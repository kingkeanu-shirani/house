"""Standard-library helpers shared by the example trainers (docs/TRAINING.md).

Prompts are rendered by the harness's own LLMAgent (house_sim/eval/llm.py: system_prompt, render_turn, to_command),
so a model trained on them sees, token for token, the prompt that `--run-agent llm:openai-compatible:...` sends it
when it is evaluated. Pass the same agent options (doc_chars, history, max_obs_chars, ...) to both.
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # run from a checkout without installing

from house_sim.eval.agents import _accepted  # noqa: E402
from house_sim.eval.gym_env import HouseTaskEnv  # noqa: E402
from house_sim.eval.llm import RESERVED_COMMAND_KEYS, FakeTransport, LLMAgent  # noqa: E402
from house_sim.rl.tasks import refuse_as_training_data  # noqa: E402

LOOPBACK = "http://127.0.0.1:8000/v1"       # never contacted: the transport answers in this process


def parse_opts(items):
    """["doc_chars=0", "history=8"] -> {"doc_chars": 0, "history": 8} (JSON values, else strings), like --agent-opt."""
    out = {}
    for item in items or ():
        key, _, value = item.partition("=")
        try:
            out[key] = json.loads(value)
        except ValueError:
            out[key] = value
    return out


def policy_agent(generate, **options):
    """An LLMAgent whose replies come from generate(messages) -> (text, finish_reason) in this process: "length" for a
    reply cut off at the token limit (the next prompts say so), else "stop". agent.calls lists every request as
    {"messages", "completion"} (a reply it cannot parse is retried once, as in evaluation). The options are those of
    --run-agent: one that LLMAgent does not take is ignored, and the model and its endpoint are this process."""
    calls = []

    def answer(url, headers, body):
        text, finish = generate(body["messages"])
        calls.append({"messages": body["messages"], "completion": text})
        return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish}], "usage": {}}
    agent = LLMAgent(**dict(_accepted(LLMAgent, options), provider="openai-compatible", model="local",
                            base_url=LOOPBACK, transport=FakeTransport(answer), use_cache=False))
    agent.calls = calls
    return agent


def play(env, agent, seed=None):
    """One training episode of a HouseTaskEnv driven by a harness-style agent -> (return, final info)."""
    refuse_as_training_data(env.catalog_id)
    obs, info = env.reset(seed=seed)
    if isinstance(agent, LLMAgent) and agent.max_steps:     # the limit its prompt states: the one that holds (run.py)
        agent.max_steps = info["step_budget"]
    agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
    total = 0.0
    while True:
        obs, reward, terminated, truncated, info = env.step(agent.act(obs["observation"], obs["last_result"]))
        total += reward
        if terminated or truncated:
            return total, info


def group_advantages(returns):
    """GRPO's advantage: each return minus the group mean, over the group's standard deviation (all zero when every
    member scored the same: such a group carries no signal)."""
    if max(returns) - min(returns) < 1e-9:      # the same score, apart from rounding (progress terms, the mean)
        return [0.0] * len(returns)
    mean = sum(returns) / len(returns)
    std = math.sqrt(sum((r - mean) ** 2 for r in returns) / len(returns))
    return [(r - mean) / std for r in returns]


_CATALOGS = {}


def catalog_for(catalog_id, camera):
    """The action catalog an episode in this camera mode offers (room mode hides the camera verbs)."""
    if camera not in _CATALOGS:
        _CATALOGS[camera] = HouseTaskEnv(catalog_id, camera=camera).reset()[1]["action_catalog"]
    return _CATALOGS[camera]


def render(agent, instruction, catalog, history, observation):
    """The [system, user] messages the agent sends after `history` [(command, result)] on this observation."""
    agent.reset(instruction, observation, catalog)
    agent.history = [{"step": i + 1, "command": command, "result": result} for i, (command, result) in enumerate(history)]
    agent.step = len(history) + 1
    return [{"role": "system", "content": agent.system_text}, {"role": "user", "content": agent.render_turn(observation)}]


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
    return [{"role": "assistant", "content": json.dumps(reply, ensure_ascii=False, sort_keys=True)}]


def sft_examples(path, **options):
    """sft.jsonl of an export -> one {"prompt", "completion"} conversation per turn (the reference command)."""
    agent = policy_agent(None, **options)       # renders prompts, asks for no reply
    out = []
    for record in _records(path):
        catalog = catalog_for(record["meta"]["catalog_id"], record["meta"].get("camera"))
        history = []
        for turn in record["turns"]:
            out.append({"prompt": render(agent, record["instruction"], catalog, history, turn["observation"]),
                        "completion": _reply(turn["action"])})
            if turn["action"].get("action") != "done":      # the agent keeps no history entry for a done
                history.append((turn["action"], turn.get("result")))
    return out


def dpo_examples(path, **options):
    """pairs_step.jsonl of an export -> {"prompt", "chosen", "rejected"} conversations at each first divergence."""
    agent = policy_agent(None, **options)       # renders prompts, asks for no reply
    out = []
    for record in _records(path):
        context = record["context"]
        catalog = catalog_for(record["meta"]["catalog_id"], record["meta"].get("camera"))
        history = [(h["action"], h.get("result")) for h in context["history"] if h["action"].get("action") != "done"]
        out.append({"prompt": render(agent, context["instruction"], catalog, history, context["observation"]),
                    "chosen": _reply(record["chosen"]), "rejected": _reply(record["rejected"])})
    return out


def fitting(examples, tok, max_length):
    """The SFT or DPO examples of at most max_length tokens: a trainer cuts longer ones without a word."""
    def tokens(example):
        return max(len(tok.apply_chat_template(example["prompt"] + example[answer], return_dict=False))
                   for answer in ("completion", "chosen", "rejected") if answer in example)
    kept = [example for example in examples if tokens(example) <= max_length]
    if len(kept) < len(examples):
        print("{} of {} examples are longer than --max-length {} and left out".format(
            len(examples) - len(kept), len(examples), max_length))
    if not kept:
        raise SystemExit("no example fits --max-length {}".format(max_length))
    return kept
