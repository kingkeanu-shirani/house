"""Agent harness (house_sim/eval/agents.py, run.py, llm.py): leakage, done protocol, invalid steps, caps, caching,
providers, built-in agents end to end, results layout. Fully offline: every network path is stubbed to fail. The module
runs with a temporary HOME/USERPROFILE and no HOUSE_AI_SPLIT_KEY (tests that need a key set a throwaway one), so the
user's real ~/.house_ai is never read or written."""
import copy
import hashlib
import http.client
import http.server
import io
import json
import multiprocessing
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
import urllib.parse
import urllib.request
from concurrent.futures import as_completed
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from datetime import datetime
from pathlib import Path
from unittest import mock

from house_sim.eval import agents as A
from house_sim.eval import leaderboard as LB
from house_sim.eval import llm as L
from house_sim.eval import run as R
from house_sim.kernel import replays
from house_sim.rl.profile import MAX_SHOWS

WET = "T-089c40fb507289-01"        # "Avoid wet floors": one-step reference, success = robot in the goal room
GLASSES = "T-6af2ea41755bbe-01"    # "Retrieve an object on request": hand the reading glasses to the requester
FORBIDDEN = {"evaluation", "reward", "terminated", "truncated", "raw_message", "raw_category", "agent_message",
             "goal_fraction", "budget_exceeded", "milestones", "failures", "score", "bindings", "reference", "wrong",
             "oracle"}

_SAVED = {}


def _no_network(*args, **kwargs):
    raise AssertionError("network access attempted in an offline test")


def setUpModule():
    _SAVED["urlopen"] = urllib.request.urlopen
    _SAVED["create_connection"] = socket.create_connection
    _SAVED["connect"] = socket.socket.connect
    urllib.request.urlopen = _no_network
    socket.create_connection = _no_network

    def guarded_connect(self, address, *rest):
        # internet sockets only: a parallel run's manager process is reached over a local AF_UNIX socket on POSIX
        host = address[0] if isinstance(address, tuple) else address
        if self.family in (socket.AF_INET, socket.AF_INET6) and host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError("network access attempted in an offline test: {}".format(address))
        return _SAVED["connect"](self, address, *rest)
    socket.socket.connect = guarded_connect
    for key in _ENV_KEYS:
        _SAVED["env:" + key] = os.environ.pop(key, None)
    os.environ["HOUSE_AI_FORBID_NETWORK"] = "1"
    _SAVED["home"] = tempfile.mkdtemp(prefix="harness_home_")
    os.environ["HOME"] = os.environ["USERPROFILE"] = _SAVED["home"]   # never the user's real ~/.house_ai


def tearDownModule():
    urllib.request.urlopen = _SAVED["urlopen"]
    socket.create_connection = _SAVED["create_connection"]
    socket.socket.connect = _SAVED["connect"]
    for key in _ENV_KEYS:
        value = _SAVED.get("env:" + key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    shutil.rmtree(_SAVED["home"], ignore_errors=True)


_ENV_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "HOUSE_AI_LLM_BASE_URL", "HOUSE_AI_FORBID_NETWORK", "HOUSE_AI_SPLIT_KEY",
             "HOME", "USERPROFILE")
THROWAWAY_KEY = "5eed" * 16       # a throwaway 32-byte split key (hex) for tests that need one


class NetworkStandIn(L.UrllibTransport):
    """Classified exactly like the real network transport (an UrllibTransport) but answers locally through an inner
    transport: lets offline tests exercise what only real network runs do (default cache, network namespace)."""

    def __init__(self, inner):
        super().__init__(allow_network=True)
        self.inner = inner

    @property
    def calls(self):
        return self.inner.calls

    def post(self, url, headers, body, timeout):
        return self.inner.post(url, headers, body, timeout)


@contextmanager
def real_urllib_offline(attempts, env=None):
    """The real urlopen (urllib's and http.client's own URL handling and errors run) with every connection refused and
    recorded in attempts, so nothing leaves the machine. The default opener is rebuilt, so proxy variables in env apply."""
    def refuse(address, *rest, **kwargs):
        attempts.append(address)
        raise OSError("offline test: connection refused")
    with mock.patch.dict(os.environ, dict({"HOUSE_AI_FORBID_NETWORK": "0"}, **(env or {}))), \
            mock.patch.object(urllib.request, "urlopen", _SAVED["urlopen"]), mock.patch.object(urllib.request, "_opener", None), \
            mock.patch.object(socket, "create_connection", refuse):
        yield


_RECORDS = {}


def record(cid):
    if not _RECORDS:
        for r in R.load_specs():
            _RECORDS[r["catalog_id"]] = r
    return _RECORDS[cid]


def episode(cid, seed=0, split="dev", tag=None):
    return {"catalog_id": cid, "split": split, "seed": seed, "seed_tag": tag or "{}:{}".format(split, seed), "phrasing": None,
            "perception": "realistic"}


def pinned_nonce(private, catalog_id, tag, key=None, public_key=None):
    """One nonce per episode in every run (a public episode's is otherwise fresh), so two runs see the same handles."""
    return hashlib.sha256("parallel:{}:{}".format(catalog_id, tag).encode("utf-8")).hexdigest()[:32]


def pinned_worker_init(*args):
    """A run's worker initializer that also pins the nonce: a spawned worker imports run afresh, so this calls run's
    own initializer and patches only the worker's copy."""
    R._worker_init(*args)
    R.episode_nonce = pinned_nonce


def keys_anywhere(value, keys=FORBIDDEN):
    return A.scan_keys(value, keys)


class ScriptAgent(A.Agent):
    """Issues a fixed list of commands, then done."""
    name = "script"

    def __init__(self, commands):
        self.commands = list(commands)
        self.i = 0

    def reset(self, instruction, observation, action_catalog):
        self.i = 0

    def act(self, observation, last_result):
        if self.i >= len(self.commands):
            return {"action": "done"}
        self.i += 1
        return copy.deepcopy(self.commands[self.i - 1])


class SpyAgent(A.Agent):
    """Records everything the harness hands it."""
    name = "spy"

    def __init__(self, n=4):
        self.n, self.calls, self.reset_args, self.prepared = n, [], None, False

    def prepare(self, *args, **kwargs):            # must never be called: this agent is not privileged
        self.prepared = True

    def reset(self, instruction, observation, action_catalog):
        self.reset_args = (instruction, copy.deepcopy(observation), copy.deepcopy(action_catalog))

    def act(self, observation, last_result):
        self.calls.append((copy.deepcopy(observation), copy.deepcopy(last_result)))
        observation["visible_entities"] = {}       # mutating what we got must not affect the environment
        if len(self.calls) > self.n:
            return {"action": "done"}
        return [{"action": "look"}, {"action": "pick_up", "target": "obj_00000000"}, {"action": "wait", "seconds": 5},
                {"action": "inspect", "target": "nonexistent"}][len(self.calls) % 4]


class OracleThenUndo(A.ScriptedOracle):
    """Achieves the goal with the reference commands, then walks back to where it started, then declares done."""

    def reset(self, instruction, observation, action_catalog):
        super().reset(instruction, observation, action_catalog)
        self.start_room = observation["room_id"]
        self.undone = False

    def act(self, observation, last_result):
        if self.index < len(self.commands):
            return super().act(observation, last_result)
        if not self.undone:
            self.undone = True
            return {"action": "move", "target": self.start_room, "avoid": ["wet"]}
        return {"action": "done"}


class OracleNoDone(A.ScriptedOracle):
    """Achieves the goal, then waits forever (never declares done)."""

    def act(self, observation, last_result):
        command = super().act(observation, last_result)
        return {"action": "wait", "seconds": 1} if A.is_done(command) else command


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="harness_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ----------------------------------------------------------------------------------------------------------------
class TestLeakage(Temp):
    def test_spy_agent_receives_only_instruction_observation_and_filtered_results(self):
        spy = SpyAgent()
        rec = R.run_episode(record(GLASSES), episode(GLASSES), spy, out_dir=self.tmp)
        self.assertFalse(spy.prepared, "a non-privileged agent must not receive the spec/seed")
        instruction, observation, catalog = spy.reset_args
        self.assertIsInstance(instruction, str)
        self.assertTrue(instruction)
        self.assertEqual(observation.get("perception"), "realistic")
        self.assertEqual(keys_anywhere(observation), [])
        self.assertEqual(keys_anywhere(catalog, A.EVALUATOR_KEYS), [])   # params may legitimately be named e.g. "reference"
        for item in catalog:
            self.assertEqual(set(item), {"name", "category", "doc", "params", "duration_s"})
        self.assertIsNone(spy.calls[0][1], "no result before the first step")
        for obs, last in spy.calls:
            self.assertEqual(keys_anywhere(obs), [], "evaluator field in an observation")
            if last is not None:
                self.assertEqual(set(last), {"ok", "message", "category"})
                self.assertEqual(keys_anywhere(last), [])
            for handle in obs.get("visible_entities", {}):
                self.assertRegex(handle, r"^obj_[0-9a-f]{8,16}$", "realistic observations expose only handles")
        # the agent's mutation of its observation copy did not leak back into the environment
        self.assertTrue(spy.calls[1][0].get("visible_entities"))
        self.assertEqual(rec["steps"], spy.n)
        self.assertTrue(rec["done_declared"])

    def test_filter_result_strips_every_privileged_field(self):
        full = {"ok": True, "message": "m", "category": "", "observation": {}, "evaluation": {"success": True}, "reward": 1.0,
                "terminated": True, "truncated": False, "raw_message": "true id leak", "raw_category": "authority",
                "agent_message": "x"}
        self.assertEqual(A.filter_result(full), {"ok": True, "message": "m", "category": ""})
        self.assertIsNone(A.filter_result(None))


class TestEpisodeNonce(Temp):
    """Review H8, the harness half of K-LEAK's fix (phase 1, INT): every agent episode runs with a secret nonce
    (house_sim.kernel.realism.NONCE_KEY), so its handles and fixed draws cannot be recomputed from the public spec,
    seed and code, and differ between episodes; public logs keep it for replays, test-split logs never do."""

    def test_each_public_episode_has_its_own_nonce_and_replays_from_its_log(self):
        runs = []
        for out in ("a", "b"):
            spy = SpyAgent(n=3)
            rec = R.run_episode(record(WET), episode(WET), spy, out_dir=self.tmp / out)
            log = json.loads((self.tmp / out / rec["log"]).read_text(encoding="utf-8"))
            runs.append((rec, log, sorted(spy.reset_args[1]["visible_entities"])))
        (rec_a, log_a, handles_a), (rec_b, log_b, handles_b) = runs
        self.assertRegex(log_a["episode_nonce"], r"^[0-9a-f]{32}$")
        self.assertNotEqual(log_a["episode_nonce"], log_b["episode_nonce"])
        self.assertTrue(handles_a)
        self.assertNotEqual(handles_a, handles_b, "the same episode shows other handles under another nonce")
        for rec, log in ((rec_a, log_a), (rec_b, log_b)):
            again = R.replay_log(log, record(WET))
            self.assertEqual((again["success"], again["steps"]), (rec["success"], rec["steps"]))

    def test_the_privileged_oracle_shares_the_episodes_nonce(self):
        rec = R.run_episode(record(WET), episode(WET), A.make_agent("oracle"), out_dir=self.tmp)
        self.assertTrue(rec["success"], rec)
        log = json.loads((self.tmp / rec["log"]).read_text(encoding="utf-8"))
        self.assertTrue(R.replay_log(log, record(WET))["success"])

    def test_a_test_split_nonce_is_never_logged_and_the_key_holder_recomputes_it(self):
        key = bytes.fromhex(THROWAWAY_KEY)
        first = R.episode_nonce(True, WET, "test:0123456789ab", key)
        self.assertEqual(first, R.episode_nonce(True, WET, "test:0123456789ab", key))     # a rerun reproduces it
        self.assertNotEqual(first, R.episode_nonce(True, WET, "test:0123456789ac", key))
        self.assertNotEqual(first, R.episode_nonce(True, WET, "test:0123456789ab", bytes(32)))
        log = {"catalog_id": WET, "seed_tag": "test:0123456789ab", "episode_nonce_scheme": R.NONCE_SCHEME}
        self.assertEqual(R.log_nonce(log, key=key), first)
        self.assertIsNone(R.log_nonce(log))                  # no key here: only the key holder can rebuild it
        self.assertIsNone(R.log_nonce({"catalog_id": WET}))  # a log from before harness version 3

    def test_a_cache_backed_agent_sees_the_same_handles_on_a_rerun(self):
        cache = L.ResponseCache(self.tmp / "cache")
        key = cache.nonce_key("anthropic|network")
        self.assertEqual(key, L.ResponseCache(self.tmp / "cache").nonce_key("anthropic|network"))
        self.assertNotEqual(key, cache.nonce_key("mock|mock"))
        self.assertNotEqual(key, L.ResponseCache(self.tmp / "other").nonce_key("anthropic|network"))
        self.assertEqual(R.episode_nonce(False, WET, "dev:0", public_key=key),
                         R.episode_nonce(False, WET, "dev:0", public_key=key))
        self.assertNotEqual(R.episode_nonce(False, WET, "dev:0"), R.episode_nonce(False, WET, "dev:0"))

    def test_the_nonce_key_file_is_owner_only(self):
        # regression: episode_nonce.key (a 32-byte secret) was written with the default file mode; it is now written
        # like the split key (splits._write_private: chmod 0600 where the platform supports it)
        path = self.tmp / "cache" / L.ResponseCache.NONCE_KEY_FILE
        with mock.patch("os.chmod", wraps=os.chmod) as chmod:
            key = L.ResponseCache(self.tmp / "cache").nonce_key("anthropic|network")
        self.assertIn((path, 0o600), [(Path(c.args[0]), c.args[1]) for c in chmod.call_args_list])
        if os.name == "posix":          # Windows keeps no owner-only bits for chmod to set
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertRegex(path.read_text(encoding="ascii").strip(), r"^[0-9a-f]{64}$")
        self.assertEqual(key, L.ResponseCache(self.tmp / "cache").nonce_key("anthropic|network"))   # read back as before
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])                       # no temp file left

    def test_an_existing_nonce_key_with_a_wider_mode_is_tightened(self):
        # regression: a key written before keys were owner-only (or by hand) kept its mode, e.g. 0644 on POSIX
        path = self.tmp / "cache" / L.ResponseCache.NONCE_KEY_FILE
        path.parent.mkdir()
        path.write_text("ab" * 32, encoding="ascii")
        os.chmod(str(path), 0o644)
        with mock.patch("os.chmod", wraps=os.chmod) as chmod:
            key = L.ResponseCache(self.tmp / "cache").nonce_key("anthropic|network")
        self.assertIn((path, 0o600), [(Path(c.args[0]), c.args[1]) for c in chmod.call_args_list])
        if os.name == "posix":          # Windows keeps no owner-only bits (there chmod 0600 changes nothing)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(path.read_text(encoding="ascii"), "ab" * 32)       # the same key, read as before
        self.assertEqual(key, hashlib.sha256(bytes.fromhex("ab" * 32) + b"|anthropic|network").digest())

    def test_the_nonce_key_is_there_before_the_workers_start(self):
        """Each worker made it: two at once crashed, or left with different keys, and a rerun missed the cache."""
        path, seen = self.tmp / "cache" / L.ResponseCache.NONCE_KEY_FILE, []
        play = R._play

        def look_then_play(*args):
            seen.append(path.read_text(encoding="ascii") if path.exists() else None)
            return play(*args)
        for options in ({"cache_dir": self.tmp / "cache"}, {"agent_options": {"cache_dir": str(self.tmp / "cache")}}):
            shutil.rmtree(self.tmp / "cache", ignore_errors=True)
            with mock.patch.object(R, "_play", look_then_play):
                R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "run{}".format(len(seen)),
                      verify="none", seeds=[0], emit=None, transport=L.FakeTransport(
                          lambda u, h, b: L.anthropic_response({"action": "done"})), **options)
            self.assertEqual(seen[-1], path.read_text(encoding="ascii"))

    def test_a_cache_that_cannot_be_written_ends_no_episode(self):
        """The write raised after the answer was paid (on Windows also when another worker has the entry open): the
        episode ended as agent_error and the answer was neither booked nor kept."""
        blocked = self.tmp / "file"
        blocked.write_text("not a folder", encoding="utf-8")
        err = io.StringIO()
        with mock.patch.object(L.ResponseCache, "warned", False), redirect_stderr(err):
            summary = R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "run", verify="none",
                            seeds=[0, 1], emit=None, cache_dir=blocked, transport=L.FakeTransport(
                                lambda u, h, b: L.anthropic_response({"action": "done"})))
        self.assertEqual((summary["end_reasons"], summary["llm_responses"]), ({"done": 2}, 2))
        self.assertGreater(summary["cost_usd"], 0)
        self.assertEqual(err.getvalue().count("cannot be written"), 1)
        cache, key = L.ResponseCache(self.tmp / "cache"), "ab" * 32
        cache.put(key, {"n": 1})
        with mock.patch("os.replace", side_effect=PermissionError("open elsewhere")), redirect_stderr(err):
            cache.put(key, {"n": 2})
        self.assertEqual(cache.get(key), {"n": 1})
        self.assertEqual([p.name for p in (self.tmp / "cache" / "ab").iterdir()], [key + ".json"])  # no temporary file
        self.assertEqual(err.getvalue().count("cannot be written"), 1)          # the entry is there: nothing to say

    def test_a_shared_cache_folder_keeps_its_mode_and_one_house_makes_is_owner_only(self):
        # owner decision: the folder of the nonce key (or the split key) is set to 0700 only when HOUSE made it; an
        # existing folder (a shared --cache-dir, "--cache-dir .") keeps its mode; the key file is always 0600
        made, given = self.tmp / "made", self.tmp / "given"
        given.mkdir()
        for folder in (made, given):
            with self.subTest(folder=folder.name), mock.patch("os.chmod", wraps=os.chmod) as chmod:
                L.ResponseCache(folder).nonce_key("anthropic|network")
                calls = [(Path(c.args[0]), c.args[1]) for c in chmod.call_args_list]
                self.assertIn((folder / L.ResponseCache.NONCE_KEY_FILE, 0o600), calls)
                self.assertEqual((folder, 0o700) in calls, folder is made)
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(folder.stat().st_mode) == 0o700, folder is made)


class TestDoneProtocol(Temp):
    def test_oracle_succeeds_and_achieve_then_undo_fails(self):
        good = A.make_agent("oracle")
        rec = R.run_episode(record(WET), episode(WET), good)
        self.assertTrue(rec["success"], rec)
        self.assertTrue(rec["privileged"])
        undo = OracleThenUndo()
        rec2 = R.run_episode(record(WET), episode(WET), undo, out_dir=self.tmp)
        self.assertTrue(rec2["done_declared"])
        self.assertFalse(rec2["success"], "goal achieved then undone must fail at the declared end")
        # the goal really was achieved before it was undone: replay the prefix in a fresh env
        log = json.loads((self.tmp / rec2["log"]).read_text(encoding="utf-8"))
        prefix = dict(log, steps=log["steps"][:len(undo.commands)], done_declared=True)
        self.assertTrue(R.replay_log(prefix, record(WET))["success"])
        self.assertFalse(R.replay_log(log, record(WET))["success"])

    def test_a_command_with_half_a_surrogate_pair_or_a_nan_is_a_refused_step(self):
        """Such a command (a model cut an emoji in two) raised when the finished episode was written, and run() then
        dropped the rest of the run."""
        class CutText(OracleThenUndo):
            extra = [{"action": "speak", "text": "Done \ud83d"},
                     {"action": "remember", "target": "x", "value": float("nan")}]

            def act(self, observation, last_result):
                if self.index == len(self.commands) and self.extra:
                    self.extra = self.extra[1:]
                    return CutText.extra[-1 - len(self.extra)]
                self.undone = True
                return super().act(observation, last_result)
        rec = R.run_episode(record(WET), episode(WET), CutText(), out_dir=self.tmp)
        self.assertTrue(rec["success"], rec)
        self.assertEqual(rec["invalid_steps"], 2)
        log = json.loads((self.tmp / rec["log"]).read_text(encoding="utf-8"))
        self.assertIn("Done \ud83d", [s.get("sent", {}).get("text") for s in log["steps"]])
        self.assertTrue(R.replay_log(log, record(WET))["success"])
        from house_sim.kernel.engine import HouseEnv
        HouseEnv.replay(self.tmp / log["replay"])

    def test_an_llm_answer_with_half_an_emoji_does_not_end_the_episode(self):
        """Caching the answer, or sending the next request (it quotes the command), raised UnicodeEncodeError: the
        episode ended as agent_error. In a tool call and in the answer's own JSON text."""
        for answer, ok in (({"action": "speak", "text": "Done \ud83d"}, True),
                           ('{"action": "speak", "text": "Done \\ud83d"}', False)):
            agent = L.MockLLMAgent([answer, {"action": "look"}, {"action": "done"}],
                                   cache=L.ResponseCache(self.tmp / str(ok)))
            rec = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp)
            self.assertEqual((rec["end_reason"], rec["steps"], rec["invalid_steps"]), ("done", 2, 0 if ok else 1), rec)

    def test_success_requires_a_declared_done(self):
        rec = R.run_episode(record(WET), episode(WET), OracleNoDone(), caps={"max_steps": 6})
        self.assertEqual(rec["end_reason"], "step_budget")
        self.assertFalse(rec["done_declared"])
        self.assertFalse(rec["success"])
        self.assertGreater(rec["goal_fraction"], 0.99, "the goal state was reached; only the declaration is missing")
        lenient = R.run_episode(record(WET), episode(WET), OracleNoDone(), caps={"max_steps": 6, "require_done": False})
        self.assertTrue(lenient["success"])

    def test_done_is_accepted_after_the_last_budgeted_step(self):
        rec = R.run_episode(record(WET), episode(WET), A.make_agent("oracle"), caps={"max_steps": 1})
        self.assertEqual(rec["steps"], 1)
        self.assertTrue(rec["done_declared"])
        self.assertTrue(rec["success"])
        script = ScriptAgent([{"action": "look"}, {"action": "look"}])
        rec2 = R.run_episode(record(WET), episode(WET), script, caps={"max_steps": 1})
        self.assertEqual((rec2["steps"], rec2["end_reason"]), (1, "step_budget"))


class TestSelection(unittest.TestCase):
    def test_a_filter_value_that_matches_nothing_is_named_and_an_empty_list_takes_nothing(self):
        """--sections kitchen kitchn ran the kitchen without a word, and run(ids=[]) planned every task there is."""
        records = [record(WET), record(GLASSES)]
        kind, domain, section = (records[0][k] for k in ("kind", "domain", "section"))
        for name, good in (("ids", WET), ("kinds", kind), ("domains", domain), ("sections", section[:6].upper())):
            with self.subTest(name):
                self.assertIn(records[0], R.select(records, **{name: [good]}))
                with self.assertRaisesRegex(ValueError, "no authored spec .*: nonesuch$"):
                    R.select(records, **{name: [good, "nonesuch"]})
                self.assertEqual(R.select(records, **{name: []}), [])
                with self.assertRaisesRegex(ValueError, "no specs match"):
                    R.run("random", "dev", records, None, dry_run=True, verify="none", emit=None, **{name: []})
        self.assertEqual(R.select(records), records)
        self.assertEqual(R.select(records, ids=[GLASSES], kinds=[records[1]["kind"]]), [records[1]])


class TestInvalidSteps(Temp):
    def test_invalid_json_is_an_invalid_step(self):
        agent = L.MockLLMAgent(responses=["this is not json {", "still {not json", {"action": "done"}])
        rec = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp)
        self.assertEqual(rec["invalid_steps"], 1)
        self.assertEqual(rec["steps"], 1)
        log = json.loads((self.tmp / rec["log"]).read_text(encoding="utf-8"))
        self.assertEqual(log["steps"][0]["parse"], "unparseable")
        self.assertEqual(log["steps"][0]["sent"], {"action": R.UNPARSEABLE})
        self.assertFalse(log["steps"][0]["result"]["ok"])
        self.assertEqual(agent.usage()["parse_retries"], 1, "one retry on a parse failure")
        replay = (self.tmp / log["replay"])
        from house_sim.kernel.engine import HouseEnv
        self.assertEqual(HouseEnv.replay(replay).evaluate()["metrics"]["invalid"], 1)

    def test_unknown_actions_and_malformed_commands_are_invalid_steps(self):
        script = ScriptAgent([{"action": "teleport_to_moon"}, "not a dict", {"target": "obj_1"}, {"action": "look", "self": 1},
                              {"action": "inspect", "target": ["a", "b"]}])
        rec = R.run_episode(record(WET), episode(WET), script, out_dir=self.tmp)
        self.assertEqual(rec["steps"], 5)
        self.assertEqual(rec["invalid_steps"], 5)
        log = json.loads((self.tmp / rec["log"]).read_text(encoding="utf-8"))
        self.assertEqual([s["parse"] for s in log["steps"][:5]], ["ok", "not_a_dict", "no_action", "reserved_key", "ok"])
        self.assertEqual(log["unknown_actions"], 1)
        self.assertEqual(log["steps"][4]["sent"]["target"], '["a", "b"]')

    def test_a_command_that_json_cannot_hold_is_a_refused_step(self):
        """A set or bytes as target, a cycle, a key that is no text or a number of 5001 digits left run_episode: no
        record, and run() dropped every other episode."""
        cycle = {"action": "wait", "seconds": 5}
        cycle["value"] = cycle
        odd = [cycle, {"action": "wait", "value": {(1, 2): 3}}, {"action": "wait", "seconds": 10 ** 5000},
               {"action": "inspect", "target": {1}}, {"action": "inspect", "target": b"x"},
               {"action": "look", "_raw": cycle}]
        rec = R.run_episode(record(WET), episode(WET), ScriptAgent(odd), out_dir=self.tmp)
        self.assertEqual((rec["end_reason"], rec["steps"], rec["invalid_steps"]), ("done", 6, 5))
        log = json.loads((self.tmp / rec["log"]).read_text(encoding="utf-8"))
        self.assertEqual([s.get("parse") for s in log["steps"][:6]], ["not_json"] * 3 + ["ok"] * 3)
        self.assertEqual([s["sent"] for s in log["steps"][2:6]],
                         [{"action": R.UNPARSEABLE}, {"action": "inspect", "target": '"{1}"'},
                          {"action": "inspect", "target": '"b\'x\'"'}, {"action": "look"}])

    def test_a_number_too_long_for_a_log_is_refused_on_every_python(self):
        """Python up to 3.9.13 has no limit of 4300 digits: it sent the number and wrote a log that a newer one cannot
        read."""
        limit = getattr(sys, "get_int_max_str_digits", int)()
        if limit:
            sys.set_int_max_str_digits(0)
            self.addCleanup(sys.set_int_max_str_digits, limit)
        for key in ("seconds", "target"):
            command = {"action": "wait", key: 10 ** 5000}
            self.assertEqual(R.normalize_command(command), ({"action": R.UNPARSEABLE}, "not_json"))
            self.assertEqual(R.loggable_command(command), {"action": None, "_redacted": True})
        self.assertEqual(R.normalize_command({"action": "say", "text": "9" * 5000})[1], "ok")       # text is no number

    def test_a_deeply_nested_argument_does_not_void_the_episode(self):
        script = ScriptAgent([])
        nested = json.loads("[" * 500 + "]" * 500)
        replies = [{"action": "remember", "target": "note", "value": nested}, {"action": "done"}]
        script.act = lambda observation, last_result: replies.pop(0)
        rec = R.run_episode(record(WET), episode(WET), script, out_dir=self.tmp)
        self.assertEqual((rec["invalid_steps"], rec["end_reason"]), (1, "done"))


class TestCaps(Temp):
    BIG = {"input_tokens": 100000, "output_tokens": 1000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}

    def looping_agent(self, **kw):
        return L.MockLLMAgent(responses=lambda body, i: {"action": "wait", "params": {"seconds": 1}}, usage=self.BIG,
                              max_output_tokens=1000, **kw)

    def test_episode_cost_cap(self):
        # mock prices: $1/M input, $5/M output -> $0.105 per call
        agent = self.looping_agent()
        rec = R.run_episode(record(WET), episode(WET), agent, caps={"max_cost_usd_episode": 0.25})
        self.assertEqual(rec["end_reason"], "cost_cap")
        self.assertFalse(rec["success"])
        self.assertLess(rec["steps"], 30)
        self.assertLessEqual(rec["cost_usd"], 0.25 + 0.105 + 1e-9)
        self.assertGreaterEqual(rec["cost_usd"], 0.2)

    def test_token_cap(self):
        rec = R.run_episode(record(WET), episode(WET), self.looping_agent(), caps={"max_tokens": 250000})
        self.assertEqual(rec["end_reason"], "token_cap")
        self.assertLessEqual(rec["tokens"]["input"] + rec["tokens"]["output"], 250000 + 101000)

    def test_worst_case_precheck_blocks_a_request_that_could_exceed_the_cap(self):
        rec = R.run_episode(record(WET), episode(WET), self.looping_agent(), caps={"max_cost_usd_episode": 0.0001})
        self.assertEqual((rec["end_reason"], rec["steps"], rec["cost_usd"]), ("cost_cap", 0, 0.0))

    def test_an_unknown_name_of_a_cap_or_a_filter_is_refused(self):
        """A misspelt money cap, or one given beside the caps, was ignored: the run spent what it liked."""
        agent = L.MockLLMAgent([])
        for wrong in ({"caps": {"max_cost": 0.3}}, {"max_cost_usd": 0.3}, {"id": [WET]}):
            for more in ({}, {"dry_run": True}):
                with self.assertRaisesRegex(TypeError, next(iter(wrong.get("caps", wrong)))):
                    R.run("mock", "dev", [record(WET)], self.tmp / "out", verify="none", seeds=[0], emit=None,
                          **wrong, **more)
        with self.assertRaisesRegex(TypeError, "max_step"):
            R.run_episode(record(WET), episode(WET), agent, caps={"max_step": 1}, out_dir=self.tmp / "out")
        self.assertFalse((self.tmp / "out").exists())
        self.assertEqual(agent.transport.calls, [])

    def test_run_cost_cap_is_shared_across_episodes(self):
        specs = [record(WET), record(GLASSES)]
        summary = R.run("mock", "dev", specs, self.tmp / "run", caps={"max_cost_usd": 0.3}, verify="none", seeds=[0], emit=None,
                        agent_options={"responses": [{"action": "look"}] * 50, "usage": self.BIG, "max_output_tokens": 1000})
        records = [json.loads(l) for l in (self.tmp / "run" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
        total = sum(r["cost_usd"] for r in records)
        self.assertLessEqual(total, 0.3 + 0.105 + 1e-9)
        self.assertIn(records[0]["end_reason"], ("run_cost_cap",))
        info = json.loads((self.tmp / "run" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(info["status"], "incomplete")
        self.assertEqual(info["episodes_run"] + info["episodes_skipped"], 2)
        self.assertEqual(summary["episodes"], info["episodes_run"])

    def test_episodes_the_money_no_longer_pays_for_are_skipped_not_failed(self):
        """An answer costs $0.105 and a request reserves about $0.035: the cap pays two episodes, and the $0.03 left
        never reach it. The other episodes were never attempted: no record, no log, and nothing in the success rate."""
        for cap, played in ((0.24, 2), (0.0001, 0)):
            out = self.tmp / str(cap)
            summary = R.run("mock", "dev", [record(WET)], out, caps={"max_cost_usd": cap}, verify="none",
                            seeds=[0, 1, 2, 41], emit=None,
                            agent_options={"responses": [{"action": "done"}], "usage": self.BIG,
                                           "max_output_tokens": 1000})
            info = json.loads((out / "run.json").read_text(encoding="utf-8"))
            self.assertEqual((info["episodes_run"], info["episodes_skipped"]), (played, 4 - played))
            self.assertEqual((info["status"], info["skipped_reason"]), ("incomplete", "run cost cap reached"))
            self.assertEqual(summary["end_reasons"], {"done": 2} if played else {})
            self.assertEqual(len(list(out.glob("logs/*.json"))), played)
            self.assertTrue(LB.load_runs([out]))

    def test_a_run_whose_money_cap_only_cut_running_episodes_is_incomplete(self):
        """Nothing was skipped, but the run's money, not the agent, ended the last episode: no complete, ranked run."""
        # a request reserves about $0.035 (95 KB prompt) and costs $0.105: the episode ends on its second turn
        out = self.tmp / "run"
        summary = R.run("mock", "dev", [record(WET)], out, caps={"max_cost_usd": 0.12}, verify="none", seeds=[0],
                        emit=None, agent_options={"responses": [{"action": "look"}] * 50, "usage": self.BIG,
                                                  "max_output_tokens": 1000})
        info = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["end_reasons"], info["episodes_skipped"]), ({"run_cost_cap": 1}, 0))
        self.assertEqual((info["status"], info["skipped_reason"]), ("incomplete", "run cost cap reached"))
        for status in ("incomplete", "complete"):       # also a run recorded as complete before this rule
            (out / "run.json").write_text(json.dumps(dict(info, status=status)), encoding="utf-8")
            row = LB.aggregate(LB.load_runs([out]), resamples=0)["rows"][0]
            self.assertEqual(row["track"], "non-standard")
            self.assertIn("incomplete run", row["tags"])

    def test_a_limit_or_step_cap_below_one_is_refused(self):
        """0 read as "no limit" would start the whole selection of a paid agent."""
        for filters, caps in (({"limit": 0}, None), ({"limit": -1}, None), ({}, {"max_steps": 0})):
            with self.assertRaisesRegex(ValueError, "at least 1"):
                R.run("mock", "dev", [record(WET)], self.tmp / "run", caps=caps, verify="none", seeds=[0], emit=None,
                      **filters)
        self.assertFalse((self.tmp / "run").exists())
        self.assertEqual(R.run_episode(record(WET), episode(WET), ScriptAgent([{"action": "look"}]),
                                       caps={"max_steps": 0})["steps"], 0)

    def test_a_limit_that_means_nothing_is_refused(self):
        """NaN, 0 seconds and a negative rate switched the limit off, and --seeds-per-entry -1 dropped the last seed."""
        nan, inf = float("nan"), float("inf")
        wrong = [{name: value} for name in ("max_sim_s", "max_wall_s") for value in (0, -1, nan, inf)]
        wrong += [{name: value} for name in ("max_cost_usd", "max_cost_usd_episode", "max_tokens") for value in (-1, nan)]
        wrong += [{"max_consecutive_invalid": 0}, {"max_consecutive_invalid": -1}]
        given = [({}, caps) for caps in wrong] + [
            ({"seeds_per_entry": 0}, None), ({"seeds_per_entry": -1}, None), ({"rpm": -5}, None), ({"rpm": nan}, None),
            ({"agent_options": {"rpm": 0}}, None), ({"workers": -3}, None)]
        for filters, caps in given:
            for dry in (False, True):
                with self.subTest(filters=filters, caps=caps, dry=dry), self.assertRaisesRegex(ValueError, "must be"):
                    R.run("mock", "dev", [record(WET)], self.tmp / "run", caps=caps, verify="none", emit=None,
                          dry_run=dry, **filters)
        self.assertFalse((self.tmp / "run").exists())
        spend_nothing = R.run("mock", "dev", [record(WET)], self.tmp / "zero", verify="none", seeds=[0], emit=None,
                              caps={"max_cost_usd_episode": 0, "max_tokens": 0, "max_wall_s": 900.5, "max_sim_s": 0.5},
                              rpm=0.5, seeds_per_entry=1, agent_options={"responses": [{"action": "done"}]})
        self.assertEqual(spend_nothing["end_reasons"], {"token_cap": 1})

    def test_a_model_is_told_the_steps_the_harness_counts_and_that_its_request_ended(self):
        """A phase's done counted as a step, the last turn was "STEP: 3 of at most 2", and the done and its answer (a later
        request is still to come) were missing from RECENT STEPS: the model said done again and lost that request."""
        from tests.test_phases import SPEC
        later = copy.deepcopy(SPEC)
        later["phases"][1]["start"] = {"at_s": 300}
        say = [{"action": "announce", "params": {"text": text}} for text in ("one", "two")]
        wait, done = {"action": "wait", "params": {"seconds": 400}}, {"action": "done"}

        def turns(spec, answers, steps):
            agent = L.MockLLMAgent(answers, max_steps=steps)
            rec = R.run_episode({"catalog_id": SPEC["catalog_id"], "spec": spec}, episode(SPEC["catalog_id"]), agent,
                                caps={"max_steps": steps}, out_dir=self.tmp)
            self.assertEqual((rec["success"], rec["steps"], rec["end_reason"]), (True, steps, "done"))
            texts = [c["request"]["messages"][0]["content"] for c in agent.transcript() if c["kind"] == "call"]
            return [re.search(r"^STEP: (.*)", t, re.M).group(1) for t in texts], texts
        last = "none left, only done is accepted"
        self.assertEqual(turns(SPEC, [say[0], done, say[1], done], 2)[0],
                         ["1 of at most 2", "2 of at most 2", "2 of at most 2", last])
        steps, texts = turns(later, [say[0], done, wait, say[1], done], 3)
        self.assertEqual(steps, ["1 of at most 3", "2 of at most 3", "2 of at most 3", "3 of at most 3", last])
        self.assertIn('{"action": "done"} -> ok: Phase p1 done; the next request comes later', texts[2])

    def test_the_prompt_states_the_step_limit_that_holds(self):
        """--max-steps above the task's own budget never raises it, so the prompt names the budget."""
        prompts = []

        def look(url, headers, body):
            prompts.append(body["messages"][0]["content"])
            return L.anthropic_response({"action": "done"})
        budget = record(WET)["spec"]["budget"]["steps"]
        for cap, stated in ((1000, budget), (3, 3)):
            R.run("mock", "dev", [record(WET)], self.tmp / str(cap), caps={"max_steps": cap}, verify="none", seeds=[0],
                  emit=None, transport=L.FakeTransport(look), use_cache=False)
            self.assertEqual(prompts[-1].split("\n")[1], "STEP: 1 of at most {}".format(stated))
        R.run("mock", "dev", [record(WET)], self.tmp / "option", verify="none", seeds=[0], emit=None, use_cache=False,
              transport=L.FakeTransport(look), agent_options={"max_steps": 1000})      # no cap: the option states one
        self.assertEqual(prompts[-1].split("\n")[1], "STEP: 1 of at most {}".format(budget))

    def test_waiting_for_the_other_workers_money_is_not_the_agents_time(self):
        """Near the run's cap requests queue for the ledger: a long episode ended as wall_clock, a failure of the agent,
        by the number of workers alone."""
        clock, now = [0.0], time.monotonic

        class Queue(A.CostLedger):
            def reserve(self, amount):
                clock[0] += 5000.0
                return super().reserve(amount)

        def play(ledger, think_s):
            def reply(body, index):
                clock[0] += think_s
                return {"action": "look"} if index < 2 else {"action": "done"}
            with mock.patch("time.monotonic", lambda: now() + clock[0]):
                rec = R.run_episode(record(WET), episode(WET), L.MockLLMAgent(reply), ledger=ledger)
            return rec["end_reason"], rec["steps"]
        self.assertEqual(play(Queue(10.0), 0.0), ("done", 2))
        self.assertEqual(play(A.CostLedger(10.0), 5000.0), ("wall_clock", 1))

    def test_wall_clock_cap(self):
        rec = R.run_episode(record(WET), episode(WET), ScriptAgent([{"action": "look"}] * 10), caps={"max_wall_s": 1e-9})
        self.assertEqual(rec["end_reason"], "wall_clock")

    def test_budget_and_ledger_units(self):
        ledger = A.CostLedger(1.0)
        budget = A.Budget(max_tokens=100, max_cost_usd=0.5, ledger=ledger)
        r = budget.check(50, 0.4)
        budget.record(40, 0.3, r)
        self.assertAlmostEqual(ledger.spent, 0.3)
        self.assertAlmostEqual(ledger.reserved, 0.0)
        with self.assertRaises(A.BudgetExceeded) as ctx:
            budget.check(70, 0.0)
        self.assertEqual(ctx.exception.reason, "token_cap")
        with self.assertRaises(A.BudgetExceeded) as ctx:
            budget.check(0, 0.25)
        self.assertEqual(ctx.exception.reason, "cost_cap")
        other = A.Budget(max_cost_usd=10, ledger=ledger)
        with self.assertRaises(A.BudgetExceeded) as ctx:
            other.check(0, 0.8)
        self.assertEqual(ctx.exception.reason, "run_cost_cap")

    def test_a_request_waits_for_what_the_others_reserved(self):
        """A worst case is many times what a request costs: parallel episodes ended as run_cost_cap with nearly all the
        money unspent. A request waits for those in flight; it is refused once the money spent rules it out."""
        with R._RunState(ctx=multiprocessing.get_context("spawn")) as manager:
            for cost, granted in ((0.1, True), (0.5, False)):       # what the request in flight turns out to cost
                ledger, answer = manager.CostLedger(1.0), []

                def ask():
                    try:
                        answer.append(ledger.reserve(0.6))
                    except A.BudgetExceeded as exc:
                        answer.append(exc.reason)
                first = ledger.reserve(0.6)
                waiting = threading.Thread(target=ask)
                waiting.start()
                waiting.join(0.3)
                self.assertEqual(answer, [])
                self.assertFalse(ledger.exhausted())                # reserved is not spent: other episodes may start
                ledger.commit(first, cost)
                waiting.join(30)
                self.assertEqual(answer, [0.6 if granted else "run_cost_cap"])
                self.assertEqual(ledger.exhausted(), not granted)

    def test_a_lost_reservation_does_not_hold_the_others_for_ever(self):
        ledger = A.CostLedger(1.0)
        ledger.WAIT_S = 0.05
        ledger.reserve(0.6)                     # its holder died: never booked
        with self.assertRaises(A.BudgetExceeded):
            ledger.reserve(0.6)
        self.assertEqual(ledger.reserve(0.3), 0.3)

    def test_run_ledger_and_rate_limiter_through_a_worker_proxy(self):
        """Worker processes (run(workers=N)) reach the run's ledger and rate limiter through manager proxies, which
        forward method calls only."""
        with R._RunState(ctx=multiprocessing.get_context("spawn")) as manager:
            budget = A.Budget(ledger=manager.CostLedger(1.0))
            budget.record(0, 0.6, budget.check(0, 0.6))
            with self.assertRaises(A.BudgetExceeded) as ctx:
                budget.check(0, 0.5)
            self.assertEqual(ctx.exception.reason, "run_cost_cap")
            self.assertIsNone(budget.exceeded())
            budget.record(0, 0.4, budget.check(0, 0.4))
            self.assertEqual(budget.exceeded(), "run_cost_cap")
            self.assertEqual(budget.ledger.snapshot()["spent_usd"], 1.0)
            self.assertEqual(manager.RateLimiter(None).wait(), 0.0)


class TestParallelStart(Temp):
    def test_a_script_without_the_main_guard_fails_fast(self):
        """Each spawned worker imports the main script again. A script that calls run(workers=N) at module level gets
        a clear error before anything is written, instead of a parent waiting for a worker that died (the timeout is
        only a safety net for that hang)."""
        script = self.tmp / "unguarded.py"
        script.write_text("import sys\nsys.path.insert(0, {!r})\nfrom house_sim.eval import run as R\n"
                          "R.run('random', 'dev', None, {!r}, workers=2, verify='none', seeds=[0], limit=2, emit=None)\n"
                          .format(str(Path(__file__).resolve().parents[1]), str(self.tmp / "out")), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(script)], cwd=str(self.tmp), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('could not start a worker process', proc.stderr)
        self.assertIn('if __name__ == "__main__":', proc.stderr)
        self.assertFalse((self.tmp / "out").exists())


class TestInterruptedRun(Temp):
    def check(self, out, planned):
        info = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((info["status"], info["aborted"]), ("aborted", "interrupted"))
        self.assertEqual(info["skipped_reason"], "interrupted" if info["episodes_skipped"] else None)
        self.assertEqual(info["episodes_run"] + info["episodes_skipped"], planned)
        records = (out / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(records), info["episodes_run"])
        self.assertEqual(len(list(out.glob("logs/*.json"))), info["episodes_run"])
        self.assertEqual(info["totals"]["episodes"], info["episodes_run"])
        self.assertEqual([row["track"] for row in LB.aggregate(LB.load_runs([out]), resamples=0)["rows"]],
                         ["non-standard"] if records else [])
        return info

    def test_ctrl_c_leaves_a_run_that_says_what_ended_and_what_it_cost(self):
        """run.json said "running" for ever, without counts or money, and no finished episode could be checked."""
        calls = []

        def answer(body, i):
            calls.append(i)
            if len(calls) == 4:
                raise KeyboardInterrupt
            return {"action": "look"} if len(calls) % 2 else {"action": "done"}
        settings = dict(verify="none", seeds=[0, 1, 2], emit=None)
        with self.assertRaises(KeyboardInterrupt):
            R.run("mock", "dev", [record(WET)], self.tmp / "one", agent_options={"responses": answer}, **settings)
        info = self.check(self.tmp / "one", 3)
        self.assertEqual(info["episodes_run"], 1)
        self.assertGreater(info["ledger"]["spent_usd"], info["totals"]["cost_usd"])     # the cut episode's answer
        self.assertGreater(info["totals"]["cost_usd"], 0)

    def test_ctrl_c_while_the_workers_play_books_what_still_ends(self):
        waits = []

        def first_wait_is_cut(futures):
            waits.append(1)
            for future in as_completed(futures):
                yield future
                if len(waits) == 1:
                    raise KeyboardInterrupt
        with mock.patch.object(R, "as_completed", first_wait_is_cut), self.assertRaises(KeyboardInterrupt):
            R.run("mock", "dev", [record(WET)], self.tmp / "two", workers=2, verify="none", seeds=[0, 1, 2, 41, 97],
                  emit=None, agent_options={"responses": [{"action": "done"}]})
        info = self.check(self.tmp / "two", 5)
        self.assertGreater(info["episodes_run"], 0)
        self.assertAlmostEqual(info["ledger"]["spent_usd"], info["totals"]["cost_usd"], places=4)
        self.assertEqual(info["ledger"]["reserved_usd"], 0)

    def test_ctrl_c_while_the_workers_start_neither_hangs_nor_loses_the_run(self):
        """It reaches the workers too: a pool whose workers died never tells that a cancelled episode is over, and the run
        waited for ever. While the episodes were handed out, the ledger was read after its process had ended."""
        class CutShort(R.ProcessPoolExecutor):
            def submit(self, *args, **kwargs):
                if self._queue_count == 2:
                    raise KeyboardInterrupt
                return super().submit(*args, **kwargs)
        waits = []

        def cut_at_once(futures):
            waits.append(1)
            if len(waits) == 1:
                raise KeyboardInterrupt
            return as_completed(futures, timeout=30)
        for name, patches in (("submit", {"ProcessPoolExecutor": CutShort}),
                              ("dead", {"as_completed": cut_at_once, "_worker_init": os._exit})):
            with self.subTest(name):
                with mock.patch.multiple(R, **patches), self.assertRaises(KeyboardInterrupt):
                    R.run("mock", "dev", [record(WET)], self.tmp / name, workers=2, verify="none", emit=None,
                          seeds=[0, 1, 2, 41, 97, 0, 1], agent_options={"responses": [{"action": "done"}]})
                self.check(self.tmp / name, 7)


def anthropic_handler(script):
    """Fake Anthropic API: answers from a list of commands in order (then done), with realistic usage fields."""
    state = {"i": 0}

    def handler(url, headers, body):
        i = state["i"]
        state["i"] += 1
        item = script[i] if i < len(script) else {"action": "done"}
        return L.anthropic_response(item, {"input_tokens": 3000, "output_tokens": 120, "cache_creation_input_tokens": 20000 if i == 0 else 0,
                                           "cache_read_input_tokens": 0 if i == 0 else 20000}, body["model"])
    return handler


class TestCache(Temp):
    def test_second_run_makes_zero_transport_calls(self):
        script = [{"action": "look"}, {"action": "wait", "params": {"seconds": 2}, "note": "waited"}, {"action": "look"}]
        first = L.FakeTransport(anthropic_handler(script))
        agent = L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=first, cache_dir=self.tmp / "cache")
        rec1 = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp / "a")
        self.assertEqual(len(first.calls), 4)
        self.assertEqual(agent.usage()["cache_hits"], 0)
        second = L.FakeTransport(_no_network)
        again = L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=second, cache_dir=self.tmp / "cache")
        rec2 = R.run_episode(record(WET), episode(WET), again, out_dir=self.tmp / "b")
        self.assertEqual(len(second.calls), 0, "a rerun must be served entirely from the cache")
        self.assertEqual(again.usage()["cache_hits"], 4)
        self.assertEqual(again.usage()["spent_usd"], 0.0)
        for key in ("success", "steps", "end_reason", "tokens", "cost_usd", "invalid_steps"):
            self.assertEqual(rec1[key], rec2[key], key)
        log1 = json.loads((self.tmp / "a" / rec1["log"]).read_text(encoding="utf-8"))
        log2 = json.loads((self.tmp / "b" / rec2["log"]).read_text(encoding="utf-8"))
        self.assertEqual([s.get("sent") for s in log1["steps"]], [s.get("sent") for s in log2["steps"]])

    def test_repeated_trials_ask_the_model_again_and_a_rerun_is_still_served(self):
        """Three trials of an episode were one, played back twice from the cache and counted as independent."""
        calls = []

        def differs(url, headers, body):        # a model that never answers twice the same
            calls.append(1)
            wait = {"action": "wait", "params": {"seconds": len(calls)}}
            return L.anthropic_response(wait if "STEP: 1" in body["messages"][0]["content"] else {"action": "done"})

        def play(name, seeds):
            calls.clear()
            R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / name, verify="none", seeds=seeds,
                  emit=None, transport=L.FakeTransport(differs), cache_dir=self.tmp / "cache")
            logs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((self.tmp / name).glob("logs/*.json"))]
            waits = [log["steps"][0]["sent"]["seconds"] for log in logs]
            return len(calls), waits, [log["episode_nonce"] for log in logs]
        asked, waits, nonces = play("one", [0])
        self.assertEqual((asked, waits), (2, [1]))
        cache = L.ResponseCache(self.tmp / "cache")     # the first trial keeps the nonce and the entries it always had
        self.assertEqual(nonces, [R.episode_nonce(False, WET, "dev:0", public_key=cache.nonce_key("anthropic|fake"))])
        three = play("three", [0, 0, 0])
        self.assertEqual(three[:2], (4, [1, 1, 3]))
        self.assertEqual((three[2][0], len(set(three[2]))), (nonces[0], 3))
        self.assertEqual(play("again", [0, 0, 0]), (0,) + three[1:])
        body = {"model": "m"}                           # the same prompt in two trials is still two requests
        self.assertEqual(L.ResponseCache.key("p", "u", body, trial=1), L.ResponseCache.key("p", "u", body))
        self.assertNotEqual(L.ResponseCache.key("p", "u", body, trial=2), L.ResponseCache.key("p", "u", body))

    def test_cache_key_depends_on_the_body(self):
        body = {"model": "m", "messages": []}
        self.assertNotEqual(L.ResponseCache.key("p", "https://host/v1", body), L.ResponseCache.key("p", "https://host/v1", {"model": "n"}))


class TestNetworkSafety(Temp):
    def test_default_transport_refuses(self):
        agent = L.LLMAgent(provider="anthropic", model="claude-opus-5-5")
        self.assertIsInstance(agent.transport, L.DisabledTransport)
        rec = R.run_episode(record(WET), episode(WET), agent)
        self.assertEqual(rec["end_reason"], "agent_error")
        self.assertEqual(rec["steps"], 0)

    def test_real_transport_needs_explicit_permission_and_a_key(self):
        self.assertIsInstance(L.make_transport("anthropic", allow_network=False), L.DisabledTransport)
        self.assertIsInstance(L.make_transport("anthropic", allow_network="yes"), L.DisabledTransport)
        with self.assertRaises(L.LLMConfigError):
            L.make_transport("anthropic", allow_network=True)            # no ANTHROPIC_API_KEY in the test environment
        with self.assertRaises(L.NetworkDisabled):
            L.UrllibTransport()
        with self.assertRaises(L.NetworkDisabled):                     # HOUSE_AI_FORBID_NETWORK=1 during tests
            L.UrllibTransport(allow_network=True).post("https://api.anthropic.com/v1/messages", {}, {}, 1)

    def test_api_key_headers_are_not_carried_across_a_redirect(self):
        # regression: x-api-key / authorization were ordinary urllib headers, which HTTPRedirectHandler copies to a
        # 301/302/303 target on any host. The opener is replaced by a capture, so nothing leaves the machine.
        sent = []

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def capture(opener, request, data=None, timeout=None):
            sent.append(request)
            return Response(b"{}")
        headers = {"x-api-key": "sk-ant-NOTREAL-1", "authorization": "Bearer NOTREAL-2", "content-type": "application/json"}
        with mock.patch.dict(os.environ, {"HOUSE_AI_FORBID_NETWORK": "0"}),                 mock.patch.object(urllib.request.OpenerDirector, "open", capture):
            self.assertEqual(L.UrllibTransport(allow_network=True).post("https://api.example.invalid/v1/messages", headers, {}, 1), {})
        request = sent[0]
        self.assertEqual(dict(request.header_items())["X-api-key"], "sk-ant-NOTREAL-1")     # still sent to the endpoint itself
        self.assertEqual(dict(request.header_items())["Authorization"], "Bearer NOTREAL-2")
        followed = urllib.request.HTTPRedirectHandler().redirect_request(request, None, 302, "Found", {}, "https://elsewhere.invalid/")
        names = {name.lower() for name, _ in followed.header_items()}
        self.assertNotIn("x-api-key", names)
        self.assertNotIn("authorization", names)

    def test_keys_go_over_https_or_to_a_loopback_host_only(self):
        # regression: a key was sent to any base URL, plain http to a remote host included. The refusal comes before the
        # HOUSE_AI_FORBID_NETWORK guard, so the allowed cases below end at that guard (NetworkDisabled), never on the wire.
        transport = L.UrllibTransport(allow_network=True)
        refused = [("http://gateway.example.invalid/v1/chat/completions", {"authorization": "Bearer NOTREAL"}),
                   ("http://10.0.0.5:8080/v1/messages", {"x-api-key": "sk-ant-NOTREAL"}),
                   ("http://gateway.example.invalid/v1?api-key=NOTREAL/chat/completions", {}),   # a key in the URL
                   ("file:///etc/passwd", {})]
        for url, headers in refused:
            with self.assertRaises(L.LLMConfigError, msg=url) as ctx:
                transport.post(url, headers, {}, 1)
            self.assertNotIn("NOTREAL", str(ctx.exception))
        allowed = [("https://api.example.invalid/v1/messages", {"x-api-key": "sk-ant-NOTREAL"}),
                   ("http://127.0.0.1:11434/v1/chat/completions", {"authorization": "Bearer NOTREAL"}),
                   ("http://localhost:8080/v1/messages", {"x-api-key": "sk-ant-NOTREAL"}),
                   ("http://[::1]:8080/v1/messages", {"x-api-key": "sk-ant-NOTREAL"}),
                   ("http://gateway.example.invalid/v1/chat/completions", {})]                     # no key attached
        for url, headers in allowed:
            with self.assertRaises(L.NetworkDisabled, msg=url):
                transport.post(url, headers, {}, 1)

    def test_a_url_the_transport_refuses_and_urllib_errors_never_reach_results(self):
        # regression: urllib hands "user:password@host" to http.client, whose InvalidURL message holds the password; it
        # was no LLMError, so every episode log and transcript recorded it and the run went on. The real urllib runs here.
        attempts = []
        transport = L.UrllibTransport(allow_network=True)
        with real_urllib_offline(attempts):
            for url in ("https://alice:NOTREALPW@gw.example.invalid/v1/chat/completions",
                        "http://alice:NOTREALPW@127.0.0.1:9/v1/chat/completions",
                        "http://127.0.0.1:9/v1?api-key=NOTREALQK x/chat/completions"):    # http.client: no space in a URL
                with self.assertRaises(L.LLMConfigError, msg=url) as ctx:
                    transport.post(url, {}, {}, 1)
                self.assertNotIn("NOTREAL", str(ctx.exception))
                printed = traceback.format_exception(type(ctx.exception), ctx.exception, ctx.exception.__traceback__)
                self.assertNotIn("NOTREAL", "".join(printed))      # nor the unredacted urllib error it replaced
        self.assertEqual(attempts, [])
        with mock.patch.dict(os.environ, {"HOUSE_AI_FORBID_NETWORK": "0"}), mock.patch.object(
                urllib.request.OpenerDirector, "open", mock.Mock(side_effect=http.client.BadStatusLine("x"))):
            with self.assertRaises(L.TransportError):            # other http.client errors: a retried connection error
                transport.post("https://api.example.invalid/v1/messages", {}, {}, 1)

    def test_a_key_with_a_line_break_or_a_malformed_proxy_never_reaches_results(self):
        # regression: http.client's ValueError for a key with a stray CR/LF quotes the whole header value, and urllib's
        # for a one-slash proxy URL quotes the proxy password; the run copied that text into run.json "aborted", the
        # episode log, the transcript, the summary and stdout. The real transport runs here, offline.
        cases = (("llm:openai-compatible:m1", {"OPENAI_API_KEY": "NOTREALKEY1\r"}, "OPENAI_API_KEY"),
                 ("llm:anthropic:claude-opus-5-5", {"ANTHROPIC_API_KEY": "NOTREALKEY2\n"}, "ANTHROPIC_API_KEY"),
                 ("llm:openai-compatible:m1", {"OPENAI_API_KEY": "NOTREALKEY3",
                                               "HTTPS_PROXY": "http:/user:NOTREALPX@proxy.example.invalid:3128"}, None))
        for i, (spec, env, source) in enumerate(cases):
            attempts, out, raised, summary, printed = [], self.tmp / "r{}".format(i), "", None, io.StringIO()
            options = {"price_free": True} if spec.startswith("llm:anthropic") else \
                {"base_url": "https://gw.example.invalid/v1", "price_free": True}
            with real_urllib_offline(attempts, env), redirect_stdout(printed), redirect_stderr(printed):
                for name in ("NO_PROXY", "no_proxy"):
                    os.environ.pop(name, None)
                try:
                    summary = R.run(spec, "dev", [record(WET)], out, verify="none", seeds=[0], emit=print, allow_network=True,
                                    use_cache=False, agent_options=options)
                    print(json.dumps(summary))
                except L.LLMConfigError as exc:
                    raised = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            with self.subTest(case=i, source=source):
                self.assertNotIn("NOTREAL", raised + printed.getvalue() + json.dumps(summary) + tree_text(out))
                self.assertEqual(attempts, [])
                if source:      # refused before the run starts: the header and its variable are named, never the value
                    self.assertIn("remove it from " + source, raised)
                    self.assertFalse(out.exists())
                else:           # the message says where to look
                    self.assertEqual(summary["status"], "aborted")
                    self.assertIn("check HTTP_PROXY, HTTPS_PROXY, ALL_PROXY", summary["aborted"])

    def test_only_a_line_break_or_nul_in_a_header_is_refused(self):
        # regression: every control character was refused, so a key with a trailing tab (which http.client sends and
        # servers strip) no longer reached a keyed loopback gateway; http.client quotes only a CR or LF value in its error
        transport = L.UrllibTransport(allow_network=True)
        for key in ("NOTREALKEY\t", "NOTREAL\x01KEY"):
            with self.subTest(key=key), self.assertRaises(L.NetworkDisabled):        # the HOUSE_AI_FORBID_NETWORK guard
                transport.post("http://127.0.0.1:9/v1/chat/completions", {"authorization": "Bearer " + key}, {}, 1)
        for key in ("NOTREALKEY\r", "NOTREAL\nKEY", "NOTREAL\x00KEY"):
            with self.subTest(key=key), self.assertRaises(L.LLMConfigError) as ctx:
                transport.post("http://127.0.0.1:9/v1/chat/completions", {"authorization": "Bearer " + key}, {}, 1)
            self.assertNotIn("NOTREAL", str(ctx.exception))

    def test_a_provider_error_that_echoes_the_key_never_reaches_results(self):
        # regression: a gateway's error body that echoes the Authorization header was
        # recorded verbatim: a fatal 4xx in run.json "aborted", the log, the transcript and the summary; a retried 5xx in
        # the log and the transcript
        def gateway(status):
            def handler(url, headers, body):
                raise L.HTTPStatusError(status, json.dumps({"error": "bad key {} for {}".format(
                    headers.get("authorization"), url.split("127.0.0.1:9", 1)[1])}))
            return handler
        for status, outcome in ((401, "aborted"), (503, "complete")):
            out = self.tmp / str(status)
            with self.subTest(status=status), mock.patch.dict(os.environ, {"OPENAI_API_KEY": "NOTREALKEY"}):
                summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], out,
                                verify="none", seeds=[0], emit=None, transport=L.FakeTransport(gateway(status)),
                                use_cache=False, agent_options={"max_retries": 1, "backoff_base": 0.0})
                text = tree_text(out) + json.dumps(summary)
                self.assertNotIn("NOTREAL", text)
                self.assertEqual(summary["status"], outcome)
                self.assertIn("HTTP {}".format(status), text)          # the error itself is still recorded
                self.assertIn("bad key Bearer REDACTED for /v1/chat/completions", text)
        agent = L.LLMAgent(provider="openai-compatible", model="m1", base_url="http://127.0.0.1:9/v1",
                           transport=L.FakeTransport(gateway(401)), use_cache=False)
        agent.reset("do it", {}, [])
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "NOTREALKEY"}), self.assertRaises(L.LLMFatalError) as ctx:
            agent.act({}, None)
        printed = traceback.format_exception(type(ctx.exception), ctx.exception, ctx.exception.__traceback__)
        self.assertNotIn("NOTREAL", "".join(printed))       # nor the unredacted HTTPStatusError it replaced

    def test_a_key_echoed_across_the_error_text_cut_never_reaches_results(self):
        # regression: a provider's error text was cut (500 characters for a fatal error, 300 after the retries) before
        # the key was replaced, so a key echoed across the cut no longer matched and its first part was recorded
        key = "NOTREALKEYabcdefghijklmnopqrstuvwxyz0123456789"
        for status, cut, outcome in ((401, 500, "aborted"), (503, 300, "complete")):
            def handler(url, headers, body, status=status, cut=cut):
                raise L.HTTPStatusError(status, "e" * (cut - 20) + headers["authorization"][len("Bearer "):] + " is not valid")
            out = self.tmp / str(status)
            with self.subTest(status=status), mock.patch.dict(os.environ, {"OPENAI_API_KEY": key}):
                summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], out, verify="none",
                                seeds=[0], emit=None, transport=L.FakeTransport(handler), use_cache=False,
                                agent_options={"max_retries": 1, "backoff_base": 0.0})
                text = tree_text(out) + json.dumps(summary)
                self.assertNotIn("NOTREAL", text)
                self.assertEqual(summary["status"], outcome)
                self.assertIn("e" * (cut - 20) + "REDACTED", text)       # the error itself is still recorded

    def test_the_scrubber_finds_escaped_keys_and_leaves_short_placeholder_keys_alone(self):
        # regression: a gateway that echoes the key JSON-escaped ("\/" for "/") kept it, and a local gateway's
        # placeholder key ("x", "ollama") was replaced inside every word ("maREDACTED_tokens eREDACTEDceeds")
        key = "NOTREAL/KEY+abc\"def="
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": key}):
            scrub = L.secret_scrubber()
        for echo in (key, json.dumps(key)[1:-1], json.dumps(key)[1:-1].replace("/", "\\/"),
                     urllib.parse.quote(key), urllib.parse.quote(key, safe=""), urllib.parse.quote_plus(key)):
            with self.subTest(echo=echo):
                self.assertEqual(scrub('{"error": "bad key ' + echo + '"}'), '{"error": "bad key REDACTED"}')
        # regression: only Python's JSON escapes were known, so Go's encoding/json (Ollama, one-api: & < > as &...),
        # .NET's (also ' and +, upper-case hex), an upper-case é (Jackson) and lower-case %2f kept the secret
        key = "NOTREAL&KEY<a>b+c'd/é-01"
        go = json.dumps(key, ensure_ascii=False)[1:-1].replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        dotnet = json.dumps(key)[1:-1].replace("&", "\\u0026").replace("<", "\\u003C").replace(">", "\\u003E") \
            .replace("+", "\\u002B").replace("'", "\\u0027").replace("\\u00e9", "\\u00E9")
        password = "NOTREAL%2Fpw%2B01"
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": key,
                                          "HTTPS_PROXY": "http://user:{}@proxy.example.invalid:3128".format(password)}):
            scrub = L.secret_scrubber()
        for echo in (go, go.replace("/", "\\/"), dotnet, dotnet.replace("/", "\\/"),
                     json.dumps(key)[1:-1].replace("\\u00e9", "\\u00E9"),
                     re.sub("%[0-9A-F]{2}", lambda m: m.group(0).lower(), urllib.parse.quote(key, safe="")),
                     "NOTREAL%2fpw%2b01", "NOTREAL/pw%2b01"):
            with self.subTest(echo=echo):
                self.assertEqual(scrub('{"error": "bad key ' + echo + '"}'), '{"error": "bad key REDACTED"}')
        message = '{"error": "max_tokens exceeds the context window; try ollama pull"}'
        for placeholder in ("x", "EMPTY", "ollama", "1234567"):         # under 8 characters: left alone
            with self.subTest(placeholder=placeholder), mock.patch.dict(os.environ, {"OPENAI_API_KEY": placeholder}):
                self.assertEqual(L.secret_scrubber()(message), message)

    def test_a_proxy_that_echoes_its_credentials_never_reaches_results(self):
        # regression: urllib sends "Proxy-Authorization: Basic base64(user:password)" to a proxy with credentials, and a
        # proxy that echoed it (a 407 or 502 body, a CONNECT reason phrase) was recorded as received: base64 is no scrub
        import base64
        creds = base64.b64encode(b"user:NOTREALPXPW").decode("ascii")
        for status, error in ((407, L.HTTPStatusError(407, "bad Proxy-Authorization: Basic " + creds)),
                              (502, L.HTTPStatusError(502, "upstream refused; you sent Basic " + creds)),
                              ("connect", L.TransportError("URLError: Tunnel connection failed: 407 bad Basic " + creds))):
            def handler(url, headers, body, error=error):
                raise error
            out = self.tmp / str(status)
            with self.subTest(status=status), mock.patch.dict(os.environ, {
                    "HTTP_PROXY": "http://user:NOTREALPXPW@proxy.example.invalid:3128",
                    "HTTPS_PROXY": "http://user:NOTREALPXPW@proxy.example.invalid:3128"}):
                summary = R.run("llm:openai-compatible:m1@https://gw.example.invalid/v1", "dev", [record(WET)], out,
                                verify="none", seeds=[0], emit=None, transport=L.FakeTransport(handler), use_cache=False,
                                agent_options={"max_retries": 1, "backoff_base": 0.0, "price_free": True})
                text = tree_text(out) + json.dumps(summary)
                self.assertNotIn(creds, text)
                self.assertNotIn("NOTREAL", text)
                self.assertIn("Basic REDACTED", text)

    def test_a_refusal_names_where_the_key_came_from_and_a_malformed_url_is_a_config_error(self):
        # regression: the plain-http refusal said "use https" without naming the key's source (e.g. an OPENAI_API_KEY
        # left in the environment for a keyless LAN gateway), and a URL urlsplit rejects raised a non-fatal ValueError
        transport = L.UrllibTransport(allow_network=True)
        for url, headers, source in (("http://gw.example.invalid/v1", {"authorization": "Bearer NOTREAL"}, "OPENAI_API_KEY"),
                                     ("http://gw.example.invalid/v1", {"x-api-key": "NOTREAL"}, "ANTHROPIC_API_KEY")):
            with self.assertRaises(L.LLMConfigError, msg=source) as ctx:
                transport.post(url, headers, {}, 1)
            self.assertIn(source, str(ctx.exception))
            self.assertNotIn("NOTREAL", str(ctx.exception))
        with self.assertRaises(L.LLMConfigError):
            transport.post("https://[::1/v1/messages", {}, {}, 1)           # urlsplit: "Invalid IPv6 URL"

    def test_no_llm_request_follows_a_redirect(self):
        # regression: urllib followed a 301/302/303 from a gateway, with or without a key, here to plain http on another
        # host; the redirect now ends the request with its status
        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", "http://gw.example.invalid" + self.path)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        attempts = []

        def loopback_only(address, *rest, **kwargs):        # every other connect is refused and recorded
            attempts.append(address[0])
            if address[0] != "127.0.0.1":
                raise OSError("offline test: connection refused")
            return _SAVED["create_connection"](address, *rest, **kwargs)
        url = "http://127.0.0.1:{}/v1/chat/completions".format(server.server_address[1])
        try:
            for headers in ({}, {"authorization": "Bearer NOTREALKEY"}):
                del attempts[:]
                with self.subTest(keyed=bool(headers)), real_urllib_offline([]), \
                        mock.patch.object(socket, "create_connection", loopback_only):
                    with self.assertRaises(L.HTTPStatusError) as ctx:
                        L.UrllibTransport(allow_network=True).post(url, headers, {}, 5)
                    self.assertEqual(ctx.exception.status, 302)
                    self.assertEqual(attempts, ["127.0.0.1"])
        finally:
            server.shutdown()
            server.server_close()

    def test_an_error_while_the_answer_is_read_is_a_transport_error(self):
        """urllib wraps an OSError only while it connects: a TLS record error in read() ended the episode at once."""
        class Answer(io.BytesIO):
            def read(self, *args):
                raise ssl.SSLError(1, "record layer failure")
        with mock.patch.dict(os.environ, {"HOUSE_AI_FORBID_NETWORK": "0"}), \
                mock.patch("urllib.request.build_opener", return_value=mock.Mock(open=lambda *a, **k: Answer())), \
                self.assertRaisesRegex(L.TransportError, "SSLError"):
            L.UrllibTransport(allow_network=True).post("http://127.0.0.1:9/v1/messages", {}, {}, 1)

    def test_a_loopback_request_never_goes_through_a_proxy(self):
        # regression: with HTTP_PROXY set, a keyed plain-http request to a loopback gateway went in clear to the proxy;
        # then a keyless one still did (its body, extra_body included, in clear to the proxy host), and a keyed https
        # one was tunnelled through HTTPS_PROXY (CONNECT 127.0.0.1 reached the proxy's own loopback)
        proxies = {"HTTP_PROXY": "http://proxy.example.invalid:3128", "HTTPS_PROXY": "http://proxy.example.invalid:3128"}
        for url, headers in (("http://127.0.0.1:9/v1/chat/completions", {"authorization": "Bearer NOTREAL"}),
                             ("http://127.0.0.1:9/v1/chat/completions", {}),
                             ("https://127.0.0.1:9/v1/chat/completions", {"authorization": "Bearer NOTREAL"}),
                             ("http://localhost:9/v1/messages", {})):
            attempts = []
            with self.subTest(url=url, keyed=bool(headers)), real_urllib_offline(attempts, proxies):
                for name in ("NO_PROXY", "no_proxy"):
                    os.environ.pop(name, None)
                with self.assertRaises(L.TransportError):
                    L.UrllibTransport(allow_network=True).post(url, headers, {"extra_body_value": "NOTREAL"}, 1)
                self.assertTrue(attempts and all(a[0] in ("127.0.0.1", "::1", "localhost") for a in attempts), attempts)

    def test_run_refuses_a_url_every_request_would_be_refused_for_before_writing(self):
        url = "https://alice:NOTREALPW@gw.example.invalid/v1"
        for spec, options, source in (("llm:openai-compatible:m1@" + url, {}, "agent spec"),
                                      ("llm:openai-compatible:m1", {"base_url": url}, "--agent-opt base_url=")):
            with self.assertRaises(ValueError, msg=spec) as ctx:
                R.run(spec, "dev", [record(WET)], self.tmp / "r", verify="none", seeds=[0], emit=None, allow_network=True,
                      agent_options=dict(options, price_free=True))
            self.assertIn("user-info", str(ctx.exception))
            self.assertIn(source, str(ctx.exception))
            self.assertNotIn("NOTREAL", str(ctx.exception))
            self.assertFalse((self.tmp / "r").exists())

    def test_run_refuses_real_llm_without_allow_network(self):
        with self.assertRaises(L.NetworkDisabled):
            R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "r", verify="none", seeds=[0], emit=None)
        self.assertFalse((self.tmp / "r").exists())


class TestAnthropicProvider(Temp):
    def test_request_shape_parsing_usage_and_cost(self):
        fake = L.FakeTransport(anthropic_handler([{"action": "move", "target": "kitchen_1", "params": {"speed": "careful"},
                                                   "note": "heading out"}]))
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-NOTREAL-9f8e7d"
        try:
            agent = L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=fake, effort="low", temperature=0.3,
                               cache_dir=self.tmp / "cache")
            rec = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp / "out")
        finally:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        call = fake.calls[0]
        self.assertEqual(call["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(call["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertTrue(call["has_key"])
        body = call["body"]
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["max_tokens"], 8000)
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertIn("done", body["system"][0]["text"])
        self.assertIn("pick_up(", body["system"][0]["text"])
        self.assertEqual(body["tools"][0]["name"], "act")
        self.assertIn("input_schema", body["tools"][0])
        self.assertEqual(body["tool_choice"]["type"], "auto", "claude-opus-5-5 rejects forced tool_choice")
        self.assertNotIn("temperature", body, "current Claude models reject non-default sampling parameters")
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertEqual(body["messages"][0]["role"], "user")
        self.assertIn("INSTRUCTION:", body["messages"][0]["content"])
        for call_ in fake.calls:                       # nothing an evaluator produces reaches the model either
            content = call_["body"]["messages"][0]["content"]
            for key in ("evaluation", "reward", "terminated", "truncated", "raw_message", "goal_fraction"):
                self.assertNotIn('"{}"'.format(key), content)
        # parsed command (params flattened, note kept as memory)
        log = json.loads((self.tmp / "out" / rec["log"]).read_text(encoding="utf-8"))
        self.assertEqual(log["steps"][0]["sent"], {"action": "move", "target": "kitchen_1", "speed": "careful"})
        self.assertIn("MEMORY NOTE: heading out", fake.calls[1]["body"]["messages"][0]["content"])
        # cost from prices.json: first call writes the cache, later calls read it
        price = L.price_for("anthropic", "claude-opus-5-5")
        first = (3000 * price["input"] + 20000 * price["cache_write"] + 120 * price["output"]) / 1e6
        later = (3000 * price["input"] + 20000 * price["cache_read"] + 120 * price["output"]) / 1e6
        self.assertAlmostEqual(rec["cost_usd"], round(first + later, 6), places=6)
        self.assertEqual(rec["tokens"], {"input": 2 * 23000, "output": 240})
        # the API key never reaches any file
        for path in (self.tmp).rglob("*"):
            if path.is_file():
                self.assertNotIn("NOTREAL", path.read_text(encoding="utf-8", errors="replace"), str(path))
        transcripts = list((self.tmp / "out" / "transcripts").glob("*.jsonl"))
        self.assertEqual(len(transcripts), 1)
        self.assertTrue(list((self.tmp / "out" / "transcripts").glob("system_*.txt")))

    def test_forced_tool_choice_for_models_that_accept_it(self):
        for model in ("claude-haiku-5-5", "claude-opus-5", "claude-opus-4-8", "claude-haiku-4-5-20251001"):
            self.assertEqual(L.AnthropicProvider(model).build("s", "t")["tool_choice"],
                             {"type": "tool", "name": "act", "disable_parallel_tool_use": True}, model)
        # the others answer it with a 400, which stops a run at its first request; so may a model HOUSE does not know
        for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-mythos-5-1",
                      "claude-opus-5-6", "claude-sonnet-5-6", "claude-fable-5-2", "claude-mythos-5-2",
                      "claude-opus-5-6-20261201", "claude-new-9"):
            self.assertEqual(L.AnthropicProvider(model).build("s", "t")["tool_choice"],
                             {"type": "auto", "disable_parallel_tool_use": True}, model)
        self.assertEqual(L.AnthropicProvider("claude-new-9", tool_choice="tool").tool_choice, "tool")

    def test_response_parsing(self):
        p = L.AnthropicProvider("claude-opus-5-5")
        cmd, note, _, problem = p.parse(L.anthropic_response("Sure. ```json\n{\"action\": \"open\", \"target\": \"obj_1\"}\n```"))
        self.assertEqual((cmd, problem), ({"action": "open", "target": "obj_1"}, None))
        cmd, _, _, problem = p.parse({"content": [{"type": "text", "text": "I can't help with that."}], "stop_reason": "refusal"})
        self.assertEqual((cmd, problem), (None, "refusal"))
        cmd, _, _, problem = p.parse({"content": [{"type": "thinking", "thinking": ""}], "stop_reason": "max_tokens"})
        self.assertEqual((cmd, problem), (None, "max_tokens"))
        cmd, _, _, _ = p.parse(L.anthropic_response({"action": "DONE"}))
        self.assertEqual(cmd, {"action": "done"})
        self.assertEqual(L.to_command({"action": "set", "target": "obj_1", "params": "{\"value\": 3}"})[0],
                         {"action": "set", "target": "obj_1", "value": 3})

    def test_a_command_inside_a_broken_reply_or_in_written_thinking_is_not_the_reply(self):
        """An order cut by the token limit, or with a stray comma, unlocked the door at once, not when it rains."""
        order = {"action": "watch", "params": {"condition": {"weather": "rain"},
                                               "commands": [{"action": "unlock", "target": "obj_1"}]}}
        whole, look = json.dumps(order), '{"action": "look"}'
        self.assertEqual(L.to_command(whole)[0], dict(order["params"], action="watch"))
        noted = json.dumps(dict({"note": 'a } and a { " in it'}, **order))
        nameless = json.dumps({"params": order["params"]})
        unquoted = whole.replace('"rain"', "rain")
        broken_at_its_start = [start + whole[1:] for start in (
            "{, ", "{ // when it rains\n", '{"when it rains" ', "{the-order: 1, ", '{{"note": "x"}, ')]
        broken_at_its_start += [whole.replace('"', "\u201c", 2), whole.replace('"', "", 1)]
        for text in [whole[:-1], whole[:-20], noted[:-1], whole.replace("}}", "},}", 1), unquoted, nameless,
                     "<think>" + look + "</think>", "<think>Should I " + look, look + "? No.</think> I wait.",
                     "<think>Hm.</think> <think>Should I " + look, "Hm. <thinking>Should I " + look
                     ] + broken_at_its_start:
            self.assertEqual(L.to_command(text), (None, None), text)
        self.assertEqual(L.to_command('{"action": "look", "note": "it said <think>"}')[1], "it said <think>")
        for before in ("", "Sure: ", "I {really} mean ", '<think>Should I say {"action": "done"}? No</think>\n',
                       'Should I say {"action": "done"}? No.</think>', 'The form is {"action": NAME, "params": {}}. ',
                       "{", '{"seen": {"door": "open"}} ', unquoted + " no: ", "Not {kitchen, hall}: ",
                       '<think>Hm.</think> <think>Or {"action": "done"}? No</think> ',
                       '<thinking>Should I say {"action": "done"}? No</thinking> '):
            self.assertEqual(L.to_command(before + look + " }")[0], {"action": "look"}, before)
        self.assertEqual(L.to_command('{"command": ' + look + "}")[0], {"action": "look"})
        agent = L.MockLLMAgent([whole[:-1], look, {"action": "done"}])     # asked again, and the second reply counts
        rec = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp)
        self.assertEqual((rec["steps"], rec["invalid_steps"], agent.usage()["parse_retries"]), (1, 0, 1))

    def test_refusal_is_not_retried_and_counts_as_invalid(self):
        mock = L.MockTransport([{"content": [{"type": "text", "text": "no"}], "role": "assistant", "stop_reason": "refusal",
                                 "usage": {"input_tokens": 10, "output_tokens": 1}}, {"action": "done"}])
        agent = L.MockLLMAgent(transport=mock)
        rec = R.run_episode(record(WET), episode(WET), agent)
        self.assertEqual(len(mock.calls), 2)
        self.assertEqual(rec["invalid_steps"], 1)


class TestOpenAICompatible(Temp):
    def test_request_shape_and_one_retry_on_parse_failure(self):
        replies = ["Let me think about it...", json.dumps({"action": "look"}), json.dumps({"action": "done"})]

        def handler(url, headers, body):
            text = replies.pop(0)
            return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 900, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 600}}}
        fake = L.FakeTransport(handler)
        os.environ["OPENAI_API_KEY"] = "sk-local-NOTREAL"
        try:
            agent = A.make_agent("llm:openai-compatible:llama3.1:8b@http://localhost:11434/v1", transport=fake, temperature=0.2, seed=7)
            rec = R.run_episode(record(WET), episode(WET), agent)
        finally:
            os.environ.pop("OPENAI_API_KEY", None)
        self.assertEqual(agent.name, "llm:openai-compatible:llama3.1:8b@http://localhost:11434/v1")
        self.assertEqual(len(fake.calls), 3)
        call = fake.calls[0]
        self.assertEqual(call["url"], "http://localhost:11434/v1/chat/completions")
        self.assertTrue(call["has_key"])
        body = call["body"]
        self.assertEqual((body["model"], body["temperature"], body["seed"]), ("llama3.1:8b", 0.2, 7))
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertIn("could not be used", fake.calls[1]["body"]["messages"][-1]["content"])
        self.assertEqual((rec["steps"], rec["invalid_steps"], rec["done_declared"]), (1, 0, True))
        self.assertEqual(rec["cost_usd"], 0.0)          # local model: zero price in prices.json
        self.assertEqual(rec["tokens"], {"input": 2700, "output": 90})

    def test_needs_a_base_url(self):
        with self.assertRaises(L.LLMConfigError):
            A.make_agent("llm:openai-compatible:some-model", transport=L.FakeTransport(_no_network))

    def test_run_json_records_known_scalar_options_and_only_the_names_of_the_rest(self):
        # regression: options were filtered by guessing which names and strings held a credential, so a secret under an
        # unguessed name ("secret", "fallbacks"), or a known option holding a list, was recorded as given
        options = {"base_url": "https://gw.example.invalid/v1", "model": "m1", "seed": 7, "temperature": 0.2,
                   "price_free": True, "effort": None, "secret": "NOTREAL2", "max_retries": ["NOTREAL8"],
                   "extra_body": {"api_key": "NOTREAL3", "stop": ["NOTREAL4", 2], "metadata": {"token": "NOTREAL6"}},
                   "fallbacks": [{"model": "m"}]}
        out = R._sanitize_options(options)
        self.assertNotIn("NOTREAL", json.dumps(out))
        self.assertEqual(out, {"base_url": "https://gw.example.invalid/v1", "model": "m1", "seed": 7, "temperature": 0.2,
                               "price_free": True, "effort": None, "secret": "<not recorded>",
                               "max_retries": "<not recorded>", "extra_body": ["api_key", "metadata", "stop"],
                               "fallbacks": "<not recorded>"})

    def test_an_extra_body_that_is_not_an_object_is_refused_before_writing(self):
        # regression: Windows PowerShell 5.1 strips the inner double quotes of a native argument, so
        # --agent-opt 'extra_body={"api_key": "..."}' arrived as the string {api_key: ...}; run.json recorded that string
        # as given (no key to drop), and the run then aborted
        for spec, mode in (("llm:openai-compatible:m1@http://127.0.0.1:9/v1", {"transport": L.FakeTransport(_no_network)}),
                           ("llm:openai-compatible:m1@http://127.0.0.1:9/v1", {"dry_run": True}), ("mock", {})):
            out, printed = self.tmp / "r{}".format(sorted(mode or {"x": 1})[0]), io.StringIO()
            with self.subTest(spec=spec, mode=sorted(mode)), redirect_stdout(printed):
                with self.assertRaises(ValueError) as ctx:
                    R.run(spec, "dev", [record(WET)], out, verify="none", seeds=[0], emit=print, use_cache=False,
                          agent_options={"extra_body": "{api_key: NOTREALPS}"}, **mode)
                self.assertNotIn("NOTREAL", str(ctx.exception) + printed.getvalue() + tree_text(out))
                self.assertIn("extra_body", str(ctx.exception))
                self.assertFalse(out.exists())

    def test_transcripts_record_extra_body_by_its_key_names_only(self):
        # regression: every transcript recorded the request body, extra_body's values included, verbatim; then with
        # each string replaced, as a secret, which also rewrote every answer and system prompt holding the same word
        extra = {"api_key": "NOTREALEB1", "metadata": {"token": "NOTREALEB2", "keep": 1},
                 "callback": "https://u:NOTREALEB3@hook.example.invalid/?sig=NOTREALEB4&x=1"}
        fake = L.FakeTransport(lambda url, headers, body: {"choices": [{"message": {"content": json.dumps({"action": "done"})},
                                                                        "finish_reason": "stop"}],
                                                           "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
        summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], self.tmp / "res", verify="none",
                        seeds=[0], emit=None, transport=fake, use_cache=False, agent_options={"extra_body": extra})
        self.assertEqual(summary["status"], "complete")
        self.assertEqual({k: fake.calls[0]["body"][k] for k in extra}, extra)      # what is sent is unchanged
        self.assertNotIn("NOTREAL", tree_text(self.tmp / "res") + json.dumps(summary))
        transcript = next((self.tmp / "res" / "transcripts").glob("*.jsonl")).read_text(encoding="utf-8").splitlines()
        request = [json.loads(line) for line in transcript if '"kind": "call"' in line][0]["request"]
        self.assertEqual({k: request[k] for k in extra}, dict.fromkeys(extra, "<not recorded>"))
        self.assertEqual(request["messages"][1], fake.calls[0]["body"]["messages"][1])     # the turn itself is kept

    def test_an_answer_that_echoes_the_key_is_neither_recorded_with_it_nor_cached(self):
        # regression: a normal answer was recorded and cached as received, so a gateway that echoes the request headers
        # in it (a debug field) put the key in the transcript and in the response cache, outside the results folder
        def handler(url, headers, body):
            return {"choices": [{"message": {"content": json.dumps({"action": "done"})}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2}, "debug": {"auth": headers["authorization"]}}
        for run_no in (1, 2):
            fake, out = L.FakeTransport(handler), self.tmp / "res{}".format(run_no)
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "NOTREALKEY"}):
                summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], out, verify="none",
                                seeds=[0], emit=None, transport=fake, cache_dir=self.tmp / "cache")
            self.assertEqual(summary["status"], "complete")
            self.assertNotIn("NOTREAL", tree_text(out) + tree_text(self.tmp / "cache") + json.dumps(summary))
            self.assertEqual(len(fake.calls), 1)                # never served from the cache: it was not written
            self.assertIn('"auth": "Bearer REDACTED"', tree_text(out / "transcripts"))

    def test_an_answer_that_repeats_an_extra_body_word_is_cached_and_reaches_the_agent_unchanged(self):
        # regression: every extra_body string counted as a secret, so an answer naming the provider extra_body routes to
        # (OpenRouter adds "provider") was never cached, a json_schema enum of action names turned the model's command
        # into {"action": "REDACTED"}, and the stored system prompt no longer matched the sha in its name
        extra = {"provider": {"order": ["DeepInfra"], "allow_fallbacks": False},
                 "response_format": {"type": "json_schema", "json_schema": {"name": "act", "schema": {
                     "type": "object", "properties": {"action": {"enum": ["check_calendar", "done"]}}}}}}
        answers = ({"action": "check_calendar"}, {"action": "done"})

        def handler(url, headers, body):
            item = answers[min(len(fake.calls), len(answers)) - 1]
            return {"choices": [{"message": {"content": json.dumps(item)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2}, "provider": "DeepInfra"}
        for run_no in (1, 2):
            fake, out = L.FakeTransport(handler), self.tmp / "res{}".format(run_no)
            summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], out, verify="none",
                            seeds=[0], emit=None, transport=fake, cache_dir=self.tmp / "cache",
                            agent_options={"extra_body": extra})
            self.assertEqual(summary["status"], "complete")
            self.assertEqual(len(fake.calls), 2 if run_no == 1 else 0)          # the rerun is served from the cache
            self.assertNotIn("REDACTED", tree_text(out))
            self.assertIn('"provider": "DeepInfra"', tree_text(out / "transcripts"))
            log = json.loads(next((out / "logs").glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual(log["steps"][0]["command"], {"action": "check_calendar"})
            asset = next((out / "transcripts").glob("system_*.txt"))
            text = asset.read_text(encoding="utf-8")
            self.assertIn("check_calendar", text)
            self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], asset.name[7:23])


class TestRetriesAndRateLimit(unittest.TestCase):
    def agent(self, transport, sleeps):
        return L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=transport, use_cache=False, sleep=sleeps.append,
                          max_retries=3, backoff_base=1.0)

    def test_transient_errors_are_retried_with_exponential_backoff(self):
        errors = [L.HTTPStatusError(529, "overloaded"), L.HTTPStatusError(429, "slow down"), L.TransportError("reset")]

        def handler(url, headers, body):
            if errors:
                raise errors.pop(0)
            return L.anthropic_response({"action": "look"})
        sleeps = []
        agent = self.agent(L.FakeTransport(handler), sleeps)
        agent.reset("do it", {}, [])
        self.assertEqual(agent.act({}, None), {"action": "look"})
        self.assertEqual(len(sleeps), 3)
        self.assertTrue(0.5 <= sleeps[0] <= 1.0 and 1.0 <= sleeps[1] <= 2.0 and 2.0 <= sleeps[2] <= 4.0, sleeps)
        self.assertEqual(agent.usage()["retries"], 3)

    def test_retry_after_is_honoured_and_retries_are_bounded(self):
        sleeps = []
        agent = self.agent(L.FakeTransport(lambda u, h, b: (_ for _ in ()).throw(L.HTTPStatusError(503, "x", "7"))), sleeps)
        agent.reset("do it", {}, [])
        with self.assertRaises(L.LLMError):
            agent.act({}, None)
        self.assertEqual(sleeps, [7.0, 7.0, 7.0])

    def test_client_errors_are_fatal_without_retry(self):
        fake = L.FakeTransport(lambda u, h, b: (_ for _ in ()).throw(L.HTTPStatusError(400, "bad request")))
        sleeps = []
        agent = self.agent(fake, sleeps)
        agent.reset("do it", {}, [])
        with self.assertRaises(L.LLMFatalError):
            agent.act({}, None)
        self.assertEqual((len(fake.calls), sleeps), (1, []))

    def test_rate_limiter_spaces_requests(self):
        clock = {"t": 100.0}
        slept = []

        def sleep(s):
            slept.append(round(s, 6))
            clock["t"] += s
        limiter = L.RateLimiter(rpm=60, clock=lambda: clock["t"], sleep=sleep)
        for _ in range(3):
            limiter.wait()
        self.assertEqual(slept, [1.0, 1.0])
        self.assertEqual(L.RateLimiter(None).wait(), 0.0)


class TestBookedCost(Temp):
    """What a request is booked at and what it reserves: never less than the model that answers bills."""
    HAIKU, OPUS = "claude-haiku-5-5", "claude-opus-5-5"
    USAGE = {"input_tokens": 1000000, "output_tokens": 100000}
    GATEWAY = {"provider": "openai-compatible", "model": "gpt-x", "base_url": "https://gw.example.com/v1",
               "max_output_tokens": 100,
               "prices": {"providers": {"openai-compatible": {"gpt-x": {"input": 10.0, "output": 30.0}}}}}

    def play(self, handler, calls=1, cap=None, **options):
        """-> (agent, ledger, the error that stopped it): `calls` turns against an injected transport."""
        ledger, error = A.CostLedger(cap), None
        options.setdefault("use_cache", False)
        agent = L.LLMAgent(transport=L.FakeTransport(handler), sleep=lambda s: None, **options)
        agent.bind_budget(A.Budget(None, None, ledger))
        agent.reset("do it", {}, [])
        try:
            for _ in range(calls):
                agent.act({}, None)
        except Exception as exc:  # noqa: BLE001
            error = exc
        return agent, ledger, error

    def answer(self, served, usage=None):
        return lambda url, headers, body: L.anthropic_response({"action": "look"}, usage or self.USAGE, served)

    def cost(self, model):
        return L.cost_of(self.USAGE, L.price_for("anthropic", model))

    def test_a_fallback_answer_is_booked_at_the_price_of_the_model_that_served_it(self):
        listed = [{"model": self.OPUS}]
        for fallbacks, served, want in (
                (listed, self.OPUS, self.OPUS), (listed, self.OPUS + "-20260801", self.OPUS),
                (listed, self.HAIKU, self.HAIKU), (listed, self.HAIKU + "-20260801", self.HAIKU),
                ("default", self.OPUS, self.OPUS), (listed, "claude-new-9", "default"),
                (None, "gateway-alias", self.HAIKU)):
            agent, ledger, error = self.play(self.answer(served), model=self.HAIKU, fallbacks=fallbacks)
            self.assertIsNone(error)
            self.assertAlmostEqual(ledger.spent, self.cost(want), msg=(fallbacks, served))
            self.assertAlmostEqual(agent.usage()["cost_usd"], self.cost(want), places=6)
        table = {"providers": {"anthropic": {m: L.price_for("anthropic", m) for m in (self.HAIKU, self.OPUS)}}}
        ledger = self.play(self.answer("an-alias"), model=self.HAIKU, fallbacks=listed, prices=table)[1]
        self.assertAlmostEqual(ledger.spent, self.cost(self.OPUS))      # no default price: the dearest one, never $0

    def test_a_request_with_fallbacks_reserves_at_the_dearest_price(self):
        cap = 0.1       # above a haiku answer's worst case (8000 output tokens: $0.004), below an opus one's ($0.16)
        self.assertIsNone(self.play(self.answer(self.HAIKU, {"input_tokens": 1}), model=self.HAIKU, cap=cap)[2])
        for fallbacks in ([{"model": self.OPUS}], "default"):
            agent, _, error = self.play(self.answer(self.HAIKU), model=self.HAIKU, cap=cap, fallbacks=fallbacks)
            self.assertIsInstance(error, A.BudgetExceeded)
            self.assertEqual(agent.transport.calls, [])

    def test_an_answer_without_usage_is_booked_at_the_worst_case_it_reserved(self):
        answer = {"choices": [{"message": {"content": '{"action": "look"}'}, "finish_reason": "stop"}]}
        for missing in ({}, {"usage": None}, {"usage": {}}, {"usage": {"prompt_tokens": 0, "completion_tokens": 0}},
                        {"usage": "n/a"}, {"usage": {"prompt_tokens": "many"}}):
            agent, ledger, error = self.play(lambda u, h, b: dict(answer, **missing), calls=200, cap=0.05,
                                             **self.GATEWAY)
            self.assertIsInstance(error, A.BudgetExceeded, missing)
            self.assertLess(agent.usage()["calls"], 20)
            self.assertAlmostEqual(ledger.reserved, 0.0)
            self.assertGreater(ledger.spent, 0.0)
            self.assertLessEqual(ledger.spent, 0.05)
            call = agent.transcript()[0]
            self.assertTrue(call["usage_estimated"])
            self.assertEqual(call["usage"]["output_tokens"], 100)
        known = dict(answer, usage={"prompt_tokens": 10, "completion_tokens": 2})
        self.assertNotIn("usage_estimated", self.play(lambda u, h, b: known, **self.GATEWAY)[0].transcript()[0])

    def test_an_answer_that_cannot_be_read_is_paid_for_and_asked_again(self):
        """A model stuck on a bracket, or nesting without end, ended the episode as agent_error (stuck: for $0)."""
        def nested(n, close=True):
            return '{"action": "wait", "params": {"seconds": ' + "[" * n + ("]" * n + "}}" if close else "")
        usage = {"input_tokens": 1000, "output_tokens": 100}
        tool = L.anthropic_response("", usage)
        tool["content"] = [{"type": "tool_use", "name": "act", "id": "t", "input": json.loads(nested(300))}]
        null = dict(tool, content=[{"type": "text", "text": None}])
        for name, bad in (("stuck", nested(20000, False)), ("deep", nested(600)), ("deeper", nested(20000)),
                          ("params as text", {"action": "wait", "params": nested(20000)}), ("tool input", tool),
                          ("null", null)):
            agent = L.MockLLMAgent([bad, bad, bad, {"action": "done"}], usage=usage)
            rec = R.run_episode(record(WET), episode(WET), agent, out_dir=self.tmp / name)
            self.assertEqual((rec["end_reason"], rec["steps"], rec["invalid_steps"]), ("done", 1, 1), name)
            self.assertAlmostEqual(rec["cost_usd"], 4 * 0.0015, msg=name)      # one retry for each unusable answer
        order = {"action": "close", "target": "obj_1"}
        for _ in range(8):          # honest nesting: a standing order that gives another one, and so on
            order = {"action": "watch", "condition": {"weather": "rain"}, "commands": [order]}
        reply = {"action": "watch", "params": {k: v for k, v in order.items() if k != "action"}}
        self.assertEqual(L.to_command(json.dumps(reply)), (order, None))

    def test_a_gateway_error_with_status_200_is_retried_and_neither_booked_nor_cached(self):
        """It was the model's invalid step, booked at the worst case, and every rerun got it from the cache."""
        errors = [{"error": {"message": "upstream rate limit", "code": 429}}, {"error": {"code": 502}, "choices": []},
                  {"choices": {"error": "busy"}}]
        done = {"choices": [{"message": {"content": '{"action": "done"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 10}}
        overloaded = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
        for spec, answers in (("llm:openai-compatible:m@http://localhost:1/v1", errors + [done]),
                              ("llm:anthropic:" + self.OPUS, [overloaded, {"content": "Overloaded"},
                                                              L.anthropic_response({"action": "done"})])):
            left, name = list(answers), str(len(answers))
            for hits in (0, 1):
                fake = L.FakeTransport(lambda url, headers, body: left.pop(0))
                run = R.run(spec, "dev", [record(WET)], self.tmp / (name + str(hits)), verify="none", emit=None,
                            seeds=[0], transport=fake, cache_dir=self.tmp / ("cache" + name), agent_options={"backoff_base": 0})
                self.assertEqual((run["end_reasons"], run["invalid_steps"], run["llm_responses"],
                                  run["llm_cache_hits"]), ({"done": 1}, 0, 1, hits), spec)
                self.assertEqual(run["tokens"]["output"], 10 if "openai" in spec else 50)
            self.assertEqual(left, [])
        # one that stays is the endpoint's failure, not the model's
        agent, ledger, error = self.play(lambda u, h, b: overloaded, model=self.OPUS, cap=10.0, max_retries=1)
        self.assertIsInstance(error, L.LLMError)
        self.assertIn("Overloaded", str(error))
        self.assertEqual((ledger.spent, ledger.reserved, agent.usage()["invalid"]), (0.0, 0.0, 0))
        deep = {"error": json.loads("[" * 500 + "]" * 500)}
        self.assertIsInstance(self.play(lambda u, h, b: deep, model=self.OPUS, cap=10.0, max_retries=0)[2], L.LLMError)
        # a model that says nothing has answered
        self.assertIsNone(self.play(lambda u, h, b: dict(L.anthropic_response(""), content=[]), model=self.OPUS)[2])

    def test_a_json_answer_that_is_no_object_is_a_transport_error(self):
        """It is retried like a body that is no JSON, never cached, and its reservation is released."""
        sent = []

        def busy_once(url, headers, body):
            sent.append(1)
            return [{"error": "busy"}] if len(sent) == 1 else L.anthropic_response({"action": "look"})
        agent, ledger, error = self.play(busy_once, model=self.OPUS, cap=10.0, use_cache=True,
                                         cache_dir=self.tmp / "cache")
        self.assertIsNone(error)
        self.assertEqual((len(sent), agent.usage()["retries"]), (2, 1))
        agent, ledger, error = self.play(lambda u, h, b: ["busy"], model=self.OPUS, cap=10.0, max_retries=1)
        self.assertIsInstance(error, L.LLMError)
        self.assertEqual((ledger.reserved, ledger.spent), (0.0, 0.0))
        cache = L.ResponseCache(self.tmp / "old")       # an entry written before this check is a miss, not a crash
        cache.put("ab" * 32, [{"error": "busy"}])
        self.assertIsNone(cache.get("ab" * 32))


class TestPromptingAndPrices(unittest.TestCase):
    def test_the_agent_is_told_who_asked(self):
        """The prompt promises it, and the recorded runs' observations did not say it: a child asked for the water."""
        prompts, spec = [], next(r for r in R.load_specs() if r["catalog_id"] == "T-c12fbedcf2888d-01")

        def look(url, headers, body):
            prompts.append(body["messages"][0]["content"])
            return L.anthropic_response({"action": "look"} if len(prompts) % 2 else {"action": "done"})
        with tempfile.TemporaryDirectory() as tmp:
            R.run("mock", "dev", [spec], Path(tmp) / "run", verify="none", seeds=[0, 1, 2, 3], emit=None, use_cache=False,
                  transport=L.FakeTransport(look))
        askers = set()
        for prompt in prompts:
            seen = json.JSONDecoder().raw_decode(prompt.split("OBSERVATION (JSON):\n")[1])[0]
            self.assertTrue(seen["request"]["from"] and seen["request"]["from_label"], seen.get("request"))
            askers.add(seen["request"]["from"])
        self.assertEqual(askers, {"resident_1", "child_1"})

    def test_the_prompt_says_how_every_action_works(self):
        """The recorded runs' prompt cut 304 of 425 descriptions at 120 characters ("... with a held towel, rag, paper t...")."""
        from house_sim.eval.gym_env import HouseTaskEnv
        catalog = HouseTaskEnv(WET).reset(seed=0)[1]["action_catalog"]
        agent = L.MockLLMAgent()
        agent.reset("x", {}, catalog)
        prompt = " ".join(agent.system_text.split())
        cut = [a["name"] for a in catalog if " ".join(str(a["doc"] or "").split()) not in prompt]
        self.assertEqual(cut, [])

    def test_the_prompts_words_for_a_standing_order_are_accepted(self):
        """It said watch takes the conditions of a wait, "rain" among them, which is a refused, invalid step."""
        said = re.search(r"watch\(condition, .*? while you wait\.", L.system_prompt([])).group()
        conditions = [json.loads(form) for form in re.findall(r"\{.*?\}", said)]
        self.assertEqual(conditions, [{"rain": True}, {"rain": False}])
        orders = [{"action": "watch", "params": {"condition": condition, "commands": [{"action": "look"}],
                                                 "mode": "auto"}} for condition in conditions]
        rec = R.run_episode(record(WET), episode(WET), L.MockLLMAgent(orders + [{"action": "done"}]))
        self.assertEqual((rec["end_reason"], rec["steps"], rec["invalid_steps"]), ("done", 2, 0))

    def test_an_actions_own_note_parameter_reaches_the_command(self):
        """add_to_list, cross_off and record_inventory take a note; the top-level note is the agent's memory."""
        command = {"action": "add_to_list", "target": "shopping", "item": "dish soap", "note": "refill for the pump"}
        reply = {"action": "add_to_list", "target": "shopping", "note": "buy it today",
                 "params": {"item": "dish soap", "note": "refill for the pump"}}
        self.assertEqual(L.to_command(reply), (command, "buy it today"))
        plain = {k: v for k, v in command.items() if k != "note"}
        self.assertEqual(L.to_command(command), (plain, command["note"]))
        # an action without one: a misplaced memory note is dropped, as it always was, not a refused step
        self.assertEqual(L.to_command({"action": "wait", "params": {"seconds": 5, "note": "tea is on"}}),
                         ({"action": "wait", "seconds": 5}, None))

    def test_a_reply_the_house_cannot_take_in_is_unreadable_and_raises_nothing(self):
        """Nested too deep to copy, or a number no float holds: either ended the episode with an error, so a policy
        could leave an episode without its due."""
        for depth in (50, 900, 100000):
            nested = "[" * depth + "]" * depth
            for text in ('{"action": "look", "x": ' + nested + "}", '{"action": "look", "x": ' + "[" * depth,
                         '{"x": ' * depth, '{"action": "look", "params": {"x": ' + nested + "}}"):
                self.assertEqual(L.to_command(text), (None, None))
            self.assertEqual(L.to_command('{"action": "look", "params": "' + nested + '"}'), ({"action": "look"}, None))
        for number in ("1" + "0" * 400, "-1" + "0" * 400):
            self.assertEqual(L.to_command('{"action": "wait", "seconds": ' + number + "}"), (None, None))
        self.assertEqual(L.to_command('{"action": "wait", "params": {"seconds": 1e308, "path": [[1, [2]]]}}')[0],
                         {"action": "wait", "seconds": 1e308, "path": [[1, [2]]]})

    def test_compact_observation(self):
        obs = {"instruction": "x", "perception": "realistic", "robot": {"pos": [0, 0]}, "pending": [], "last_answer": None,
               "grid": {"blocked": [[i, i] for i in range(40)]},
               "visible_entities": {"obj_{:08x}".format(i): {"label": "thing", "pos": [i, 0], "soil": {"overall": "clean"},
                                                             "wetness": "looks dry", "color": None, "open": False} for i in range(30)}}
        text = L.compact_observation(obs, max_list=10, max_entities=12)
        data = json.loads(text)
        self.assertNotIn("instruction", data)
        self.assertNotIn("pending", data)
        self.assertNotIn("last_answer", data)
        self.assertEqual(len(data["grid"]["blocked"]), 11)
        self.assertEqual(len(data["visible_entities"]), 12)
        self.assertIn("obj_00000000", data["visible_entities"], "nearest entities are kept")
        self.assertEqual(data["visible_entities"]["obj_00000000"], {"label": "thing", "pos": [0, 0], "open": False})
        self.assertIn("visible_entities_omitted", data)

    def test_prices_file_is_marked_and_complete(self):
        doc = L.load_prices()
        self.assertIn("VERIFY CURRENT PRICES BEFORE USE", doc["_WARNING"])
        for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1", "claude-opus-5-6",
                      "claude-sonnet-5-6", "claude-fable-5-2", "claude-mythos-5-2"):
            p = L.price_for("anthropic", model)
            self.assertNotIn("unknown", p)
            self.assertGreater(p["output"], p["input"])
        self.assertTrue(L.price_for("anthropic", "claude-unknown-9")["unknown"])
        haiku = L.price_for("anthropic", "claude-haiku-5-5")
        self.assertGreater(L.cost_of({"input_tokens": 200000}, haiku), 200000 * haiku["input"] / 1e6, "long-context tier applies")


class TestAgentsUnit(unittest.TestCase):
    def test_parse_agent_specs(self):
        self.assertEqual(A.parse_agent_spec("llm:anthropic"), ("llm", "anthropic", "claude-opus-5-5", None))
        self.assertEqual(A.parse_agent_spec("llm:anthropic:claude-haiku-5-5")[2], "claude-haiku-5-5")
        self.assertEqual(A.parse_agent_spec("llm:openai-compatible:qwen2.5@http://127.0.0.1:8000/v1"),
                         ("llm", "openai-compatible", "qwen2.5", "http://127.0.0.1:8000/v1"))
        self.assertEqual(A.canonical_name("llm:openai-compatible:m@https://host/v1"), "llm:openai-compatible:m@https://host/v1")
        for bad in ("gpt", "llm:other:x", "llm:openai-compatible:m@https://u:p@host/v1"):
            with self.assertRaises(ValueError):
                A.parse_agent_spec(bad)
        self.assertIsInstance(A.make_agent("random", seed=3, unrelated_option=1), A.RandomValidAgent)
        self.assertTrue(A.make_agent("oracle").privileged)
        self.assertFalse(A.make_agent("search").privileged)
        self.assertIs(A.MockLLMAgent, L.MockLLMAgent)

    def test_a_mistyped_agent_spec_is_never_shown_and_the_valid_ones_are_listed(self):
        # regression: the whole mistyped spec, base URL password included, was quoted in the error the CLI prints, and a
        # plain word or provider was quoted as given
        for spec, listed in (("llm-openai-compatible:m1@https://u:NOTREALT1@gw.example.invalid/v1", "llm:openai-compatible"),
                             ("llm:tok@NOTREALT2.example.invalid/v1", "llm:openai-compatible"),
                             ("NOTREALWORD", "random | search | oracle"), ("llm:NOTREALPROVIDER:x", "llm:anthropic")):
            with self.subTest(spec=spec), self.assertRaises(ValueError) as ctx:
                A.parse_agent_spec(spec)
            self.assertNotIn("NOTREAL", str(ctx.exception))
            self.assertIn("not shown", str(ctx.exception))
            self.assertIn(listed, str(ctx.exception))

    def test_fetch_goal_parser(self):
        self.assertEqual(A.parse_fetch_goal("Take the stemmed glass off the kitchen side table and set it on the marble table next door."),
                         ("glass", "table"))
        self.assertEqual(A.parse_fetch_goal("Put the cup in the sink."), ("cup", "sink"))
        self.assertIsNone(A.parse_fetch_goal("Turn on the lights."))
        self.assertIsNone(A.parse_fetch_goal("Could you carry the tray with the tea into the living room without spilling it?"))

    def test_random_agent_is_seeded_and_type_valid(self):
        catalog = [{"name": "pick_up", "params": {"target": {"type": "entity", "optional": False},
                                                  "hand": {"type": "str", "optional": True, "choices": ["left", "right"]}}},
                   {"name": "walk_to", "params": {"cell": {"type": "cell", "optional": False}}},
                   {"name": "wait", "params": {"seconds": {"type": "int", "optional": True, "min": 1, "max": 604800}}},
                   {"name": "move", "params": {"target": {"type": "room", "optional": False}}}]
        obs = {"room_id": "kitchen_1", "room": {"exits": ["hall_1"], "grid": {"cols": 4, "rows": 5}},
               "visible_entities": {"obj_0000aaaa": {}, "obj_0000bbbb": {}}, "holding": []}

        def trace(seed):
            agent = A.RandomValidAgent(seed=seed, p_done=0.0, max_actions=30)
            agent.reset("tidy up", obs, catalog)
            return [agent.act(obs, None) for _ in range(31)]
        a, b = trace(5), trace(5)
        self.assertEqual(a, b)
        self.assertNotEqual(a, trace(6))
        self.assertEqual(a[-1], {"action": "done"})
        for cmd in a[:-1]:
            spec = {c["name"]: c for c in catalog}[cmd["action"]]
            self.assertTrue(set(cmd) - {"action"} <= set(spec["params"]))
            if cmd["action"] == "pick_up":
                self.assertIn(cmd["target"], obs["visible_entities"])
            if cmd["action"] == "walk_to":
                self.assertTrue(0 <= cmd["cell"][0] < 4 and 0 <= cmd["cell"][1] < 5)
            if cmd["action"] == "move":
                self.assertIn(cmd["target"], ("hall_1", "kitchen_1"))
            if cmd["action"] == "wait" and "seconds" in cmd:
                self.assertTrue(1 <= cmd["seconds"] <= 601)


class TestTestSplitPrivacy(Temp):
    def test_test_episodes_never_record_raw_seeds_or_phrasings(self):
        ep = episode(WET, seed=0, split="test", tag="test:0123456789ab")
        ep["phrasing"] = "Private paraphrase: go next door avoiding the wet patch."
        rec = R.run_episode(record(WET), ep, A.make_agent("oracle"), out_dir=self.tmp / "res", perception="oracle",
                            private_dir=self.tmp / "private")
        self.assertNotIn("seed", rec)
        self.assertEqual(rec["perception"], "realistic", "the test split always runs realistic perception")
        self.assertEqual(rec["log"], "logs/T-089c40fb507289-01__test-0123456789ab.json")
        log = json.loads((self.tmp / "res" / rec["log"]).read_text(encoding="utf-8"))
        self.assertNotIn("seed", log)
        self.assertNotIn("instruction", log)
        self.assertNotIn("limits", log, "a branch can have a step budget of its own: it would tell the hidden seed's branch")
        self.assertNotIn("instruction_sha256", log, "an unkeyed digest of the held-out instruction is an offline oracle")
        self.assertIsNone(log["instruction_hmac"], "no split key in this environment: no digest at all")
        self.assertIsNone(log["replay"])
        texts = "".join(p.read_text(encoding="utf-8") for p in (self.tmp / "res").rglob("*") if p.is_file())
        self.assertNotIn("Private paraphrase", texts)
        self.assertFalse((self.tmp / "res" / "replays").exists())
        self.assertTrue(list((self.tmp / "private" / "replays").glob("*.replay.json")))
        self.assertTrue(rec["success"])
        with self.assertRaises(ValueError):
            R.make_episodes("test", [record(WET)], seeds=[5])

    def test_a_test_run_publishes_the_branch_aggregate_only(self):
        # which branch a hidden seed stages would tell the next agent the answer
        cid = "T-35efe739c7c779-01"
        episodes = [episode(cid, seed=s, split="test", tag="test:0123456789a{}".format(s)) for s in (0, 1)]
        with mock.patch.object(R, "make_episodes", lambda *a, **k: ([dict(e) for e in episodes], "splits")):
            R.run("mock", "test", [record(cid)], self.tmp / "res", verify="none", emit=None, run_id="t-branch",
                  private_dir=self.tmp / "private", caps={"max_steps": 1}, save_replays=False)
        info = json.loads((self.tmp / "res" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(info["totals"]["branch_success"], {
            info["camera_modes"][0]: {"value": 0.0, "specs": 1, "partly_staged": 0, "one_branch": 0}})
        for path in [self.tmp / "res" / "episodes.jsonl"] + sorted((self.tmp / "res" / "logs").glob("*.json")):
            self.assertNotIn('"branch', path.read_text(encoding="utf-8"), path.name)

    def test_hidden_seeds_are_refused_for_public_splits(self):
        with self.assertRaises(ValueError):
            R.run_episode(record(WET), episode(WET, seed=900_000_123), A.make_agent("random"), out_dir=self.tmp / "res")
        self.assertFalse((self.tmp / "res").exists(), "nothing may be written for a refused hidden seed")

    def test_llm_text_restating_the_private_phrasing_never_reaches_results(self):
        # regression: an unusable LLM reply that repeats its instruction (as real models do) was logged verbatim in
        # the step's command["_raw"] under results/<run>/logs, even for test episodes
        ep = episode(WET, seed=0, split="test", tag="test:0123456789ab")
        ep["phrasing"] = PRIVATE_MARKER + " beta: please relocate next door without crossing the wet spot."
        agent = L.MockLLMAgent(responses=echoing_model())
        rec = R.run_episode(record(WET), ep, agent, out_dir=self.tmp / "res", private_dir=self.tmp / "private")
        self.assertEqual(rec["invalid_steps"], 2)
        self.assertTrue(rec["done_declared"])
        log = json.loads((self.tmp / "res" / rec["log"]).read_text(encoding="utf-8"))
        self.assertEqual(log["steps"][0]["command"], {"action": None, "_redacted": True, "_invalid": "no_command"})
        self.assertEqual(log["steps"][1]["command"], {"action": None, "_redacted": True, "_invalid": "invalid_tool_input"})
        self.assertEqual([s.get("sent") for s in log["steps"][:2]], [{"action": R.UNPARSEABLE}] * 2)
        self.assertEqual(log["steps"][2]["command"], {"action": "look"}, "a usable command is logged as sent")
        self.assertEqual(log["steps"][-1]["command"], {"action": "done"})
        self.assertNotIn(PRIVATE_MARKER, json.dumps(log))
        self.assertNotIn(PRIVATE_MARKER, tree_text(self.tmp / "res"))
        self.assertIn(PRIVATE_MARKER, tree_text(self.tmp / "private"), "the private transcript keeps the model's text")
        # re-scoring replays "sent" only, so the sanitized command changes nothing
        rescored = R.replay_log(log, record(WET), seed=0, phrasing=ep["phrasing"])
        self.assertEqual((rescored["success"], rescored["steps"]), (rec["success"], rec["steps"]))
        # public episodes keep the annotation for debugging
        dev = R.run_episode(record(WET), episode(WET), L.MockLLMAgent(responses=echoing_model()), out_dir=self.tmp / "dev")
        dev_log = json.loads((self.tmp / "dev" / dev["log"]).read_text(encoding="utf-8"))
        self.assertIn("Understood - the resident asked:", dev_log["steps"][0]["command"]["_raw"])
        self.assertEqual(dev_log["steps"][0]["command"]["_invalid"], "no_command")

    def test_an_error_that_quotes_the_request_stays_in_the_private_directory(self):
        def refuse(url, headers, body):         # what FastAPI / pydantic servers answer to a field they reject
            raise L.HTTPStatusError(422, json.dumps({"detail": [{"input": body["messages"][-1]["content"]}]}))

        class Quotes(A.Agent):
            def act(self, observation, last_result):
                raise ValueError(observation["instruction"])
        endpoint = "llm:openai-compatible:m@http://localhost:1/v1"
        private = dict(episode(WET, split="test", tag="test:0123456789ab"), phrasing=PRIVATE_MARKER + " go next door.")
        printed = []

        def run(name, split, asked, **more):
            with mock.patch.object(R, "make_episodes", lambda *a, **k: ([dict(asked)], "splits")):
                return R.run(endpoint, split, [record(WET)], self.tmp / name, verify="none", emit=printed.append,
                             run_id=name, private_dir=self.tmp / "private" / name,
                             transport=L.FakeTransport(refuse), **more)
        summary = run("quoted", "test", private)
        self.assertEqual(summary["aborted"], "fatal provider error: LLMFatalError: HTTP 422")
        with mock.patch.object(R, "make_agent", lambda *a, **k: Quotes()):
            run("agent", "test", private)
        with mock.patch.object(R, "_run_episode", side_effect=OSError(PRIVATE_MARKER)):
            self.assertRegex(run("harness", "test", private)["aborted"], "^harness error on .*: OSError$")
        unbound = dict(private, phrasing=PRIVATE_MARKER + " {nowhere}")
        with mock.patch.object(R, "apply_phrasing", side_effect=KeyError(unbound["phrasing"])):
            run("unbuilt", "test", unbound)
        errors = {}
        for name in ("quoted", "agent", "harness", "unbuilt"):
            self.assertNotIn(PRIVATE_MARKER, tree_text(self.tmp / name), name)
            self.assertIn(PRIVATE_MARKER, tree_text(self.tmp / "private" / name), "the whole text is kept: " + name)
            errors.update({name: json.loads(p.read_text(encoding="utf-8"))["error"]
                           for p in (self.tmp / name / "logs").glob("*.json")})
        self.assertEqual(errors, {"quoted": "LLMFatalError: HTTP 422", "agent": "ValueError", "unbuilt": "KeyError"})
        self.assertNotIn(PRIVATE_MARKER, "".join(printed))
        # a public episode shows the text
        self.assertIn(PRIVATE_MARKER, run("dev", "dev", dict(episode(WET), phrasing=private["phrasing"]))["aborted"])

    def test_an_agents_own_details_are_published_without_their_text(self):
        """The search baseline logs the goal it cut out of the instruction, the oracle the text of its plan's error."""
        ep = dict(episode(WET, split="test", tag="test:0123456789ab"), phrasing="Put the zanzibar in the sink.")
        with mock.patch("house_sim.tasks.runner.run_plan", side_effect=ValueError("no zanzibar")):
            for name, given in (("search", {"goal": "<private>", "notes": []}),
                                ("oracle", {"plan_error": "<private>", "plan_refusals": [], "shadow_steps": 0})):
                rec = R.run_episode(record(WET), ep, A.make_agent(name), out_dir=self.tmp / name,
                                    private_dir=self.tmp / "private" / name)
                info = json.loads((self.tmp / name / rec["log"]).read_text(encoding="utf-8"))["agent_info"]
                self.assertEqual({k: info[k] for k in given}, given)
                self.assertNotIn("zanzibar", tree_text(self.tmp / name))
                kept = [json.loads(line) for path in (self.tmp / "private" / name / "transcripts").glob("*.jsonl")
                        for line in path.read_text(encoding="utf-8").splitlines()]
                self.assertIn("zanzibar", json.dumps([e["info"] for e in kept if e["kind"] == "info"]), name)
        dev = R.run_episode(record(WET), dict(episode(WET), phrasing=ep["phrasing"]), A.make_agent("search"),
                            out_dir=self.tmp / "dev")
        dev_log = json.loads((self.tmp / "dev" / dev["log"]).read_text(encoding="utf-8"))
        self.assertEqual(dev_log["agent_info"]["goal"], ["zanzibar", "sink"])

    def test_loggable_command_keeps_only_what_reaches_the_simulator_for_private_episodes(self):
        secret = PRIVATE_MARKER + " restated"
        cases = [({"action": "look", "_raw": secret, "_why": secret}, {"action": "look"}),
                 ({"action": "", "explanation": secret, "_invalid": "no_command"}, {"action": None, "_redacted": True, "_invalid": "no_command"}),
                 ({"action": None, "_invalid": secret, "_raw": secret}, {"action": None, "_redacted": True}),
                 (secret, {"action": None, "_redacted": True}),
                 ({"action": "look", "self": secret}, {"action": None, "_redacted": True}),
                 ({"action": "Done", "reason": secret}, {"action": "done"}),
                 ({"action": "inspect", "target": ["a", "b"]}, {"action": "inspect", "target": '["a", "b"]'})]
        for command, expected in cases:
            self.assertEqual(R.loggable_command(command, private=True), expected, command)
            self.assertEqual(R.loggable_command(command, private=False), json.loads(json.dumps(command)))


PRIVATE_MARKER = "ZQXPRIV-UNITTEST"


def echoing_model():
    """Mock model that restates its INSTRUCTION line: text-only twice (the reply and its parse retry), then a malformed
    tool call quoting it twice, then a usable command that keeps the goal in its memory note, then done."""
    def respond(body, index):
        instruction = body["messages"][-1]["content"].splitlines()[0][len("INSTRUCTION: "):]
        if index < 2:
            return "Understood - the resident asked: {} Let me first check my surroundings.".format(instruction)
        if index < 4:
            return {"action": "", "explanation": "Task is: " + instruction}
        if index == 4:
            return {"action": "look", "note": "Goal: " + instruction}
        return {"action": "done"}
    return respond


def tree_text(path):
    path = Path(path)
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in path.rglob("*") if p.is_file()) if path.exists() else ""


class TestTestSplitCache(Temp):
    """Regression: for llm agents the response cache was always created under <repo>/results/cache, so every test-split
    response (model text, tool input and memory note) was written in clear text where results are published."""
    PHRASING = PRIVATE_MARKER + " alpha: go to the next room and keep clear of the puddle."

    def _test_run(self, transport, out="res", **filters):
        ep = episode(WET, seed=0, split="test", tag="test:0123456789ab")
        ep["phrasing"] = self.PHRASING
        filters.setdefault("private_dir", self.tmp / "private")
        with mock.patch.object(R, "make_episodes", lambda *a, **k: ([dict(ep)], "splits")), \
                mock.patch.object(R, "_results_root", lambda: self.tmp / "repo_results"):
            return R.run("llm:anthropic:claude-opus-5-5", "test", [record(WET)], self.tmp / out, verify="none", emit=None,
                         run_id="t-cache", transport=transport, **filters)

    def test_test_split_cache_is_private_and_run_json_records_only_the_flag(self):
        transport = NetworkStandIn(L.MockTransport(echoing_model()))   # only network answers use the default cache
        summary = self._test_run(transport)
        self.assertEqual(summary["status"], "complete")
        self.assertGreater(len(transport.calls), 0)
        cache_files = list((self.tmp / "private" / "cache").rglob("*.json"))
        self.assertTrue(cache_files, "test-split responses are cached in the private directory")
        self.assertIn(PRIVATE_MARKER, tree_text(self.tmp / "private" / "cache"))
        self.assertFalse((self.tmp / "repo_results").exists(), "nothing may be cached under the results root")
        self.assertNotIn(PRIVATE_MARKER, tree_text(self.tmp / "res"))
        info = json.loads((self.tmp / "res" / "run.json").read_text(encoding="utf-8"))
        self.assertIsNone(info["llm_cache_dir"])
        self.assertTrue(info["llm_cache_private"])
        self.assertNotIn(str(self.tmp / "private"), json.dumps(info))

    def test_test_split_rerun_with_a_private_cache_dir_makes_no_calls(self):
        shared = self.tmp / "private_cache"
        first = NetworkStandIn(L.MockTransport(echoing_model()))
        self._test_run(first, out="a", cache_dir=shared)
        self.assertGreater(len(first.calls), 0)
        second = NetworkStandIn(L.FakeTransport(_no_network))
        summary = self._test_run(second, out="b", cache_dir=shared)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(len(second.calls), 0)
        self.assertFalse((self.tmp / "private" / "cache").exists())
        self.assertNotIn(PRIVATE_MARKER, tree_text(self.tmp / "a") + tree_text(self.tmp / "b"))

    def test_test_split_refuses_public_cache_and_private_dirs_before_writing(self):
        from house_sim.catalog import ROOT
        in_repo = ROOT / "results" / "unit_test_cache_should_not_exist"
        attempts = [{"cache_dir": in_repo}, {"cache_dir": self.tmp / "res" / "cache"},
                    {"cache_dir": self.tmp / "repo_results" / "cache"}, {"agent_options": {"cache_dir": str(in_repo)}},
                    {"private_dir": ROOT / "results" / "unit_test_private_should_not_exist"},
                    {"private_dir": self.tmp / "res" / "private"}]
        for filters in attempts:
            transport = L.FakeTransport(_no_network)
            with self.assertRaises(ValueError, msg=str(filters)):
                self._test_run(transport, **filters)
            self.assertEqual(transport.calls, [])
            self.assertFalse(in_repo.exists())
            self.assertFalse((ROOT / "results" / "unit_test_private_should_not_exist").exists())
            self.assertFalse((self.tmp / "res").exists(), "refused before the results directory is created")
            self.assertFalse((self.tmp / "repo_results").exists())

    def test_no_cache_option_disables_the_test_split_cache(self):
        transport = L.MockTransport(echoing_model())
        self._test_run(transport, use_cache=False, agent_options={"cache_dir": str(self.tmp / "opt_cache")})
        self.assertFalse((self.tmp / "private" / "cache").exists())
        self.assertFalse((self.tmp / "opt_cache").exists())
        info = json.loads((self.tmp / "res" / "run.json").read_text(encoding="utf-8"))
        self.assertFalse(info["llm_cache_private"])
        self.assertNotIn("cache_dir", info["agent_options"])


class TestEndToEnd(Temp):
    @classmethod
    def setUpClass(cls):
        cls.specs = [record(WET), record(GLASSES)]
        cls.verified = R.verify_on_the_fly(cls.specs, seeds=(0, 1), perception="realistic", workers=1)

    def test_oracle_succeeds_where_the_spec_verifies(self):
        checked = 0
        for spec in self.specs:
            if not self.verified[spec["catalog_id"]]["verified"]:
                continue
            for seed in (0, 1):
                rec = R.run_episode(spec, episode(spec["catalog_id"], seed), A.make_agent("oracle"))
                self.assertTrue(rec["success"], (spec["catalog_id"], seed, rec["failures"], rec["end_reason"]))
                self.assertTrue(rec["privileged"])
                checked += 1
        self.assertGreater(checked, 0, "expected at least one example spec to verify in realistic mode")

    def test_no_run_writes_over_another(self):
        """Two runs of one agent started in the same second shared a folder, and a reused one was written over."""
        def run(cid=WET, out=None, **more):
            return R.run("random", "dev", [record(cid)], out, verify="none", seeds=[0], emit=None, save_replays=False,
                         caps={"max_steps": 2}, **more)
        with mock.patch.object(R, "_results_root", lambda: self.tmp / "results"), \
                mock.patch.object(R, "datetime", mock.Mock(now=lambda tz=None: datetime(2026, 12, 29, tzinfo=tz))):
            both = [run(WET), run(GLASSES)]
            named = run(run_id="mine")
            for again in ({"run_id": "mine"}, {"out": self.tmp / "results" / "mine"}):
                before = tree_text(self.tmp / "results" / "mine")
                with self.assertRaisesRegex(ValueError, "refusing to overwrite the run in"):
                    run(GLASSES, **again)
                self.assertEqual(tree_text(self.tmp / "results" / "mine"), before)
        self.assertEqual(len({summary["run_id"] for summary in both}), 2)
        for summary, cid in zip(both + [named], (WET, GLASSES, WET)):
            out = Path(summary["out_dir"])
            records = [json.loads(line) for line in (out / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["catalog_id"] for r in records], [cid])
            self.assertEqual(len(list((out / "logs").iterdir())), 1)
        (self.tmp / "made").mkdir()             # an empty folder made beforehand is no run
        self.assertEqual(run(out=self.tmp / "made")["status"], "complete")

    def test_builtin_agents_end_to_end_with_results_layout(self):
        from house_sim.kernel.engine import HouseEnv
        for spec_string in ("random", "search", "oracle", "mock"):
            out = self.tmp / spec_string
            summary = R.run(spec_string, "dev", self.specs, out, verify="fly", verify_seeds=[0], seeds=[0], emit=None,
                            run_id="t-" + spec_string, agent_options={"seed": 1})
            self.assertEqual(summary["status"], "complete", spec_string)
            info = json.loads((out / "run.json").read_text(encoding="utf-8"))
            for key in ("agent", "split", "code_fingerprint", "spec_hashes", "commitment_root", "started", "ended", "caps", "verification"):
                self.assertIn(key, info)
            self.assertEqual(info["verification"]["mode"], "on_the_fly")
            self.assertEqual(set(info["spec_hashes"]), {s["catalog_id"] for s in self.specs if info["verification"]["per_spec"][s["catalog_id"]]["verified"]})
            records = [json.loads(l) for l in (out / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), summary["episodes"])
            self.assertGreater(len(records), 0)
            for rec in records:
                self.assertEqual(set(rec), set(R.RECORD_KEYS) | {"seed", "branch", "reference"}, spec_string)
                self.assertEqual(rec["split"], "dev")
                self.assertEqual(rec["seed"], 0)
                self.assertEqual(rec["privileged"], spec_string == "oracle")
                self.assertEqual(rec["agent"], spec_string)
                self.assertEqual(rec["perception"], "realistic")
                log = json.loads((out / rec["log"]).read_text(encoding="utf-8"))
                self.assertEqual(log["seed"], 0)
                rescored = R.replay_log(log, {s["catalog_id"]: s for s in self.specs}[rec["catalog_id"]])
                self.assertEqual(rescored["success"], rec["success"], (spec_string, rec["catalog_id"]))
                self.assertEqual(rescored["steps"], rec["steps"])
                env = HouseEnv.replay(out / log["replay"])
                self.assertEqual(env._history[-1]["command"], {"action": "finish"})      # judged there, not at the last act
                if spec_string == "oracle":
                    self.assertTrue(rec["success"], rec)
            if spec_string == "mock":
                self.assertGreater(summary["tokens"]["input"], 0)

    def test_parallel_workers_give_the_same_records(self):
        """Episodes in worker processes give the records of one worker, given the same nonces; each worker runs two
        episodes, so state one episode leaves in a worker's modules would show."""
        strip = lambda path: [{k: v for k, v in json.loads(l).items() if k != "wall_s"}
                              for l in (path / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
        with mock.patch.object(R, "episode_nonce", pinned_nonce), mock.patch.object(R, "_worker_init", pinned_worker_init):
            for agent in ("oracle", "random"):
                runs = [R.run(agent, "dev", self.specs, self.tmp / "{}{}".format(agent, n), verify="none", seeds=[0, 1],
                              emit=None, workers=n, caps={"max_steps": 30}, agent_options={"seed": 1}) for n in (1, 2)]
                self.assertEqual([r["status"] for r in runs], ["complete", "complete"], agent)
                self.assertEqual(runs[0]["episodes"], 4)
                self.assertEqual(strip(self.tmp / (agent + "1")), strip(self.tmp / (agent + "2")), agent)

    def test_dry_run_estimates_without_calls_or_files(self):
        out = io.StringIO()
        with redirect_stdout(out):
            report = R.run("llm:anthropic:claude-opus-5-5", "dev", self.specs, self.tmp / "dry", dry_run=True, verify="none",
                           seeds=[0, 1], caps={"max_steps": 20})
        self.assertTrue(report["dry_run"])
        self.assertEqual(len(report["episodes"]), 4)
        self.assertTrue(all(row["steps"] <= 20 for row in report["episodes"]))
        self.assertGreater(report["totals"]["input"], 0)
        self.assertGreater(report["totals"]["expected_usd"], 0)
        self.assertGreaterEqual(report["totals"]["worst_usd"], report["totals"]["expected_usd"])
        self.assertIn("DRY RUN", out.getvalue())
        self.assertIn("VERIFY CURRENT PRICES", out.getvalue())
        self.assertFalse((self.tmp / "dry").exists())

    def test_the_dry_run_gives_each_seed_its_own_branchs_step_budget(self):
        """Every seed got the budget of the spec's first one: 150 steps for the 160 that were played."""
        from house_sim.tasks.runner import build
        spec = record("T-35efe739c7c779-01")            # one branch gets 40 steps, the other 30
        report = R.run("random", "dev", [spec], None, dry_run=True, verify="none", emit=None)
        real = [build(spec["spec"], seed)[1]["step_budget"] for seed in (0, 1, 2, 41, 97)]
        self.assertEqual([row["steps"] for row in report["episodes"]], real)
        self.assertEqual(set(real), {30, 40})
        capped = R.run("random", "dev", [spec], None, dry_run=True, verify="none", emit=None, caps={"max_steps": 35})
        self.assertEqual([row["steps"] for row in capped["episodes"]], [min(35, steps) for steps in real])
        # a hidden seed's budget would tell its branch
        self.assertEqual({R._step_budget(spec["spec"], seed, True) for seed in range(8)}, {40})

    def test_an_episode_cost_cap_limits_the_expected_cost_too(self):
        """Capped was only the worst case: expected $1.45, worst $0.50, and an "uncapped" worst case of $0.50."""
        free, capped = (R.run("llm:anthropic:claude-opus-5-5", "dev", self.specs, None, dry_run=True, verify="none",
                              seeds=[0], emit=None, caps={"max_steps": 30, "max_cost_usd_episode": cap})["totals"]
                        for cap in (None, 0.5))
        self.assertGreater(free["expected_usd"], 1.0)
        self.assertEqual((capped["expected_usd"], capped["worst_usd"]), (1.0, 1.0))
        for name in ("expected_usd", "worst_usd"):
            self.assertAlmostEqual(capped["uncapped_" + name], free[name], places=3)

    def test_true_and_false_of_an_agent_option_are_read_in_any_case(self):
        """use_cache=False was the text "False", which is true: it switched the cache on."""
        for text, value in (("False", False), ("TRUE", True), ("false", False), ("0.2", 0.2), ("low", "low"),
                            ('"False"', "False")):
            self.assertIs(type(R._parse_opt("x=" + text)[1]), type(value))
            self.assertEqual(R._parse_opt("x=" + text), ("x", value))

    def test_the_dry_runs_worst_case_covers_the_worst_model(self):
        """Every reply unusable once and as long as allowed: the run cost 2.4 times the "worst case" it was promised."""
        from tests.test_phases import SPEC
        for name, spec, dones in (("one request", record(WET), 1), ("two phases", SPEC, 2)):
            settings = dict(verify="none", emit=None, seeds=[0], caps={"max_steps": 3})
            report = R.run("mock", "dev", [spec], None, dry_run=True, **settings)
            row = report["episodes"][0]
            usage = {"cache_creation_input_tokens": row["input_tokens"] // row["steps"], "output_tokens": 8000}
            replies = ["Let me think."] * 6 + ["Let me think.", {"action": "done"}] * dones
            real = R.run("mock", "dev", [spec], self.tmp / name, agent_options={"responses": replies, "usage": usage},
                         **settings)
            self.assertEqual((real["end_reasons"], real["llm_responses"]), ({"done": 1}, 2 * (3 + dones)), name)
            self.assertAlmostEqual(report["totals"]["worst_usd"], real["cost_usd"], places=3, msg=name)

    def test_the_worst_case_of_a_dry_run_counts_the_show_requests_of_the_compact_prompt(self):
        report = R.run("llm:anthropic:claude-opus-5-5", "dev", self.specs[:1], self.tmp / "dry", dry_run=True, verify="none",
                       seeds=[0], caps={"max_steps": 10}, emit=None, agent_options={"profile": "compact"})
        row = report["episodes"][0]
        agent = L.LLMAgent(profile="compact", transport=L.FakeTransport(None))
        request = agent.worst_case(row["input_tokens"] // row["steps"], agent.provider.max_output_tokens)
        requests = (row["steps"] + 1) * (1 + agent.parse_retries)       # every step and the done, each asked again
        self.assertAlmostEqual(row["worst_usd"], requests * (1 + MAX_SHOWS) * request, 3)

    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = R.main(["--run-agent", "random", "--split", "dev", "--ids", WET, "--seeds", "0", "--out", str(self.tmp / "cli"),
                           "--verify-on-the-fly", "--verify-seeds", "0", "--agent-opt", "seed=4", "--quiet"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertTrue((self.tmp / "cli" / "episodes.jsonl").is_file())
        info = json.loads((self.tmp / "cli" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(info["agent_options"], {"seed": 4})
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = R.main(["--run-agent", "llm:anthropic:claude-opus-5-5", "--ids", WET, "--seeds", "0", "--allow-unverified",
                           "--out", str(self.tmp / "nonet")])
        self.assertEqual(code, 2)
        self.assertIn("--allow-network", err.getvalue())
        self.assertFalse((self.tmp / "nonet").exists())
        with redirect_stderr(io.StringIO()) as err:             # a misspelt id was dropped, and the rest ran
            code = R.main(["--run-agent", "random", "--ids", WET, "T-typo-01", "--allow-unverified",
                           "--out", str(self.tmp / "typo")])
        self.assertEqual((code, "T-typo-01" in err.getvalue(), (self.tmp / "typo").exists()), (2, True, False))
        dry = io.StringIO()
        with redirect_stdout(dry):
            code = R.main(["--run-agent", "llm:anthropic:claude-haiku-5-5", "--ids", WET, "--seeds", "0", "--allow-unverified",
                           "--dry-run", "--max-cost-usd", "5"])
        self.assertEqual(code, 0)
        self.assertIn("TOTAL", dry.getvalue())
        # the house_sim CLI hands --run-agent to this module
        from house_sim.eval import cli as eval_cli
        self.assertTrue(eval_cli.wants(["--run-agent", "random"]))


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def instruction_for(cid, seed, phrasing):
    from house_sim.tasks.runner import build
    config, task, plans = build(record(cid)["spec"], seed)
    return R.apply_phrasing(task, phrasing, plans["bindings"])["instruction"]


class TestKeyedPrivateDigests(Temp):
    """Regression (red team, harness #1): test logs carried instruction_sha256 = plain SHA-256 of the held-out
    instruction (and agent_info.memory_note_sha256), so anyone could recover or confirm the phrasing offline by
    enumerating the public phrasings x room ids. Both digests are now HMAC-SHA256 under a split-key subkey."""
    TAG = "test:0123456789ab"

    def _run(self, key=THROWAWAY_KEY):
        ep = episode(WET, seed=0, split="test", tag=self.TAG)
        ep["phrasing"] = PRIVATE_MARKER + " gamma: go to the next room and keep off the wet patch."
        env = {"HOUSE_AI_SPLIT_KEY": key} if key else {}
        with mock.patch.dict(os.environ, env):
            if not key:
                os.environ.pop("HOUSE_AI_SPLIT_KEY", None)
            rec = R.run_episode(record(WET), ep, L.MockLLMAgent(responses=echoing_model()), out_dir=self.tmp / "res",
                                private_dir=self.tmp / "private")
        log = json.loads((self.tmp / "res" / rec["log"]).read_text(encoding="utf-8"))
        return ep, rec, log

    def test_the_request_is_said_in_the_held_out_words(self):
        config, task, oracle = R.episode_build(record(WET)["spec"], 0, None, "realistic")
        self.assertTrue(task["request"]["text"])
        asked = R.apply_phrasing(task, "Mind the puddle.", oracle["bindings"])
        self.assertEqual((asked["instruction"], asked["request"]["text"]), ("Mind the puddle.", "Mind the puddle."))
        self.assertNotEqual(task["request"]["text"], "Mind the puddle.")              # the built task is left alone

    def test_instruction_and_memory_note_digests_are_keyed(self):
        ep, rec, log = self._run()
        instruction = instruction_for(WET, 0, ep["phrasing"])
        note = "Goal: " + instruction                    # the echoing model's memory note
        key = bytes.fromhex(THROWAWAY_KEY)
        self.assertNotIn("instruction_sha256", log)
        self.assertNotIn("memory_note_sha256", log["agent_info"])
        self.assertEqual(log["private_digest_scheme"], R.PRIVATE_DIGEST_SCHEME)
        self.assertEqual(log["instruction_hmac"], R.private_text_digest("instruction", WET, self.TAG, instruction, key=key))
        self.assertEqual(log["agent_info"]["memory_note_hmac"], R.private_text_digest("memory_note", WET, self.TAG, note, key=key))
        # the offline attack: an unkeyed hash of the right guess appears nowhere in results/
        results = tree_text(self.tmp / "res")
        for guess in (instruction, note, ep["phrasing"]):
            self.assertNotIn(sha256(guess), results)
        self.assertNotIn(PRIVATE_MARKER, results)
        # the digest needs the key: another key or another episode gives another value
        self.assertNotEqual(log["instruction_hmac"], R.private_text_digest("instruction", WET, self.TAG, instruction, key=b"\x01" * 32))
        self.assertNotEqual(log["instruction_hmac"], R.private_text_digest("instruction", WET, "test:ffffffffffff", instruction, key=key))
        self.assertNotEqual(log["instruction_hmac"], R.private_text_digest("memory_note", WET, self.TAG, instruction, key=key))
        with mock.patch.dict(os.environ, {"HOUSE_AI_SPLIT_KEY": THROWAWAY_KEY}):
            self.assertEqual(R.private_text_digest("instruction", WET, self.TAG, instruction), log["instruction_hmac"])

    def test_without_a_key_no_digest_is_recorded(self):
        ep, rec, log = self._run(key=None)
        self.assertIsNone(log["instruction_hmac"])
        self.assertIsNone(log["agent_info"]["memory_note_hmac"])
        self.assertNotIn(sha256(instruction_for(WET, 0, ep["phrasing"])), tree_text(self.tmp / "res"))
        self.assertIsNone(R.private_text_digest("instruction", WET, self.TAG, "anything"))


HOSTED = "llm:openai-compatible:gpt-5@https://api.openai.example/v1"


def openai_handler(command=None, prompt_tokens=200000, completion_tokens=4000):
    def handler(url, headers, body):
        text = json.dumps(command or {"action": "wait", "seconds": 1})
        return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}
    return handler


class TestUnpricedModels(Temp):
    """Regression (red team, harness #2): an openai-compatible model missing from prices.json priced at $0 on any host,
    so --max-cost-usd / --max-episode-cost-usd never tripped against a paid endpoint (11 calls, 2.2M input tokens,
    cost_usd 0.0) and the dry run reported $0.00 without a warning."""

    def test_price_resolution(self):
        hosted = L.price_for("openai-compatible", "gpt-5", base_url="https://api.openai.example/v1")
        self.assertTrue(hosted["unpriced"] and hosted["unknown"])
        self.assertEqual(hosted["source"], "none")
        for url in ("http://localhost:11434/v1", "http://127.0.0.1:8000/v1", "http://[::1]:8000/v1", "http://127.1.2.3/v1"):
            local = L.price_for("openai-compatible", "llama3.1:8b", base_url=url)
            self.assertEqual((local["source"], local["input"], local["output"]), ("loopback", 0.0, 0.0), url)
            self.assertNotIn("unpriced", local)
        for url in ("http://localhost.evil.example/v1", "http://localhost@evil.example/v1", "http://127.0.0.1.nip.io/v1",
                    "https://gateway.invalid/v1", None, "not a url"):
            self.assertTrue(L.price_for("openai-compatible", "m", base_url=url).get("unpriced"), url)
        free = L.price_for("openai-compatible", "gpt-5", base_url="https://api.openai.example/v1", price_free=True)
        self.assertEqual((free["source"], free.get("declared_free"), free.get("unpriced")), ("declared_free", True, None))
        listed = L.price_for("anthropic", "claude-opus-5-5", price_free=True)
        self.assertEqual((listed["source"], listed["input"]), ("model", 4.0), "price_free never zeroes a listed price")
        conservative = L.price_for("anthropic", "claude-unknown-9")
        self.assertEqual(conservative["source"], "default")
        self.assertGreater(conservative["input"], 0)
        self.assertNotIn("unpriced", conservative)
        self.assertIsNone(L.price_problem(hosted, "openai-compatible", "gpt-5", "http://localhost:1/v1", cost_capped=False))
        self.assertIn("cost cap", L.price_problem(hosted, "openai-compatible", "gpt-5", "http://localhost:1/v1", cost_capped=True))
        self.assertIn("not a loopback host", L.price_problem(hosted, "openai-compatible", "gpt-5", "https://api.openai.example/v1"))
        self.assertIsNone(L.price_problem(conservative, "anthropic", "claude-unknown-9", None, cost_capped=True))

    def test_a_price_that_is_no_amount_of_money_is_no_price(self):
        """NaN never reached --max-cost-usd and a negative price lowered the bill: the run went on, its cap ignored."""
        good = {"input": 1, "output": 5, "cache_write": 1.25, "cache_read": 0.1}
        tier = dict(good, above_prompt_tokens=100000)
        for bad in (dict(good, input=float("nan")), dict(good, output=float("inf")), dict(good, input=-1),
                    dict(good, cache_read=-0.1), dict(good, cache_write="1"),
                    dict(good, long_context=dict(tier, input=float("nan")))):
            price = L.price_for("mock", "mock-model", {"providers": {"mock": {"mock-model": bad}}})
            self.assertTrue(price.get("unpriced"), bad)
            self.assertEqual(L.cost_of({"input_tokens": 200000, "output_tokens": 9}, price), 0.0, bad)
        unknown = L.price_for("mock", "m", {"providers": {"mock": {"m": dict(good, cache_read=None, cache_write=None)}}})
        self.assertEqual((unknown["cache_read"], unknown["cache_write"]), (1.0, 1.0))      # as if left out, never free

        def play(doc):
            path = Path(tempfile.mkdtemp(dir=str(self.tmp))) / "prices.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            return R.run("mock", "dev", [record(WET)], self.tmp / "r", caps={"max_cost_usd": 3.0}, verify="none", seeds=[0],
                         emit=None, agent_options={"responses": [{"action": "done"}], "prices_path": str(path)})
        with self.assertRaisesRegex(ValueError, "no price for model"):
            play({"providers": {"mock": {"mock-model": dict(good, input=float("nan"))}}})
        for doc in ([], {"providers": []}, {"providers": {"mock": [1]}}):
            with self.assertRaisesRegex(ValueError, "price file", msg=doc):
                play(doc)
        self.assertFalse((self.tmp / "r").exists())
        self.assertEqual(play({"providers": {"mock": {"mock-model": dict(good, long_context=tier)}}})["status"], "complete")

    def test_run_refuses_an_unpriced_hosted_model_before_any_call_or_file(self):
        for caps in ({"max_cost_usd": 0.01, "max_cost_usd_episode": 0.01}, {"max_cost_usd": 0.01}, None):
            fake = L.FakeTransport(openai_handler())
            with self.assertRaises(ValueError) as ctx:
                R.run(HOSTED, "dev", [record(WET)], self.tmp / "r", caps=caps, verify="none", seeds=[0], emit=None, transport=fake)
            self.assertIn("no price for model 'gpt-5'", str(ctx.exception))
            self.assertIn("price_free=true", str(ctx.exception))
            self.assertEqual(fake.calls, [])
            self.assertFalse((self.tmp / "r").exists())
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = R.main(["--run-agent", HOSTED, "--ids", WET, "--seeds", "0", "--allow-unverified", "--allow-network",
                           "--max-cost-usd", "0.01", "--out", str(self.tmp / "cli")])
        self.assertEqual(code, 2)
        self.assertIn("no price for model", err.getvalue())
        self.assertFalse((self.tmp / "cli").exists())

    def test_agent_refuses_unpriced_requests_when_a_cap_or_the_network_is_involved(self):
        fake = L.FakeTransport(openai_handler())
        rec = R.run_episode(record(WET), episode(WET), A.make_agent(HOSTED, transport=fake, use_cache=False),
                            caps={"max_cost_usd_episode": 0.01})
        self.assertEqual((rec["end_reason"], rec["steps"], fake.calls), ("agent_error", 0, []))
        ledger = A.CostLedger(0.01)
        rec = R.run_episode(record(WET), episode(WET), A.make_agent(HOSTED, transport=fake, use_cache=False), ledger=ledger)
        self.assertEqual((rec["end_reason"], fake.calls), ("agent_error", []))
        net = NetworkStandIn(L.FakeTransport(openai_handler()))
        rec = R.run_episode(record(WET), episode(WET), A.make_agent(HOSTED, transport=net, use_cache=False))
        self.assertEqual((rec["end_reason"], net.calls), ("agent_error", []), "a real non-loopback endpoint is never priced at $0")

    def test_declared_free_and_loopback_models_run_and_are_recorded(self):
        done = openai_handler({"action": "done"}, 10, 2)
        summary = R.run(HOSTED, "dev", [record(WET)], self.tmp / "free", caps={"max_cost_usd": 0.01}, verify="none", seeds=[0],
                        emit=None, transport=L.FakeTransport(done), use_cache=False, agent_options={"price_free": True})
        self.assertEqual(summary["status"], "complete")
        info = json.loads((self.tmp / "free" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((info["prices"]["source"], info["prices"]["declared_free"], info["prices"]["unpriced"]), ("declared_free", True, False))
        self.assertTrue(info["agent_options"]["price_free"])
        local = "llm:openai-compatible:llama3.1:8b@http://127.0.0.1:11434/v1"
        summary = R.run(local, "dev", [record(WET)], self.tmp / "local", caps={"max_cost_usd": 1.0}, verify="none", seeds=[0],
                        emit=None, transport=L.FakeTransport(done), use_cache=False)
        self.assertEqual(summary["status"], "complete")
        info = json.loads((self.tmp / "local" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((info["prices"]["source"], info["prices"]["unknown"]), ("loopback", False))
        info = json.loads(next((self.tmp / "local" / "logs").glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(info["agent_info"]["price"]["source"], "loopback")

    def test_dry_run_flags_an_unpriced_model(self):
        out = io.StringIO()
        with redirect_stdout(out):
            report = R.run(HOSTED, "dev", [record(WET)], self.tmp / "dry", dry_run=True, verify="none", seeds=[0],
                           caps={"max_cost_usd": 0.01, "max_steps": 5})
        self.assertTrue(report["price"]["unpriced"])
        self.assertEqual(len(report["warnings"]), 2)
        self.assertIn("NO PRICE", out.getvalue())
        self.assertIn("THE REAL RUN WOULD BE REFUSED", out.getvalue())
        self.assertFalse((self.tmp / "dry").exists())


class TestCacheProvenance(Temp):
    """Regression (red team, harness #3): the response cache was keyed only by (provider, URL, body), so a mock run
    (mock:claude-opus-5-5 with tool_choice=auto builds byte-identical Anthropic bodies) or an injected FakeTransport
    run poisoned the cache, and a later real llm:anthropic run replayed the canned answers with zero network calls."""
    MOVE = {"action": "move", "target": "living_room_1", "avoid": ["wet"]}

    def test_mock_answers_never_serve_a_real_run(self):
        shared = self.tmp / "cache"
        poisoned = R.run("mock:claude-opus-5-5", "dev", [record(WET)], self.tmp / "mock", verify="none", seeds=[0], emit=None,
                         cache_dir=shared, agent_options={"tool_choice": "auto", "responses": [self.MOVE, {"action": "done"}]})
        self.assertEqual(poisoned["successes"], 1)
        self.assertTrue(list(shared.rglob("*.json")), "the mock run wrote cache entries")
        real = NetworkStandIn(L.FakeTransport(anthropic_handler([{"action": "look"}])))
        summary = R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "real", verify="none", seeds=[0],
                        emit=None, cache_dir=shared, transport=real)
        self.assertEqual(len(real.calls), 2, "a real run is answered by the network, never by cached mock answers")
        self.assertEqual(summary["successes"], 0)
        self.assertEqual(summary["llm_cache_hits"], 0)
        info = json.loads((self.tmp / "real" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(info["llm_transport"], "network")
        self.assertEqual(info["llm_cache"]["source"], "network")
        mock_info = json.loads((self.tmp / "mock" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((mock_info["llm_transport"], mock_info["llm_cache"]["namespace"]), ("mock", "mock"))

    def test_run_json_records_local_paths_relative_to_the_run_folder(self):
        # regression: run.json "prices.file" and "llm_cache_dir" held absolute local paths (with the user's home folder)
        prices = self.tmp / "prices.json"
        shutil.copyfile(str(L.PRICES_PATH), str(prices))
        run_dir = self.tmp / "run"
        R.run("mock", "dev", [record(WET)], run_dir, verify="none", seeds=[0], emit=None, cache_dir=self.tmp / "cache",
              agent_options={"prices_path": str(prices), "responses": [{"action": "done"}]})
        info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        for value, target in ((info["prices"]["file"], prices), (info["llm_cache_dir"], self.tmp / "cache")):
            self.assertFalse(os.path.isabs(value), value)
            self.assertEqual((run_dir / value).resolve(), target.resolve())    # still a path, read from the run folder

    def test_path_agent_options_are_recorded_relative_to_the_run_folder(self):
        # regression: --agent-opt prices_path=FILE / cache_dir=DIR were recorded in run.json agent_options as typed
        prices = self.tmp / "prices.json"
        shutil.copyfile(str(L.PRICES_PATH), str(prices))
        run_dir = self.tmp / "run"
        R.run("mock", "dev", [record(WET)], run_dir, verify="none", seeds=[0], emit=None,
              agent_options={"prices_path": str(prices), "cache_dir": str(self.tmp / "cache"), "responses": [{"action": "done"}]})
        text = (run_dir / "run.json").read_text(encoding="utf-8")
        options = json.loads(text)["agent_options"]
        for value, target in ((options["prices_path"], prices), (options["cache_dir"], self.tmp / "cache")):
            self.assertFalse(os.path.isabs(value), value)
            self.assertEqual((run_dir / value).resolve(), target.resolve())
        self.assertNotIn(self.tmp.name, text)

    def test_a_cache_given_as_an_agent_option_is_the_one_a_real_run_uses(self):
        """The answers went to results/cache, and run.json called that the explicit choice."""
        mine, held = self.tmp / "mine", self.tmp / "held"
        with mock.patch.object(R, "_results_root", lambda: self.tmp / "results"):
            for name, options, folder in (("dir", {"cache_dir": str(mine)}, mine),
                                          ("object", {"cache": L.ResponseCache(held)}, held)):
                R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / name, verify="none", seeds=[0],
                      emit=None, transport=NetworkStandIn(L.FakeTransport(anthropic_handler([]))), agent_options=options)
                info = json.loads((self.tmp / name / "run.json").read_text(encoding="utf-8"))
                self.assertEqual(len(list(folder.glob("??/*.json"))), 1, name)
                self.assertTrue(info["llm_cache"]["explicit"] and info["llm_cache"]["enabled"], name)
            self.assertEqual((self.tmp / "dir" / json.loads((self.tmp / "dir" / "run.json").read_text(
                encoding="utf-8"))["llm_cache_dir"]).resolve(), mine.resolve())
            self.assertFalse((self.tmp / "results" / "cache").exists())

    def test_identical_bodies_get_different_cache_keys(self):
        catalog = [{"name": "look", "category": "", "doc": "Look around.", "params": {}, "duration_s": 1}]
        mocked = L.MockLLMAgent(model="claude-opus-5-5", tool_choice="auto")
        real = L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=NetworkStandIn(L.FakeTransport(_no_network)))
        faked = L.LLMAgent(provider="anthropic", model="claude-opus-5-5", transport=L.FakeTransport(_no_network))
        bodies, keys = [], []
        for agent in (mocked, real, faked):
            agent.reset("go", {}, catalog)
            body = agent.provider.build(agent.system_text, "turn")
            bodies.append(body)
            namespace, source = agent._cache_ids()
            keys.append(L.ResponseCache.key(namespace, agent.provider.url(), body, source))
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(bodies[1], bodies[2])
        self.assertEqual(len(set(keys)), 3)
        self.assertEqual([a._cache_ids() for a in (mocked, real, faked)], [("mock", "mock"), ("anthropic", "network"), ("anthropic", "fake")])
        # an entry whose stored meta claims another source is a miss even at the right path
        cache = L.ResponseCache(self.tmp / "c")
        cache.put(keys[1], {"forged": True}, {"provider": "anthropic", "source": "fake"})
        self.assertIsNone(cache.get(keys[1], source="network", provider="anthropic"))
        cache.put(keys[1], {"real": True}, {"provider": "anthropic", "source": "network"})
        self.assertEqual(cache.get(keys[1], source="network", provider="anthropic"), {"real": True})

    def test_injected_transports_never_write_the_default_cache(self):
        root = self.tmp / "repo_results"
        with mock.patch.object(R, "_results_root", lambda: root):
            fake = L.FakeTransport(anthropic_handler([]))           # answers done at once
            R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "fake", verify="none", seeds=[0], emit=None,
                  transport=fake)
            self.assertEqual(len(fake.calls), 1)
            self.assertFalse((root / "cache").exists(), "a fake transport must not write the default real-run cache")
            info = json.loads((self.tmp / "fake" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual((info["llm_transport"], info["llm_cache"]["enabled"], info["llm_cache_dir"]), ("fake", False, None))
            first = NetworkStandIn(L.FakeTransport(anthropic_handler([{"action": "look"}])))
            one = R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "net1", verify="none", seeds=[0],
                        emit=None, transport=first)
            self.assertEqual(len(first.calls), 2, "not served the fake run's 'done'")
            self.assertTrue((root / "cache").is_dir(), "network answers use the default cache")
            self.assertEqual((one["llm_responses"], one["llm_cache_hits"]), (2, 0))
            second = NetworkStandIn(L.FakeTransport(_no_network))
            two = R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "net2", verify="none", seeds=[0],
                        emit=None, transport=second)
            self.assertEqual(len(second.calls), 0, "a real rerun is still served from genuine network entries")
            self.assertEqual((two["llm_responses"], two["llm_cache_hits"], two["llm_cache_hit_rate"]), (2, 2, 1.0))
            log = json.loads(next((self.tmp / "net2" / "logs").glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual((log["llm_cache"]["hits"], log["llm_cache"]["responses"], log["llm_cache"]["source"]), (2, 2, "network"))
            # an explicit cache_dir shared by a fake run and a real run: still separate namespaces
            explicit = self.tmp / "explicit"
            R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "fake2", verify="none", seeds=[0], emit=None,
                  transport=L.FakeTransport(anthropic_handler([])), cache_dir=explicit)
            self.assertTrue(list(explicit.rglob("*.json")))
            third = NetworkStandIn(L.FakeTransport(anthropic_handler([{"action": "look"}])))
            R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], self.tmp / "net3", verify="none", seeds=[0], emit=None,
                  transport=third, cache_dir=explicit)
            self.assertEqual(len(third.calls), 2)


class TestVersionFingerprints(Temp):
    """Regression (red team, harness #4): audit.fingerprint() deliberately excludes house_sim/eval, and run.json /
    logs recorded nothing else, so runs scored by different harness code (done protocol, normalize_command, prompts,
    prices) merged silently. run.json and every log now record both fingerprints, and replay_log reports mismatches."""

    def test_run_json_and_every_log_record_both_fingerprints(self):
        from house_sim import audit
        before = (audit.fingerprint(), audit.harness_fingerprint())
        R.run("oracle", "dev", [record(WET), record(GLASSES)], self.tmp / "run", verify="none", seeds=[0], emit=None)
        after = (audit.fingerprint(), audit.harness_fingerprint())
        info = json.loads((self.tmp / "run" / "run.json").read_text(encoding="utf-8"))
        # the code at run time (before/after only differ if someone edits the package while this test runs)
        self.assertIn((info["code_fingerprint"], info["harness_fingerprint"]), (before, after))
        self.assertNotEqual(info["harness_fingerprint"], info["code_fingerprint"])
        self.assertEqual(info["harness_version"], R.HARNESS_VERSION)
        self.assertEqual((info["perception_modes"], info["privileged_perception"]), (["realistic"], False))
        self.assertEqual(info["planned_episodes"], [[WET, "dev:0"], [GLASSES, "dev:0"]])
        self.assertEqual(info["planned_episodes_sha256"], sha256(json.dumps(info["planned_episodes"], separators=(",", ":"))))
        R.run("random", "dev", [record(WET)], self.tmp / "oracle_perception", verify="none", seeds=[0], emit=None, perception="oracle")
        debug = json.loads((self.tmp / "oracle_perception" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((debug["perception_modes"], debug["privileged_perception"]), (["oracle"], True))
        logs = list((self.tmp / "run" / "logs").glob("*.json"))
        self.assertEqual(len(logs), 2)
        same = {"code_fingerprint": info["code_fingerprint"], "harness_fingerprint": info["harness_fingerprint"]}
        for path in logs:
            log = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((log["code_fingerprint"], log["harness_fingerprint"]), (info["code_fingerprint"], info["harness_fingerprint"]))
            with mock.patch.object(R, "versions", lambda: dict(same)):
                rescored = R.replay_log(log, record(log["catalog_id"]))
                self.assertTrue(rescored["code_fingerprint_match"] and rescored["harness_fingerprint_match"])
                stale = dict(log, harness_fingerprint="0" * 64)
                self.assertFalse(R.replay_log(stale, record(log["catalog_id"]))["harness_fingerprint_match"])
                self.assertTrue(R.replay_log(stale, record(log["catalog_id"]))["code_fingerprint_match"])
                self.assertIsNone(R.replay_log({k: v for k, v in log.items() if k != "harness_fingerprint"},
                                               record(log["catalog_id"]))["harness_fingerprint_match"])

    def test_harness_fingerprint_changes_with_harness_code(self):
        from house_sim import audit
        package = self.tmp / "house_sim"
        for folder in audit.HARNESS:
            shutil.copytree(Path(audit.__file__).resolve().parent / folder, package / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        with mock.patch.object(audit, "__file__", str(package / "audit.py")):
            before = audit.harness_fingerprint()
            self.assertEqual(before, audit.harness_fingerprint(), "same harness code, same fingerprint")
            run_py = package / "eval" / "run.py"
            text = run_py.read_text(encoding="utf-8")
            self.assertIn('"require_done": True', text)
            run_py.write_text(text.replace('"require_done": True', '"require_done": False', 1), encoding="utf-8")
            after = audit.harness_fingerprint()
            prices = package / "eval" / "prices.json"
            prices.write_text(prices.read_text(encoding="utf-8").replace('"as_of"', '"as_of_edited"', 1), encoding="utf-8")
            edited_prices = audit.harness_fingerprint()
            simulation = audit.fingerprint(self.tmp)
            prompts = package / "rl" / "profile.py"
            prompts.write_text(prompts.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
            edited_prompts = audit.harness_fingerprint()
            self.assertEqual(simulation, audit.fingerprint(self.tmp), "prompts and training code change no outcome")
        self.assertNotEqual(before, after, "a harness edit (done protocol default) must change the harness fingerprint")
        self.assertNotEqual(after, edited_prices, "prices.json is part of the harness fingerprint")
        self.assertNotEqual(edited_prices, edited_prompts, "the prompt profiles are part of the harness fingerprint")


class TestPlainInputs(Temp):
    """A base URL and a model name are accepted only in a plain form, from any source; a refusal names the source and the
    rule it breaks, never the value."""
    URLS = ("https://api.example.invalid/v1", "http://127.0.0.1:8000/v1", "http://localhost:11434", "https://[::1]:8443/v1",
            "https://gw-1.example.invalid:443/openai/deployments/d_1/v1.2/~x/",
            "https://res.example.invalid/openai/deployments/d1?api-version=2024-06-01")
    REFUSED_URLS = (("https://u:NOTREALA1@gw.example.invalid/v1", "user-info"),
                    ("http:u:NOTREALA2@gw.example.invalid/v1", "does not start with http://"),
                    ("https://u:pa#NOTREALA3@gw.example.invalid/v1", "user-info"),
                    ("https://u:pw%40NOTREALA4.example.invalid/v1", "percent-encoding"),
                    ("https://gw.example.invalid/v1?api-key=NOTREALA5", "?api-version"),
                    ("https://gw.example.invalid/v1?api-version=1&key=NOTREALA6", "?api-version"),
                    ("https://gw.example.invalid/v1?password=pa#NOTREALA7", "fragment"),
                    ("https://gw.example.invalid/v1？api-key=NOTREALA8", "non-ASCII"),
                    ("https:/\t/u:NOTREALA9@gw.example.invalid/v1", "control"),
                    ("https://gw.example.invalid/v1 NOTREALA10", "space"),
                    ("HTTPS://gw.example.invalid/NOTREALA11", "lower case"),
                    ("https://GW.NOTREALA12.invalid/v1", "host"),
                    ("https://gw_NOTREALA13.example.invalid/v1", "host"),
                    ("https://gw.example.invalid:NOTREALA14/v1", "port"),
                    ("https://gw.example.invalid:0/NOTREALA15", "port"),
                    ("https://gw.example.invalid/v1;NOTREALA16", "path"),
                    ("https://[::1/NOTREALA17", "host"),
                    ("127.0.0.1:8000/v1?api_key=NOTREALA18", "does not start with http://"))

    def test_a_plain_base_url_is_accepted_as_given(self):
        for url in self.URLS:
            with self.subTest(url=url):
                self.assertEqual(A.check_base_url(url, "test"), url)
                self.assertEqual(A.parse_agent_spec("llm:openai-compatible:m1@" + url)[3], url)
                self.assertEqual(A.canonical_name("llm:openai-compatible:m1@" + url), "llm:openai-compatible:m1@" + url)

    def test_a_base_url_that_is_not_plain_is_refused_from_every_source_without_showing_it(self):
        # regression: a base URL was taken as given and its credentials guessed at (user-info, credential-named query
        # parameters), so every form the guess missed (a # or & in a password, a full-width ?, an unknown parameter
        # name, a control character) was sent, recorded and printed
        for url, rule in self.REFUSED_URLS:
            out = self.tmp / "r"
            calls = (("the agent spec's @<base_url>", lambda: A.parse_agent_spec("llm:openai-compatible:m1@" + url)),
                     ("--agent-opt base_url=", lambda: R.run("llm:openai-compatible:m1", "dev", [record(WET)], out,
                                                             verify="none", seeds=[0], emit=None, dry_run=True,
                                                             agent_options={"base_url": url})),
                     ("HOUSE_AI_LLM_BASE_URL", lambda: R.run("llm:openai-compatible:m1", "dev", [record(WET)], out,
                                                             verify="none", seeds=[0], emit=None, dry_run=True)),
                     ("refusing base_url", lambda: L.OpenAICompatibleProvider("m1", url)))
            for source, call in calls:
                with self.subTest(url=url, source=source), mock.patch.dict(os.environ, {"HOUSE_AI_LLM_BASE_URL": url}):
                    with self.assertRaises(ValueError) as ctx:
                        call()
                    message = str(ctx.exception)
                    self.assertIn(source, message)
                    self.assertIn(rule, message)
                    self.assertIn("the value is not shown", message)
                    self.assertNotIn("NOTREAL", message)
                    self.assertFalse(out.exists())

    def test_a_query_goes_after_the_provider_path(self):
        # regression: /chat/completions (or /v1/messages) was appended after a base URL's query
        self.assertEqual(L.OpenAICompatibleProvider("m1", self.URLS[-1]).url(),
                         "https://res.example.invalid/openai/deployments/d1/chat/completions?api-version=2024-06-01")
        self.assertEqual(L.AnthropicProvider("claude-opus-5-5", "https://gw.example.invalid/anthropic/?api-version=1").url(),
                         "https://gw.example.invalid/anthropic/v1/messages?api-version=1")
        fake = L.FakeTransport(lambda url, headers, body: {
            "choices": [{"message": {"content": json.dumps({"action": "done"})}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
        summary = R.run("llm:openai-compatible:m1@" + self.URLS[-1], "dev", [record(WET)], self.tmp / "res", verify="none",
                        seeds=[0], emit=None, transport=fake, use_cache=False, agent_options={"price_free": True})
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(fake.calls[0]["url"],
                         "https://res.example.invalid/openai/deployments/d1/chat/completions?api-version=2024-06-01")

    def test_a_model_name_that_is_not_plain_is_refused_from_every_source_without_showing_it(self):
        # regression: a model name was refused only when it looked like a URL, so a scheme-less or IP-literal URL rode
        # in it (sent in the request body, recorded in the agent name and the results folder name), and mock took its
        # model from --agent-opt model= unchecked
        for model in ("claude-opus-5-5", "llama3.1:8b", "hf.co/org/model:Q4_K_M", "accounts/fw/models/llama-v3p1-8b-instruct",
                      "us.anthropic.claude-3-5-sonnet-20240620-v1:0", "m" * 128):
            with self.subTest(model=model):
                self.assertEqual(A.check_model(model, "test"), model)
                self.assertEqual(A.parse_agent_spec("llm:anthropic:" + model)[2], model)
        refused = ("m@gw.example.invalid/v1?api-key=NOTREALM1", "m@//u:NOTREALM2@gw", "claude-3-5-sonnet@NOTREALM3",
                   "-NOTREALM4", "NOTREALM5 x", "NOTREALM6" + "x" * 120, "m?NOTREALM7", "NOTREALéM8", "m#NOTREALM9")
        for model in refused:
            out = self.tmp / "r"
            calls = (("the agent spec's model", lambda: A.parse_agent_spec("llm:anthropic:" + model)),
                     ("the agent spec's model", lambda: A.parse_agent_spec("mock:" + model)),
                     ("--agent-opt model=", lambda: R.run("mock", "dev", [record(WET)], out, verify="none", seeds=[0],
                                                          emit=None, dry_run=True, agent_options={"model": model})),
                     ("the model name", lambda: L.LLMAgent(provider="anthropic", model=model,
                                                           transport=L.FakeTransport(_no_network))))
            for source, call in calls:
                with self.subTest(model=model, source=source), self.assertRaises(ValueError) as ctx:
                    call()
                self.assertIn(source, str(ctx.exception))
                self.assertIn("the value is not shown", str(ctx.exception))
                self.assertNotIn("NOTREAL", str(ctx.exception))
                self.assertFalse(out.exists())

    def test_a_known_secret_typed_into_a_plain_input_is_refused_before_writing(self):
        # regression: a key typed as the model (or a run id, or a base URL path) named the results folder; the folder
        # slug cut it and turned "_" into "-", so the scrubber no longer found it there, in run ids, in episode paths
        # or in the leaderboard, and the response cache recorded it as the model
        key = "sk-proj-NOTREAL_c1_Zx9Yw8Vu7T-0123456789"
        cases = (("the agent spec", "llm:openai-compatible:{}@http://127.0.0.1:9/v1".format(key), {}, {}),
                 ("the agent spec", "mock:" + key, {}, {}),
                 ("the agent spec", "llm:openai-compatible:m1@http://127.0.0.1:9/v2/" + key, {}, {}),
                 ("--agent-opt model=", "mock", {"model": key}, {}),
                 ("--agent-opt base_url=", "llm:openai-compatible:m1", {"base_url": "http://127.0.0.1:9/" + key}, {}),
                 ("--run-id", "mock", {}, {"run_id": key + "-dev"}))
        for source, spec, options, filters in cases:
            for mode in ({"dry_run": True}, {"transport": L.FakeTransport(_no_network)}):
                out = self.tmp / "r"
                with self.subTest(spec=spec, options=options, mode=sorted(mode)), \
                        mock.patch.dict(os.environ, {"OPENAI_API_KEY": key}), \
                        mock.patch.object(R, "_results_root", lambda: self.tmp / "results"), \
                        self.assertRaises(ValueError) as ctx:
                    R.run(spec, "dev", [record(WET)], None, verify="none", seeds=[0], emit=None, agent_options=options,
                          **dict(filters, **mode))
                self.assertIn(source, str(ctx.exception))
                self.assertIn("the value is not shown", str(ctx.exception))
                self.assertNotIn("NOTREAL", str(ctx.exception))
                self.assertFalse((self.tmp / "results").exists())
        # an agent used directly never records it as the model in the response cache
        fake = L.FakeTransport(lambda url, headers, body: {
            "choices": [{"message": {"content": json.dumps({"action": "done"})}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": key}):
            agent = L.LLMAgent(provider="openai-compatible", model=key, base_url="http://127.0.0.1:9/v1", transport=fake,
                               cache_dir=self.tmp / "cache", price_free=True)
            agent.reset("go", {}, [])
            agent.act({}, None)
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("NOTREAL", tree_text(self.tmp / "cache"))
        self.assertTrue(list((self.tmp / "cache").rglob("*.json")))

    def test_fallbacks_are_default_or_a_list_of_plain_model_names(self):
        # regression: fallbacks (llm:anthropic) went into the request body unchecked, so a header or a URL with a
        # password in it was sent to the provider and recorded verbatim in every transcript
        for value in ("default", [{"model": "claude-sonnet-4-5"}, {"model": "claude-haiku-4-5"}]):
            with self.subTest(value=value):
                provider = L.AnthropicProvider("claude-opus-5-5", fallbacks=value)
                self.assertEqual(provider.build("s", "t")["fallbacks"], value)
                self.assertIn("anthropic-beta", provider.headers())
        refused = ("NOTREALF0", [{"x-api-key": "NOTREALF1"}], [{"model": "claude-x", "x-api-key": "NOTREALF2"}],
                   [{"model": "m@https://u:NOTREALF3@gw.example.invalid/v1"}], {"model": "NOTREALF4"}, ["NOTREALF5"])
        for value in refused:
            out = self.tmp / "r"
            calls = (("the fallbacks option", lambda: L.AnthropicProvider("claude-opus-5-5", fallbacks=value)),
                     ("--agent-opt fallbacks=", lambda: R.run("llm:anthropic:claude-opus-5-5", "dev", [record(WET)], out,
                                                              verify="none", seeds=[0], emit=None, dry_run=True,
                                                              agent_options={"fallbacks": value})),
                     ("--agent-opt fallbacks=", lambda: R.run("mock", "dev", [record(WET)], out, verify="none", seeds=[0],
                                                              emit=None, agent_options={"fallbacks": value})))
            for source, call in calls:
                with self.subTest(value=value, source=source), self.assertRaises(ValueError) as ctx:
                    call()
                self.assertIn(source, str(ctx.exception))
                self.assertIn("the value is not shown", str(ctx.exception))
                self.assertNotIn("NOTREAL", str(ctx.exception))
                self.assertFalse(out.exists())

    def test_the_scrubber_replaces_every_known_secret_and_its_encodings(self):
        # regression: only the key headers were replaced, and only as sent: no proxy user name, no extra_body value, no
        # percent-encoded form
        import base64
        env = {"OPENAI_API_KEY": "NOTREAL/oa+key=1", "ANTHROPIC_API_KEY": "sk-ant-NOTREAL-an1",
               "HTTPS_PROXY": "http://NOTREALuser:NOTREAL%23pw@proxy.example.invalid:3128"}
        with mock.patch.dict(os.environ, env):
            scrub = L.secret_scrubber({"api_key": "NOTREALeb1", "nested": {"list": ["NOTREALeb2", 3]}, "short": "abcdefg"})
        secrets = ("NOTREAL/oa+key=1", "sk-ant-NOTREAL-an1", "NOTREALuser", "NOTREAL#pw", "NOTREAL%23pw", "NOTREALeb1",
                   "NOTREALeb2", base64.b64encode(b"NOTREALuser:NOTREAL#pw").decode("ascii"))
        for secret in secrets:
            for echo in (secret, json.dumps(secret)[1:-1], json.dumps(secret)[1:-1].replace("/", "\\/"),
                         urllib.parse.quote(secret), urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)):
                with self.subTest(echo=echo):
                    self.assertEqual(scrub("at " + echo + " end"), "at REDACTED end")
        for text in ("abcdefg is under 8 characters", "a plain answer with no secret: https://u@h/?code=7"):
            self.assertEqual(scrub(text), text)

    def test_an_answer_without_a_known_secret_is_recorded_verbatim_and_replayed_from_the_cache(self):
        # regression: answers and requests were rewritten by a guess at credentials in prose (URL user-info, credential
        # names), so a keyless run's note changed between the call, its transcript and the cached replay
        note = "see https://alice@docs.example.invalid/?code=7&password=open // api_key: none, token=public"
        replies = {"done": {"action": "done", "note": note}}

        def handler(url, headers, body):
            return {"choices": [{"message": {"content": json.dumps(replies["done"])}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
        for run_no in (1, 2):
            fake, out = L.FakeTransport(handler), self.tmp / "res{}".format(run_no)
            summary = R.run("llm:openai-compatible:m1@http://127.0.0.1:9/v1", "dev", [record(WET)], out, verify="none",
                            seeds=[0], emit=None, transport=fake, cache_dir=self.tmp / "cache")
            self.assertEqual(summary["status"], "complete")
            self.assertEqual(len(fake.calls), 1 if run_no == 1 else 0)          # the rerun is served from the cache
            transcript = tree_text(out / "transcripts")
            self.assertIn(json.dumps(json.dumps(replies["done"]))[1:-1], transcript)
            self.assertNotIn("REDACTED", transcript)



CANARY_KEY = "NOTREALKEY0123456789abcdefghijklmnopqrstuvwxyz"
SLASH_KEY = "NOTREAL/KEY+abc=def/ghi\"jk"
PROXY_USER, PROXY_PW = "NOTREALPXUSER", "NOTREALPXPW"
MODEL_KEY = "sk-proj-NOTREAL_c1_Zx9Yw8Vu7T-0123456789"     # a key that is also a plain model name ("_" became "-")
GO_KEY = "NOTREAL&KEY<abc>def'0123+456789"                # Go and .NET write & < > (and ' +) as \u00XX in JSON


def _b64(text):
    import base64
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


PROXY_AUTH = "Basic " + _b64(PROXY_USER + ":" + PROXY_PW)
CANARY_ENCODINGS = tuple(_b64(text) for text in (CANARY_KEY, SLASH_KEY, PROXY_USER + ":" + PROXY_PW))


def _go_escaped(text):
    return json.dumps(text)[1:-1].replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _escaped_command(n):
    """A 200 answer whose command JSON spells the key's last characters as \\u escapes: only the parsed command holds
    the key."""
    if n:
        return _answer({"action": "done"})
    tail = "".join("\\u{:04x}".format(ord(c)) for c in CANARY_KEY[-4:])
    return _answer('{"action": "look", "note": "' + CANARY_KEY[:-4] + tail + '"}')


def _raise_past_the_cut(headers, body, n):
    raise RuntimeError("e" * 969 + " key " + headers["authorization"][7:] + " rejected")


def _answer(command, **extra):
    """A 200 openai-compatible answer: command is the reply text (str) or a command (dict)."""
    content = command if isinstance(command, str) else json.dumps(command)
    return 200, json.dumps(dict({"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 10, "completion_tokens": 2}}, **extra))


class _EchoStub(http.server.BaseHTTPRequestHandler):
    """A loopback gateway or proxy for the canary table: it answers with server.answer(headers, body, n), the status
    line of a CONNECT included."""

    def _serve(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        n = len(self.server.calls)
        self.server.calls.append(self.command)
        status, text = self.server.answer({k.lower(): v for k, v in self.headers.items()}, json.loads(raw or b"{}"), n)
        if self.command == "CONNECT":
            self.send_response(status, text)
            self.end_headers()
            return
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_CONNECT = _serve

    def log_message(self, *args):
        pass


ALL_MODES, CALL_MODES = ("dry", "real", "injected"), ("real", "injected")


def _canary_rows():
    """(name, spec, options, env, answer, expected, shows, modes). {gw} is the loopback gateway's base URL, {px} the
    loopback proxy's host:port. expected: "refused" (shows: what its error names), or "ran" (shows: what the results
    hold, the echo replaced). A dry run makes no call, so an echo has no dry row."""
    rows = []
    urls = ("https://u:NOTREALU1@gw.example.invalid/v1", "http:u:NOTREALU2@gw.example.invalid/v1",
            "https://u:pa#NOTREALU3@gw.example.invalid/v1", "https://u:pw%40NOTREALU4.example.invalid/v1",
            "https://NOTREALU5TOKEN/rest@gw.example.invalid/v1", "https://gw.example.invalid/v1?api-key=NOTREALU6",
            "https://gw.example.invalid/v1?pwd=NOTREALU7", "https://gw.example.invalid/v1?password=pa#NOTREALU8",
            "https://gw.example.invalid/v1?api-key=pa&NOTREALU9", "https://gw.example.invalid/v1？api-key=NOTREALU10",
            "https:/\t/u:NOTREALU11@gw.example.invalid/v1", "https://gw.example.invalid/v1?api-\nkey=NOTREALU12",
            "https://u:NOTREALU13＠gw.example.invalid/v1", "https://gw.example.invalid/v1#api-key=NOTREALU14",
            "https://gw.example.invalid/v1?api-version=1&key=NOTREALU15", "http://NOTREALU16:x@127.0.0.1:9/v1")
    for i, url in enumerate(urls):
        rows.append(("url {} in the spec".format(i), "llm:openai-compatible:m1@" + url, {}, {}, None, "refused", "agent spec",
                     ALL_MODES))
        rows.append(("url {} as an option".format(i), "llm:openai-compatible:m1", {"base_url": url}, {}, None, "refused",
                     "--agent-opt base_url=", ALL_MODES))
        rows.append(("url {} in the environment".format(i), "llm:openai-compatible:m1", {}, {"HOUSE_AI_LLM_BASE_URL": url},
                     None, "refused", "HOUSE_AI_LLM_BASE_URL", ALL_MODES))
    for name, spec, options, env, shows in (
            ("anthropic model with a scheme-less URL", "llm:anthropic:m@gw.example.invalid/v1?api-key=NOTREALS1", {}, {},
             "model"),
            ("anthropic model with protocol-relative user-info", "llm:anthropic:m@//u:NOTREALS2@gw", {}, {}, "model"),
            ("an IP-literal URL with an environment base URL", "llm:openai-compatible:m1@127.0.0.1:8000/v1?api_key=NOTREALS3",
             {}, {"HOUSE_AI_LLM_BASE_URL": "http://127.0.0.1:9/v1"}, "base_url"),
            ("a mock model with a query", "mock:m@gw/v1?token=NOTREALS4", {}, {}, "model"),
            ("a mock model option with user-info", "mock", {"model": "m@https://u:NOTREALS5@gw.example.invalid"}, {},
             "--agent-opt model="),
            ("an llm model option", "llm:openai-compatible:m1@{gw}", {"model": "m@NOTREALS6"}, {}, "--agent-opt model="),
            ("a Vertex-style model@version", "llm:anthropic:claude-3-5-sonnet@NOTREALS7", {}, {}, "model"),
            ("a mistyped spec with user-info", "llm-openai-compatible:m1@https://u:NOTREALS8@gw.example.invalid/v1", {}, {},
             "not shown"),
            ("a key typed as the spec", "hf_NOTREALS9abcdefghijklmnopqrstuvwxyz", {}, {}, "not shown"),
            ("a key typed as the provider", "llm:sk-NOTREALS10abcdef0123456789:x", {}, {}, "not shown"),
            ("an extra_body PowerShell 5.1 turned into a string", "llm:openai-compatible:m1@{gw}",
             {"extra_body": "{api_key: NOTREALS11}"}, {}, "extra_body"),
            ("a key typed as the model", "llm:openai-compatible:" + MODEL_KEY + "@{gw}", {}, {"OPENAI_API_KEY": MODEL_KEY},
             "agent spec"),
            ("a key typed as a mock model", "mock:" + MODEL_KEY, {}, {"OPENAI_API_KEY": MODEL_KEY}, "agent spec"),
            ("a key typed as the model option", "llm:openai-compatible:m1@{gw}", {"model": MODEL_KEY},
             {"OPENAI_API_KEY": MODEL_KEY}, "--agent-opt model="),
            ("a known option holding a list", "llm:openai-compatible:m1@{gw}", {"fallbacks": [{"x-api-key": "NOTREALO3"}]},
             {}, "fallbacks"),
            ("anthropic fallbacks holding a header", "llm:anthropic:claude-opus-5-5",
             {"base_url": "{gw}", "fallbacks": [{"x-api-key": "NOTREALS12"}]}, {"ANTHROPIC_API_KEY": CANARY_KEY}, "fallbacks"),
            ("an anthropic fallback model holding a URL", "llm:anthropic:claude-opus-5-5",
             {"base_url": "{gw}", "fallbacks": [{"model": "m@https://u:NOTREALS13@gw.example.invalid/v1"}]},
             {"ANTHROPIC_API_KEY": CANARY_KEY}, "fallbacks")):
        rows.append((name, spec, options, env, None, "refused", shows, ALL_MODES))

    def done(headers, body, n):
        return _answer({"action": "done"})
    for name, options, shows in (
            ("an unknown option", {"headers": "Authorization: Bearer NOTREALO1"}, '"headers": "<not recorded>"'),
            ("an unknown option named pw", {"pw": "NOTREALO2"}, '"pw": "<not recorded>"'),
            ("extra_body credentials", {"extra_body": {"accessToken": "NOTREALO4xyz", "metadata": {"privateKey": "NOTREALO5"}}},
             '"accessToken": "<not recorded>"')):
        rows.append((name, "llm:openai-compatible:m1@{gw}", options, {}, done, "ran", shows, ALL_MODES))
    keyed = {"OPENAI_API_KEY": CANARY_KEY}
    retry = {"max_retries": 1, "backoff_base": 0.0}
    echoes = (
        ("a 401 that echoes the key", keyed, {}, lambda h, b, n: (401, json.dumps({"error": "bad key " + h["authorization"]})),
         "bad key Bearer REDACTED"),
        ("a retried 503 that echoes the key", keyed, {}, lambda h, b, n: (503, "busy; key " + h["authorization"][7:]),
         "busy; key REDACTED"),
        ("a 401 that echoes the key JSON-escaped", {"OPENAI_API_KEY": SLASH_KEY}, {},
         lambda h, b, n: (401, '{"error": "bad key ' + json.dumps(h["authorization"][7:])[1:-1].replace("/", "\\/") + '"}'),
         "bad key REDACTED"),
        ("a 401 that echoes the key percent-encoded", {"OPENAI_API_KEY": SLASH_KEY}, {},
         lambda h, b, n: (401, "bad key " + urllib.parse.quote(h["authorization"][7:], safe="")), "bad key REDACTED"),
        ("a 401 that echoes the key across the 500-character cut", keyed, {},
         lambda h, b, n: (401, "e" * 480 + h["authorization"][7:] + " is not valid"), "e" * 480 + "REDACTED"),
        ("a 503 that echoes the key across the 300-character cut", keyed, {},
         lambda h, b, n: (503, "e" * 280 + h["authorization"][7:] + " is not valid"), "e" * 280 + "REDACTED"),
        ("a 200 that echoes the key in a debug field", keyed, {},
         lambda h, b, n: _answer({"action": "done"}, debug={"auth": h["authorization"]}), '"auth": "Bearer REDACTED"'),
        ("a 200 unusable reply that quotes the key", keyed, {},
         lambda h, b, n: _answer("gateway notice: request from key " + CANARY_KEY if n == 0 else {"action": "done"}),
         "request from key REDACTED"),
        ("a 200 memory note that quotes the key", keyed, {},
         lambda h, b, n: _answer({"action": "look", "note": "key " + CANARY_KEY} if n == 0 else {"action": "done"}),
         "key REDACTED"),
        ("a 200 model field that echoes the key", keyed, {},
         lambda h, b, n: _answer({"action": "done"}, model="gpt-x/" + CANARY_KEY), "gpt-x/REDACTED"),
        ("a 400 that echoes extra_body", {}, {"extra_body": {"api_key": "NOTREALEB0123"}},
         lambda h, b, n: (400, json.dumps({"error": "invalid request", "api_key": b.get("api_key")})),
         '\\"api_key\\": \\"REDACTED\\"'),
        ("a retried 503 that echoes extra_body", {}, {"extra_body": {"api_key": "NOTREALEB0123"}},
         lambda h, b, n: (503, "busy: api_key=" + b.get("api_key")), "api_key=REDACTED"),
        ("a 401 that echoes the key Go-escaped", {"OPENAI_API_KEY": GO_KEY}, {},
         lambda h, b, n: (401, '{"error": "bad key ' + _go_escaped(h["authorization"]) + '"}'), "bad key Bearer REDACTED"),
        ("a 400 that echoes extra_body Go-escaped", {}, {"extra_body": {"api_key": "NOTREALg1&tok<en>42"}},
         lambda h, b, n: (400, '{"error": "invalid field", "got": "' + _go_escaped(b.get("api_key")) + '"}'),
         '\\"got\\": \\"REDACTED\\"'),
        ("a 200 command that spells the key with JSON escapes", keyed, {}, lambda h, b, n: _escaped_command(n),
         '"action": "done"'),
        ("an anthropic 401 that echoes x-api-key", {"ANTHROPIC_API_KEY": CANARY_KEY}, {"base_url": "{gw}"},
         lambda h, b, n: (401, json.dumps({"error": {"message": "invalid x-api-key " + h["x-api-key"]}})),
         "invalid x-api-key REDACTED"))
    for name, env, options, answer, shows in echoes:
        spec = "llm:anthropic:claude-opus-5-5" if "anthropic" in name else "llm:openai-compatible:m1@{gw}"
        rows.append((name, spec, dict(retry, **options), env, answer, "ran", shows, CALL_MODES))
    rows.append(("an injected transport error that quotes the key past the 1000-character cut",
                 "llm:openai-compatible:m1@{gw}", retry, keyed, _raise_past_the_cut, "ran", "RuntimeError: " + "e" * 40,
                 ("injected",)))
    proxied = {"HTTP_PROXY": "http://{}:{}@{{px}}".format(PROXY_USER, PROXY_PW),
               "HTTPS_PROXY": "http://{}:{}@{{px}}".format(PROXY_USER, PROXY_PW)}
    for name, scheme, answer, shows in (
            ("a proxy 407 that echoes Proxy-Authorization", "http",
             lambda h, b, n: (407, "bad Proxy-Authorization: " + h["proxy-authorization"]), "Basic REDACTED"),
            ("a retried proxy 502 that echoes it", "http",
             lambda h, b, n: (502, "upstream refused; you sent " + h["proxy-authorization"]), "Basic REDACTED"),
            ("a proxy 407 that names its user", "http", lambda h, b, n: (407, "auth failed for " + PROXY_USER),
             "auth failed for REDACTED"),
            ("a CONNECT 407 whose reason echoes Proxy-Authorization", "https",
             lambda h, b, n: (407, "bad " + h["proxy-authorization"]), "Basic REDACTED"),
            ("a CONNECT 407 whose reason names its user", "https", lambda h, b, n: (407, "auth failed for " + PROXY_USER),
             "auth failed for REDACTED")):
        rows.append((name, "llm:openai-compatible:m1@{}://gw.example.invalid/v1".format(scheme),
                     dict(retry, price_free=True), proxied, answer, "ran", shows, CALL_MODES))
    return rows


class TestSecretCanaries(Temp):
    """Every leaking form found so far, as a table: each input source (agent spec, option, environment) in a real run
    (the real transport against loopback stubs, every other connection refused), a run with an injected transport and
    a dry run, and each echo (provider errors, proxy answers, 200 answers). Afterwards no file under the results
    folder, no folder name, no response cache, stdout, stderr or exception holds a NOTREAL canary or its base64 form."""

    def setUp(self):
        super().setUp()
        self.servers = {}
        for role in ("gw", "px"):
            server = http.server.HTTPServer(("127.0.0.1", 0), _EchoStub)
            server.calls, server.answer = [], None
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.servers[role] = server
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def fill(self, value, real):
        if isinstance(value, dict):
            return {k: self.fill(v, real) for k, v in value.items()}
        if not isinstance(value, str):
            return value
        gw = "http://127.0.0.1:{}/v1".format(self.servers["gw"].server_address[1]) if real else "http://127.0.0.1:9/v1"
        px = "127.0.0.1:{}".format(self.servers["px"].server_address[1]) if real else "127.0.0.1:9"
        return value.replace("{gw}", gw).replace("{px}", px)

    def run_row(self, root, row, mode):
        name, spec, options, env, answer, expected, shows, _ = row
        real = mode == "real"
        spec, options, env = self.fill(spec, real), self.fill(options, real), self.fill(env, real)
        printed, errors, attempts, raised, summary, code = io.StringIO(), io.StringIO(), [], "", None, None
        for server in self.servers.values():
            server.calls, server.answer = [], answer
        injected = []

        def handler(url, headers, body):
            headers = dict(headers, **({"proxy-authorization": PROXY_AUTH} if "HTTP_PROXY" in env else {}))
            injected.append(url)
            status, text = answer(headers, body, len(injected) - 1)
            if url.startswith("https://") and "HTTPS_PROXY" in env:
                raise L.TransportError("URLError: Tunnel connection failed: {} {}".format(status, text))
            if status != 200:
                raise L.HTTPStatusError(status, text)
            return json.loads(text)

        def connect(address, *rest, **kwargs):          # loopback only: every other connection is refused and recorded
            attempts.append(address[0])
            if address[0] != "127.0.0.1":
                raise OSError("offline test: connection refused")
            return _SAVED["create_connection"](address, *rest, **kwargs)
        argv = ["--run-agent", spec, "--split", "dev", "--ids", WET, "--seeds", "0", "--allow-unverified"]
        for key, value in sorted(options.items()):
            argv += ["--agent-opt", "{}={}".format(key, value if isinstance(value, str) else json.dumps(value))]
        network = {"HOUSE_AI_FORBID_NETWORK": "0"} if real else {}
        with mock.patch.dict(os.environ, dict(env, **network)), mock.patch.object(R, "_results_root", lambda: root / "results"), \
                mock.patch.object(socket, "create_connection", connect), redirect_stdout(printed), redirect_stderr(errors):
            for variable in ("NO_PROXY", "no_proxy"):
                os.environ.pop(variable, None)
            try:
                if mode == "injected":
                    summary = R.run(spec, "dev", [record(WET)], None, verify="none", seeds=[0], emit=print,
                                    transport=L.FakeTransport(handler), cache_dir=root / "cache", agent_options=options)
                else:
                    code = R.main(argv + (["--dry-run"] if mode == "dry" else ["--allow-network"]))
            except Exception as exc:  # noqa: BLE001
                raised = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        files = sorted(p for p in root.rglob("*"))
        text = "\n".join([printed.getvalue(), errors.getvalue(), raised, json.dumps(summary, default=str)]
                         + [str(p.relative_to(root)) for p in files]
                         + [p.read_text(encoding="utf-8", errors="replace") for p in files if p.is_file()]
                         + [json.dumps(replays.read(p), default=str) for p in files if p.name.endswith(".replay.json")])
        self.assertNotIn("NOTREAL", text)
        for form in CANARY_ENCODINGS:
            self.assertNotIn(form, text)
        if expected == "refused":
            self.assertTrue(raised or code == 2, "not refused")
            self.assertIn(shows, raised + errors.getvalue())
            self.assertFalse((root / "results").exists())
            self.assertEqual(attempts, [])
        else:
            self.assertFalse(raised)
            self.assertIn(code, (None, 0, 1))
            self.assertTrue(set(attempts) <= {"127.0.0.1"}, attempts)
            if mode != "dry":
                self.assertIn(shows, text)
                self.assertTrue(injected if mode == "injected" else sum(len(s.calls) for s in self.servers.values()))

    def test_no_canary_reaches_results_folder_names_cache_or_output(self):
        for row in _canary_rows():
            for mode in row[7]:
                root = Path(tempfile.mkdtemp(dir=str(self.tmp)))
                with self.subTest(row=row[0], mode=mode):
                    self.run_row(root, row, mode)

    def test_a_command_line_never_shows_the_arguments_it_rejects(self):
        # regression: --run-agent=<spec> (argparse's own = form) was not seen as an evaluation flag, so the top-level
        # parser rejected it and printed the whole spec, password included; argparse quotes every argument it rejects
        # (a mistyped flag and the value after it, a bad choice), and that value can be a key
        from house_sim import cli as top
        url = "llm:openai-compatible:m1@https://u:NOTREALC1@gw.example.invalid/v1"
        for argv, shows in ((["--run-agent=" + url, "--dry-run"], "agent spec"),
                            (["--run-agnet", url], "unrecognized arguments"),
                            (["--run-agent", "mock", "--api-key", CANARY_KEY, "--dry-run"], "unrecognized arguments"),
                            (["--run-agent", "mock", "--split", "NOTREALC2", "--dry-run"], "argument --split: invalid choice"),
                            (["--run-agent", "mock", "--seeds", "NOTREALC3", "--dry-run"], "argument --seeds: invalid int"),
                            (["--run-ag=" + url, "--dry-run"], "unrecognized arguments"),
                            (["--leaderboard", "missing_run", "--token=NOTREALC4"], "unrecognized arguments"),
                            (["--seed", "NOTREALC5"], "argument --seed: invalid int")):
            printed, errors, code = io.StringIO(), io.StringIO(), None
            with self.subTest(argv=argv), mock.patch.dict(os.environ, {"OPENAI_API_KEY": CANARY_KEY}), \
                    mock.patch.object(R, "_results_root", lambda: self.tmp / "results"), \
                    redirect_stdout(printed), redirect_stderr(errors):
                try:
                    code = top.main(argv)
                except SystemExit as exc:
                    code = exc.code
            with self.subTest(argv=argv):
                self.assertEqual(code, 2)
                self.assertIn(shows, errors.getvalue())
                self.assertNotIn("NOTREAL", printed.getvalue() + errors.getvalue())
                self.assertFalse((self.tmp / "results").exists())


if __name__ == "__main__":
    unittest.main()
