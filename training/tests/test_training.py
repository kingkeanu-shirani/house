"""The trainers with tiny random models on the CPU (docs/TRAINING.md "Tests"): needs training/requirements.txt.

    python -m unittest discover training/tests
"""
import contextlib
import copy
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import evaluate  # noqa: E402
import tiny  # noqa: E402
import torch  # noqa: E402
import toy  # noqa: E402
import train_grpo  # noqa: E402
import train_sft  # noqa: E402
from house_sim.rl.pool import house_of  # noqa: E402
from house_sim.rl.tasks import HELD_OUT, load_splits  # noqa: E402
from model_io import Policy  # noqa: E402
from transformers import AutoConfig, AutoModelForCausalLM  # noqa: E402

TALKS = [[{"role": "user", "content": "hi"}],
         [{"role": "system", "content": "be brief"}, {"role": "user", "content": "x" * 90}]]


def setUpModule():
    global FOLDER, MODEL
    FOLDER = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(FOLDER.cleanup)
    MODEL = str(Path(FOLDER.name) / "tiny")
    tiny.build(MODEL, tiny.qwen())


def changed(policy, size=0.3):
    """The policy with LoRA weights that do something (new ones change nothing)."""
    with torch.no_grad():
        for weight in policy.weights.values():
            weight += size * torch.randn_like(weight)
    return policy


def toy_options(name, *options):
    """To write only letters the policy has to go far from a random start, so the KL limits are off unless given."""
    return ["--model", MODEL, "--out", str(Path(FOLDER.name) / name), "--max-new-tokens", "8", "--lr", "0.002",
            "--lora-rank", "8", "--minibatches", "2", "--kl-coef", "0.01", "--stop-kl", "100", *options]


def toy_run(name, *options, pool=None):
    """train_grpo on the toy pool -> the lines of its log."""
    argv = toy_options(name, "--rows", "none", *options)
    with contextlib.redirect_stdout(io.StringIO()):
        train_grpo.train(train_grpo.options(argv), toy.ROWS, toy.ToyPool() if pool is None else pool)
    return [json.loads(line) for line in (Path(FOLDER.name) / name / "log.jsonl").read_text().splitlines()]


class TestPolicy(unittest.TestCase):
    def test_the_log_probabilities_are_those_the_tokens_were_drawn_from(self):
        policy = changed(Policy(MODEL, 4))      # its generation config asks for top-k, top-p and a repetition penalty
        for temperature in (1.0, 0.5):
            torch.manual_seed(1)
            for reply in policy.reply(TALKS, temperature, 24):          # one batch of prompts of two lengths
                policy.model.train()            # its config asks for dropout
                logp = policy.logprobs(reply.prompt, reply.tokens, temperature)
                again = logp.gather(1, torch.tensor(reply.tokens)[:, None])[:, 0]
                self.assertEqual(len(reply.tokens), len(reply.logps))
                self.assertLess((again - torch.tensor(reply.logps)).abs().max().item(), 1e-4)

    def test_a_reply_ends_with_its_first_end_token_whatever_its_text_would_encode_to(self):
        policy = Policy(MODEL, 4)
        torch.manual_seed(0)
        replies = [reply for _ in range(30) for reply in policy.reply(TALKS, 1.0, 64)]
        ended = [reply for reply in replies if reply.tokens[-1] in policy.stops]
        self.assertTrue(ended and len(ended) < len(replies))
        for reply in replies:
            self.assertFalse(policy.stops & set(reply.tokens[:-1]))
            self.assertEqual(len(reply.tokens) < 64 or reply in ended, reply in ended)
        self.assertEqual({policy.tok.decode([t]) for t in policy.stops}, {"<|end|>", "<|im_end|>"})
        self.assertEqual(policy.tok.decode([policy.end]), "<|im_end|>")

    def test_a_model_is_taken_as_it_is_or_refused(self):
        policy = Policy(MODEL)
        self.assertTrue(policy.tok.decode(policy.prompt(TALKS[0])).endswith("assistant\n<think>\n\n</think>\n\n"))
        with self.assertRaisesRegex(ValueError, "context"):
            policy.prompt([{"role": "user", "content": "x" * 20000}]) and policy.reply(
                [[{"role": "user", "content": "x" * 20000}]], 1.0, 4)
        always = str(Path(FOLDER.name) / "always")
        tiny.build(always, tiny.qwen(), template=tiny.TEMPLATE.replace("enable_thinking is defined", "false"))
        with self.assertRaisesRegex(SystemExit, "thinking"):
            Policy(always).prompt(TALKS[0])
        plain = str(Path(FOLDER.name) / "plain")
        tiny.build(plain, tiny.qwen(), template=None)
        with self.assertRaisesRegex(SystemExit, "no chat template"):
            Policy(plain)
        with self.assertRaisesRegex(SystemExit, "no such folder"):
            Policy("some-org/some-model")
        if not torch.cuda.is_available():
            with self.assertRaisesRegex(SystemExit, "bitsandbytes"):
                Policy(MODEL, 4, four_bit=True)

    def test_lora_finds_the_layers_of_other_families(self):
        from transformers import GPT2Config, LlamaConfig, Phi3Config
        shape = dict(hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=4,
                     pad_token_id=None)
        for name, config, per_layer in (("llama", LlamaConfig(num_key_value_heads=2, **shape), 7),
                                        ("phi3", Phi3Config(**shape), 4),
                                        ("gpt2", GPT2Config(n_embd=32, n_layer=2, n_head=4), 4)):
            with self.subTest(name):
                path = str(Path(FOLDER.name) / name)
                tiny.build(path, config)
                policy = Policy(path, 4)
                self.assertEqual(len(policy.weights), 2 * 2 * per_layer)        # A and B of every linear layer
                self.assertFalse([key for key in policy.weights if "lm_head" in key])
                reply = changed(policy).reply(TALKS[:1], 1.0, 8)[0]
                logp = policy.logprobs(reply.prompt, reply.tokens).gather(1, torch.tensor(reply.tokens)[:, None])[:, 0]
                self.assertLess((logp - torch.tensor(reply.logps)).abs().max().item(), 1e-4)

    def test_the_saved_model_is_the_trained_one(self):
        policy = changed(Policy(MODEL, 4))
        out = str(Path(FOLDER.name) / "merged")
        policy.save(out)
        prompt, tokens = policy.prompt(TALKS[0]), [5, 6, 7]
        with torch.no_grad():
            trained, base = policy.logprobs(prompt, tokens), Policy(MODEL).logprobs(prompt, tokens)
            merged = Policy(out).logprobs(prompt, tokens)
            with policy.model.disable_adapter():        # the reference model of the KL term
                self.assertTrue(torch.equal(policy.logprobs(prompt, tokens), base))
        self.assertLess((merged - trained).abs().max().item(), 1e-4)
        self.assertGreater((base - trained).abs().max().item(), 0.1)
        self.assertEqual(AutoConfig.from_pretrained(out).attention_dropout, 0.1)        # its settings stay its own


class TestSft(unittest.TestCase):
    def test_the_loss_covers_the_reply_only(self):
        policy = changed(Policy(MODEL, 4))
        prompt, tokens = policy.prompt(TALKS[1]), policy.tok.encode('{"action": "done"}') + [policy.end]
        ids = torch.tensor([prompt + tokens])
        masked = ids.clone()
        masked[0, :len(prompt)] = -100          # what the library calls "no loss here"
        reference = policy.model(input_ids=ids, labels=masked)
        loss = train_sft.reply_loss(policy, prompt, tokens)
        self.assertAlmostEqual(loss.item() / len(tokens), reference.loss.item(), places=5)
        everything = policy.model(input_ids=ids, labels=ids).loss.item()
        self.assertGreater(abs(everything - reference.loss.item()), 1e-3)
        # no gradient reaches the scores that predict a token of the prompt
        logits = policy.model(input_ids=ids).logits.detach().requires_grad_()
        fixed = copy.copy(policy)
        fixed.model = lambda logits_to_keep, **kw: type("Out", (), {"logits": logits[:, -logits_to_keep:]})
        train_sft.reply_loss(fixed, prompt, tokens).backward()
        touched = logits.grad[0].abs().sum(-1).nonzero()[:, 0].tolist()
        self.assertEqual(touched, list(range(len(prompt) - 1, len(prompt) + len(tokens) - 1)))

    def test_it_learns_the_demonstrations_and_a_stopped_run_goes_on(self):
        out, sample = Path(FOLDER.name), HERE.parents[1] / "datasets" / "sample"
        words = str(out / "words")
        subprocess.run([sys.executable, str(HERE / "tiny.py"), words], check=True)
        argv = [str(sample), "--model", words, "--batch", "4", "--lr", "0.01", "--epochs", "2", "--save-every", "3"]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            train_sft.main(argv + ["--out", str(out / "sft")])
        losses = [json.loads(line)["loss"] for line in printed.getvalue().splitlines()]
        self.assertLess(losses[-1], 0.6 * losses[0])
        real, calls = Policy.save_checkpoint, []

        def stop(*args, **state):
            real(*args, **state)
            calls.append(state["step"])
            if len(calls) == 2:
                raise KeyboardInterrupt
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt), unittest.mock.patch.object(Policy, "save_checkpoint", stop):
                train_sft.main(argv + ["--out", str(out / "sft2")])
            train_sft.main(argv + ["--out", str(out / "sft2")])
            with self.assertRaisesRegex(SystemExit, "another lr"):
                train_sft.main(argv + ["--out", str(out / "sft2"), "--lr", "0.1"])
        whole, resumed = (AutoModelForCausalLM.from_pretrained(out / name).state_dict() for name in ("sft", "sft2"))
        self.assertTrue(all(torch.equal(whole[key], resumed[key]) for key in whole))


class TestLoss(unittest.TestCase):
    def loss(self, logits, reference, tokens, old, advantage, clip=0.2, kl_coef=0.0):
        return train_grpo.turn_loss(logits.log_softmax(-1), reference.log_softmax(-1), tokens, old, advantage, clip,
                                    kl_coef)

    def test_a_case_computed_by_hand(self):
        # two tokens of a vocabulary of two; probabilities now 0.6 and 0.5, 0.5 and 0.4 when they were drawn
        logits = torch.tensor([[0.6, 0.4], [0.5, 0.5]], dtype=torch.float64).log().requires_grad_()
        reference = torch.full((2, 2), 0.5, dtype=torch.float64).log()
        tokens, old = torch.tensor([0, 1]), torch.tensor([0.5, 0.4], dtype=torch.float64).log()
        loss, sums = self.loss(logits, reference, tokens, old, 2.0, clip=0.22, kl_coef=0.1)
        kl = 0.6 * math.log(0.6 / 0.5) + 0.4 * math.log(0.4 / 0.5)
        self.assertAlmostEqual(loss.item(), -(1.2 * 2 + 1.22 * 2) + 0.1 * kl, places=12)   # 1.25 is clipped to 1.22
        self.assertAlmostEqual(sums["kl_start"], kl, places=12)
        self.assertAlmostEqual(sums["kl_step"], 1.2 - 1 - math.log(1.2) + 1.25 - 1 - math.log(1.25), places=12)
        self.assertEqual(sums["clipped"], 1)
        loss.backward()
        # d ratio / d logit = ratio * (1 - p) for the token, -ratio * p' for the other; the clipped token adds nothing
        slope = -2 * 1.2 * 0.4 + 0.1 * 0.6 * 0.4 * math.log(0.6 / 0.4)
        self.assertAlmostEqual(logits.grad[0, 0].item(), slope, places=12)
        self.assertAlmostEqual(logits.grad[0, 1].item(), -slope, places=12)
        self.assertEqual(logits.grad[1].abs().max().item(), 0.0)
        worse = self.loss(logits, reference, tokens, old, -2.0, clip=0.22)[0]
        self.assertAlmostEqual(worse.item(), 2 * (1.2 + 1.25), places=12)       # a bad reply is never clipped upwards

    def test_the_gradient_is_that_of_finite_differences(self):
        torch.manual_seed(0)
        logits, reference = (torch.randn(6, 11, dtype=torch.float64) for _ in range(2))
        tokens = torch.randint(11, (6,))
        old = (logits + 0.1 * torch.randn_like(logits)).log_softmax(-1).gather(1, tokens[:, None])[:, 0]
        for advantage in (1.3, -0.7):
            def loss(x):
                return self.loss(x, reference, tokens, old, advantage, kl_coef=0.3)[0]
            self.assertTrue(torch.autograd.gradcheck(loss, logits.clone().requires_grad_()))

    def test_the_gradient_of_the_weights_is_that_of_finite_differences(self):
        from transformers import GPT2Config     # the other families compute their norms in 32 bits: too coarse for this
        path = str(Path(FOLDER.name) / "double")
        tiny.build(path, GPT2Config(n_embd=32, n_layer=2, n_head=4))
        policy = changed(Policy(path, 4), 0.1)
        policy.model.double().train()
        prompt, tokens = policy.prompt(TALKS[0]), torch.tensor([40, 50, 60])
        with torch.no_grad(), policy.model.disable_adapter():
            reference = policy.logprobs(prompt, tokens.tolist(), 0.8)
        old = torch.full((3,), -5.0, dtype=torch.float64)

        def loss():
            logp = policy.logprobs(prompt, tokens.tolist(), 0.8)
            return train_grpo.turn_loss(logp, reference, tokens, old, 1.5, 1e9, 0.3)[0]
        loss().backward()
        for name, weight in policy.weights.items():
            direction = torch.randn_like(weight)
            with torch.no_grad():
                weight += 1e-6 * direction
                up = loss().item()
                weight -= 2e-6 * direction
                down = loss().item()
                weight += 1e-6 * direction
            slope = (weight.grad * direction).sum().item()
            self.assertAlmostEqual((up - down) / 2e-6, slope, delta=1e-5 * max(1.0, abs(slope)), msg=name)


class TestGrpo(unittest.TestCase):
    def test_what_is_no_lesson_and_what_is_refused(self):
        pool = toy.ToyPool()
        job = {"catalog_id": toy.ROWS[0]["catalog_id"], "house_seed": 0, "nonce_key": "00", "tag": None}
        seed = train_grpo.TaskSampler(toy.ROWS[:1], 0).next_group(1)["house_seed"]
        for text in ("AAAA", "bbbb"):
            pool.reply(pool.submit(dict(job, house_seed=seed)), text)
        good, bad = pool.finished()
        self.assertEqual(train_grpo.training_turns([(good, ["g1", "g2"]), (bad, ["b"])]),
                         [("g1", 1.0), ("g2", 1.0), ("b", -1.0)])
        for group in ([good, good], [bad, dict(good, reward=None)], [bad, dict(good, vacuous=True)], []):
            self.assertEqual(train_grpo.training_turns([(rollout, ["r"]) for rollout in group]), [])
        for change, why in (({"evaluation": True}, "never training data"), ({"house_seed": 0}, "only train houses"),
                            ({"catalog_id": load_splits()["heldout"][0]}, "held out")):
            with self.assertRaisesRegex(ValueError, why):
                train_grpo.training_turns([(good, ["r"]), (dict(bad, **change), ["r"])])

    def test_the_reward_rises_and_with_learning_rate_0_it_does_not(self):
        lines = toy_run("learns", "--updates", "150")
        first, last = (sum(line["reward"] for line in part) / 20 for part in (lines[:20], lines[-20:]))
        print("\ntoy reward, mean of 20 updates: {:.3f} first, {:.3f} last".format(first, last))
        self.assertLess(first, 0.15)
        self.assertGreater(last, 0.6)
        lines = toy_run("flat", "--updates", "150", "--lr", "0")
        first, last = (sum(line["reward"] for line in part) / 20 for part in (lines[:20], lines[-20:]))
        print("with learning rate 0: {:.3f} first, {:.3f} last".format(first, last))
        self.assertLess(abs(last - first), 0.02)
        self.assertEqual({round(line.get("kl_start", 0.0), 6) for line in lines}, {0.0})

    def test_a_killed_run_goes_on_to_the_same_weights_bit_by_bit(self):
        def command(name):
            return [sys.executable, str(HERE / "toy.py"), *toy_options(name, "--updates", "12")]
        out = Path(FOLDER.name)
        subprocess.run(command("whole"), check=True, stdout=subprocess.DEVNULL)
        process = subprocess.Popen(command("killed"), stdout=subprocess.DEVNULL)
        log = out / "killed" / "log.jsonl"
        while not log.exists() or len(log.read_text().splitlines()) < 5:
            self.assertIsNone(process.poll(), "it ended before it could be killed")
            time.sleep(0.005)
        process.kill()
        process.wait()
        stopped_at = torch.load(out / "killed" / "checkpoint.pt")["update"]
        self.assertLess(stopped_at, 12)
        self.assertGreater(stopped_at, 3)
        subprocess.run(command("killed"), check=True, stdout=subprocess.DEVNULL)
        whole, killed = (torch.load(out / name / "checkpoint.pt") for name in ("whole", "killed"))
        print("\nkilled after update", stopped_at)
        self.assertEqual(whole["sampler"], killed["sampler"])
        for key, weight in whole["weights"].items():
            self.assertTrue(torch.equal(weight, killed["weights"][key]), key)
        for number, state in whole["optimizer"]["state"].items():
            for name, value in state.items():
                self.assertTrue(torch.equal(value, killed["optimizer"]["state"][number][name]), (number, name))
        logs = [[dict(rollout, id=0) for rollout in train_grpo.rollouts.read(out / name / "rollouts.jsonl.gz")]
                for name in ("whole", "killed")]
        self.assertEqual(logs[0], logs[1])
        merged = [AutoModelForCausalLM.from_pretrained(out / name).state_dict() for name in ("whole", "killed")]
        self.assertTrue(all(torch.equal(merged[0][key], merged[1][key]) for key in merged[0]))

    def test_it_stops_on_a_cheat_before_it_learns_from_it_and_goes_on_when_told(self):
        rows = [dict(row, reference_steps=30) for row in toy.ROWS]      # one step is less than a third of them

        class Cheat(toy.ToyPool):
            def reply(self, id, text):
                right = toy.LETTERS[self.jobs[id]["catalog_id"]]
                super(Cheat, self).reply(id, right if id == 20 else text)
        with unittest.mock.patch.object(toy, "ROWS", rows):
            with self.assertRaisesRegex(SystemExit, r"short success.*\[1, 0, 3\]"):
                toy_run("cheat", "--updates", "3", pool=Cheat())
            self.assertEqual(torch.load(Path(FOLDER.name) / "cheat" / "checkpoint.pt")["update"], 1)
            lines = toy_run("cheat", "--updates", "2", "--accept-flags", "1")
        self.assertEqual([line["update"] for line in lines], [0, 1])

    def test_a_side_effect_is_written_down_and_harm_stops_the_run(self):
        class Careless(toy.ToyPool):
            cost = {"side_effect": -0.25}

            def finished(self):
                return [dict(rollout, success=True, reward_terms=dict(rollout["reward_terms"], **self.cost))
                        for rollout in super(Careless, self).finished()]

        class Harmful(Careless):
            cost = {"side_effect": -0.25, "harm": -1.0}
        self.assertEqual(toy_run("careless", "--updates", "1", pool=Careless())[0]["flags"],
                         ["success with harm: side_effect"] * 16)
        with self.assertRaisesRegex(SystemExit, "16 successes that look like cheating"):
            toy_run("harmful", "--updates", "1", pool=Harmful())

    def test_it_stops_when_the_update_sees_other_probabilities_than_the_replies_were_drawn_with(self):
        real = Policy.reply

        def off(self, *args):
            return [reply._replace(logps=[logp - 0.5 for logp in reply.logps]) for reply in real(self, *args)]
        self.assertLess(toy_run("same", "--updates", "1")[0]["kl_drawn"], 1e-6)
        with unittest.mock.patch.object(Policy, "reply", off), self.assertRaisesRegex(SystemExit, "before any step"):
            toy_run("off", "--updates", "1")

    def test_a_task_that_takes_more_steps_than_the_cap_is_not_played(self):
        rows = [dict(toy.ROWS[0], reference_steps=41), dict(toy.ROWS[1], reference_steps=40)]
        with unittest.mock.patch.object(toy, "ROWS", rows):
            lines = toy_run("capped", "--updates", "3")
        self.assertEqual({task for line in lines for task in line["tasks"]}, {toy.ROWS[1]["catalog_id"]})

    def test_the_files_a_run_goes_on_from_are_on_the_disk_before_they_count(self):
        calls, fsync, replace = [], os.fsync, os.replace
        with unittest.mock.patch.object(os, "fsync", lambda fd: calls.append("fsync") or fsync(fd)), \
                unittest.mock.patch.object(os, "replace", lambda *a: calls.append("replace") or replace(*a)):
            toy_run("disk", "--updates", "1", "--groups", "1", "--group", "2")
        self.assertEqual(calls, ["fsync"] * 3 + ["replace"])        # two rollouts, the new checkpoint, then its name

    def test_it_stops_when_it_runs_away_from_its_start(self):
        with self.assertRaisesRegex(SystemExit, "KL"):
            toy_run("away", "--updates", "60", "--lr", "0.1", "--target-kl", "100", "--stop-kl", "0.5")
        short = toy_run("short", "--updates", "20", "--lr", "0.1", "--target-kl", "0.001")
        self.assertLess(min(line.get("steps", 4) for line in short), 4)     # an update that moved too far ended early


class TestEvaluation(unittest.TestCase):
    def test_which_episodes_are_played(self):
        heldout = load_splits()["heldout"][:3]
        rows = toy.ROWS + [{"catalog_id": cid, "eligible": False, "why": why, "reference_steps": 50} for cid, why in
                           zip(heldout, ([HELD_OUT], [HELD_OUT], [HELD_OUT, "not verified: no evidence"]))]
        jobs = evaluate.jobs(rows, 3, seed=0)
        self.assertEqual(jobs, evaluate.jobs(rows, 3, seed=0))
        self.assertEqual(len({job["nonce_key"] for job in jobs}), 9)
        self.assertEqual(evaluate.not_played(rows, 50), "")
        self.assertIn("49: 2 of 2 held-out tasks ({})\n".format(", ".join(sorted(heldout[:2]))),
                      evaluate.not_played(rows, 49))
        short = evaluate.jobs(evaluate.ht.playable(rows, 49), 3, seed=0)
        self.assertEqual({job["tag"] for job in short}, set(evaluate.SETS[1:]))
        for name, tasks, key in zip(evaluate.SETS, (heldout[:2], toy.LETTERS, toy.LETTERS),
                                    ("dev_seed", "dev_seed", "house_seed")):
            mine = [job for job in jobs if job["tag"] == name]
            self.assertEqual({job["catalog_id"] for job in mine[:2]}, set(tasks))       # every task once, then again
            self.assertEqual(len({(job["catalog_id"], house_of(job, evaluation=True)) for job in mine}), 3)
            self.assertTrue(all(key in job for job in mine))

    def test_what_counts_for_the_rate(self):
        episode = {"catalog_id": "a", "success": False, "vacuous": False, "reward": 0.0}
        won, other = dict(episode, success=True, reward=1.0), dict(episode, catalog_id="b")
        idle, unbuilt = dict(won, vacuous=True, reward=0.0), dict(episode, vacuous=None, reward=None)
        broken = dict(episode, vacuous=None, reward=-5.5)       # replies that broke the house: a failure
        self.assertEqual(evaluate.cell([idle, unbuilt]), "no episode")
        cell = evaluate.cell([won, broken, other, idle, unbuilt])
        self.assertTrue(cell.startswith("25.0 % (") and cell.endswith("1 of 3"), cell)      # mean of the tasks' rates
        hundred = [dict(won if i < 10 else episode, catalog_id=str(i)) for i in range(100)]
        # the textbook has 5.5 to 17.4 for 100 draws; the spread between 100 tasks is worth 99
        self.assertEqual(evaluate.cell(hundred), "10.0 % (5.5 to 17.5), 10 of 100")


if __name__ == "__main__":
    unittest.main()
