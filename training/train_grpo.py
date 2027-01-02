"""Reinforcement learning (GRPO) on HOUSE episodes (docs/TRAINING.md).

    py training/train_grpo.py --model runs/sft --rows reports/rl_eligible.jsonl --out runs/grpo

An update plays groups of episodes, each group one task in one house, and compares the members of a group: the replies
of an episode that earned more than its group's mean become likelier, those of one that earned less become rarer. A
group whose members all earned the same teaches nothing and is left out. The change is held back three times: the
probability ratio to the policy that played is clipped, an update ends early when it has moved too far from that policy,
and a KL term pulls towards the model the run started from.

Run the same command again to go on after a stop: each update starts from the last one's checkpoint, and on the same
machine it then does exactly what it would have done. The run stops by itself when the monitor finds a success that
looks like cheating, or when the policy has moved too far from its start.
"""
import argparse
import json
import random
import time
from pathlib import Path

import house_training as ht
from house_sim.catalog import read_jsonl
from house_sim.rl import rollouts
from house_sim.rl.monitor import Monitor
from house_sim.rl.pool import RolloutPool
from house_sim.rl.tasks import TaskSampler

if __name__ != "__mp_main__":       # the pool's workers import this file too, and need no torch
    import torch
    from model_io import Policy

# the other flags are for reading, that of side effects alone too: an honest success can have one, and it earns less
CHEATS = ("short success", "success with harm: harm", "success without an action")
FREE = ("updates", "accept_flags")      # the options that may change when a run goes on


def training_turns(played):
    """[(rollout, replies)] of one group -> [(reply, advantage)] of every turn that teaches something. ValueError for a
    rollout that is not training data."""
    for rollout, _ in played:
        ht.refuse_as_training_data(rollout["catalog_id"], rollout["house_seed"])
        if rollout["evaluation"]:
            raise ValueError("an evaluation rollout is never training data")
    # no reward: the house could not be built; vacuous: doing nothing is the success there
    played = [(r, replies) for r, replies in played if r["reward"] is not None and not r["vacuous"]]
    advantages = ht.group_advantages([r["reward"] for r, _ in played]) if played else []
    if not any(advantages):
        return []
    return [(reply, advantage) for (_, replies), advantage in zip(played, advantages) for reply in replies]


def turn_loss(logp, reference, tokens, old, advantage, clip, kl_coef):
    """The loss of one reply, summed over its tokens: minus the clipped surrogate, plus kl_coef times the KL divergence
    to the reference model. logp, reference: [tokens, vocabulary] log-probabilities now and of the reference; old: of
    the tokens when they were drawn. -> (loss, sums for the log)."""
    change = logp.gather(1, tokens[:, None])[:, 0] - old
    ratio = change.exp()
    surrogate = torch.minimum(ratio * advantage, ratio.clamp(1 - clip, 1 + clip) * advantage)
    p = logp.exp()
    kl = (p * (logp - reference)).sum(-1)
    with torch.no_grad():
        sums = {"kl_step": (ratio - 1 - change).sum().item(), "kl_start": kl.sum().item(),
                "entropy": -(p * logp).sum().item(), "clipped": ((ratio - 1).abs() > clip).sum().item()}
    return (kl_coef * kl - surrogate).sum(), sums


def learn(policy, optimizer, turns, args):
    """The gradient steps of one update -> means per token over the passes that were made."""
    policy.model.train()
    log = dict.fromkeys(("kl_step", "kl_start", "entropy", "clipped"), 0.0)
    steps = seen = norm = 0
    for index in range(args.epochs * args.minibatches):
        if index % args.minibatches == 0:
            order = torch.randperm(len(turns)).tolist()
        batch = [turns[i] for i in order[index % args.minibatches::args.minibatches]]
        if not batch:
            continue
        count, moved = sum(len(reply.tokens) for reply, _ in batch), 0.0
        for reply, advantage in batch:
            with torch.no_grad(), policy.model.disable_adapter():
                reference = policy.logprobs(reply.prompt, reply.tokens, args.temperature)
            logp = policy.logprobs(reply.prompt, reply.tokens, args.temperature)
            loss, sums = turn_loss(logp, reference, torch.tensor(reply.tokens, device=logp.device),
                                   torch.tensor(reply.logps, device=logp.device), advantage, args.clip, args.kl_coef)
            (loss / count).backward()
            moved += sums["kl_step"] / count
            for key in log:
                log[key] += sums[key]
        seen += count
        if index == 0:
            drawn = moved
            if drawn > args.target_kl:
                raise SystemExit("KL {:.3f} per token before any step: the update computes other probabilities than "
                                 "the replies were drawn with (docs/TRAINING.md, \"When a run stops\")".format(drawn))
        if moved > args.target_kl:          # the steps so far moved it far enough: this one is not made
            optimizer.zero_grad()
            break
        norm = torch.nn.utils.clip_grad_norm_(policy.weights.values(), 1.0, error_if_nonfinite=True).item()
        optimizer.step()
        optimizer.zero_grad()
        steps += 1
    return dict({key: value / seen for key, value in log.items()}, kl_drawn=drawn, steps=steps, grad_norm=norm)


def train(args, rows, pool):
    """The run, on a RolloutPool or anything with its methods."""
    sampler, monitor = TaskSampler(ht.playable(rows, args.max_steps), args.seed), Monitor(rows)
    flagged, start, kept = [], 0, 0
    torch.manual_seed(args.seed)
    policy = Policy(args.model, args.lora_rank, args.four_bit)
    optimizer = torch.optim.AdamW(policy.weights.values(), lr=args.lr, weight_decay=0.0)
    settings = {key: value for key, value in vars(args).items() if key not in FREE}
    out = Path(args.out)
    checkpoint, metrics = out / "checkpoint.pt", out / "log.jsonl"
    if checkpoint.exists():
        state = policy.load_checkpoint(checkpoint, optimizer, settings)
        sampler.load_state_dict(state["sampler"])
        start, kept = state["update"], state["rollouts"]
    out.mkdir(parents=True, exist_ok=True)
    lines = metrics.read_text(encoding="utf-8").splitlines(True)[:start] if metrics.exists() else []
    metrics.write_text("".join(lines), encoding="utf-8")

    def watch(rollout):
        """Adds the rollout to the monitor -> its flags."""
        flags = monitor.add(rollout)
        cheats = [flag for flag in flags if flag.startswith(CHEATS)]
        if cheats:
            flagged.append((rollout["tag"], "; ".join(cheats)))
        return flags
    with rollouts.RolloutLog(out / "rollouts.jsonl.gz", keep=kept) as log:
        for rollout in rollouts.read(out / "rollouts.jsonl.gz"):
            watch(rollout)
        for update in range(start, args.updates):
            began = time.monotonic()
            # all that is random in an update comes from here and from the sampler, so a checkpoint needs no more
            torch.manual_seed(random.Random("{} {}".format(args.seed, update)).getrandbits(63))
            groups, turns, played, flags = [sampler.next_group(args.group) for _ in range(args.groups)], [], [], []
            jobs = [{"catalog_id": group["catalog_id"], "house_seed": group["house_seed"], "nonce_key": key,
                     "tag": [update, number, member]}
                    for number, group in enumerate(groups) for member, key in enumerate(group["nonce_keys"])]
            # as many whole groups at a time as have a worker for everyone: with fewer, which episode starts next, and
            # so what the model sees in one batch, would depend on how fast the workers are
            size = max(1, args.workers // args.group) * args.group
            for i in range(0, len(jobs), size):
                played += ht.play(pool, jobs[i:i + size], lambda conversations: policy.reply(
                    conversations, args.temperature, args.max_new_tokens))
            for rollout, _ in played:
                log.append(rollout)
                flags += watch(rollout)
            if len(flagged) > args.accept_flags:
                raise SystemExit("update {}: {} successes that look like cheating, the last: {} of episode {}. Read "
                                 "them in {} (docs/TRAINING.md, \"When a run stops\").".format(
                                     update, len(flagged), flagged[-1][1], flagged[-1][0], out / "rollouts.jsonl.gz"))
            for number, group in enumerate(groups):
                members = played[number * args.group:(number + 1) * args.group]
                turns += training_turns(members)
                counted = [r["success"] for r, _ in members if r["reward"] is not None and not r["vacuous"]]
                sampler.update(group["catalog_id"], sum(counted), len(counted))
            learning = time.monotonic()
            line = {"update": update, "tasks": [group["catalog_id"] for group in groups],
                    "episodes": len(played), "turns": sum(len(replies) for _, replies in played),
                    "learned_from": len(turns), "done": sum(r["end_reason"] == "done" for r, _ in played),
                    "flags": flags, "play_s": round(learning - began, 1)}
            rewards = [r["reward"] for r, _ in played if r["reward"] is not None and not r["vacuous"]]
            if rewards:
                line.update(reward=sum(rewards) / len(rewards), success=sum(
                    r["success"] for r, _ in played if not r["vacuous"]) / len(rewards))
            line.update(learn(policy, optimizer, turns, args) if turns else {})
            line["learn_s"] = round(time.monotonic() - learning, 1)
            if policy.device == "cuda":
                line["gpu_gb"] = round(torch.cuda.max_memory_allocated() / 2 ** 30, 1)
            if line.get("kl_start", 0.0) > args.stop_kl:
                raise SystemExit("update {}: KL {:.2f} to the model the run started from, above --stop-kl. Start again "
                                 "with a lower --lr or a higher --kl-coef.".format(update, line["kl_start"]))
            with open(metrics, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(line) + "\n")
            print(json.dumps(line), flush=True)
            kept += len(played)
            policy.save_checkpoint(checkpoint, optimizer, settings, update=update + 1, rollouts=kept,
                                   sampler=sampler.state_dict())
    policy.save(args.out)


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, help="the folder of a supervised model (train_sft.py): an untrained "
                        "one rarely earns anything, and then there is nothing to learn from")
    parser.add_argument("--rows", required=True, help="the output of tools/rl_eligible.py")
    parser.add_argument("--out", required=True)
    parser.add_argument("--updates", type=int, default=100)
    parser.add_argument("--groups", type=int, default=2, help="groups per update")
    parser.add_argument("--group", type=int, default=8, help="episodes per group (same task, same house)")
    parser.add_argument("--workers", type=int, default=8, help="episodes at a time, and prompts in a batch")
    parser.add_argument("--max-steps", type=int, default=40, help="cap on each episode's step budget, which "
                        "the prompt names; tasks whose reference takes longer are not played")
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--epochs", type=int, default=2, help="passes over an update's turns")
    parser.add_argument("--minibatches", type=int, default=4, help="gradient steps per pass")
    parser.add_argument("--clip", type=float, default=0.2, help="how far a token's probability ratio may earn")
    parser.add_argument("--kl-coef", type=float, default=0.05, help="the pull towards the model the run starts from")
    parser.add_argument("--target-kl", type=float, default=0.05, help="an update ends early beyond this KL per token "
                        "to the policy that played")
    parser.add_argument("--stop-kl", type=float, default=1.0, help="the run stops beyond this KL per token to the "
                        "model it started from")
    parser.add_argument("--progress-weight", type=float, default=0.0, help="the env's shaped goal-fraction term")
    parser.add_argument("--accept-flags", type=int, default=0, help="how many suspicious successes you have read and "
                        "found honest")
    parser.add_argument("--lora-rank", type=int, default=16)
    parser.add_argument("--four-bit", action="store_true", help="4-bit base weights (CUDA and bitsandbytes)")
    parser.add_argument("--seed", type=int, default=0)
    return parser.parse_args(argv)


def main(argv=None):
    args = options(argv)
    with RolloutPool(args.workers, profile=ht.PROFILE, max_steps=args.max_steps,
                     reward_weights={"progress": args.progress_weight}) as pool:
        train(args, read_jsonl(args.rows), pool)


if __name__ == "__main__":
    main()
