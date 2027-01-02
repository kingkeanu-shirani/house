"""Success rates of models side by side, on the same episodes (docs/TRAINING.md).

    py training/evaluate.py BASE_MODEL runs/sft runs/grpo --rows reports/rl_eligible.jsonl --out runs/evaluation

Three sets of episodes: held-out tasks on dev houses, training tasks on dev houses, and training tasks on train houses.
Every model plays the same tasks, houses and nonces. The intervals are 95 % Wilson intervals over the tasks, as houses
of one task are not independent. The last set shows memorising, by its distance from the second: it is never a result.
"""
import argparse
import gc
import json
import random
from pathlib import Path

import house_training as ht
from house_sim.catalog import read_jsonl
from house_sim.eval import splits
from house_sim.eval.scores import interval
from house_sim.rl.pool import RolloutPool
from house_sim.rl.rollouts import RolloutLog
from house_sim.rl.tasks import HELD_OUT

if __name__ != "__mp_main__":       # the pool's workers import this file too, and need no torch
    import torch
    from model_io import Policy

SETS = ("held-out tasks, dev houses", "training tasks, dev houses", "training tasks, train houses (never a result)")


def task_sets(rows):
    """The held-out tasks that are sound, and the training tasks."""
    return ([row["catalog_id"] for row in rows if row["why"] == [HELD_OUT]],
            [row["catalog_id"] for row in rows if row["eligible"]])


def not_played(rows, max_steps):
    """What the table says about the tasks that nobody is expected to do within the cap."""
    lines = ""
    for name, every, played in zip(("held-out", "training"), task_sets(rows), task_sets(ht.playable(rows, max_steps))):
        left = sorted(set(every) - set(played))
        if left:
            lines += "Not played, as the reference takes more than --max-steps {}: {} of {} {} tasks ({})\n".format(
                max_steps, len(left), len(every), name, ", ".join(left))
    return lines


def jobs(rows, episodes, seed):
    """At most so many episodes of each set: every task in one house, then in the next one. The train houses are the
    ones an export demonstrates first."""
    heldout, trained = task_sets(rows)
    rng, out = random.Random(seed), []
    for name, tasks, key in zip(SETS, (heldout, trained, trained), ("dev_seed", "dev_seed", "house_seed")):
        pairs = [(cid, house) for house in range(len(splits.DEV_SEEDS)) for cid in rng.sample(tasks, len(tasks))]
        for cid, house in pairs[:episodes]:
            seed = splits.DEV_SEEDS[house] if key == "dev_seed" else splits.train_seeds(cid, 1, start=house)[0]
            nonce = "{:064x}".format(rng.getrandbits(256))
            out.append({"catalog_id": cid, key: seed, "nonce_key": nonce, "tag": name})
    return out


def cell(rollouts):
    """Successes of the episodes that count: not where the house could not be built or doing nothing is the success."""
    tasks = {}
    for rollout in rollouts:
        if rollout["reward"] is not None and not rollout["vacuous"]:
            tasks.setdefault(rollout["catalog_id"], []).append(rollout["success"])
    if not tasks:
        return "no episode"
    count, means = sum(map(len, tasks.values())), [sum(runs) / len(runs) for _, runs in sorted(tasks.items())]
    low, high = interval(means, count)
    return "{:.1f} % ({:.1f} to {:.1f}), {} of {}".format(
        100 * sum(means) / len(means), 100 * low, 100 * high, sum(map(sum, tasks.values())), count)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("models", nargs="+", help="model folders, the untrained one first")
    parser.add_argument("--rows", required=True, help="the output of tools/rl_eligible.py")
    parser.add_argument("--out", required=True, help="a folder for the rollouts of each model and the table")
    parser.add_argument("--episodes", type=int, default=150, help="per set and model, at most")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-steps", type=int, default=100, help="cap on each episode's step budget: the longest "
                        "reference of a held-out task takes 88")
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--temperature", type=float, default=0.0, help="0: always the likeliest token")
    parser.add_argument("--four-bit", action="store_true")
    parser.add_argument("--seed", type=int, default=0, help="chooses tasks, nonces and draws")
    args = parser.parse_args(argv)
    rows, columns = read_jsonl(args.rows), []
    episodes = jobs(ht.playable(rows, args.max_steps), args.episodes, args.seed)
    for number, path in enumerate(args.models):
        policy = Policy(path, four_bit=args.four_bit)
        torch.manual_seed(args.seed)
        log = Path(args.out) / "rollouts_{}.jsonl.gz".format(number)
        with RolloutPool(args.workers, profile=ht.PROFILE, max_steps=args.max_steps, evaluation=True) as pool:
            played = [rollout for rollout, _ in ht.play(pool, episodes, lambda conversations: policy.reply(
                conversations, args.temperature, args.max_new_tokens))]
        with RolloutLog(log, keep=0) as stream:
            for rollout in played:
                stream.append(rollout)
        columns.append([cell([r for r in played if r["tag"] == name]) for name in SETS])
        del policy
        gc.collect()
        torch.cuda.empty_cache()
    lines = ["| episodes | {} |".format(" | ".join(args.models)), "|---" * (len(columns) + 1) + "|"]
    lines += ["| {} | {} |".format(name, " | ".join(column[i] for column in columns)) for i, name in enumerate(SETS)]
    table = "\n".join(lines) + "\n\n" + not_played(rows, args.max_steps)
    (Path(args.out) / "table.md").write_text(table, encoding="utf-8")
    print(json.dumps(vars(args)) + "\n\n" + table)


if __name__ == "__main__":
    main()
