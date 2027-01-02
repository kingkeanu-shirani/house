"""The guide's commands on real HOUSE episodes with a tiny random model, on the CPU (docs/TRAINING.md "Tests"). It
learns the four commands of one short demonstration by heart, no more, so that some of its replies are commands and the
episodes of a group do not all earn the same. Shown is that SFT, RL and the evaluation run one after the other, and that
memory stays level. About ten minutes.

    python -m unittest training/tests/test_end_to_end.py
"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil

TRAINING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TRAINING))

from house_training import refuse_as_training_data  # noqa: E402
from house_sim.rl.rollouts import read, replay  # noqa: E402
from house_sim.rl.tasks import HELD_OUT, load_splits  # noqa: E402

DEMONSTRATION = "T-5ad61b6881821b-01"       # go to the dock, dock, wait, done
TASKS = (DEMONSTRATION, "T-ce25a2474ffb3d-01")
UPDATES, WARM = 12, 4       # memory is compared from update WARM on: the first ones import, compile and fill caches


def run(script, *args, seen=None):
    """A command of the guide -> what it printed; seen(process) is called while it runs."""
    command = [sys.executable, str(TRAINING / script), *map(str, args)]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    while seen and process.poll() is None:
        seen(psutil.Process(process.pid))
        time.sleep(0.2)
    out = process.communicate()[0]
    if process.returncode:
        raise AssertionError("{} ended with {}".format(script, process.returncode))
    return out


class TestEndToEnd(unittest.TestCase):
    def test_sft_rl_and_evaluation_on_real_episodes(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            heldout = load_splits()["heldout"][:2]
            rows = [{"catalog_id": cid, "risk": 0, "reference_steps": 5, "reference_acts": True, "eligible": not why,
                     "why": why} for why, tasks in (([], TASKS), ([HELD_OUT], heldout)) for cid in tasks]
            (folder / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            sample = (TRAINING.parent / "datasets" / "sample" / "sft.jsonl").read_text(encoding="utf-8").splitlines()
            (folder / "sft.jsonl").write_text(next(line for line in sample if DEMONSTRATION in line), encoding="utf-8")
            run("tests/tiny.py", folder / "base")
            print("\nsft:", run("train_sft.py", folder, "--model", folder / "base", "--out", folder / "sft", "--lr",
                                "0.01", "--epochs", "60", "--batch", "2").splitlines()[-1])
            memory, log = {}, folder / "grpo" / "log.jsonl"

            def watch(process):
                try:
                    update = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
                    # the trainer is the largest: with a virtual environment the process started here is its launcher
                    family = [process] + process.children(recursive=True)
                    *workers, trainer = sorted(p.memory_info().rss for p in family)
                    old = memory.get(update, (0, 0))
                    memory[update] = (max(old[0], trainer), max(old[1], sum(workers)))
                except psutil.NoSuchProcess:
                    pass
            run("train_grpo.py", "--model", folder / "sft", "--rows", folder / "rows.jsonl", "--out", folder / "grpo",
                "--updates", UPDATES, "--groups", "1", "--group", "3", "--workers", "3", "--max-steps", "6",
                "--max-new-tokens", "32", "--lr", "0.001", "--stop-kl", "10", seen=watch)
            lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            for line in lines:
                print({key: line.get(key) for key in (
                    "tasks", "reward", "success", "turns", "learned_from", "steps", "kl_start", "play_s", "learn_s")})
            print("memory in MB by update (trainer, workers):",
                  {update: tuple(x // 2 ** 20 for x in pair) for update, pair in sorted(memory.items())})
            rollouts = list(read(folder / "grpo" / "rollouts.jsonl.gz"))
            self.assertEqual(len(lines), UPDATES)
            self.assertEqual(len(rollouts), 3 * UPDATES)
            self.assertTrue(any(line["learned_from"] for line in lines), "no group whose members earned differently")
            for rollout in rollouts:
                refuse_as_training_data(rollout["catalog_id"], rollout["house_seed"])
                self.assertNotEqual(rollout["end_reason"], "worker_error", rollout.get("error"))
            self.assertEqual(replay(rollouts[-1]), rollouts[-1])
            trainer = [memory[update][0] for update in sorted(memory) if update >= WARM]
            self.assertLess(max(trainer) - trainer[0], 100 * 2 ** 20)
            table = run("evaluate.py", folder / "sft", folder / "grpo", "--rows", folder / "rows.jsonl", "--out",
                        folder / "eval", "--episodes", "2", "--workers", "2", "--max-steps", "2",
                        "--max-new-tokens", "16")
            print(table)
            played = [[{key: rollout[key] for key in ("tag", "catalog_id", "house_seed", "nonce_key", "evaluation")}
                       for rollout in read(folder / "eval" / "rollouts_{}.jsonl.gz".format(number))]
                      for number in (0, 1)]
            self.assertEqual(played[0], played[1])              # the same tasks, houses and nonces for both models
            self.assertEqual(len(played[0]), 6)
            self.assertTrue(all(job["evaluation"] for job in played[0]))
            self.assertEqual({job["catalog_id"] for job in played[0][:2]}, set(heldout))


if __name__ == "__main__":
    unittest.main()
