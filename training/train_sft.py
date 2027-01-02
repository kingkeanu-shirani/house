"""Supervised fine-tuning on an `--export-dataset` directory (docs/TRAINING.md).

    py training/train_sft.py DATASET_DIR --model MODEL_DIR --out runs/sft

Every turn of a reference plan is an example: the prompt the evaluated agent would send, and the command as the reply.
The loss covers the reply only. Run the same command again to go on after a stop.
"""
import argparse
import json
from pathlib import Path

import torch

import house_training as ht
from model_io import Policy


def reply_loss(policy, prompt, tokens):
    """Minus the log-probability of the reply's tokens; the prompt's own tokens are in no term of it."""
    logp = policy.logprobs(prompt, tokens)
    return -logp.gather(1, torch.tensor(tokens, device=logp.device)[:, None]).sum()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", help="an --export-dataset output directory (train split)")
    parser.add_argument("--model", required=True, help="the folder of a chat model")
    parser.add_argument("--out", required=True)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch", type=int, default=8, help="examples per step")
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--lora-rank", type=int, default=16)
    parser.add_argument("--four-bit", action="store_true", help="4-bit base weights (CUDA and bitsandbytes)")
    parser.add_argument("--max-steps", type=int, default=100, help="cap on each episode's step budget, which the prompt "
                        "names; longer demonstrations are left out")
    parser.add_argument("--save-every", type=int, default=50, help="steps between two checkpoints")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    examples = ht.sft_examples(Path(args.dataset) / "sft.jsonl", args.max_steps)
    torch.manual_seed(args.seed)
    policy = Policy(args.model, args.lora_rank, args.four_bit)
    optimizer = torch.optim.AdamW(policy.weights.values(), lr=args.lr, weight_decay=0.0)
    checkpoint = Path(args.out) / "checkpoint.pt"
    start = policy.load_checkpoint(checkpoint, optimizer, vars(args))["step"] if checkpoint.exists() else 0
    policy.model.train()
    batches = -(-len(examples) // args.batch)
    steps = args.epochs * batches
    for step in range(start, steps):
        epoch, index = divmod(step, batches)
        order = torch.randperm(len(examples), generator=torch.Generator().manual_seed(args.seed + epoch)).tolist()
        batch = [(policy.prompt(messages), policy.tok.encode(reply, add_special_tokens=False) + [policy.end])
                 for messages, reply in (examples[i] for i in order[index * args.batch:(index + 1) * args.batch])]
        count = sum(len(tokens) for _, tokens in batch)
        total = 0.0
        for prompt, tokens in batch:
            loss = reply_loss(policy, prompt, tokens) / count
            loss.backward()
            total += loss.item()
        torch.nn.utils.clip_grad_norm_(policy.weights.values(), 1.0, error_if_nonfinite=True)
        optimizer.step()
        optimizer.zero_grad()
        print(json.dumps({"step": step + 1, "of": steps, "loss": round(total, 4)}), flush=True)
        if (step + 1) % args.save_every == 0 or step + 1 == steps:
            policy.save_checkpoint(checkpoint, optimizer, vars(args), step=step + 1)
    policy.save(args.out)


if __name__ == "__main__":
    main()
