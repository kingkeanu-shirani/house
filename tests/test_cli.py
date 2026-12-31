"""The interactive prompt's lines and --check on a file (house_sim/cli.py)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import cli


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


if __name__ == "__main__":
    unittest.main()
