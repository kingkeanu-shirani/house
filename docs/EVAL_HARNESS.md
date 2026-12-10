# Agent harness (house_sim/eval/agents.py, run.py, llm.py)

Runs agents on task episodes and records results that can be re-scored by replay. Contract: section B of
docs/EVAL_CONTRACTS.md. Standard library only, Python 3.9+, Windows-friendly paths. No network access unless a real
LLM run is started explicitly with `--allow-network`.

## What an agent sees

```python
class Agent:
    name = "agent"
    privileged = False
    def reset(self, instruction, observation, action_catalog): ...
    def act(self, observation, last_result) -> dict: ...      # a command, or {"action": "done"}
```

* `instruction`: the task text (for the test split, the held-out phrasing).
* `observation`: the environment's own observation, in **realistic** perception unless `--perception` says otherwise
  (the test split is always realistic; `--perception oracle` gives a dev/train debugging run true records): opaque
  `obj_xxxxxxxx` handles, field tiers, noise (docs/PERCEPTION.md). Each call gets a deep copy. Kernel v3.1 adds
  `request` (who asked and how, in episodes with requests) and `notices` (what the robot heard or noticed during its
  last step, when anything);
  `instruction` follows the current request (docs/DIALOGUE.md).
* `action_catalog`: `[{"name", "category", "doc", "params", "duration_s"}]` from `env.describe_action` (the
  guard/effect hook lists are dropped).
* `last_result`: `None` on the first step, then exactly `{"ok", "message", "category"}` of the previous step.

The harness never passes evaluation, reward, terminated/truncated, untranslated (`raw_message`) messages or
refusal categories (`raw_category`), the spec, the seed, bindings or privileged state. `tests/test_eval_harness.py`
instruments a spy agent and fails if any of those reach it. The only exception is `ScriptedOracle` (`privileged = True`, labelled in every record and in
`run.json`): the harness calls its `prepare(spec, episode, perception, camera)` before `reset` (`camera` only when
its `prepare` accepts it; its shadow environment runs in the episode's camera mode).

Optional hooks (no-ops by default): `bind_budget(budget)` (the per-episode/run caps, see below), `usage()` (token
usage so far), `transcript()` (LLM requests/responses, never keys) and `info()` (extra details for the command log).

## Episode protocol

1. `config, task, plans = runner.build(spec, seed, camera=<--camera, else None>, perception=<mode>)`, where mode is
   realistic unless `--perception` says otherwise, always on the test split (the run's modes, as the verifier passes
   them: a spec's geometric camera setup ops apply only in a geometric episode; the
   oracle's shadow, re-scoring, leaderboard replays and the viewer rebuild the same way); a test phrasing replaces the
   instruction (placeholders bound like `runner.build`, as `splits.apply_phrasing`). Non-test episodes pass
   `splits.guard_not_test`.
2. The episode's secret nonce goes into the task (`task["episode_nonce"]`, `run.episode_nonce`; harness version 3,
   review H8): handles and every fixed draw follow it, so nothing public recomputes them and another episode of the
   same spec and seed shows other handles. A dev/train episode draws a fresh random nonce and records it in its log
   (`episode_nonce`; `replay_log` and the leaderboard re-inject it) -- unless the agent has a persistent response cache,
   whose secret `episode_nonce.key` (kept in the cache directory, scoped by the agent's cache namespace) derives it, so
   a rerun against the same cache sees the same handles and makes no calls. A test-split episode's nonce is an HMAC of
   the episode under a subkey of the split key (`episode_nonce_scheme`, never the nonce, is logged); the key holder
   recomputes it to re-score (`run.log_nonce`). A privileged agent's shadow episode gets the same nonce. The nonce
   covers handles and fixed draws only: the world of a public (spec, seed) is a pure function of public data, so an
   agent that runs code or was trained on the generator can rebuild a dev/train house offline and decode what it sees
   by content (label, cell, slot, container) -- phase-1 red team. Public-split scores are therefore labelled not
   comparable across agents (`leaderboard.PUBLIC_SPLIT_NOTE`, `row["comparable"]`); only test-split rows are (hidden
   seeds, one attempt per hidden seed: docs/SPLITS.md).
   `HouseEnv(config, task, seed, perception=<mode>, camera=<--camera, else None>, trace=False,
   observe_on_step=True)`; one `env.observe()`. With `camera=None` the spec's own `"camera"` decides, else
   `camera.default_mode("realistic")` ("room" until the D3 switch-over makes realistic episodes geometric; kernel
   v3.0, docs/PERCEPTION.md "Geometric camera"). The mode the episode ran in is recorded (`camera`).
3. `agent.reset(...)`, then `agent.act(...)` per step until one of these **end reasons**:

| end_reason | when |
|---|---|
| `done` | the agent emitted `{"action": "done"}` (a harness-level declaration, not an environment action) |
| `step_budget` | the task's step budget (or `--max-steps`, whichever is lower) is used up. The agent still gets one more turn in which only `done` is accepted ("done" costs no step) |
| `time_budget` | simulated time passed the task's time budget (or `--max-sim-s`) |
| `wall_clock` | `--max-wall-s` per episode (default 3600 s) |
| `token_cap` / `cost_cap` / `run_cost_cap` | per-episode tokens, per-episode estimated USD, per-run estimated USD |
| `invalid_limit` | `--max-consecutive-invalid` refused steps in a row (off by default) |
| `agent_error` | the agent raised (for LLM agents: provider errors after retries, network disabled, missing key) |
| `sim_error` | `env.step` raised (simulator defect; the CLI sets `HOUSE_SIM_SAFE=1` so such defects become refused steps) |
| `harness_error` | the episode could not be built |

**Success** is the environment's evaluation at the end of the episode **and** a declared done
(`require_done`, default on; `--no-require-done` scores the final state without a declaration). The environment's
`terminated` flag is ignored, so reaching the goal and then undoing it fails.

**Invalid steps**: unknown action names go to `env.step`, which refuses and counts them. Output that is not a usable
command (unparseable LLM text, a non-dict, no `action`, a reserved key) is sent as the unknown action
`__unparseable__`, so it is refused, counted in `stats.invalid` and replays identically. `invalid_steps` in the record
is the environment's `stats.invalid` (every refused step). Non-string `target`/`destination` values are JSON-encoded
like the task runner does; keys starting with `_` are agent annotations and never sent.

**Power-down steps** (kernel v3.0 robot body; docs/KERNEL_API.md "v3.0 robot body", docs/PERCEPTION.md
"Proprioception and the robot's sensors"). Running the pack flat is a consequence, not a refusal: the step that powers
the robot down returns `ok: true` with a message that says so ("Battery depleted after 8.0 m; the robot powered
down", "... Battery depleted as it finished; the robot powered down", or "Powered down partway: <the refusal that
stopped a chain>"), and what already happened is kept. From then on every action except `wait` is refused with
"The robot is powered down (battery depleted); it must be charged or have its battery swapped" (category
capability): each such step counts as an invalid step, so `--max-consecutive-invalid` (when set) ends the episode with
`invalid_limit` soon after a power-down. `wait` is accepted while off and advances time (a robot left seated on a live
dock charges and wakes at a 3 % gauge, in parked standby). While powered down the observation shows only what the
robot holds, its map (room, exits, connections) and its own state (`obs.robot.power_state` "off",
`battery_state` "depleted"); no people, pets, hazards, sounds, messages or observer channels. The failure label
`robot_stranded` (a power-down away from a dock, or ending the episode off and undocked) fails the task. Agents should
watch `obs.robot.battery` (an integer gauge in realistic perception), `battery_state`, `runtime_min_est` and
`range_m_est`, and dock before the reserve.

## Built-in agents (`make_agent(spec_string, **options)`)

| spec | agent |
|---|---|
| `random` | `RandomValidAgent`: random catalog action, parameters filled from their declared types, visible handles, people, pets, exits and the room grid. Seeded per (seed, instruction, start room); `p_done` (0.02) per step, `max_actions` (60) |
| `search` | `SearchAgentAdapter`: wraps `house_sim.agent.SearchAgent` for simple "put/bring X to/in/on Y" instructions (parsed from the instruction text only); otherwise declares done at once. Done after a successful place, a handoff, or the same command refused `give_up_after` (3) times |
| `oracle` | `ScriptedOracle` (**privileged**): runs the spec's reference plan through the task runner in a shadow environment (same config, task, seed and perception, with trace), takes the shadow's command history (handles as issued; skills expanded into primitive commands) and replays it through a normal harness episode, then declares done. `info()` records plan errors, refusals and any divergence |
| `mock` | `MockLLMAgent`: `LLMAgent` driven by canned responses (`responses=[...]` of command dicts / text / full Anthropic responses, or a callable) through `MockTransport`; FICTIONAL "mock" prices from prices.json. For offline tests |
| `llm:anthropic:<model>` | `LLMAgent`, Anthropic Messages API (default model `claude-opus-5-5`; also `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-1`) |
| `llm:openai-compatible:<model>@<base_url>` | `LLMAgent` against `{base_url}/chat/completions` (Ollama `http://localhost:11434/v1`, vLLM, LM Studio...). Without `@<base_url>`, `HOUSE_AI_LLM_BASE_URL` |

Options a constructor does not accept are ignored, so one option dict (CLI `--agent-opt KEY=VALUE`, JSON values)
can serve any agent.

## Driving the robot through one shell command (`tools/robot_step.py` and the tools around it)

An outside agent that can run a shell command, such as a model in a coding CLI, can drive the robot through the normal harness loop
with no `llm:*` agent. Each `step` is a stateless rebuild: the session folder stores the spec, seed, nonce and commands so far, the whole
episode re-runs through `run._run_episode` with a small `Agent` that replays them, stops at the next decision and prints what the harness
handed it. Every decision's digest and print are compared on each later rebuild, so every step re-proves determinism; a difference halts the
session.

```
python tools/robot_launch.py prepare --commit REV --spec FILE [--catalog-id ID] --seed N [--nonce TEXT] [--root DIR] [--name sim_x] [--agent-tool-form]
python tools/robot_launch.py launch --run-dir DIR [--dry]          # the headless `claude -p --safe-mode` child: the primary form
python tools/robot_launch.py resume --run-dir DIR --cause TEXT [--dry]   # a run cut by a restart or a usage limit: the same child, --resume, stdin "Continue."
python tools/robot_launch.py finalize --run-dir DIR --out DIR/final [--agent-label TEXT] [--stop-reason TEXT]
python tools/robot_launch.py audit --run-dir DIR [--transcript FILE] --finalized DIR/final   # --transcript: the Agent-tool form only
python tools/robot_verdict.py --run-dir DIR [--out FILE] [--json]  # exit 0 success, 10 completed without success, 2 unusable
python tools/cold_check.py --run-dir DIR --checkout REPO [--transcript FILE]   # exit 0 PASS, 1 FAIL; --transcript: the Agent-tool form only
```

* **prepare** makes a neutral run directory in `~/robot_run`, named `sim_` and six random hex digits, unless `--root` or `--name` says otherwise
  (Claude Code shows the robot its working directory, so the pass check takes only that root and that form). The root is taken as written, never
  resolved, and a root that is a symlink or junction is refused: `sim/` a `git archive` of the named commit (the code, audit and verdict
  a run is judged by), `run/` the session (a train seed's episode says `train`), `work/` only a few-line `robot.py`, and `launch/`. The robot types `python robot.py step --why "..." --goal "..."
  [--plan "..."] --json '{"action": "look"}'` (and `more` for the rest of a long print). It refuses when what the robot reads names the home
  folder, the user, the run directory, the spec path, the catalog id, the nonce or one of the audit's project words. `run_meta.json` says
  whether the spec was a file inside the frozen tree (`spec_inside_commit`, `spec_in_commit`); a path that climbs out through `..` is not.
* **launch** builds the child's environment from a list of names (API key variables are never named, so never passed), requires
  `claude auth status` to show a login that is not a key, kills the child if its first record names an API key, and never uses `--bare`.
  **The Agent-tool form** (`prepare --agent-tool-form`) is the fallback when that login cannot be used: a parent gives a subagent the few lines
  in `launch/agent_prompt.txt`, the subagent reads the briefing in pages with `brief` and types `python ~/robot_run/sim_x/work/robot.py ...`.
  It carries more of the parent's context, which the audit reports.
* **resume**: a run cut by a restart is resumed, never replaced. Only a cut qualifies (the launcher never saw its child end and that child
  no longer runs, by the process id and start time in `launch/child_pid.json`, or the child ended with no result record), only while the
  episode is not over, and never once a stream of the run holds a result record (a turn that ended is finalized). The one finished turn that
  is resumed is a cut by a usage limit, the 5-hour or the weekly one: its result record must be Claude Code's own usage-limit error word for
  word, with the fields its stream gives it (api_error `usage_limit_reached`, status 429, the limit named in `rate_limit_info`) and the
  last record of its stream, and the resume waits until the limit's reset time has passed. The child is started
  again with the same flags and environment, `--resume <session id>` in place of `--session-id`, and the single message `Continue.` on
  stdin; the cause, the kind of cut (for a usage limit Claude Code's words, the limit and its reset time), when the cut came, the gap until
  the resume and the stored command count go to `launch/resumes.jsonl`, and the transcript is copied again afterwards. `launch`
  refuses a run directory that was launched before.
* **What the robot reads**: the harness's own prompt and whole action docs (`llm.system_prompt(..., doc_chars=None)`), with its format
  paragraph replaced by the step form (with the clock's stop and the command limit from the spec's budget) and three phrases that are not
  true of this form replaced (nothing is repeated each turn; after `done` the house runs on until the clock's stop and is judged then; a wait
  ends early only at a 30 s mark). Each step prints the lossless per-room delta of
  `tools/robot_print.py`. `--why`, `--goal` and `--plan` reach the log as `_why`, `_goal`, `_plan` and never the simulator. A hash chain links
  every step to the print before it.
* **The consistency audit** (`tools/audit_robot_transcript.py`, standard library only) shows that the files agree, not attestation: A1 only
  the step form, read as bash reads it; A2 only known record kinds, none from a hook; A3 transcript = `steps.jsonl` = log = replay; A4 every
  output the robot read is exact (a step's its stored print, which a fresh `reprint` settles with its pages, a `more` the stored next page, a
  `brief` its page, a refused call's one of `robot_step.py`'s fixed texts or Claude Code's own permission refusal with one of its own
  reasons), or the run is void; A5 no id, nonce, label, helper or project word reaches the model, and in the headless form the system prompt
  is the briefing and the working directory Claude Code names is the run's own `work/` as written, character for character but for the
  separators; Python's "can't open file" output voids the run in either form; A6 one model; A9 the chain; A10 timing. After the
  first message only `Continue.`, Claude Code's own fixed messages (`CLAUDE_CODE_TEXTS`, word for word: the nudge after a turn with no visible
  output, the retry after a malformed tool call, the interrupted-turn markers), a compaction summary right after Claude Code's own marker of an
  automatic compaction (its trigger published), and in the subagent form Claude Code's hand-back reminder word for word may come; anything else
  voids the run. Claude Code's own `[Tool call interrupted: ...]` text may also stand as a tool result, word for word, after which the model
  goes on only past a `Continue.` resume. Each `Continue.`, each of Claude Code's messages, each cut call and each summary is counted. In
  the headless form CLAUDE.md text voids wherever it arrives, and Claude Code's own context that reaches the model (working directory, date,
  the login's e-mail, reminders) is published as warnings. Exit 0 PASS, 1 FAIL (a void run).
* **The settled verdict** (`tools/robot_verdict.py`) imports the simulator from the run's own `sim/`, replays the log on a fresh env comparing
  every result and the final state, lets the world run on with nobody acting to the spec's time limit, and reads the spec's own success and
  failure labels there, beside the same with no robot. Success: `finish()` succeeds, no success label is false at the settled end, and the robot
  said `done`.
* **The pass check** (`tools/cold_check.py`) first compares the run's `sim/` file by file with `git archive` of its commit in `--checkout`
  (only bytecode and the simulator's disk caches may be extra, and the processes it starts read neither), and requires `work/` to hold
  `robot.py` alone, the commit's `ROBOT_PY` byte for byte; a tree or work folder that differs fails unchecked. It passes only when the run
  folder sits in `~/robot_run` as written (no `..`, no other letter case, neither it nor the root a symlink or junction) and is named as prepare names it, the run was prepared from the commit alone (no overlay, the spec a file of the commit, nothing added to the first
  message, the launch's first message the session's byte for byte), the session is what the commit's code writes (`start` again from the
  same spec, seed, nonce and catalog id: the briefing, its pages, the first message, the spec and `session.json` compared), the audit frozen
  at prepare says PASS, the log replays bit for bit on the run's tree, the settled verdict reads success, and no failure label, harm or norm
  flag is left. Nothing else is judged.

Tests: `tests/test_robot_step.py`, `tests/test_robot_audit.py`, `tests/test_robot_verdict.py`, `tests/test_cold_check.py`, also with
`HOUSE_SIM_STRICT=1`.

## LLMAgent (llm.py)

Each step is one **stateless** request: a static system prompt plus one user turn. Nothing earlier is ever replayed
or edited, so there are no history-editing or thinking-block replay issues, and the static prefix stays cacheable.

* **System prompt** (static, prompt-cached): robot role; perception (handles, inspect/read/measure, look-alikes);
  norms (safety first, privacy, permission/authority via `ask` with aspect `ok`, `act` and `about`, act `enter` about
  a room to enter it -- the older topic `permission:<action>:<handle>` also works -- ask when ambiguous but not
  unnecessarily, minimal side effects); an "Asking, reporting, waiting, memory" section (kernel v3.1, about 2 KB: the
  question aspects and subjects, clarify-back, what counts against the agent, typed reports (a finding may name the part
  concerned, `of`) and their delivery channels, the older report form (`target`, `field`, `value`) and that the two do
  not mix, waits that end on what the robot perceives and auto standing orders, recall forms, `obs.request` and
  `obs.notices`; docs/DIALOGUE.md); the
  command format; the `done` protocol (judged at that moment, do not undo work, do not stop early); the compact
  action catalog (`name(param:type, opt?:type, choice:a|b, n[min..max]) - doc`, docs cut to `doc_chars`, 120: a doc
  whose sentence ends within the last quarter of the limit is cut there, so the schema sentence of `ask`, `report`,
  `recall`, `wait` and `watch` arrives whole, else cut with "..."). About 95 KB for the full catalog. When the catalog offers the camera verbs
  (`face`, `peek`: geometric-camera episodes; `env.action_names()` hides them in room mode) a camera paragraph
  (`llm.CAMERA_PROMPT`) explains framing, the view levels ("object", category, full description), the `view` dict,
  `face` / `look around` (`rows` 2) / `look up|down|left|right` / `peek`, `obs.camera` and `obs.lidar`.
* **User turn**: instruction (the observation's `instruction` when it has one -- the current request of a
  multi-phase episode -- else the episode's), step number (`of at most N` when `--max-steps` is set), the memory note, the last
  `history` (8) steps as `command -> ok|refused[category]: message`, and the compacted observation: empty fields
  and unremarkable defaults (clean, looks dry, room temperature) dropped, lists capped at `max_list` (25), at most
  `max_entities` (80) entities, nearest first, every handle verbatim, at most `max_obs_chars` (12000).
* **Answer**: `{"action", "target", "destination", "params": {...}, "note"}`. `params` (and any other top-level
  keys) become named parameters; `note` replaces the running memory note (`max_note_chars` 1500). On a parse
  failure there is `parse_retries` (1) retry with the problem quoted back; still unusable -> an invalid step. A
  `refusal` stop reason is not retried.

### Providers

* **anthropic**: `POST {base_url or https://api.anthropic.com}/v1/messages`, headers `x-api-key`
  (`ANTHROPIC_API_KEY`), `anthropic-version: 2023-06-01`, `content-type: application/json`. Body: `model`,
  `max_tokens` (`max_output_tokens`, 8000), `system` = one text block with `"cache_control": {"type": "ephemeral"}`,
  `messages`, `tools` = one tool `act` with an `input_schema`, `tool_choice`. Claude Opus 5.5, Sonnet 5.5, Fable 5.1
  and Mythos 5.1 reject forced tool use, so they get `{"type": "auto", "disable_parallel_tool_use": true}` plus the
  prompt instruction to always call `act`; other models get `{"type": "tool", "name": "act"}` (override with
  `tool_choice=auto|tool`). A text answer containing a JSON command is accepted too. Current Claude models reject
  non-default sampling parameters, so `temperature` is sent only with `send_temperature=true`; there is no seed.
  Thinking is left at the model default (adaptive); `effort=low|medium|high|xhigh|max` sets `output_config.effort`.
  `fallbacks` (server-side refusal fallback, `"default"` or `[{"model": ...}]`) is **off by default** because a
  fallback model would silently answer under another model's name in the results; when enabled, transcripts record
  `served_model`. Any other form, or a fallback model that is not a plain model name, is refused before anything is
  written. Usage: `input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`.
* **openai-compatible**: `POST {base_url}/chat/completions`, `Authorization: Bearer $OPENAI_API_KEY` when set;
  `model`, `messages` (system + user), `temperature` (0.0 default), `max_tokens` (2000), `seed` when given,
  `response_format: {"type": "json_object"}` unless `json_mode=false`. Usage `prompt_tokens`,
  `completion_tokens`, `prompt_tokens_details.cached_tokens`. An unlisted model is free only on a loopback host; a
  hosted one needs a price in prices.json (or `prices_path`) or an explicit `--agent-opt price_free=true` (see
  Prices below).

### Safety rails

HOUSE does not try to find secrets inside free text. It accepts only inputs it can check, takes keys only from the
environment, and replaces the secret values it knows wherever it writes or prints.

* The default transport refuses every request. A real urllib transport exists only when `allow_network=True` is
  passed explicitly (the CLI does this for `--allow-network`) **and** the provider is configured
  (`ANTHROPIC_API_KEY`, or a base URL for openai-compatible). `HOUSE_AI_FORBID_NETWORK=1` makes even that transport
  refuse (the tests set it, and also refuse every non-loopback connection).
* **Plain inputs only.** Every base URL (the agent spec's `@<base_url>`, `--agent-opt base_url=`,
  `HOUSE_AI_LLM_BASE_URL`) goes through one check, `agents.check_base_url`:
  * the scheme is `http` or `https`, in lower case;
  * the host is a lower-case DNS name, an IPv4 address or a bracketed IPv6 address (`[::1]`);
  * an optional port from 1 to 65535;
  * a path of letters, digits and `. _ ~ / -` only;
  * no query, except one `?api-version=<letters, digits, . _ ->` (Azure OpenAI);
  * no user-info (`user:password@`), no `#fragment`, no `%`, and no space, control or non-ASCII character.

  With `?api-version=`, the provider's path (`/chat/completions`, `/v1/messages`) goes before the query. Every model
  name (the agent spec, `--agent-opt model=`, `mock:<model>`) goes through `agents.check_model`: 1 to 128 letters,
  digits and `. _ : / -`, starting with a letter or a digit. A refusal (`ValueError`, or `LLMConfigError` from the
  transport) says which input broke which rule and never shows the value. An unknown agent spec or LLM provider is
  not shown either; the error lists the valid ones. `--agent-opt fallbacks=` must be `"default"` or a list of
  `{"model": <plain model name>}`. `run()` makes these checks before it prints or writes anything, in real, dry and
  injected-transport runs alike, and it also refuses an agent spec, `--agent-opt model=` or `base_url=`, or
  `--run-id` that holds the value of a key variable or a proxy credential (a key typed as the model would otherwise
  name the results folder, cut to a slug the scrubber cannot match).
* **A plain input is sent and recorded as given.** HOUSE cannot tell a key in a URL path (`/v2/<key>`) or in a model
  name from any other path or name, so it does not refuse one unless it is the value of a key variable: it is sent,
  and recorded in `run.json`, logs, `episodes.jsonl` and the results folder name. Do not type a key there.
* **Command-line errors never show arguments.** argparse quotes what it rejects (a mistyped flag and the value after
  it, a bad choice or number), so every HOUSE parser cuts the message before the first quoted argument:
  `error: unrecognized arguments (the arguments are not shown)`. `--run-agent=<spec>` (the `=` form) is dispatched
  like `--run-agent <spec>`.
* **Inputs refused since this rule, and what to change:**
  * a key or password in the URL (`https://user:key@host/v1`, `?api-key=...`, `?key=...`, `#token=...`): put the
    key in `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. HOUSE sends keys only in headers, so a gateway that takes its
    key only in user-info, the query or a fragment cannot be used (one that takes it in the path can, but see above);
  * any query other than a single `?api-version=<version>` (`?api-version=1&deployment=x`, `?region=eu`): move the
    value into the path, if the gateway accepts that;
  * `%`-escapes, spaces or non-ASCII characters (`https://gw.exämple.org/v1`): write the host in its `xn--` form
    and the path without escapes;
  * an upper-case scheme or host (`HTTPS://API.Example.com/v1`): write it in lower case;
  * an underscore in the host (`http://my_gw:8000/v1`): use a name without `_`, or the IP address;
  * a URL without `http://` or `https://` (`127.0.0.1:8000/v1`, `http:host/v1`): write the scheme and `//`;
  * a model name with `@`, a space or another character outside `. _ : / -` (Vertex-style
    `claude-3-5-sonnet@20240620`, `@cf/meta/llama-3`): use the provider's name for the model without it.
* **Keys only from the environment, only in headers.** `ANTHROPIC_API_KEY` goes in `x-api-key` and
  `OPENAI_API_KEY` in `Authorization: Bearer`, read at request time and never stored in agent options. A header
  value holding a line break or a NUL (a key with a stray line break from a CRLF key file or a pasted secret) is
  refused, naming the header and its variable but never the value: `http.client` would quote the whole value in
  its error. Other control characters, such as a trailing tab, are sent as they are.
* A key goes only over https, or over plain http to a loopback host (`localhost`, `127.0.0.0/8`, `::1`: a local
  gateway such as Ollama). A loopback host is always reached directly, with or without a key, over http or https,
  even when `HTTP_PROXY` or `HTTPS_PROXY` is set, so no proxy sees the request. Plain http
  to any other host with a key is refused before any connection (`LLMConfigError`, fatal: the run stops), and the
  message names the variable the key came from. An http base URL without a key (a keyless remote gateway) is still
  allowed; `OPENAI_API_KEY` goes to every openai-compatible endpoint, so unset it for one.
* **No redirects.** An LLM request never follows an HTTP redirect: a 3xx answer is an HTTP error with its status,
  like any other. A POST turned into a GET elsewhere is never a valid LLM call.
* **One scrubber** (`llm.secret_scrubber`) is built at the start of a run from the secret values HOUSE knows:
  * each API key variable that is set (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`);
  * each proxy variable's user name and password (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`...), and the base64
    `user:password` urllib sends in `Proxy-Authorization`;

  It replaces each value with `REDACTED`, as written and in the forms an echo uses: JSON-escaped as Python, Go
  (`&`, `<`, `>` as `&`...) and .NET (also `'` and `+`) write it, with `\u` hex in either case, and
  percent-encoded with hex in either case. **A value under 8 characters is left alone** (a local gateway's
  placeholder key such as `x` or `ollama` would otherwise be replaced inside every word). It runs where results are
  written or printed: `run.json`, `episodes.jsonl`, logs, transcripts, the run summary, every message printed to
  stdout or stderr, and error text (a provider's, the transport's, or any exception an episode records) before it is
  cut to length. An answer that holds a known secret (a gateway echoing the request) is replaced before the agent
  reads it, so the key is not parsed, remembered, sent again or written to the env replay, and it is not written to
  the response cache; an answer whose own command JSON spells one with escapes is dropped (an unusable step) and
  not cached either. Everything else, model answers and requests included, is recorded as it is.
* **`extra_body` is sent as given.** It is recorded by its key names only (`run.json` `agent_options`, and
  `"<not recorded>"` for each of its fields in a transcript's request copy). Its string values (8 characters or
  more) are also replaced in error text, where a gateway quotes the field it rejects, but not in model answers or
  anywhere else: an answer naming the provider `extra_body` routes to, or an action name from a schema enum in it,
  reaches the agent, the cache and the transcript unchanged. Keys belong in the key variables, not in `extra_body`.
* What the scrubber cannot know stays: a secret under 8 characters, part of a key (a 401 that quotes only its first
  characters), an `extra_body` value a model repeats in an answer, or a secret given some other way than the
  variables above. Keep secrets out of free-text options.
* `run.json` `agent_options` records an option an agent's constructor names (`temperature`, `seed`, `base_url`...)
  with its value when that is a string, number, boolean or null; any other option, or a known one holding a list or
  an object, by name only (`"<not recorded>"`); `extra_body` as its key names only.
* urllib and `http.client` connection errors become `TransportError` (the error type and its reason). An
  `InvalidURL` or `ValueError` raised while the request is built or opened (a malformed header or proxy setting,
  such as `HTTPS_PROXY=http:/user:password@proxy:3128`) becomes `LLMConfigError` (fatal) with the error type and the
  URL only, never the error's own text, which can quote a key or a proxy password.
* `run()` refuses an `llm:` agent without `allow_network` before it creates any results directory, and a key the
  transport would refuse for every request before anything is written. It also refuses an `extra_body` that is not
  a JSON object, without showing it: Windows PowerShell 5.1 strips the inner double quotes of a native command's
  argument, so `--agent-opt 'extra_body={"k": "v"}'` arrives as the string `{k: v}` (write the inner quotes as `\"`
  there).
* `run()` also refuses, before any transport exists or anything is written, a model **without a usable price**
  (see Prices below) when a cost cap is set or its host is not loopback; `LLMAgent` repeats the check before every
  request (`LLMConfigError`, fatal), so a direct `run_episode` cannot bypass it either.

### Cost, caps, cache, retries, rate limit, parallelism

* **Prices**: `house_sim/eval/prices.json` ("VERIFY CURRENT PRICES BEFORE USE"; USD per million tokens: input,
  output, cache_write, cache_read, optional long-context tier). Override with `--agent-opt prices_path=FILE`.
  `llm.price_for(provider, model, prices, base_url=None, price_free=False)` resolves a price and says where it came
  from (`source`):
  * `model`: the model is listed by name (always wins, also over `price_free`);
  * `default`: the provider's `default` entry, flagged `unknown` (unknown Anthropic models: the conservative most
    expensive tier, so caps trip early rather than never);
  * `loopback`: an unlisted `openai-compatible` model whose base URL host is loopback (`localhost`, `127.0.0.0/8`,
    `::1`; not look-alikes such as `localhost.example.com`): local servers (Ollama, vLLM, LM Studio) are free
    (`"(loopback)"` entry);
  * `declared_free`: an unlisted model with `--agent-opt price_free=true` (the user declares the endpoint free);
  * `none`: **no price at all** (`unknown` and `unpriced`): an unlisted `openai-compatible` model on any other host
    (`"default": null` in prices.json means unknown, not free). Its $0 estimate would make every cost cap a no-op
    against a paid endpoint, so such a run is **refused** when `--max-cost-usd` / `--max-episode-cost-usd` is set or
    the host is not loopback, unless the model is added to prices.json (or a `prices_path` file) or declared free.
    A local proxy on `localhost` that forwards to a paid API is the user's responsibility: list its models.

  `run.json` `prices` records the file's path, sha256 and `as_of`, plus `source`, `unknown`, `unpriced`,
  `declared_free` and the resolved `per_million` prices; each log's `agent_info.price` has the same `source` flags.
  The dry run prints a prominent `WARNING` for an unpriced, default-priced or declared-free model and says when the
  real run would be refused (`report["warnings"]`, `report["price"]`).
* **Cost** of a response = uncached input x input + cache writes x cache_write + cache reads x cache_read + output x
  output. `cost_usd` in a record is this estimate for every response the agent used, whether it came from the
  network or the cache, so caps trip at the same step on reruns; `spent_usd` in the log's usage counts network
  responses only.
* **Caps**: before each request the agent checks the per-episode token cap (`--max-tokens`), per-episode cost cap
  (`--max-episode-cost-usd`) and the per-run cost cap (`--max-cost-usd`, one ledger shared by all episodes and
  worker processes, with reservations so parallel workers cannot overshoot together) against a worst case (prompt estimated
  at 3 characters per token at the higher of the input and cache-write prices, plus `max_output_tokens` of output).
  After each step the harness also checks the recorded totals. When the run ledger is exhausted, remaining episodes
  are skipped (`run.json`: `episodes_skipped`, `skipped_reason`).
* **Response cache**: on disk (`--cache-dir`, `--no-cache`), so a rerun makes no calls (`usage.cache_hits`): the
  cache directory also keeps the secret `episode_nonce.key` from which a rerun's episodes get the same nonces and so
  the same handles (deleting it, or a fresh cache, gives new ones); it is written like the split key
  (`splits._write_private`: the file 0600 where the platform supports it, and the directory 0700 only when HOUSE
  creates it; an existing directory, such as a shared `--cache-dir`, keeps its mode), and a key file found with
  a wider mode (written before this, or by hand) is set back to 0600 when it is read. The key
  is the SHA-256 of (namespace, source, URL, request body): the namespace is the provider name
  for `LLMAgent` and `mock` for `MockLLMAgent`; the source is where answers come from (`llm.cache_source`:
  `network` for the real `UrllibTransport`, also read by a network-disabled agent; `mock`, `fake` or `custom:<class>`
  for canned or injected transports). The stored record's meta repeats namespace, source and transport and a hit
  must match them, so canned mock answers (`mock:claude-opus-5-5 --agent-opt tool_choice=auto` builds byte-identical
  Anthropic bodies) or injected `FakeTransport` answers can never be served to a real run. The default cache
  (`results/cache`; for the test split the run's private cache) is used **only by real network runs**; a mock or
  injected transport caches only into a `--cache-dir` given explicitly, in its own namespace. Provenance is
  recorded: `run.json` `llm_transport` (`network` / `mock` / `fake` / ...) and `llm_cache` (`enabled`, `source`,
  `namespace`, `explicit`, `private`), `totals.llm_responses` / `llm_cache_hits` / `llm_cache_hit_rate`, and each
  log's `llm_cache` (`namespace`, `source`, `transport`, `enabled`, `responses`, `hits`), so a leaderboard can flag
  runs served mostly from the cache. Entries written before this scheme (key version 1) are never hit. **Test split**: a
  cached response holds the model's whole reply (text, thinking, tool input and memory note) for a private episode,
  which can quote or paraphrase the held-out phrasing, so the cache defaults to
  `%USERPROFILE%/.house_ai/private_results/<run_id>/cache` (next to the private replays and transcripts). A
  `--cache-dir` (or `--agent-opt cache_dir=...`) inside the repository, the results root or the run's `--out`
  directory is refused before anything is written; pass a private directory outside the repository to share a cache
  between test runs. `run.json` then records `"llm_cache_dir": null` and `"llm_cache_private": true`.
* **Retries**: 408/409/425/429/5xx/529 and connection errors, up to `max_retries` (4) with exponential backoff
  (`backoff_base` 1 s doubling, jitter, `backoff_max` 30 s; `retry-after` honoured). Other 4xx are fatal: the episode
  ends with `agent_error` and the run stops scheduling new episodes (`status: aborted`).
* **Rate limit**: `--rpm N` request starts per minute shared by all workers.
* **Parallel episodes**: `--workers N` runs N episodes at once, each worker a separate process (spawned, cap 61),
  with one fresh agent per episode; `episodes.jsonl` is written in episode order. The simulator keeps per-episode
  working state in its modules, so episodes never share a process (threads did, and corrupted each other: errors and
  scores no single episode gives). Given the same episode nonces, the records equal those of `--workers 1` except
  `wall_s`; a live model's answers, the run cost cap and the wall-clock cap can still differ. A public episode's
  nonce is fresh on every run, so an agent whose choices depend on handles (`random`) gives different records on
  any two runs. The run's cost ledger and rate limiter live in a manager process the workers reach by proxy. From
  Python, `run(workers=N)` needs `agent_options` and an injected transport that pickle; each worker gets its own
  copy of them, and a calling script needs the `if __name__ == "__main__":` guard (Python API below).

## Command line

```
python -m house_sim --run-agent AGENT_SPEC --split dev|train|test [--ids ...] [--sections ...] [--kinds ...]
    [--domains ...] [--limit N] [--seeds ...] [--seeds-per-entry N] [--workers N] [--out results/<run_id>/]
    [--run-id ID] [--dry-run] [--max-steps N] [--max-sim-s S] [--max-cost-usd X] [--max-episode-cost-usd X]
    [--max-tokens N] [--max-wall-s S] [--max-consecutive-invalid N] [--no-require-done] [--allow-network]
    [--verify-on-the-fly [--verify-seeds ...] [--verify-perception realistic|oracle] [--verify-workers N] | --allow-unverified]
    [--perception realistic|oracle|episode] [--camera room|geometric] [--agent-opt KEY=VALUE ...] [--cache-dir DIR]
    [--no-cache] [--rpm N]
    [--no-replays] [--quiet]
```

Examples:

```
python -m house_sim --run-agent oracle --split dev --ids T-089c40fb507289-01 --verify-on-the-fly
python -m house_sim --run-agent random --split train --seeds-per-entry 2 --limit 20 --verify-on-the-fly --agent-opt seed=7
python -m house_sim --run-agent llm:anthropic:claude-opus-5-5 --split dev --limit 10 --dry-run --max-steps 40
python -m house_sim --run-agent llm:anthropic:claude-opus-5-5 --split dev --limit 10 --max-steps 40 --max-cost-usd 5 --allow-network --verify-on-the-fly --agent-opt effort=medium
python -m house_sim --run-agent "llm:openai-compatible:llama3.1:8b@http://localhost:11434/v1" --split dev --limit 5 --allow-network --verify-on-the-fly
```

* `--dry-run` prints the episode list with estimated input/output tokens and expected and worst-case cost per
  episode (from the actual system prompt and a compacted first observation per spec, the step budgets, ~400 output
  tokens per step (`--agent-opt expected_output_tokens=N`), a warm prompt cache, prices.json) and makes no calls and
  writes nothing. With `--max-cost-usd` the totals are capped (uncapped figures shown too). With
  `--verify-on-the-fly` the dry run first verifies the selected specs (offline simulator work, no LLM call, nothing
  written) and estimates only the ones that pass, i.e. exactly the episodes the real run would execute; without it,
  every selected spec is estimated (with a warning when evidence is stale). Example, the whole dev split:
  `python -m house_sim --run-agent llm:anthropic:claude-opus-5-5 --split dev --dry-run --verify-on-the-fly`.
* Real LLM runs require `--allow-network` and the provider's key in the environment. Exit codes: 0 run complete
  (or skipped by the cost cap), 1 aborted, 2 configuration error.
* `--perception` defaults to `realistic` (the evaluation mode; the test split is always realistic). `oracle` forces
  oracle perception for dev/train debugging; `episode` uses each episode's own field from `splits.episodes`.
* `--camera room|geometric` forces the camera mode of every episode (kernel v3.0); without it each spec's own
  `"camera"` (else `camera.default_mode`) applies. A run in the camera mode that is not the default is a different
  evaluation config: its leaderboard rows are labelled (`[geometric camera]`) and never merged with the other mode.

### Verified specs

By default only specs with **current passing verification evidence** run: a passing record in
`reports/verification.jsonl` whose `implementation_hash == house_sim.audit.fingerprint()` and whose `spec_hash`
matches. While the domain code changes that evidence goes stale, so:

* `--verify-on-the-fly` verifies the selected specs now with `house_sim.tasks.verify.verify_many` on the dev seeds
  (`--verify-seeds`), in each spec's own perception mode (`--verify-perception realistic` forces realistic
  perception, the default episode mode) and, with `--camera room|geometric`, in the camera mode the episodes run in
  (a spec whose reference fails with the geometric camera is not kept for a geometric run); failing specs are
  dropped. `run.json` records the verification's perception and camera
  (`"verification": {"perception", "camera", ...}`).
* `--allow-unverified` runs them anyway, marked `"verification": {"mode": "unverified"}` in `run.json`.

Unverified specs are never silently treated as verified; `run.json` lists the verification source and detail per
spec. A dry run without `--verify-on-the-fly` estimates every selected spec and warns when evidence is missing.

A catalog id authored in more than one `tasks/authored/*.json` file (while an author moves a spec) is left out of
`load_specs()` with a warning and listed in `run.json` `authored_conflicts`, instead of making every spec unusable
(`house_sim.eval.common.load_authored`).

## How a spec becomes "verified": the CI checks

Verification (`house_sim/tasks/verify.py`) runs on every seed: the initial state and waiting out the budget must not
satisfy the task, the reference plan must (strictly), and every wrong plan must run fully and fail. A wrong plan that
raises (PlanError or any exception) never performs its mistake, so it is not evidence: its spec fails, with a
`wrong_not_run` message naming the plan and the step. The same holds, until VERIFY_HARDENING 14.3 rule 1 lands, for a
wrong plan that names an unknown action (the spec fails to build), whose step is refused for its form (an unknown
parameter, a missing or mistyped argument: `MalformedStep`) or that never acts: every action it attempted was
refused, waiting aside, with a physical "success" that changed nothing counting as no act (`NeverActed`; a refusal
that stopped a harm -- safety, privacy, social, authority -- and a plan declaring its `mistake` steps are left to the
full rule). Each wrong plan's record keeps its failure labels, their classes (`reasons`), its goal fraction, the
actions it attempted and whether it acted.

CI stands between an edit and a spec counted as verified; it trusts no author's own report:

* **CI** (`.github/workflows/ci.yml`): the Python 3.9 lint (`tools/py39_lint.py`), the unit suite
  (`tools/green_tests.py`: every test file in its own process, normally and with `HOUSE_SIM_STRICT=1`, a leg per mode),
  the slow set in a job of its own (`tools/green_tests.py 4 "slow_*.py"`; docs/CONVENTIONS.md section 9) and every
  spec on one seed in the normal leg (`tools/run_check.py run --all --seeds 41 --allowlist`, which records the verdicts
  itself in a hash-chained log), on Python 3.9 and 3.14, Windows and Linux, offline (`HOUSE_AI_FORBID_NETWORK=1`), no
  secrets. A spec that an unexpired entry of the committed, dated allowlist `tests/data/known_failing.json` excuses on
  its failing seeds does not fail the spec step. A schema-4 spec is held to the same bar there as a legacy one: on seed
  41 gates G1 and G2 must hold (the reference passes in every mode the spec runs; the initial state, idle and every
  wrong plan, each encoded cheat included, fail, each wrong plan for a label its `expect` names and attributed). A
  forced seed makes the hardened run a debugging run that never rises above PROVISIONAL, so the step records its
  hardening verdict and `level_passes` as information (`"judged_on": ["G1", "G2"]` in the log line) and does not
  judge on them. The full grade (many seeds, the split key, reviews) stays a local run, and a schema-4 spec counts
  as verified (DONE) only with a HARDENED record, never because CI passed it. The unit suite runs every wall-clock bound
  relaxed (its body and functional assertions run; `tools/wallclock.py`), because it runs four test processes at once on
  a shared runner, where a bound fails for reasons that are not regressions; it fails on a bound missing from the
  registry `tests/data/perf_tests.json` or one that skips its body, and on any other skip or expected failure whose
  reason is not one of `tools/green_tests.py`'s `ENVIRONMENT_SKIPS`. The bounds' timing is asserted in a separate `perf`
  job (`tools/green_tests.py --perf`: alone, normal and strict, Ubuntu and Windows, Python 3.14) that fails the build
  when a bound fails all 3 attempts. Best of 3 does not hide a regression of an absolute bound: a busy moment only adds
  time to it, so one clean attempt measures the code, and code that got slower is slow in every attempt. A difference or
  ratio bound (four and two of the registered bounds) can pass an attempt whose baseline a busy moment slowed. Shared
  runners are slower than the developer machine the bounds were set on (20 CI runs to December 2026: the worst failure
  reported was 1.48 times its limit; a report stops at a test's first failing assertion, so the true worst may be
  higher), so the job sets `HOUSE_SIM_PERF_HEADROOM: "2"`: only `--perf` reads it (a number from 1 to 4, anything else
  is refused), prints it and records it in its `--json` rows, and its worker runs every clock twice slow, so each
  absolute or difference limit is in effect doubled without editing a test (`tools/wallclock.py`; a ratio of two timings
  is unchanged, as a slower runner slows both sides). A regression that stays under twice a limit passes CI, and most
  limits are already about 3 times their design budget, so for those CI asserts about 6 times the budget; `python
  tools/green_tests.py --perf` on a quiet machine, without the variable, asserts every bound as written.
* **Locally** `python tools/run_ci_local.py` runs CI's steps on this machine, in CI's order and with CI's env (a
  throwaway home, no network, no inherited `HOUSE_SIM_*`, `HOUSE_AI_*` or `PYTHON*` variable, headroom 2 for the perf
  step, as in CI, so it does not assert the bounds as written either): `lint`, `unit-normal`, `unit-strict`,
  `spec-sample`, `slow`, `perf`, each with a PASS / FAIL line and its time, exit status 1 when any failed (`--only
  STEP`, `--skip STEP`, `--jobs N`; the whole run takes hours). `tests/test_ci_tools.py` fails when its commands or
  env and ci.yml's differ, or when a step does not get that env.

### Schema-4 specs (VERIFY_HARDENING; docs/EVALUATION.md "Verification hardening")

The hardened pipeline changes what an episode and "verified" mean for a `"schema": 4` spec; schema 2 and 3 specs run
as above. Landed (kernel side, usable by the harness now):

* `HouseEnv.finish(settle_s=None, lookahead_s=None, process=None) -> evaluation` (kernel/engine.py, WP2) ends an
  episode the way verification does: the goal at the moment the agent declares done, an idle settle window (default
  60 s; `settle:<label>` on a robot-attributable regression, `consumed` for a consumer's own change), the optional
  look-ahead (`later:<label>`); not a step, recorded in the history and replayed. Arguments default to the task's
  hardening block. `HouseEnv.fast_forward(seconds, tick=300)` is a plain wait on coarse substeps where nothing needs
  fine time.
* `env.idle` (None): the idle counterfactual (`counterfactual.Projections`) the ledger judges harm against; the
  harness sets it from a cached idle rollout of the same seed (`verify.idle_rollout`, below, or
  `counterfactual.rollout(env, horizon_s, counterfactual.interval_for(budget))`); without one every change counts as
  diverging (the strict reading). `env.save(path)` records the counterfactual's digest; `HouseEnv.load(path,
  idle=...)` re-attaches it digest-checked, and reading `env.idle` on a fork that owes one raises `IdleMissing`.
  `env.robot_attributable(...)` is three-valued (linked, ruled out, link unknown); `finish` rounds its windows to
  the clock's millisecond grid.
* Evidence gating applies to agents in the evaluation mode: `perceive.agent_labels(env, task, answers)` lists the
  `perceive:*` failures of a run (a correct but unfounded act, branch decision, report or claim fails; decision 5 of
  docs/design/VERIFY_HARDENING_DECISIONS.md). Content is recorded for speech only in content-scoring tasks
  (`speech.enabled(env)`).

Landed (WP5): the hardened verifier itself (`verify.verify_hardened`, `--check --level quick|standard|full`,
evidence record v2 with `verdict`; docs/KERNEL_API.md "Verification core") and its idle counterfactual
(`verify.idle_rollout(env, task, horizon_s=None)`, which the harness should reuse so an agent is judged against the
same idle house the spec was verified against). Not landed yet (WP10): `run.py` calling `finish` at episode end with
the cached idle rollout, `splits.verified_specs()` selecting `verdict == "HARDENED"` records at the current
fingerprint (evidence v2 in `reports/verification.jsonl`), the hidden test manifest built in the evaluation mode, and
the leaderboard's chance-corrected column (agent success rate minus the best constant policy's pass share, 19.4).
12 authored specs are schema 4 (the pilot batch, docs/SCHEMA4_MIGRATION.md); none of them is HARDENED yet, so none
counts as verified, although CI's spec step checks each on seed 41 (G1 and G2, above).

## Results (`results/<run_id>/`)

* `run.json`: `format`, `harness_version` (`"2"`), `run_id`, `status` (running / complete / incomplete / aborted),
  `agent`, `agent_spec`, `privileged`, `split`, `filters`, `seeds` (never for test), `caps` (including
  `require_done` and `max_steps`: the done protocol and step cap every log must repeat), `workers`, `perception`,
  `perception_modes` (the modes the episodes actually ran in) and `privileged_perception` (true when that is anything
  but `["realistic"]`: such a run must be labelled and ranked apart from normal runs, like a privileged agent),
  `camera` (the `--camera` value, null: each spec's own) and `camera_modes` (the camera modes the episodes ran in),
  `code_fingerprint` (`house_sim.audit.fingerprint()`: simulation code and data, which
  deliberately excludes `house_sim/eval` so harness edits do not invalidate verification evidence),
  `harness_fingerprint` (`house_sim.audit.harness_fingerprint()`: every `.py`, `.json` and `.html` file of
  `house_sim/eval`, i.e. the done protocol, `normalize_command`, the LLM prompt, prices.json and the viewer
  template), `actions_hash`, `spec_hashes` (`house_sim.tasks.verify.spec_hash`), `commitment_root`
  (`splits.commitment_root()`), `episode_source` (`splits` or `fallback`), `verification`, `authored_conflicts`,
  `agent_options` (an option an agent names, with its value when that is a scalar; any other option by name only,
  as `"<not recorded>"`; `extra_body` as its key names; see Safety rails; the `prices_path` and `cache_dir` options
  recorded like `prices.file`),
  `allow_network`, `llm_cache_dir` (null for test runs), `llm_cache_private` (true when a test run's cache lives in
  the private directory), `llm_transport`, `llm_cache`, `prices` (its `file`, like `llm_cache_dir`, is relative to
  the run directory, or just the name when that path would climb through the home folder or cross drives:
  `leaderboard.portable_path`), `sim_safe_mode`, `started`, `ended`, `episodes_planned` / `episodes_run` /
  `episodes_skipped`, `planned_episodes` (the exact `[catalog_id, seed_tag]` list the run was asked to execute,
  public tags only) and `planned_episodes_sha256` (so deleted, duplicated or added episodes are detectable),
  `ledger`, `totals` (LLM runs add `llm_responses`, `llm_cache_hits`, `llm_cache_hit_rate`). Runs, logs or re-scores
  whose `code_fingerprint` **or** `harness_fingerprint` differ were produced by different code and must not be
  merged (the leaderboard compares both).
* `episodes.jsonl`: one record per episode with exactly the contract keys `catalog_id, split, seed_tag, agent,
  privileged, success, goal_fraction, failures, harm_flags, side_effects, blocks{safety,privacy,authority},
  invalid_steps, questions{necessary,unnecessary}, steps, sim_time_s, wall_s, tokens{input,output}, cost_usd,
  done_declared, end_reason, log, spec_hash, perception, camera, kind, section, domain, risk_level, fidelity`, plus
  `seed`
  for dev/train only. `harm_flags` = failure labels that are not about the goal, process, side effects or questions
  (global flags such as damage/fire and domain invariant harms); `side_effects` = `changed:/moved:/broke:/soiled:/
  new_mess:` labels; `tokens.input` counts all prompt tokens including cached ones.
* `logs/<catalog_id>__<seed_tag>.json` with `:` written as `-` (Windows file names; `splits.safe_tag`); the record's
  `log` field holds the exact relative path. Format `house-harness-log-v1`: episode metadata (`harness_version`,
  `code_fingerprint`, `harness_fingerprint`, `perception`, `camera`, `privileged`, `caps`), `seed` and `instruction`
  (dev/train) or `instruction_hmac` and `private_digest_scheme` (test, instead of the instruction; see Test split
  below), `require_done`, `limits`, `llm_cache` (LLM agents), and `steps`: one item per agent
  turn with `command` (as the agent issued it; for test episodes only what reaches the simulator, see below), `sent`
  (the kwargs given to `env.step`), `parse`, `result` (what
  the agent saw), `t_agent_s`, `t_env_s`, `sim_time_s`, per-step `usage`; a `done: true` item; a `discarded` item when
  the final turn after the step budget was not done; an `error` item for `sim_error`. Then `end_reason`,
  `done_declared`, `evaluation`, `usage`, `unparseable`, `unknown_actions`, `agent_info`, `replay`, `transcript`.
* `replays/<name>.replay.json`: `env.save_replay` for the viewer (`HouseEnv.replay` reproduces it exactly). Each is
  a compact `house-replay-v3` file (kernel/replays.py: the start state, the baseline and the command log exactly, the
  bulky parts compressed together) of about 60-95 KB, i.e. about 4-5 MB for 55 episodes (the `house-replay-v2` files
  of earlier runs were about 1-3 MB each; `python tools/compact_replays.py results/` converts them losslessly).
  `--no-replays` (`save_replays=False`; `run.json` `replays_saved`) skips them: the log's `replay` is then `null`, the
  leaderboard re-scores from the log alone and the viewer rebuilds the episode from the spec and seed.
* `transcripts/<name>.jsonl` (LLM agents): per call the request (system prompt and tool schema replaced by their
  hashes; the prompt itself stored once as `transcripts/system_<sha>.txt`), the response, usage, cost, cache hit,
  retries, latency, served model, as sent and received except for the secret values the scrubber knows (see Safety
  rails).

**Re-scoring**: `run.replay_log(log, spec, seed=None, phrasing=None)` rebuilds the episode, re-issues every `sent`
command and returns the evaluation and done-protocol success (the leaderboard's `verify_submission` does the same),
plus `code_fingerprint_match` and `harness_fingerprint_match` (`None` for a log that records no fingerprint): a
re-score under different simulation or harness code is not evidence for the original run. `run.versions()` returns
both current fingerprints.

**Test split**: episodes come from `splits.episodes("test", ...)` (split key and private manifest required; raw
`--seeds` are refused). Records and logs carry only the seed tag, never the raw seed or the private phrasing, and
never an **unkeyed** digest of private text: a plain SHA-256 of the instruction could be recovered offline by
enumerating the public phrasings and room ids (or used to confirm a guessed paraphrase). The log's
`instruction_hmac` and `agent_info.memory_note_hmac` (an LLM's free-text memory note, which could paraphrase the
instruction; the note itself is dropped) are `run.private_text_digest(purpose, catalog_id, seed_tag, text)`:
HMAC-SHA256 under a subkey derived from the split key (`HMAC(key, "house-harness/private-text-digest/v1")`), bound to
the purpose (`"instruction"` / `"memory_note"`), the catalog id and the seed tag (`private_digest_scheme` names the
scheme). Without a split key both are `null`. The split-key holder (viewer, leaderboard) recomputes them to check a
recovered phrasing. Env replays, transcripts and the LLM response cache (which embed private text) go to
`%USERPROFILE%/.house_ai/private_results/<run_id>/` instead of the results directory, and `run()` refuses a
`private_dir` or `--cache-dir` inside the repository, the results root or `--out`. A test log's step `command` is
`run.loggable_command(command, private=True)`: the `"_"`-prefixed agent annotations (e.g. an LLM's unusable reply,
`_raw`, which often restates the instruction) and every other key that never reaches `env.step` are dropped. A
usable command is logged as exactly what was sent, an unusable one as `{"action": null, "_redacted": true,
"_invalid": "<problem code>"}`, a done as `{"action": "done"}`. Re-scoring replays `sent`, so it is unchanged. Text
the agent puts into the arguments it actually sends (for example an `ask`) is logged in `sent` by design, because
re-scoring needs it. Dev/train logs keep the command verbatim. `run.json` `commitment_root`
is `splits.commitment_root()` (the published `reports/test_commitment.json`, or `HOUSE_AI_COMMITMENT_FILE` in a
sandbox, see docs/SPLITS.md).

## Python API

```python
from house_sim.eval import run, agents
records = run.load_specs()                                  # authored specs as records, read-only
summary = run.run("oracle", "dev", records[:3], "results/demo", verify="fly", verify_seeds=[0], seeds=[0])
rec = run.run_episode(records[0], {"catalog_id": records[0]["catalog_id"], "split": "dev", "seed": 0,
                                   "seed_tag": "dev:0", "phrasing": None}, agents.make_agent("random", seed=1))
```

`run(agent_spec, split, specs, out_dir, workers=1, caps=None, dry_run=False, **filters)`; filters: `ids, sections,
kinds, domains, limit, seeds, seeds_per_entry, verify ("evidence" | "fly" | "none"), verify_seeds,
verify_perception, verify_workers, perception, camera ("room" | "geometric" | None), save_replays, agent_options,
allow_network, transport (inject a fake;
it never uses the default cache), cache_dir, use_cache, rpm, run_id, private_dir, emit`. caps: `max_steps, max_sim_s,
max_wall_s, max_tokens, max_cost_usd_episode, max_cost_usd, require_done, max_consecutive_invalid`. LLM agent
options include `prices_path`, `price_provider` and `price_free` (declare an unlisted model free). With `workers`
above 1, call `run()` under `if __name__ == "__main__":`: each worker process is spawned and imports the main script
again, so a script without the guard would start runs in its workers. `run()` first tries one worker and raises
`RuntimeError` naming the guard, before anything is read or written, when a worker cannot start.

## Tests

```
python -m unittest tests/test_eval_harness.py
```

Offline, with a temporary HOME/USERPROFILE and no split key unless a test sets a throwaway one (the user's
`~/.house_ai` is never touched): spy-agent leakage, done protocol (achieve-then-undo fails, no done no success, done after the last budgeted
step), invalid JSON / unknown actions / malformed commands counted, cost/token/run/wall-clock caps with mock usage,
cache hits (a rerun makes zero transport calls), Anthropic and OpenAI-compatible request shapes and parsing, retries
and rate limiting, network refusal, test-split privacy, random/search/oracle/mock end to end with the results layout,
re-scoring by replay, parallel determinism, dry run and CLI; the oracle succeeds on seeds 0 and 1 of two example specs
wherever they verify on the fly in realistic perception.
Test-split regressions: an LLM reply that restates the held-out phrasing (text-only, malformed tool input, memory
note) never reaches `results/` (logs, run.json, cache); the test-split response cache lives in the private directory
and is refused inside the repository or `--out`. Secrets: a base URL or model name that is not plain is refused
from every source without being shown, a key typed into a plain input and malformed `fallbacks` are refused, and a
query goes after the provider path (`TestPlainInputs`, one test per rule, with the scrubber; the cache directory's
mode in `TestEpisodeNonce`); `TestSecretCanaries` is a table of every leaking form found so far (each input source
in a real run against loopback stubs, an injected-transport run and a dry run; provider errors, proxy answers and
200 answers that echo a key, a proxy credential or an `extra_body` value, Go-escaped echoes, an error quoting a key
past the cut) and checks that no NOTREAL canary or its base64 form reaches a file or folder name under the results
folder, the response cache, stdout, stderr or an exception, with a command line argparse rejects (also
`TestNetworkSafety`, `TestOpenAICompatible`: an answer repeating an `extra_body` word is cached and unchanged). Red-team regressions:
test logs carry only keyed (split-key HMAC) digests of the instruction and memory note, never a plain SHA-256
(`TestKeyedPrivateDigests`); an unpriced hosted model is refused under a cost cap or on a non-loopback host, by
`run()` before any call or file and by the agent per request, loopback and declared-free models run, and the dry run
warns (`TestUnpricedModels`); mock and injected-transport answers never serve a real run and never write the default
cache, while genuine network entries still do (`TestCacheProvenance`); run.json and every log record both
fingerprints, `replay_log` reports mismatches, and the harness fingerprint moves with harness code and prices.json
(`TestVersionFingerprints`).

## Limits

* `SearchAgentAdapter` is a toy baseline (the legacy fetch agent); it rarely succeeds on catalog tasks. With the
  geometric camera its SearchAgent looks around on entering a room (with the low row while the target is small),
  walks up to far "object" detections whose size fits until it can tell what they are, and, when a room is surveyed
  without a find, kneels and looks under its beds and sofas (`peek`, else `inspect where=under`); it needs the
  extended `look` (CAM-ACTIONS) to survey a room (`tests/test_camera_realism.py` `SearchAgentTests`).
* The geometric camera's tests and audits: `tests/test_camera_realism.py` (episode records, logs, replay re-scoring,
  leaderboard labels, the LLM camera paragraph, the viewer overlay), `tools/perception_audit.py --camera geometric`.
* The system prompt with the full catalog is ~90 KB (~25k tokens; ~44 KB with `--agent-opt doc_chars=0`, names and
  parameters only). Local servers need a context window that large (e.g. `OLLAMA_CONTEXT_LENGTH=32768`), or they
  silently truncate the prompt.
* Token counts for estimates use a conservative characters-per-token rule, not a tokenizer. The expected output is
  ~400 tokens per step; thinking is billed as output, and models whose thinking cannot be turned off (e.g. Claude
  Opus 5.5, adaptive thinking at default effort `medium`) may use several times that. Measure a small pilot run's
  `usage` and pass `--agent-opt expected_output_tokens=N` before trusting a dry-run total.
* Episodes run in realistic perception unless `--perception` says otherwise (the test split is always realistic),
  while `--verify-on-the-fly` (like the evidence file) verifies each spec in its own mode, which is oracle for most
  example specs. A reference plan verified in oracle mode can fail under realistic perception (refused "not visible"
  steps or values the robot never observed): on 2026-10-09 that was 22 of the 192 example specs that verified then,
  and 1 of 243 on 2026-10-28 (docs/KNOWN_LIMITS.md section 1). With `--verify-on-the-fly`, `--verify-perception
  realistic` keeps only specs that pass verification in realistic perception (on every verification seed the
  reference plan passes and the initial state, an idle run and every wrong plan fail; a schema-4 spec, and every
  spec when HOUSE_SIM_HARDENED_ONLY is set, also needs a HARDENED verdict). That shows the reference passed on those
  seeds, not that every episode passes or that an agent can do the task. In runs on 2026-12-05 (UTC) at commit
  2d356b2 (main on 2026-12-04), with specs chosen by that commit's own-mode `--verify` evidence, the privileged
  `oracle` agent passed the task check in all 1,155 dev episodes (231 specs x the five dev seeds, which are the seeds
  the specs were verified on: a consistency check on known seeds, not a test on unseen houses or of an agent that
  works from observations) with realistic perception and each spec's own camera, in each of three runs, and in 1,074
  of them with the geometric camera forced (one run; only 25 of the 231 specs have that camera as their own). The run
  records are not published in this repository.
* Threads share one process; a hostile in-process agent could read private attributes (docs/EVALUATION.md):
  evaluate untrusted agents in a separate process speaking to the harness.

## Leaderboard and submission verification (`house_sim/eval/leaderboard.py`)

```
python -m house_sim --leaderboard RUN_DIR [RUN_DIR ...] [--out reports] [--allow-mixed] [--verify] [--allow-incomplete]
    [--verify-specs] [--verified-only] [--resamples N] [--ci-seed S] [--workers N]
python -m house_sim --verify-submission RUN_DIR [RUN_DIR ...] [--allow-mixed] [--allow-incomplete] [--no-write] [--workers N]
```

Everything inside a run directory (run.json, episodes.jsonl, logs, transcripts, `submission_verification.json`) is
treated as untrusted input written by the submitter.

**Loading** (`load_runs`). Runs with different code fingerprints (`house_sim.audit.fingerprint()`, simulation code
and data only), harness fingerprints (`harness_fingerprint()`, the digest of `house_sim/eval/**`), test commitment
roots or spec hashes are refused unless `--allow-mixed` (every output is then labelled MIXED VERSIONS). Every episode
record must carry every contract key with its type (`record_problems`, `REQUIRED_RECORD_KEYS`) and a non-empty seed
tag: a record without `blocks`, `questions`, `invalid_steps`, `steps`, `sim_time_s`, `tokens` or `cost_usd` is a load
error, never a 0. Two directories with the same `run_id` (a copied run) are refused. Every command log is read for
the privileged / perception / done-protocol facts it records.

**Rows, labels and tracks** (`aggregate`). One row per (agent, split, evaluation config). The config comes from
run.json, the records and the logs together, and any one of them can only make it less standard:

* privileged: run.json `privileged` (or agent `oracle`), any record or log with `privileged: true`, or a log whose
  `agent_info` holds ScriptedOracle details (`shadow_success`, `plan_refusals`, ...);
* perception: run.json `perception` / `perception_modes`, else any record or log naming a mode other than
  realistic. Oracle perception hands the agent true ids and never-tier fields (owner, home, value, ...), so it counts
  as privileged;
* camera: the record's `camera`, else its log's, else run.json's (`camera`, or a single `camera_modes` entry), else
  `room` (results from before kernel v3.0). The mode that is not `camera.default_mode("realistic")` is a label
  (`[geometric camera]` today); it is not privileged (the geometric camera only ever shows less) and keeps its track.
  The CSV has a `camera` column. Submission verification replays each episode in its log's camera mode;
* done protocol: run.json `caps.require_done`, off if any log says so;
* the protocol caps that differ from the harness defaults (`max_steps`, `max_sim_s`, `max_wall_s`, `max_tokens`,
  `max_cost_usd_episode`, `max_consecutive_invalid`), a digest of `agent_options`, and whether the run is complete
  (`status` complete, nothing skipped, `episodes_run` == the records in episodes.jsonl).

Every deviation is a label on the row (`random [oracle perception]`, `mock [no require_done, max_steps=4]`,
`oracle [privileged, incomplete run]`, `llm:... [options 1a2b3c4d]`), so runs of one agent under different configs
are never merged. Rows are ranked within (split, track): **standard**; **non-standard** (done protocol off, changed
protocol caps, incomplete runs); **privileged** (a privileged agent or non-realistic perception). The markdown and
HTML reports and the CLI show a rank only on test-split rows outside the privileged track (the JSON keeps every row's
rank). The Protocol column lists the deviations, the Episodes column shows `N of M planned` for partial runs, and
each row lists its runs' status and planned / run / skipped counts. Repeated trials of one episode (`--seeds 0 0 0`,
or the same episodes in two runs of one config) are averaged per episode (each episode weighs the same, the order of
the records never matters) and reported as `trials` / `repeated_trials`; nothing is "first one wins". Breakdowns
(kind, section, domain, risk level, fidelity, perception-centric) come from the catalog and the authored spec, never
from the record.

**Verification** (`verify_submission`, `--verify-submission`, `--leaderboard --verify`). A run passes only if

* the episode set equals the one run.json declares: `splits.episodes` over its spec set (`spec_hashes`; with
  on-the-fly verification `verification.per_spec`, since the limit is applied before failing specs are dropped), its
  `seeds` / `filters.seeds_per_entry`, then `filters.limit` and `verification.excluded`. A deleted, added or duplicated
  record, a record of another split, two records sharing one log, an empty seed tag, a dev seed outside the published
  dev seeds (`DEV_SEEDS` + `DEV_EXTRA`), a train seed outside the train range or a private seed rejects the run;
* the run is complete; `--allow-incomplete` (`allow_incomplete=True`) accepts a consistent partial run (stopped by
  the run cost cap or an abort, the missing episodes being exactly the skipped ones) and labels the verdict;
* the done protocol, caps and perception come from run.json and every record and log agrees with them and with each
  other on agent, privileged, run id, perception, `require_done`, caps and code / harness fingerprints;
* every episode replays within run.json's limits (`episode_limits`: no more environment steps than
  min(task step budget, `caps.max_steps`), none after the simulated time budget or after `max_consecutive_invalid`
  consecutive refusals, a done or a step-budget end only where the harness allows it, nothing logged after the item
  that ended the episode) and every score field re-scores identically (an absent field is a mismatch);
* tokens and cost equal the log's usage totals, which cover the per-step usage and add up to the transcript's per-call
  usage when there is one; kind / section / domain match the catalog and risk level / fidelity the built task;
* the run's code and harness fingerprints equal the current ones (`--allow-mixed` relaxes this and labels the verdict).

Privileged agents and non-realistic perception verify with a warning (the trajectories are legal) and are ranked in
the privileged track. Replay proves that the logged trajectories are legal and re-score identically under the declared
protocol; it cannot prove who produced them: a fully re-forged log (agent, privileged flag and usage rewritten
consistently) is indistinguishable from a real one, and wall-clock caps are not re-checkable.

**Trusted verdicts.** The Replay check column shows "passed (this machine)" only for a verdict produced by
`verify_submission` in the same process for exactly the current run digest (`run_digest`: run.json, episodes.jsonl,
every file under logs/ and transcripts/ and every log a record points to), or for a `submission_verification.json`
whose HMAC verifies with this machine's verifier key (`HOUSE_AI_VERIFIER_KEY`, else `~/.house_ai/verifier_key`,
created by the CLI on first use; API callers pass `sign=True`). Either verdict must name the run's `run_id` and digest
and the code and harness fingerprints running now. An unsigned or foreign-signed file shows as "not verified (unsigned
verdict file)", a file for changed content or code as "stale". The file records the run directory's name only
(`run_dir`), never its absolute path, since it is the file a submitter hands over.

**Reports** (`write_reports`): leaderboard.md / .csv / .json / .html in `--out` (default `reports/`). Paths in the
written files are relative to the output directory, or just the run directory's name when the relative path would
climb through the home folder or cross drives (`portable_path`); no absolute path or user name is written.
Test-split rows stay aggregate-only.

Tests: `python -m unittest tests/test_eval_leaderboard.py` (temporary HOME, throwaway split and verifier keys, real
harness runs tampered in every way listed above).
