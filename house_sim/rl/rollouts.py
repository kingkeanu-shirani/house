"""The rollouts of a training run on disk, and their replay (docs/TRAINING.md "The rollout pool").

A log is JSON lines, one rollout of rl/pool.py each, and every line is a gzip member of its own: `zcat` and gzip.open
read the file, a crash can only cut the last line short, and RolloutLog drops that one when it goes on.

A rollout holds what an episode depends on: the task, the house, the nonce key, the pool's options and every reply.
replay() plays it again in a new process, from a fresh build, so `replay(rollout) == rollout` says that the logged
reward is what the house gives for these replies, on the same code.
"""
import gzip
import json
import os
import zlib
from pathlib import Path

from ..eval import splits
from .pool import RolloutPool


def _members(stream):
    """(text, end offset) of every whole gzip member of a file; one that is cut short ends it."""
    data = b""
    while True:
        unzip, text = zlib.decompressobj(31), []
        while not unzip.eof:
            data = data or stream.read(1 << 20)
            if not data:
                return
            text.append(unzip.decompress(data))
            data = unzip.unused_data
        yield b"".join(text), stream.tell() - len(data)


def read(path):
    """The rollouts of a log, in order. A last one cut short by a crash is left out."""
    with open(str(path), "rb") as stream:
        for text, _ in _members(stream):
            yield json.loads(text)


class RolloutLog(object):
    """Appends to a log, a new or an existing one. keep=N drops all but the first N rollouts: a run that resumes from a
    checkpoint goes on from the log as it was then."""

    def __init__(self, path, keep=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._stream = open(str(path), "a+b")
        self._stream.seek(0)
        end = count = 0
        for _, offset in _members(self._stream):
            if count == keep:
                break
            end, count = offset, count + 1
        if keep is not None and count < keep:
            self.close()
            raise ValueError("{} holds {} whole rollouts, not {}".format(path, count, keep))
        self._stream.truncate(end)

    def append(self, rollout):
        line = json.dumps(rollout, sort_keys=True, allow_nan=False) + "\n"
        self._stream.write(gzip.compress(line.encode("ascii"), mtime=0))
        self._stream.flush()
        os.fsync(self._stream.fileno())     # a checkpoint counts on it, also after a power failure

    def close(self):
        self._stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def replay(rollout):
    """The rollout played again with its logged replies. ValueError when the house asks something else than it did."""
    if rollout["end_reason"] == "worker_error":
        raise ValueError("a worker error has no outcome to replay")
    seed, turns = rollout["house_seed"], iter(rollout["turns"])
    kind = "dev_seed" if splits.seed_tag(rollout["catalog_id"], seed).startswith("dev:") else "house_seed"
    with RolloutPool(1, profile=rollout["profile"], max_steps=rollout["max_steps"],
                     reward_weights=rollout["reward_weights"], evaluation=rollout["evaluation"],
                     share_builds=False) as pool:
        pool.submit({"catalog_id": rollout["catalog_id"], kind: seed, "nonce_key": rollout["nonce_key"],
                     "tag": rollout["tag"]})
        n, done = 0, []
        while not done:
            for prompt in pool.poll(1.0):
                turn, n = next(turns, None), n + 1
                if turn is None or turn["messages"] != prompt["messages"]:
                    raise ValueError("the prompt of turn {} is not the logged one".format(n))
                pool.reply(prompt["id"], turn["completion"])
            done = pool.finished()
    return dict(done[0], id=rollout["id"])
