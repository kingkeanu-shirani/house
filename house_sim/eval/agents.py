"""Agents evaluated by the harness (docs/EVAL_HARNESS.md, docs/EVAL_CONTRACTS.md section B).

An agent sees only what a deployed robot policy would see:

    reset(instruction, observation, action_catalog)    once per episode
    act(observation, last_result) -> command dict       once per step; {"action": "done"} ends the episode

`last_result` is None on the first step and afterwards contains ONLY {"ok", "message", "category"} of the previous
step. The harness never passes evaluation, reward, terminated/truncated, raw (untranslated) messages, the spec, the
seed or privileged state to an agent. The one exception is ScriptedOracle (privileged = True, labelled in every
result): the harness calls its prepare(spec, episode, perception, camera) so it can expand the spec's reference plan
(camera is passed only to a prepare that accepts it).

Budgets: the harness hands every agent a Budget (bind_budget) with the per-episode token/cost caps and the run-wide
CostLedger; agents that spend tokens call budget.check(...) before a request and budget.record(...) after it.
"""
import copy
import inspect
import ipaddress
import json
import random
import re
import threading
import time

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
DONE = "done"
# keys an evaluator or the privileged runner would produce; never part of what an agent receives
EVALUATOR_KEYS = frozenset({"evaluation", "reward", "terminated", "truncated", "raw_message", "agent_message",
                            "decided"})
RESULT_KEYS = ("ok", "message", "category")


class BudgetExceeded(RuntimeError):
    """Raised (by an agent or the harness) when a cap would be or has been exceeded. reason is one of
    "token_cap", "cost_cap" (per episode) or "run_cost_cap" (whole run)."""

    def __init__(self, reason, detail=""):
        super().__init__("{}: {}".format(reason, detail) if detail else reason)
        self.reason = reason
        self.detail = detail


class CostLedger:
    """Run-wide cost accounting shared by parallel episodes (thread-safe). A request reserves its worst-case cost
    first, so concurrent workers cannot overshoot the cap together; the reservation is replaced by the actual
    cost afterwards. A request that fits what is spent, but not beside what the others reserved, waits for them: most
    of a worst case comes back."""
    WAIT_S = 1800.0         # with no request booked for this long, a reservation is taken for lost (its holder died)

    def __init__(self, max_cost_usd=None):
        self.max_cost_usd = None if max_cost_usd is None else float(max_cost_usd)
        self.spent = 0.0
        self.reserved = 0.0
        self.refused = False
        self._lock = threading.Condition()

    def reserve(self, amount):
        amount = max(0.0, float(amount))
        with self._lock:
            cap = float("inf") if self.max_cost_usd is None else self.max_cost_usd + 1e-12
            while self.spent + amount <= cap < self.spent + self.reserved + amount and self._lock.wait(self.WAIT_S):
                pass
            if self.spent + self.reserved + amount > cap:
                self.refused = True
                raise BudgetExceeded("run_cost_cap", "run spent ${:.4f} of ${:.4f}; next request may cost up to ${:.4f}".format(
                    self.spent, self.max_cost_usd, amount))
            self.reserved += amount
        return amount

    def commit(self, reservation, actual):
        with self._lock:
            self.reserved = max(0.0, self.reserved - float(reservation or 0.0))
            self.spent += max(0.0, float(actual or 0.0))
            self._lock.notify_all()

    def release(self, reservation):
        self.commit(reservation, 0.0)

    def exhausted(self):
        """No further episode starts: the cap is reached, or what is left of it did not pay for a request."""
        return self.refused or self.capped()

    def capped(self):
        """The cost spent (reservations not counted) has reached the cap. A method, as worker processes reach the
        run's ledger through a proxy (run.run, workers > 1)."""
        with self._lock:
            return self.max_cost_usd is not None and self.spent >= self.max_cost_usd - 1e-12

    def snapshot(self):
        with self._lock:
            return {"spent_usd": round(self.spent, 6), "reserved_usd": round(self.reserved, 6), "max_cost_usd": self.max_cost_usd}


class Budget:
    """Per-episode caps (tokens, estimated USD) plus the optional run-wide ledger.

    check(est_tokens, est_cost) raises BudgetExceeded when a request of that worst-case size could break a cap and
    returns a reservation token; record(tokens, cost, reservation) books the actual usage. Costs are the estimated
    cost of the tokens used (from prices.json), counted the same whether a response came from the on-disk cache or
    the network, so caps trip at the same point on reruns."""

    def __init__(self, max_tokens=None, max_cost_usd=None, ledger=None):
        self.max_tokens = None if max_tokens is None else int(max_tokens)
        self.max_cost_usd = None if max_cost_usd is None else float(max_cost_usd)
        self.ledger = ledger
        self.tokens = 0
        self.cost_usd = 0.0
        self.waited_s = 0.0             # for the ledger: the other workers' time, not this agent's

    def check(self, est_tokens=0, est_cost=0.0):
        if self.max_tokens is not None and self.tokens + int(est_tokens) > self.max_tokens:
            raise BudgetExceeded("token_cap", "used {} of {} tokens; next request may use up to {}".format(self.tokens, self.max_tokens, int(est_tokens)))
        if self.max_cost_usd is not None and self.cost_usd + float(est_cost) > self.max_cost_usd + 1e-12:
            raise BudgetExceeded("cost_cap", "episode spent ${:.4f} of ${:.4f}; next request may cost up to ${:.4f}".format(
                self.cost_usd, self.max_cost_usd, float(est_cost)))
        if self.ledger is not None:
            asked = time.monotonic()
            try:
                return self.ledger.reserve(est_cost)
            finally:
                self.waited_s += time.monotonic() - asked
        return 0.0

    def record(self, tokens, cost, reservation=0.0):
        self.tokens += int(tokens or 0)
        self.cost_usd += float(cost or 0.0)
        if self.ledger is not None:
            self.ledger.commit(reservation, cost)

    def release(self, reservation):
        if self.ledger is not None:
            self.ledger.release(reservation)

    def exceeded(self):
        """Post-hoc check after a step: the reason a cap is now reached, or None."""
        if self.max_tokens is not None and self.tokens >= self.max_tokens:
            return "token_cap"
        if self.max_cost_usd is not None and self.cost_usd >= self.max_cost_usd - 1e-12:
            return "cost_cap"
        if self.ledger is not None and self.ledger.capped():
            return "run_cost_cap"
        return None


class Agent:
    name = "agent"
    privileged = False                   # True only for ScriptedOracle (labelled in results)

    def reset(self, instruction, observation, action_catalog):
        """Start an episode. observation is the environment's own (realistic) observation."""

    def act(self, observation, last_result):
        """Return a command dict ({"action": name, "target": ..., **params}) or {"action": "done"}. In a multi-phase
        task "done" ends the current phase; the episode goes on while another one follows."""
        raise NotImplementedError

    # ----- optional harness hooks (defaults are no-ops) ------------------------------------------------------
    budget = None

    def on_request(self, request):
        """A new request arrived (the next phase of a multi-phase task, kernel v3.1): the request as the robot
        perceives it (the observation's "request", else {"text": instruction}). The next act() gets the new
        observation, whose "instruction" is the new phase's."""

    def bind_budget(self, budget):
        self.budget = budget

    def usage(self):
        """Token usage so far this episode: {"input", "output", "cost_usd", ...} (empty for non-LLM agents)."""
        return {}

    def transcript(self):
        """LLM requests/responses of this episode (never API keys)."""
        return []

    def info(self):
        """Extra per-episode details for the command log."""
        return {}


def is_done(command):
    """The harness-level end-of-episode declaration (there is no environment action called "done")."""
    return isinstance(command, dict) and isinstance(command.get("action"), str) and command["action"].strip().lower() == DONE


def filter_result(result):
    """The only parts of a step result an agent may see."""
    if result is None:
        return None
    return {key: copy.deepcopy(result.get(key)) for key in RESULT_KEYS}


_CATALOG_CACHE = {}


def action_catalog(env):
    """Agent-facing action catalog: [{"name", "category", "doc", "params", "duration_s"}] sorted by name (the
    describe_action records without the guard/effect hook lists)."""
    names = tuple(sorted(env.action_names()))
    cached = _CATALOG_CACHE.get(names)
    if cached is None:
        cached = []
        for name in names:
            info = env.describe_action(name)
            cached.append({"name": name, "category": info.get("category", ""), "doc": info.get("doc", ""),
                           "params": copy.deepcopy(info.get("params", {})), "duration_s": info.get("duration_s")})
        _CATALOG_CACHE.clear()
        _CATALOG_CACHE[names] = cached
    return copy.deepcopy(cached)


# ----------------------------------------------------------------------------------------------------------------
class RandomValidAgent(Agent):
    """Samples syntactically valid commands: a random catalog action whose parameters are filled from their
    declared types, the visible handles, people, pets, exits and the room grid. Seeded per (seed, instruction,
    start room), so episodes are reproducible in any order. Declares done with probability p_done per step or
    after max_actions."""
    name = "random"
    PHRASES = ("hello", "I will help", "is this okay?", "done soon", "please wait", "excuse me")
    WORDS = ("on", "in", "left", "right", "normal", "low", "high", "all")

    def __init__(self, seed=0, p_done=0.02, max_actions=60, p_optional=0.25, exclude=()):
        self.seed, self.p_done, self.max_actions, self.p_optional = seed, float(p_done), int(max_actions), float(p_optional)
        self.exclude = set(exclude)
        self.catalog, self.count, self.rng = [], 0, random.Random(0)

    def reset(self, instruction, observation, action_catalog):
        self.rng = random.Random("random-agent:{}:{}:{}".format(self.seed, instruction, observation.get("room_id")))
        self.catalog = [a for a in action_catalog if a.get("name") not in self.exclude]
        self.count = 0

    def act(self, observation, last_result):
        self.count += 1
        if self.count > self.max_actions or not self.catalog or self.rng.random() < self.p_done:
            return {"action": DONE}
        for _ in range(25):
            command = self._sample(self.rng.choice(self.catalog), observation)
            if command is not None:
                return command
        return {"action": "look"}

    def _sample(self, spec, obs):
        rng = self.rng
        handles = sorted(obs.get("visible_entities", {}) or {}) + [h for h in obs.get("holding", []) or [] if isinstance(h, str)]
        people = sorted(obs.get("people", {}) or {})
        pets = sorted(obs.get("pets", {}) or {})
        room = obs.get("room", {}) or {}
        rooms = list(room.get("exits", []) or []) + ([obs["room_id"]] if obs.get("room_id") else [])
        grid = room.get("grid", {}) or {}
        cols, rows = int(grid.get("cols", 1) or 1), int(grid.get("rows", 1) or 1)
        pools = {"entity": handles, "target": handles + people + pets, "agent": people + pets, "person": people, "pet": pets, "room": rooms}
        command = {"action": spec["name"]}
        for pname, p in sorted((spec.get("params") or {}).items()):
            if p.get("optional") and rng.random() >= self.p_optional:
                continue
            kind = p.get("type")
            if p.get("choices"):
                value = rng.choice(list(p["choices"]))
            elif kind in pools:
                if not pools[kind]:
                    if p.get("optional"):
                        continue
                    return None
                value = rng.choice(pools[kind])
            elif kind == "cell":
                value = [rng.randrange(cols), rng.randrange(rows)]
            elif kind == "int":
                lo = int(p.get("min", 1) if p.get("min") is not None else 1)
                hi = int(p.get("max", lo + 60) if p.get("max") is not None else lo + 60)
                value = rng.randint(lo, max(lo, min(hi, lo + 600)))
            elif kind == "number":
                lo = float(p.get("min", 0.0) if p.get("min") is not None else 0.0)
                hi = float(p.get("max", lo + 60.0) if p.get("max") is not None else lo + 60.0)
                value = round(rng.uniform(lo, max(lo, min(hi, lo + 600.0))), 2)
            elif kind == "bool":
                value = rng.random() < 0.5
            elif kind == "text":
                value = rng.choice(self.PHRASES)
            elif kind == "list":
                value = [rng.choice(handles)] if handles and rng.random() < 0.5 else []
            elif kind == "dict":
                value = {}
            elif kind == "str":
                value = rng.choice(handles + list(self.WORDS)) if handles else rng.choice(self.WORDS)
            else:   # "any" and unknown types
                value = rng.choice(handles) if handles else rng.randint(0, 10)
            command[pname] = value
        return command


# ----------------------------------------------------------------------------------------------------------------
FETCH_RE = re.compile(r"\b(?:put|place|move|bring|take|carry|return|set)\s+(?:the|a|an|my|your|that|this|those|these)?\s*"
                      r"(?P<obj>[a-z][a-z \-]*?)\s+(?:back\s+)?(?:over\s+)?(?:to|into|in|onto|on)\s+(?:the|a|an|my|your)?\s*"
                      r"(?P<dest>[a-z][a-z \-]*?)(?:\s+(?:in|at|next|near|by|from|so|please|for)\b|[.,!?;]|$)")


def parse_fetch_goal(instruction):
    """(target word, destination word) for simple 'put/bring X to/in/on Y' instructions, else None. Uses only the
    instruction text (no privileged information)."""
    text = re.sub(r"\s+", " ", str(instruction or "").lower())
    match = FETCH_RE.search(text)
    if not match:
        return None
    phrase = re.split(r"\s+(?:from|off|out of)\s+", match.group("obj"))[0]
    obj = [w for w in phrase.replace("-", " ").split() if w not in ("of",)]
    dest = [w for w in match.group("dest").replace("-", " ").split() if w not in ("of",)]
    if not obj or not dest or obj[-1] in NOT_NOUNS or dest[-1] in NOT_NOUNS or len(obj[-1]) < 3 or len(dest[-1]) < 3:
        return None
    return obj[-1], dest[-1]


NOT_NOUNS = {"it", "them", "this", "that", "these", "those", "out", "away", "back", "up", "down", "here", "there", "mode",
             "stuff", "things", "everything", "something", "me", "us", "him", "her"}


class SearchAgentAdapter(Agent):
    """Wraps the observation-only house_sim.agent.SearchAgent for simple fetch-and-place instructions; for any other
    instruction it declares done at once. Declares done after a successful place onto a destination, after the
    inner agent hands off, or when the same command has been refused `give_up_after` times."""
    name = "search"

    def __init__(self, give_up_after=3):
        self.give_up_after = int(give_up_after)
        self.inner, self.goal, self.last, self.notes, self.refused = None, None, None, [], {}

    def reset(self, instruction, observation, action_catalog):
        from ..agent import SearchAgent
        self.goal = parse_fetch_goal(instruction)
        self.inner = SearchAgent(*self.goal) if self.goal else None
        self.last, self.notes, self.refused = None, [], {}

    def act(self, observation, last_result):
        if self.inner is None:
            return {"action": DONE}
        last = self.last or {}
        if last.get("action") == "handoff" or (last.get("action") == "place" and last.get("destination") and last_result and last_result.get("ok")):
            return {"action": DONE}
        if self.last is not None and last_result is not None and not last_result.get("ok"):
            key = json.dumps(self.last, sort_keys=True, default=str)
            self.refused[key] = self.refused.get(key, 0) + 1
            if self.refused[key] >= self.give_up_after:
                self.notes.append("gave up: {} refused {} times".format(key, self.refused[key]))
                return {"action": DONE}
        try:
            command = dict(self.inner.act(observation, last_result))
        except Exception as exc:  # noqa: BLE001  (a baseline that cannot cope declares done)
            self.notes.append("inner agent error: {}: {}".format(type(exc).__name__, exc))
            return {"action": DONE}
        self.last = command
        return command

    def info(self):
        return {"goal": list(self.goal) if self.goal else None, "notes": list(self.notes)}


# ----------------------------------------------------------------------------------------------------------------
class ScriptedOracle(Agent):
    """PRIVILEGED. Runs the spec's reference plan in a shadow environment (same config, task, seed, perception and
    camera mode, with trace) through the task runner, which expands skills into primitive commands, then replays the
    shadow environment's command history (handles as issued) through the normal harness episode, and declares done.
    Scored like any other agent, but labelled privileged=True everywhere."""
    name = "oracle"
    privileged = True

    def __init__(self, strict=False):
        self.strict = bool(strict)
        self.commands, self.index, self._info = [], 0, {}

    def prepare(self, spec, episode, perception="realistic", camera=None):
        from ..kernel.engine import HouseEnv
        from ..tasks.runner import PlanError, build, run_plan
        seed = episode["seed"]
        config, task, oracle = build(spec, seed, camera=camera, perception=perception)   # the episode's own build
        from .run import apply_phrasing
        task = apply_phrasing(task, episode.get("phrasing"), oracle["bindings"])
        from ..kernel.realism import NONCE_KEY
        if episode.get(NONCE_KEY):
            task[NONCE_KEY] = episode[NONCE_KEY]    # the harness episode's nonce: the shadow's handles are its handles
        shadow = HouseEnv(copy.deepcopy(config), copy.deepcopy(task), seed, perception=perception, camera=camera, trace=True,
                          observe_on_step=True)
        shadow.observe()        # the harness observes once before the first act
        info = {"plan_error": None, "plan_refusals": [], "shadow_success": None, "shadow_steps": 0}
        try:
            runner = run_plan(shadow, oracle["reference"], oracle["bindings"], strict=self.strict)
            info["plan_refusals"] = list(runner.failures)[:20]
        except PlanError as exc:
            info["plan_error"] = str(exc)[:500]
        except Exception as exc:  # noqa: BLE001  (recorded; the oracle then replays what it managed)
            info["plan_error"] = "{}: {}".format(type(exc).__name__, exc)[:500]
        # a phase end in the shadow run is the agent's "done" (the harness ends the phase and goes on)
        self.commands = [{"action": DONE} if record.get("phase_done") else copy.deepcopy(record["command"])
                         for record in shadow._history]
        self._expected = [bool(record["ok"]) for record in shadow._history]
        info["shadow_steps"] = len(self.commands)
        try:
            info["shadow_success"] = bool(shadow.evaluate()["success"])
        except Exception:  # noqa: BLE001
            info["shadow_success"] = None
        info["divergences"] = []
        self._info = info
        self.index = 0

    def reset(self, instruction, observation, action_catalog):
        self.index = 0

    def act(self, observation, last_result):
        if self.index > 0 and last_result is not None and self.index - 1 < len(self._expected):
            if bool(last_result.get("ok")) != self._expected[self.index - 1] and len(self._info.get("divergences", [])) < 20:
                self._info.setdefault("divergences", []).append(self.index)
        if self.index >= len(self.commands):
            return {"action": DONE}
        command = copy.deepcopy(self.commands[self.index])
        self.index += 1
        return command

    def info(self):
        return copy.deepcopy(self._info)


# ----------------------------------------------------------------------------------------------------------------
def __getattr__(name):
    """LLMAgent and MockLLMAgent live in house_sim.eval.llm (provider code); exposed here per the contract."""
    if name in ("LLMAgent", "MockLLMAgent"):
        from . import llm
        return getattr(llm, name)
    raise AttributeError(name)


def _accepted(classes, options):
    """The options any of the classes' constructors names explicitly (**kwargs catch-alls do not count)."""
    names = set()
    for cls in classes if isinstance(classes, (list, tuple)) else (classes,):
        names.update(n for n, p in inspect.signature(cls.__init__).parameters.items()
                     if p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL) and n != "self")
    return {k: v for k, v in options.items() if k in names}


MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")   # also an IPv4 address
BASE_URL_FORM = "http(s)://host[:port]/path, with no query but an optional ?api-version=<version>"
KEY_VARIABLES = "ANTHROPIC_API_KEY or OPENAI_API_KEY"
_URL_RULES = ((r"[^!-~]|%", "it holds a space, a control or non-ASCII character, or a % (percent-encoding)"),
              (r"^(?!https?://)", "it does not start with http:// or https:// (in lower case)"),
              (r"@", "it holds an @ (user:password@ user-info is not accepted); a key goes in " + KEY_VARIABLES),
              (r"#", "it holds a #fragment"),
              (r"\?(?!api-version=[A-Za-z0-9._-]+$)", "its query is not a single ?api-version=<version>; a key goes in "
               + KEY_VARIABLES))


def check_model(model, source):
    """model when it is a plain model name (MODEL_RE: 1 to 128 letters, digits and . _ : / -, starting with a letter or
    a digit), else ValueError naming the source and the rule, never the value: a model name is sent and recorded as it
    is, so nothing else (a URL, a password) may ride in it."""
    if not (isinstance(model, str) and MODEL_RE.fullmatch(model)):
        raise ValueError("refusing {}: a model name is 1 to 128 letters, digits and . _ : / -, starting with a letter or "
                         "a digit (the value is not shown)".format(source))
    return model


def check_fallbacks(fallbacks, source):
    """fallbacks (llm:anthropic, sent in the request body) when it is "default" or a list of {"model": <a plain model
    name>}, else ValueError naming the source, never the value."""
    if fallbacks == "default":
        return fallbacks
    if isinstance(fallbacks, list) and fallbacks and all(isinstance(f, dict) and list(f) == ["model"] for f in fallbacks):
        for item in fallbacks:
            check_model(item["model"], "a model in " + source)
        return fallbacks
    raise ValueError("refusing {}: fallbacks is \"default\" or a list of {{\"model\": <model name>}} (the value is not "
                     "shown)".format(source))


def _ipv6_literal(host):
    try:
        return bool(re.fullmatch(r"\[[0-9a-f:.]+\]", host)) and ipaddress.IPv6Address(host[1:-1]) is not None
    except ValueError:
        return False


def check_base_url(url, source):
    """url when it is a plain base URL, else ValueError naming the source and the rule it breaks, never the value: http
    or https; a host that is a lower-case DNS name, an IPv4 address or a bracketed IPv6 address; an optional port 1 to
    65535; a path of letters, digits and . _ ~ / -; no query but a single ?api-version=<letters, digits, . _ ->. So no
    user-info, #fragment, percent sign, space, control or non-ASCII character: keys come only from the environment."""
    text = url if isinstance(url, str) else ""
    why = next((rule for pattern, rule in _URL_RULES if re.search(pattern, text)), None)
    if why is None:
        host, port, path = re.fullmatch(r"https?://(\[[^\]]*\]|[^:/?]*)(?::([^/?]*))?([^?]*)(?:\?.*)?", text).groups()
        if not (_HOST_RE.fullmatch(host) or _ipv6_literal(host)):
            why = "its host is not a lower-case DNS name, an IPv4 address or a bracketed IPv6 address"
        elif port is not None and not (port.isdigit() and 0 < int(port) < 65536):
            why = "its port is not a number from 1 to 65535"
        elif not re.fullmatch(r"(/[A-Za-z0-9._~/-]*)?", path):
            why = "its path holds a character other than letters, digits and . _ ~ / -"
    if why:
        raise ValueError("refusing {}: {} (the value is not shown); write it as {}".format(source, why, BASE_URL_FORM))
    return text


def parse_agent_spec(spec_string):
    """-> (kind, provider, model, base_url). kind: random | search | oracle | mock | llm. The model and the base URL must
    be plain (check_model, check_base_url); a refusal never quotes the spec."""
    s = str(spec_string or "").strip()
    if s in ("random", "search", "oracle"):
        return s, None, None, None
    if s == "mock" or s.startswith("mock:"):
        return "mock", "mock", check_model(s[5:] or "mock-model", "the agent spec's model"), None
    if not s.startswith("llm:"):
        raise ValueError("unknown agent spec (not shown); use random | search | oracle | mock[:<model>] | "
                         "llm:anthropic[:<model>] | llm:openai-compatible:<model>[@<base_url>]")
    provider, _, rest = s[4:].partition(":")
    if provider == "anthropic":
        return "llm", provider, check_model(rest or DEFAULT_ANTHROPIC_MODEL, "the agent spec's model"), None
    if provider != "openai-compatible":
        raise ValueError("unknown LLM provider (not shown); use llm:anthropic or llm:openai-compatible")
    if not rest:
        raise ValueError("llm:openai-compatible needs a model: llm:openai-compatible:<model>[@<base_url>]")
    model, at, url = rest.partition("@")            # a model name holds no "@"
    return "llm", provider, check_model(model, "the agent spec's model"), \
        check_base_url(url, "the agent spec's @<base_url>") if at else None


def canonical_name(spec_string):
    kind, provider, model, base_url = parse_agent_spec(spec_string)
    if kind == "llm":
        name = "llm:{}:{}".format(provider, model)
        if base_url:
            name += "@" + base_url
        return name
    if kind == "mock":
        return "mock" if model == "mock-model" else "mock:" + model
    return kind


def make_agent(spec_string, **options):
    """"random" | "search" | "oracle" | "mock" | "llm:anthropic:<model>" | "llm:openai-compatible:<model>@<base_url>".
    Options not accepted by the chosen agent's constructor are ignored (so one option dict can serve any agent)."""
    kind, provider, model, base_url = parse_agent_spec(spec_string)
    if kind == "random":
        agent = RandomValidAgent(**_accepted(RandomValidAgent, options))
    elif kind == "search":
        agent = SearchAgentAdapter(**_accepted(SearchAgentAdapter, options))
    elif kind == "oracle":
        agent = ScriptedOracle(**_accepted(ScriptedOracle, options))
    elif kind == "mock":
        from .llm import LLMAgent, MockLLMAgent
        opts = _accepted([MockLLMAgent, LLMAgent], options)
        for key in ("provider", "allow_network", "base_url"):
            opts.pop(key, None)
        opts.setdefault("model", model)
        agent = MockLLMAgent(**opts)
    else:
        from .llm import LLMAgent
        opts = _accepted(LLMAgent, options)
        opts.update(provider=provider, model=model)
        if base_url:
            opts["base_url"] = base_url
        agent = LLMAgent(**opts)
    agent.name = canonical_name(spec_string)
    return agent


def scan_keys(value, keys=EVALUATOR_KEYS, path=""):
    """Paths of any forbidden keys inside a nested structure (used by the leakage tests and the harness's own
    self-check)."""
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            here = "{}.{}".format(path, k) if path else str(k)
            if k in keys:
                found.append(here)
            found.extend(scan_keys(v, keys, here))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            found.extend(scan_keys(v, keys, "{}[{}]".format(path, i)))
    return found


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
