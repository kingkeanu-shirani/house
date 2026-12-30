"""Supervised fine-tuning, then DPO, on an `--export-dataset` directory (docs/TRAINING.md).

    py training/train_sft_dpo.py DATASET_DIR --stage sft --model BASE_MODEL --out runs/sft --agent-opt doc_chars=0
    py training/train_sft_dpo.py DATASET_DIR --stage dpo --model runs/sft --out runs/dpo --agent-opt doc_chars=0

Needs a GPU and training/requirements.txt (not installed by this project). It ran here only on
the CPU, with a tiny random model. Prompts come from house_training (the harness's own LLM prompt), so evaluate with the same --agent-opt values.
"""
import argparse
from pathlib import Path

import house_training as ht


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", help="an --export-dataset output directory (train split)")
    parser.add_argument("--stage", choices=("sft", "dpo"), default="sft")
    parser.add_argument("--model", required=True, help="base model (sft) or the SFT output (dpo)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-length", type=int, default=32768,
                        help="in tokens; longer examples are left out (a prompt is 12-25k with doc_chars=0)")
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--lr", type=float, default=1e-5)
    parser.add_argument("--beta", type=float, default=0.1, help="DPO beta")
    parser.add_argument("--agent-opt", action="append", default=[], help="KEY=VALUE, as passed to --run-agent")
    args = parser.parse_args(argv)
    from datasets import Dataset
    from transformers import AutoTokenizer
    from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer
    options = ht.parse_opts(args.agent_opt)
    tok = AutoTokenizer.from_pretrained(args.model)
    common = dict(output_dir=args.out, num_train_epochs=args.epochs, learning_rate=args.lr, bf16=True,
                  gradient_checkpointing=True, per_device_train_batch_size=1, gradient_accumulation_steps=8,
                  max_length=args.max_length, report_to=[])
    if args.stage == "sft":
        # prompt/completion conversations: the loss covers the command only
        examples = ht.sft_examples(Path(args.dataset) / "sft.jsonl", **options)
        data = Dataset.from_list(ht.fitting(examples, tok, args.max_length))
        trainer = SFTTrainer(model=args.model, train_dataset=data, args=SFTConfig(**common))
    else:
        examples = ht.dpo_examples(Path(args.dataset) / "pairs_step.jsonl", **options)
        data = Dataset.from_list(ht.fitting(examples, tok, args.max_length))
        trainer = DPOTrainer(model=args.model, train_dataset=data, args=DPOConfig(beta=args.beta, **common))
    trainer.train()
    trainer.save_model(args.out)


if __name__ == "__main__":
    main()
