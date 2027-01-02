"""Check the compact prompt profile on the authored specs and measure both profiles (docs/TRAINING.md).

usage: python tools/rl_prompt_check.py [--ids ID ...] [--index N] [--out FILE.jsonl]

Per spec, the reference plan is played on train seed index N (default 0) in the training env by a scripted model
that answers through LLMAgent(profile="compact"). It knows the whole plan but may only use what its prompts showed
it. At every step it takes note of each value the rest of the plan uses that the agent is given now (in the full
profile's turn, the last result, the observation or the description of the action it is about to use), and asks with the
documented show request for what its prompt lacks: that value, or the parameters of its next action. It asks only
for what the prompt names. A spec passes when

* nothing it was given and needed stayed out of reach (missing), and no prompt was over the profile's max_prompt_tokens;
* every command is valid under action_schema and arrives in the env as the reference's command;
* the episode succeeds where the reference's own run does (that run is judged without the settle window and the
  allowances of schema 4, so a reference may succeed here only).

A value is looked for as text, so a small number is found easily. Values that the agent is never given (own: amounts,
spots and words the plan chooses, or privileged knowledge of the reference) are counted apart: no prompt can show them.
Prints the token distribution (llm.estimate_tokens, 3 characters a token: an estimate, not a tokenizer) of both profiles
over resets and steps. --out appends one row per spec and skips the ids already there. Exit 1 when a spec fails.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from house_sim.eval.agents import ScriptedOracle  # noqa: E402
from house_sim.eval.common import load_authored  # noqa: E402
from house_sim.eval.gym_env import HouseTaskEnv  # noqa: E402
from house_sim.eval.llm import RESERVED_COMMAND_KEYS, FakeTransport, LLMAgent, estimate_tokens  # noqa: E402
from house_sim.kernel.realism import NONCE_KEY  # noqa: E402
from house_sim.rl.profile import CORE, MAX_SHOWN, MAX_SHOWS, PROFILES, SHOW, action_schema, unlisted  # noqa: E402

EMPTY = ("", None)      # the kernel reads these as "not given"


def valid(schema, value):
    """Whether value satisfies a schema built from the keywords action_schema uses."""
    if "anyOf" in schema:
        return any(valid(item, value) for item in schema["anyOf"])
    if ("const" in schema and value != schema["const"]) or ("enum" in schema and value not in schema["enum"]):
        return False
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    kinds = {"string": isinstance(value, str), "number": number, "integer": number and value == int(value),
             "boolean": isinstance(value, bool), "array": isinstance(value, list), "object": isinstance(value, dict)}
    if not kinds.get(schema.get("type"), True):
        return False
    if number:
        return schema.get("minimum", value) <= value <= schema.get("maximum", value)
    if isinstance(value, str):
        return len(value) >= schema.get("minLength", 0)
    if isinstance(value, list):
        return schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)) and \
            all(valid(schema.get("items", {}), item) for item in value)
    if isinstance(value, dict) and "properties" in schema:
        known = schema["properties"]
        return set(schema["required"]) <= set(value) <= set(known) and all(valid(known[k], v) for k, v in value.items())
    return True


def reply(command):
    """The command as the JSON reply LLMAgent reads back unchanged."""
    inner = {k: v for k, v in command.items()
             if k in RESERVED_COMMAND_KEYS and k not in ("action", "target", "destination")}
    out = {k: v for k, v in command.items() if k not in inner}
    return dict(out, params=inner) if inner else out


def values(item):
    """The values a command holds: strings, the handles within them, numbers and coordinate lists (each as one value)."""
    if isinstance(item, dict):
        return [v for sub in item.values() for v in values(sub)]
    if isinstance(item, list) and not (item and all(type(v) in (int, float) for v in item)):
        return [v for sub in item for v in values(sub)]
    if isinstance(item, str):
        return [item] + [handle for handle in re.findall(r"obj_\w+", item) if handle != item]
    return [] if item is None or isinstance(item, bool) else [item]


def pattern(value):
    """A regular expression finding a value in a prompt or in JSON text, however its numbers and lists are written."""
    if isinstance(value, list):
        text = r"\s?,\s?".join(number(v) for v in value)
    else:
        text = number(value) if type(value) in (int, float) else re.escape(value.strip())
    return r"(?<!\w)(?<!\w\.)" + text + r"(?!\w|\.\d)"


def number(value):
    return re.escape(str(int(value))) + r"(?:\.0)?" if value == int(value) else re.escape(str(value))


class Model(object):
    """The scripted model behind both agents. The caller sets plan (the commands left, the next one first) and calls
    look() before each step."""

    def __init__(self, row, catalog, plan):
        self.row, self.docs, self.plan = row, {item["name"]: item for item in catalog}, plan
        self.open = {}                      # values of the plan no compact prompt has shown: their text -> pattern
        for command in plan:
            for value in values({k: v for k, v in command.items() if k != "action"}):
                self.open[json.dumps(value)] = re.compile(pattern(value), re.I)

    def look(self, observation, last_result=None):
        """What the agent is given at this step, by the word that asks for it (None: nothing does, it must be there)."""
        def text(item):
            return json.dumps(item, ensure_ascii=False, default=str)
        self.asked = 0
        action = self.plan[0]["action"]
        self.given = [(None, text(last_result)), (action, text(self.docs.get(action, "")))]
        self.given += [(key, text({key: item})) for key, item in observation.items() if key != "visible_entities"]
        self.given += [(h, text({h: item})) for h, item in (observation.get("visible_entities") or {}).items()]

    def _tokens(self, messages, kind):
        self.row["tokens"][kind].append(sum(estimate_tokens(m["content"]) for m in messages))

    def answer_full(self, messages):
        self.given.append((None, messages[-1]["content"]))
        self._tokens(messages, "full")
        return json.dumps(reply(self.plan[0]))

    def answer_compact(self, messages):
        self._tokens(messages, "show" if self.asked else "compact")
        text = "\n".join(m["content"] for m in messages)
        self.open = {value: found for value, found in self.open.items() if not found.search(text)}
        action = unlisted(messages, self.plan[0])
        if not self.asked and self.plan[0]["action"] != "done":
            self.row["listed"]["show" if action else "core" if self.plan[0]["action"] in CORE else "turn"] += 1
        named = {self.plan[0]["action"]} | set(re.findall(r"obj_\w+", text)) | \
            set(re.search(r"\nMORE \(show\): (.*)", text).group(1).split(", "))
        ask, lost = [action] if action else [], []
        for value, found in self.open.items():
            holders = [word for word, given in self.given if found.search(given)]
            words = [word for word in holders if word in named]
            if words and not set(words) & set(ask):
                ask.append(words[0])
            elif holders and not words:
                lost.append(value)
        if ask and self.asked < MAX_SHOWS:
            self.asked += 1
            return json.dumps({"action": SHOW, "target": ", ".join(ask[:MAX_SHOWN])})
        self.row["missing"].extend({"command": self.plan[0], "asked": self.asked, "value": v} for v in lost + ask)
        used = {json.dumps(v) for v in values({k: v for k, v in self.plan[0].items() if k != "action"})}
        self.row["own"].extend(json.loads(v) for v in sorted(used & set(self.open)))
        return json.dumps(reply(self.plan[0]))


def scripted(profile, answer):
    def respond(url, headers, body):
        return {"choices": [{"message": {"role": "assistant", "content": answer(body["messages"])}}], "usage": {}}
    return LLMAgent("openai-compatible", model="reference", base_url="http://127.0.0.1:9/v1", profile=profile,
                    transport=FakeTransport(respond), use_cache=False)


def check(spec, index=0):
    """One spec's row (see the module docstring)."""
    env = HouseTaskEnv(spec, evaluation=True)
    obs, info = env.reset(seed=index)
    oracle = ScriptedOracle()
    oracle.prepare(env.spec, {"seed": env._seed, NONCE_KEY: env.nonce}, camera=env.camera)
    row = {"catalog_id": env.catalog_id, "camera": info["camera"], "tokens": {"full": [], "compact": [], "show": []},
           "listed": {"core": 0, "turn": 0, "show": 0}, "missing": [], "invalid": [], "changed": [], "own": []}
    schema = {item["properties"]["action"]["const"]: item for item in action_schema(info["action_catalog"])["anyOf"]}
    commands = [{k: v for k, v in c.items() if v not in EMPTY} for c in oracle.commands] + [{"action": "done"}]
    model = Model(row, info["action_catalog"], commands)
    full, compact = scripted("full", model.answer_full), scripted("compact", model.answer_compact)
    for agent in (full, compact):
        agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
    over = False
    while not over:
        command = commands[0]
        model.look(obs["observation"], obs["last_result"])
        full.act(obs["observation"], obs["last_result"])
        sent = compact.act(obs["observation"], obs["last_result"])
        if sent != command:
            row["changed"].append([command, sent])
        if not valid(schema.get(command["action"], {"enum": []}), reply(command)):
            row["invalid"].append(command)
        obs, _, terminated, truncated, info = env.step(sent)
        commands.pop(0)
        over = terminated or truncated
    row.update(steps=info["steps"], success=info["success"], reference_success=oracle.info()["shadow_success"])
    over = max(row["tokens"]["compact"] + row["tokens"]["show"]) > PROFILES["compact"]["max_prompt_tokens"]
    failed = row["reference_success"] and not row["success"]
    row["ok"] = not (row["missing"] or row["invalid"] or row["changed"] or over or failed)
    return row


def quantiles(numbers):
    ordered = sorted(numbers)
    mean = sum(ordered) / len(ordered)
    p50, p95 = (ordered[min(len(ordered) - 1, int(len(ordered) * q))] for q in (0.5, 0.95))
    return "n {} mean {:.0f} p50 {} p95 {} max {}".format(len(ordered), mean, p50, p95, ordered[-1])


def report(rows):
    print("{} specs, {} ok".format(len(rows), sum(r["ok"] for r in rows)))
    for profile in ("full", "compact"):
        print("{:8} at reset:    {}".format(profile, quantiles([r["tokens"][profile][0] for r in rows])))
        print("{:8} every step:  {}".format(profile, quantiles([t for r in rows for t in r["tokens"][profile]])))
    shows = [t for r in rows for t in r["tokens"]["show"]]
    if shows:
        print("{:8} after show:  {}".format("compact", quantiles(shows)))
    print("where the next action's parameters were: {}; {} show requests; {} values the agent is never given".format(
        dict(sum((Counter(r["listed"]) for r in rows), Counter())), len(shows), sum(len(r["own"]) for r in rows)))
    for r in rows:
        if not r["ok"]:
            most = max(r["tokens"]["compact"] + r["tokens"]["show"])
            print("FAIL {} success {} reference {} max tokens {} missing {} invalid {} changed {}".format(
                r["catalog_id"], r["success"], r["reference_success"], most, r["missing"][:3], r["invalid"][:3],
                r["changed"][:3]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ids", nargs="+", help="catalog ids (default: every authored spec)")
    parser.add_argument("--index", type=int, default=0, help="train seed index")
    parser.add_argument("--out", help="JSON lines file, one row per spec; ids already in it are skipped")
    args = parser.parse_args(argv)
    specs = load_authored()[0]
    out = Path(args.out) if args.out else None
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out and out.exists() else []
    done = {r["catalog_id"] for r in rows}
    for cid in args.ids or sorted(specs):
        if cid in done:
            continue
        rows.append(check(specs[cid], args.index))
        if out:
            with open(str(out), "a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(rows[-1], ensure_ascii=False, sort_keys=True) + "\n")
    report(rows)
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
