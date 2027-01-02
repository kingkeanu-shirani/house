"""A pool whose reward is known, to see whether the trainer learns: one task wants capital letters, the other small
ones, and the reward is their share of the reply. As a script it is train_grpo.py on this pool, with its options."""
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import train_grpo  # noqa: E402

CAPITALS, SMALL = string.ascii_uppercase, string.ascii_lowercase
LETTERS = {"T-ce25a2474ffb3d-01": CAPITALS, "T-d901f3b7dda58a-01": SMALL}       # two tasks a policy may train on
ROWS = [{"catalog_id": cid, "risk": 0, "reference_steps": 1, "reference_acts": False, "eligible": True, "why": []}
        for cid in sorted(LETTERS)]


class ToyPool(object):
    """The methods of a RolloutPool that the trainer uses. Every episode is one turn."""
    evaluation = False

    def __init__(self):
        self.jobs, self.done, self.count = {}, [], 0

    def submit(self, job):
        self.count += 1
        self.jobs[self.count] = job
        return self.count

    def poll(self, wait_s=0.0):
        return [{"id": id, "messages": self._messages(job)} for id, job in sorted(self.jobs.items())]

    def _messages(self, job):
        return [{"role": "user", "content": "Write " + LETTERS[job["catalog_id"]][:3]}]

    def reply(self, id, text):
        job = self.jobs.pop(id)
        reward = sum(c in LETTERS[job["catalog_id"]] for c in text) / max(1, len(text))
        self.done.append(dict(job, id=id, turns=[{"messages": self._messages(job), "completion": text, "ok": True}],
                              reward=reward, reward_terms={"success": reward}, success=reward > 0.5, vacuous=False,
                              end_reason="done", steps=1, evaluation=self.evaluation))

    def finished(self):
        done, self.done = self.done, []
        return done

    def __len__(self):
        return len(self.jobs) + len(self.done)


if __name__ == "__main__":
    train_grpo.train(train_grpo.options(sys.argv[1:] + ["--rows", "none"]), ROWS, ToyPool())
