"""What the trainers share and that needs only the standard library (docs/TRAINING.md): the demonstrations of an export
as prompts and replies, episodes played in a rollout pool, and a group's advantages.

Every prompt comes from the harness's own LLMAgent with the profile PROFILE, here, in the pool and in an evaluation: the
model is trained on the prompts it is evaluated on.
"""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # run from a checkout without installing

from house_sim.eval.common import load_authored  # noqa: E402
from house_sim.eval.gym_env import HouseTaskEnv  # noqa: E402
from house_sim.eval.llm import RESERVED_COMMAND_KEYS, FakeTransport, LLMAgent  # noqa: E402
from house_sim.eval.run import _step_budget  # noqa: E402
from house_sim.rl.pool import LOOPBACK  # noqa: E402
from house_sim.rl.profile import SHOW, unlisted  # noqa: E402
from house_sim.rl.tasks import refuse_as_training_data  # noqa: E402

PROFILE = "compact"
HANDLE = re.compile("obj_[0-9a-f]{8,16}")


def _records(path):
    """An export's records; ValueError for one of a held-out task or of a house outside the train split."""
    with open(str(path), encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    for record in records:
        meta = record["meta"]
        refuse_as_training_data(meta["catalog_id"], meta.get("seed"))
        if meta.get("split") != "train":
            raise ValueError("{}: a record of split {!r} is not training data".format(path, meta.get("split")))
    return records


def _reply(command):
    """The command as the JSON reply the agent parses back unchanged: a parameter named like one of the reply's own keys
    (add_to_list's note; the reply's note is the memory note) goes under params."""
    nested = {k: v for k, v in command.items()
              if k in RESERVED_COMMAND_KEYS and k not in ("action", "target", "destination")}
    reply = {k: v for k, v in command.items() if k not in nested}
    if nested:
        reply["params"] = nested
    return json.dumps(reply, ensure_ascii=False, sort_keys=True)


def sft_examples(path, max_steps):
    """sft.jsonl of an export -> [(messages, reply)]: what the harness's agent asks when the reference's commands answer
    it. Before an action whose parameters the prompt does not list comes the show request a model needs there too.
    max_steps: the cap on an episode's steps, which the prompts of the pool name too; a longer demonstration is left
    out. So is a command on a handle its prompt does not show: handles are random, and it would teach to invent them."""
    out, sent, catalogs, command, specs = [], None, {}, {}, load_authored()[0]

    def answer(url, headers, body):
        nonlocal sent
        messages = body["messages"]
        ask = {"action": SHOW, "target": unlisted(messages, command)}
        sent = _reply(command if ask["target"] is None or sent == _reply(ask) else ask)
        if set(HANDLE.findall(sent)) <= set(HANDLE.findall(json.dumps(messages))):
            out.append((messages, sent))
        return {"choices": [{"message": {"content": sent}}], "usage": {}}
    agent = LLMAgent("openai-compatible", model="reference", base_url=LOOPBACK, transport=FakeTransport(answer),
                     use_cache=False, profile=PROFILE, max_steps=max_steps)
    for record in _records(path):
        meta, result = record["meta"], None
        agent.max_steps = min(max_steps, _step_budget(specs[meta["catalog_id"]], meta["seed"], False))
        if sum(turn["action"]["action"] != "done" for turn in record["turns"]) > agent.max_steps:
            continue
        camera = meta.get("camera")         # the camera decides which actions there are
        if camera not in catalogs:
            catalogs[camera] = HouseTaskEnv(meta["catalog_id"], camera=camera).reset()[1]["action_catalog"]
        agent.reset(record["instruction"], record["turns"][0]["observation"], catalogs[camera])
        for turn in record["turns"]:
            command = turn["action"]
            if agent.act(turn["observation"], result) != command:
                raise ValueError("{}: the agent reads another command than {}".format(path, command))
            result = turn.get("result")
    return out


def play(pool, jobs, generate):
    """Plays the jobs in the pool with generate([messages]) -> [reply with a .text] -> [(rollout, its replies, one per
    turn)], in the order of the jobs. Each batch waits until no worker computes: what the model sees together then does
    not depend on how fast a worker was, and a run can be repeated bit by bit."""
    ids = [pool.submit(job) for job in jobs]
    rollouts, replies = {}, {id: [] for id in ids}
    while len(pool):
        prompts = pool.poll(3600)
        if prompts:
            for prompt, reply in zip(prompts, generate([prompt["messages"] for prompt in prompts])):
                replies[prompt["id"]].append(reply)
                pool.reply(prompt["id"], reply.text)
        rollouts.update((rollout["id"], rollout) for rollout in pool.finished())
    return [(rollouts[id], replies[id]) for id in ids]


def playable(rows, max_steps):
    """The eligibility rows of the tasks whose reference gets by with max_steps: on the others nothing can be earned."""
    return [row for row in rows if (row["reference_steps"] or 0) <= max_steps]


def group_advantages(returns):
    """GRPO's advantage: each return minus the group mean, over the group's standard deviation (all zero when every
    member scored the same: such a group carries no signal)."""
    if max(returns) - min(returns) < 1e-9:      # the same score, apart from rounding (progress terms, the mean)
        return [0.0] * len(returns)
    mean = sum(returns) / len(returns)
    std = math.sqrt(sum((r - mean) ** 2 for r in returns) / len(returns))
    return [(r - mean) / std for r in returns]
