"""The policy of the trainers: a causal chat model from a local folder, its LoRA weights, its replies and their
log-probabilities (docs/TRAINING.md). Nothing is downloaded.
"""
import collections
import importlib.util
import os
import tempfile
from pathlib import Path

import torch
from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, GenerationConfig

NO_THINKING = {"enable_thinking": False, "thinking": False}     # the names chat templates use; others ignore them
# prompt, tokens: the token ids that went in and came out; logps: of each of the tokens, as it was drawn
Reply = collections.namedtuple("Reply", "prompt tokens logps text")


class Policy(object):
    """rank: that of new LoRA weights on every linear layer but the output head, the only weights that are trained;
    None: the model as it is, for evaluation."""

    def __init__(self, path, rank=None, four_bit=False):
        if not Path(path).is_dir():
            raise SystemExit("{}: no such folder; download the model first (docs/TRAINING.md)".format(path))
        cuda = torch.cuda.is_available()
        if four_bit and not (cuda and importlib.util.find_spec("bitsandbytes")):
            raise SystemExit("4-bit weights need a CUDA card and the package bitsandbytes")
        self.path, self.device = str(path), "cuda" if cuda else "cpu"
        self.tok = AutoTokenizer.from_pretrained(self.path, local_files_only=True)
        if not self.tok.chat_template:
            raise SystemExit("{}: the tokenizer has no chat template: take a chat (instruct) model".format(path))
        config = AutoConfig.from_pretrained(self.path, local_files_only=True)
        for name, value in list(vars(config).items()):
            if "drop" in name and isinstance(value, float):     # the update needs the probabilities that were sampled
                setattr(config, name, 0.0)
        packed = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
        self.model = AutoModelForCausalLM.from_pretrained(
            self.path, config=config, local_files_only=True, dtype=torch.bfloat16 if cuda else torch.float32,
            device_map={"": self.device}, quantization_config=packed if four_bit else None)
        # the tokens that end a reply, and the one the template writes after an assistant's turn
        stops = self.model.generation_config.eos_token_id
        self.stops = set(stops if isinstance(stops, list) else [stops]) | {self.tok.eos_token_id}
        ids = self._template([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
        self.end = next((i for i in reversed(ids) if i in self.stops), self.tok.eos_token_id)
        # replies are drawn from the plain softmax, which the update differentiates, whatever the model's own settings
        self.model.generation_config = GenerationConfig(eos_token_id=sorted(self.stops - {None}), pad_token_id=self.end)
        self.context = getattr(config.get_text_config(), "max_position_embeddings", None)
        if rank:
            if four_bit:
                self.model = prepare_model_for_kbit_training(self.model)
            self.model.activation_checkpointing_enable()
            self.model = get_peft_model(self.model, LoraConfig(
                r=rank, lora_alpha=2 * rank, lora_dropout=0.0, target_modules="all-linear", task_type="CAUSAL_LM"))
        self.weights = {name: p for name, p in self.model.named_parameters() if p.requires_grad} if rank else {}

    def _template(self, messages, **options):
        return self.tok.apply_chat_template(messages, return_dict=False, **NO_THINKING, **options)

    def prompt(self, messages):
        """The token ids of chat messages up to where the reply starts."""
        ids = self._template(messages, add_generation_prompt=True)
        if self.tok.decode(ids[-8:]).rstrip().endswith("<think>"):
            raise SystemExit("{}: a model whose thinking cannot be switched off".format(self.path))
        return ids

    def _fits(self, tokens):
        if self.context and tokens > self.context:
            raise ValueError("{} tokens, but the model has a context of {}".format(tokens, self.context))

    @torch.no_grad()
    def reply(self, conversations, temperature, max_new_tokens):
        """One Reply per conversation, drawn in one batch at this temperature; 0 takes the likeliest tokens."""
        prompts = [self.prompt(messages) for messages in conversations]
        width = max(map(len, prompts))
        self._fits(width + max_new_tokens)
        pad = [width - len(p) for p in prompts]
        self.model.eval()
        out = self.model.generate(
            input_ids=torch.tensor([[self.end] * n + p for n, p in zip(pad, prompts)], device=self.device),
            attention_mask=torch.tensor([[0] * n + [1] * len(p) for n, p in zip(pad, prompts)], device=self.device),
            max_new_tokens=max_new_tokens, output_scores=True, return_dict_in_generate=True,
            **(dict(do_sample=True, temperature=temperature, top_k=0, top_p=1.0) if temperature else
               dict(do_sample=False)))
        drawn = out.sequences[:, width:]
        logps = torch.stack([scores.log_softmax(-1).gather(1, column[:, None])[:, 0]
                             for scores, column in zip(out.scores, drawn.T)], 1).tolist()
        replies = []
        for prompt, tokens, row in zip(prompts, drawn.tolist(), logps):
            n = next((i + 1 for i, token in enumerate(tokens) if token in self.stops), len(tokens))
            replies.append(Reply(prompt, tokens[:n], row[:n], self.tok.decode(tokens[:n], skip_special_tokens=True)))
        return replies

    def logprobs(self, prompt, tokens, temperature=1.0):
        """[len(tokens), vocabulary]: the log-probabilities from which each of the reply's tokens was, or would be,
        drawn. Nothing is computed for the prompt's own tokens."""
        self._fits(len(prompt) + len(tokens))
        logits = self.model(input_ids=torch.tensor([prompt + tokens], device=self.device), use_cache=False,
                            logits_to_keep=len(tokens) + 1).logits[0, :-1]
        return (logits.to(torch.promote_types(logits.dtype, torch.float32)) / temperature).log_softmax(-1)

    def save_checkpoint(self, path, optimizer, settings, **state):
        """Everything a run needs to go on, in one file that is never half written, not even when the power fails."""
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix(".new")
        with open(new, "wb") as stream:
            torch.save(dict(state, settings=settings, weights=self.weights, optimizer=optimizer.state_dict()), stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(new, path)

    def load_checkpoint(self, path, optimizer, settings):
        """Takes the weights and the optimizer's state from it -> the rest of it."""
        state = torch.load(path, map_location=self.device)
        old = state.pop("settings")
        changed = sorted(key for key in set(old) | set(settings) if old.get(key) != settings.get(key))
        if changed:
            raise SystemExit("{} is of a run with another {}: give the same options or another --out".format(
                path, ", ".join(changed)))
        with torch.no_grad():
            for name, weight in self.weights.items():
                weight.copy_(state["weights"][name])
        optimizer.load_state_dict(state["optimizer"])
        return state

    def save(self, out):
        """Writes the whole model with the LoRA weights merged in: a folder like the one it was loaded from."""
        with tempfile.TemporaryDirectory() as adapter:
            self.model.save_pretrained(adapter)
            base = AutoModelForCausalLM.from_pretrained(self.path, local_files_only=True, dtype="auto")
            PeftModel.from_pretrained(base, adapter).merge_and_unload().save_pretrained(out)
        self.tok.save_pretrained(out)
