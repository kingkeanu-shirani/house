"""The interactive prompt's lines and --check on a file (house_sim/cli.py)."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import cli
from house_sim.kernel.errors import SpecError


class CommandLineTests(unittest.TestCase):
    def test_free_text_may_hold_an_unpaired_apostrophe_or_quote(self):
        for line, command in (
                ("speak I'm done", {"action": "speak", "text": "I'm done"}),
                ("explain It's hot, don't touch", {"action": "explain", "text": "It's hot, don't touch"}),
                ('announce The 6" shelf is full', {"action": "announce", "text": 'The 6" shelf is full'}),
                ("ask resident_1 what's wrong", {"action": "ask", "target": "resident_1", "topic": "what's wrong"}),
                ("ask resident_1 'which one'", {"action": "ask", "target": "resident_1", "topic": "which one"}),
                ("ask \"Riley Smith\" what's up", {"action": "ask", "target": "Riley Smith", "topic": "what's up"}),
                ("ask resident_1 'red' or 'blue'",
                 {"action": "ask", "target": "resident_1", "topic": "'red' or 'blue'"}),
                ("ask 'Riley Smith'", {"action": "ask", "target": "Riley Smith", "destination": ""}),
                ("speak", {"action": "speak", "text": ""}),
                ('{"action": "speak", "text": "I\'m done"}', {"action": "speak", "text": "I'm done"})):
            self.assertEqual(cli.command_of(line), command, line)

    def test_the_other_verbs_read_words_and_quotes_as_before(self):
        for line, command in (
                ("wait", {"action": "wait", "seconds": 1}), ("wait 30", {"action": "wait", "seconds": 30}),
                ("place cup_1 'the table'", {"action": "place", "target": "cup_1", "destination": "the table"}),
                ("ask resident_1", {"action": "ask", "target": "resident_1", "destination": ""}),
                ("look", {"action": "look", "target": "", "destination": ""})):
            self.assertEqual(cli.command_of(line), command, line)
        for line in ("place 'cup_1", "place a b c"):
            with self.assertRaises(ValueError):
                cli.command_of(line)

    def test_the_prompt_sends_free_text_with_an_apostrophe(self):
        sent = []

        class Env:
            def observe(self):
                return {"instruction": "x"}

            def step(self, **command):
                sent.append(command)
                return {"message": "ok", "observation": {}, "evaluation": {"success": False}}
        lines = iter(["speak I'm done", "say what's 'this", "quit"])
        with mock.patch.object(cli, "show", lambda obs: None), \
                mock.patch("builtins.input", lambda prompt: next(lines)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            cli.interactive(Env())
        self.assertEqual(sent[0], {"action": "speak", "text": "I'm done"})
        self.assertNotIn("No closing quotation", out.getvalue())

    def prompt(self, *typed, broken=()):
        """What the prompt prints for these lines, and the paths it saved to; saving to one of `broken` fails."""
        saved = []

        class Env:
            def observe(self):
                return {"instruction": "x"}

            def save(self, path):
                if path in broken:
                    raise FileNotFoundError(2, "No such file or directory", path)
                saved.append(path)
            save_replay = save
        lines = iter(typed + ("goal", "quit"))
        with mock.patch.object(cli, "show", lambda obs: None), \
                mock.patch("builtins.input", lambda prompt: next(lines)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            cli.interactive(Env())
        return out.getvalue(), saved

    def test_a_failed_save_is_reported_and_the_session_goes_on(self):
        for verb in ("save", "replay_log"):
            text, saved = self.prompt(verb + " nodir/st.json", verb + " st.json", broken=("nodir/st.json",))
            self.assertIn("Invalid command: [Errno 2] No such file or directory", text)
            self.assertEqual(saved, ["st.json"])
            self.assertTrue(text.endswith("Saved: st.json\nx\n"), text)

    def test_a_closed_output_ends_the_prompt(self):
        with mock.patch("builtins.print", side_effect=BrokenPipeError), self.assertRaises(BrokenPipeError):
            self.prompt("save st.json")

    def test_a_path_is_taken_as_typed(self):
        for typed, path in (("C:\\new\\st.json", "C:\\new\\st.json"),
                            ('"C:\\my home\\st.json"', "C:\\my home\\st.json"),
                            ("'a b.json'", "a b.json"), ("my home/st.json", "my home/st.json"),
                            ("it's.json", "it's.json"), ("  st.json ", "st.json")):
            for verb in ("save", "replay_log"):
                self.assertEqual(self.prompt(verb + " " + typed)[1], [path], typed)


class HeadlessTests(unittest.TestCase):
    def test_actions_on_stdin_are_utf8_like_those_of_a_file(self):
        """On Windows a pipe was read in the ANSI code page: the words arrived as other words."""
        line = json.dumps({"action": "speak", "text": "Caf\u00e9 is ready"}, ensure_ascii=False).encode("utf-8")
        env = dict(os.environ, PYTHONIOENCODING="cp1252")       # what a Windows pipe gives, on every platform
        run = subprocess.run([sys.executable, "-m", "house_sim", "--rooms", "5", "--headless", "-"], input=line + b"\n",
                             capture_output=True, cwd=str(cli.ROOT), env=env)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Caf\u00e9 is ready", json.loads(run.stdout.decode("utf-8"))["message"])

    def test_a_line_nested_too_deep_is_one_bad_line(self):
        """It ended the channel: no reply to that line nor to any after it."""
        deep = '{"action": "look", "x": ' + "[" * 100000
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            commands = Path(folder) / "commands.jsonl"
            commands.write_text(deep + '\n{"action": "look"}\n', encoding="utf-8")
            self.assertEqual(cli.main(["--rooms", "5", "--headless", str(commands)]), 0)
        first, second = (json.loads(line) for line in out.getvalue().splitlines())
        self.assertFalse(first["ok"])
        self.assertTrue(first["message"].startswith("Line 1: "))
        self.assertTrue(second["ok"])
        with self.assertRaises(ValueError):
            cli.command_of(deep)


class LayoutOptionTests(unittest.TestCase):
    def export(self, *options):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            path = Path(folder) / "house.json"
            self.assertEqual(cli.main(list(options) + ["--export", str(path)]), 0)
            return json.loads(path.read_text(encoding="utf-8"))

    def test_the_floors_asked_for_are_built(self):
        """A generated house ignored --floors."""
        for floors in (1, 3):
            house = self.export("--dwelling", "house", "--floors", str(floors), "--seed", "3")
            self.assertEqual(house["metadata"]["floors"], floors)
        rooms = self.export("--rooms", "4")["rooms"]
        self.assertEqual({room["floor"] for room in rooms.values()}, {0})
        rooms = self.export("--rooms", "4", "--floors", "2")["rooms"]
        self.assertEqual({room["floor"] for room in rooms.values()}, {0, 1})

    def test_a_layout_option_that_cannot_be_met_is_refused(self):
        for options, why in ((["--rooms", "0"], "rooms >= 1"), (["--floors", "0"], "floors must be"),
                             (["--rooms", "4", "--floors", "0"], "floors <= rooms"), (["--outdoors"], "--rooms")):
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                self.export(*options)
            self.assertEqual(stop.exception.code, 2, options)
            self.assertIn(why, err.getvalue())


class InputFileTests(unittest.TestCase):
    def refused(self, argv):
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch("builtins.input", side_effect=EOFError), self.assertRaises(SystemExit) as stop:
            cli.main(argv)
        self.assertEqual(stop.exception.code, 2, argv)
        return err.getvalue().split("error: ")[1]

    def test_json_of_the_wrong_shape_is_refused_in_one_line(self):
        """A traceback, or only `error: 'world'`; and null as a house opened a generated one."""
        house, task = {"world": None, "task": {"success": []}}, {"world": {}, "task": 5}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.json"
            for options, values in ((["--check"], (5, [1], {"specs": {"a": 1}}, {"specs": [1]})),
                                    (["--ids", "T-x-01", "--draft-hardening"], (5, [1], {"specs": {"a": 1}})),
                                    (["--scenario"], ([], {}, 5, None, {"world": {}}, house, task)),
                                    (["--house"], ([], {}, 5, None)),
                                    (["--load-state"], ([], {}, 5, None, {"payload": 5}))):
                for value in values:
                    with self.subTest(option=options[-1], value=value):
                        path.write_text(json.dumps(value), encoding="utf-8")
                        self.assertRegex(self.refused(options + [str(path)]), r"\A\S+ .*\n\Z")

    def test_zero_is_a_number_that_was_given(self):
        """--rooms 0 opened a generated house of 16 rooms, --heldout 0 checked the usual number of seeds."""
        self.assertIn("rooms >= 1", self.refused(["--rooms", "0"]))
        self.assertIn("--heldout >= 1", self.refused(["--check", "x.json", "--heldout", "0"]))


class QuickStartTests(unittest.TestCase):
    def test_the_cost_it_shows_is_what_the_dry_run_says(self):
        """It was a quarter too low. Within 10 %, so that a small change of the prompt needs no new example."""
        total = re.compile(r"TOTAL: .*?~(\d+) input tokens.*expected ~\$([\d.]+), worst case \$([\d.]+)")
        page = total.search((cli.ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8"))
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["bench", "--agent", "llm:anthropic", "--dry-run"]), 0)
        for shown, now in zip(page.groups(), total.search(out.getvalue()).groups()):
            self.assertLess(abs(float(shown) - float(now)), 0.1 * float(now), (page.group(), now))


    def test_a_session_shows_what_each_step_gives_whoever_saved_the_state(self):
        from house_sim.kernel.engine import HouseEnv
        env = HouseEnv(seed=0, trace=False, observe_on_step=False)
        env.judge_steps = False
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            state, commands = Path(folder) / "state.json", Path(folder) / "commands.jsonl"
            env.save(state)
            commands.write_text('{"action": "wait"}\n', encoding="utf-8")
            cli.main(["--load-state", str(state), "--headless", str(commands)])
        result = json.loads(out.getvalue())
        self.assertTrue(result["observation"])
        self.assertIn("evaluation", result)


class WrongFileTests(unittest.TestCase):
    def test_a_file_of_another_kind_is_said_to_be_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "file.json"
            for option, message in (("--load-state", "Not a saved state"), ("--scenario", "Not a scenario")):
                for text in ("[]", "{}", '"state"', '{"payload": [], "world": {}}'):
                    path.write_text(text, encoding="utf-8")
                    with self.subTest(option, text=text), contextlib.redirect_stderr(io.StringIO()) as said:
                        with self.assertRaises(SystemExit):
                            cli.main([option, str(path), "--headless", str(path)])
                        self.assertIn(message, said.getvalue())

    def test_a_malformed_house_is_refused_in_words(self):
        """People, pets and connections were not looked at: a traceback instead of a message."""
        def broken(change):
            house = {"schema_version": 2, "start_room": "hall", "entities": {"cup": {"location": "hall"}},
                     "rooms": {"hall": {"exits": ["den"]}, "den": {"exits": ["hall"]}}}
            change(house)
            return json.dumps(house)

        cases = [(lambda h, g=group, v=value: h.update({g: v}), group + " must be an object")
                 for group in ("connections", "people", "pets", "robot", "clock", "utilities", "weather", "household")
                 for value in (["x"], "x", 5)]
        cases += [(lambda h, g=group: h.update({g: {"bob": "x"}}), "bob must be an object")
                  for group in ("connections", "people", "pets")]
        cases += [(lambda h: h["rooms"].update(den=5), "den must be an object"),
                  (lambda h: h["entities"].update(cup={"location": "zed"}, zed=5), "zed must be an object"),
                  (lambda h: h["rooms"]["hall"].update(size_m=[float("inf"), 2]), "hall.size_m must be positive")]
        with tempfile.TemporaryDirectory() as folder:
            path, wait = Path(folder) / "house.json", Path(folder) / "wait.jsonl"
            wait.write_text('{"action": "wait"}\n', encoding="utf-8")
            for change, message in cases:
                path.write_text(broken(change), encoding="utf-8")
                with self.subTest(path.read_text(encoding="utf-8")), contextlib.redirect_stderr(io.StringIO()) as said:
                    with self.assertRaises(SystemExit):
                        cli.main(["--house", str(path), "--headless", str(wait)])
                    self.assertIn(message, said.getvalue())
            path.write_text(broken(lambda h: h.update(connections=None, robot=None)), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["--house", str(path), "--headless", str(wait)])


class CheckFileTests(unittest.TestCase):
    def test_a_file_without_specs_is_no_pass(self):
        """A misspelt "specs" key verified nothing and exited 0."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.json"
            for data in ({"spec": [{"catalog_id": "T-x"}]}, {"specs": []}, []):
                path.write_text(json.dumps(data), encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.check_file(str(path)), 1, data)
                self.assertIn("No specs", out.getvalue())

    def test_a_file_that_holds_no_spec_objects_is_named_with_the_item(self):
        """--compile and --check stopped with a TypeError or an AttributeError."""
        from house_sim.compiler import build_records
        good = {"catalog_id": "T-good-01"}
        for data, words in ((3, "no list"), ({"specs": None}, "no list"), ({"specs": [good, "a"]}, r"specs\[1\]"),
                            ([5], r"specs\[0\]"), ({"specs": [{"title": "x"}]}, r"specs\[0\]"),
                            ({"specs": [good, good, {"catalog_id": ["T-x"]}]}, r"specs\[2\]")):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "tasks" / "authored" / "broken.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(SpecError, r"broken\.json.*" + words):
                    build_records(Path(folder), [])
                for argv in (["--check", str(path)], ["--draft-hardening", str(path), "--ids", "T-good-01"]):
                    with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                        cli.main(argv)
                    self.assertEqual(stop.exception.code, 2, data)
                    self.assertRegex(err.getvalue(), r"broken\.json.*" + words)

    def test_the_folder_of_the_json_output_is_made_before_the_work(self):
        """The finished verification was thrown away: no verdict, no file."""
        with tempfile.TemporaryDirectory() as folder:
            path, out = Path(folder) / "x.json", Path(folder) / "new" / "sub" / "o.json"
            path.write_text(json.dumps([{"catalog_id": "T-x-01"}]), encoding="utf-8")

            def verified(specs, **options):
                self.assertTrue(out.parent.is_dir())
                self.assertFalse(out.exists())      # a stopped run leaves an old file as it was
                return [{"catalog_id": "T-x-01", "passed": True}]
            with mock.patch("house_sim.tasks.verify.verify_many", verified), \
                    contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(cli.check_file(str(path), json_out=str(out)), 0)
            self.assertIn("PASS T-x-01", shown.getvalue())
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["catalog_id"], "T-x-01")

    def test_a_misspelt_id_is_refused_before_anything_runs(self):
        """It was dropped without a word, and the rest passed."""
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch("house_sim.tasks.verify.verify_many", side_effect=AssertionError("must not run")), \
                mock.patch("house_sim.tasks.verify.draft_hardening", side_effect=AssertionError("must not run")), \
                mock.patch("house_sim.tasks.legacy_ledger.compile_spec", side_effect=AssertionError("must not run")):
            path = Path(folder) / "x.json"
            path.write_text(json.dumps({"specs": [{"catalog_id": "T-good-01"}]}), encoding="utf-8")
            for argv in (["--check", str(path), "--ids", "T-good-01", "T-typo-01"],
                         ["--draft-hardening", str(path), "--ids", "T-good-01", "T-typo-01"],
                         ["--compile-envelopes", "--ids", "T-typo-01"]):
                with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                    cli.main(argv)
                self.assertEqual(stop.exception.code, 2)
                self.assertRegex(err.getvalue(), r"no .*spec with this id.*: T-typo-01\n")


if __name__ == "__main__":
    unittest.main()
