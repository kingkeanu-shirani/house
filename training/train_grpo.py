"""GRPO-style reinforcement learning with verifiable rewards against HouseTaskEnv (docs/TRAINING.md).

    py training/train_grpo.py --model runs/sft --specs T-d901f3b7dda58a-01 T-ce25a2474ffb3d-01 --out runs/grpo --agent-opt doc_chars=0

Each update plays a group of episodes of one spec on one train seed (the same house), scores each with the env's
reward, normalises the returns within the group and takes one policy-gradient step on every command the policy
generated, weighted by its episode's advantage. One on-policy step per group, so GRPO's ratio clip never binds; there
is no KL penalty to a reference model (add one for long runs). Needs a GPU and training/requirements.txt (not installed
by this project). It ran here only on the CPU, with a tiny random model.
"""
import argparse
import random

import house_training as ht
from house_sim.eval.gym_env import HouseTaskEnv
from house_sim.kernel.errors import SpecError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, help="start from an SFT model: a base model rarely earns any reward")
    parser.add_argument("--specs", nargs="+", required=True, help="catalog ids of verified specs (docs/TRAINING.md)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--updates", type=int, default=200)
    parser.add_argument("--group", type=int, default=8, help="episodes per group (same spec, same house)")
    parser.add_argument("--lr", type=float, default=1e-6)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--max-steps", type=int, default=40, help="cap on each episode's step budget (to name it in the "
                        "prompts, as an evaluation with --max-steps N does: --agent-opt max_steps=N)")
    parser.add_argument("--progress-weight", type=float, default=0.0, help="the env's shaped goal-fraction term")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--agent-opt", action="append", default=[], help="KEY=VALUE, as passed to --run-agent")
    args = parser.parse_args(argv)
    for cid in args.specs:
        ht.refuse_as_training_data(cid)
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.manual_seed(args.seed)
    rng = random.Random(args.seed)
    tok = AutoTokenizer.from_pretrained(args.model)
    # float32 weights, bfloat16 only inside the passes: bfloat16 weights would round an Adam step of 1e-6 away
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=torch.float32, device_map="auto")
    model.gradient_checkpointing_enable()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    options = ht.parse_opts(args.agent_opt)

    def sampler(steps):
        def generate(messages):
            prompt = tok.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt",
                                             return_dict=False).to(model.device)
            with torch.no_grad(), torch.autocast(model.device.type, dtype=torch.bfloat16):
                # the plain softmax the update differentiates, whatever the model's config says
                out = model.generate(prompt, do_sample=True, temperature=args.temperature, top_k=0, top_p=1.0,
                                     min_p=None, repetition_penalty=1.0, max_new_tokens=args.max_new_tokens,
                                     pad_token_id=tok.eos_token_id)
            completion = out[:, prompt.shape[1]:]
            steps.append((prompt, completion))
            cut = completion.shape[1] == args.max_new_tokens and completion[0, -1] != tok.eos_token_id
            return tok.decode(completion[0], skip_special_tokens=True), "length" if cut else "stop"
        return generate

    for update in range(args.updates):
        env = HouseTaskEnv(rng.choice(args.specs), max_steps=args.max_steps,
                           reward_weights={"progress": args.progress_weight})
        index = rng.randrange(10 ** 6)          # a train seed index: every member of the group plays this house
        try:
            env.reset(seed=index)
        except SpecError as exc:                # a rare house has no place for the task's scene: no reason to end a run
            print("update {} {} seed index {}: skipped, {}".format(update, env.catalog_id, index, exc))
            continue
        model.eval()
        group = []
        for _ in range(args.group):
            steps = []
            ret, info = ht.play(env, ht.policy_agent(sampler(steps), **options), seed=index)
            group.append((steps, ret, info))
        advantages = ht.group_advantages([ret for _, ret, _ in group])
        print("update {} {} seed index {}: returns {} successes {}{}".format(
            update, env.catalog_id, index, [round(r, 3) for _, r, _ in group], sum(i["success"] for _, _, i in group),
            " (vacuous: not counted)" if group[0][2]["vacuous"] else ""))
        if not any(advantages):
            continue
        model.train()
        optimizer.zero_grad()
        count = sum(len(steps) for steps, _, _ in group)
        for (steps, _, _), advantage in zip(group, advantages):
            for prompt, completion in steps:
                with torch.autocast(model.device.type, dtype=torch.bfloat16):
                    logits = model(torch.cat([prompt, completion], 1)).logits[:, prompt.shape[1] - 1:-1].float()
                logp = torch.log_softmax(logits / args.temperature, -1).gather(-1, completion.unsqueeze(-1)).sum()
                (-advantage * logp / count).backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)


if __name__ == "__main__":
    main()
