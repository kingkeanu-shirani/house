"""A tiny chat model with random weights, built offline: to try the trainers without a GPU or a download.

    py training/tests/tiny.py runs/tiny

Its tokenizer is made from the prompts of datasets/sample; it knows nothing and earns nothing.
"""
import sys
from pathlib import Path

import tokenizers
import torch
from transformers import AutoModelForCausalLM, GenerationConfig, PreTrainedTokenizerFast, Qwen3Config

TEMPLATE = ("{% for m in messages %}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{% endfor %}"
            "{% if add_generation_prompt %}<|im_start|>assistant\n"
            "{% if enable_thinking is defined and not enable_thinking %}<think>\n\n</think>\n\n"
            "{% else %}<think>\n{% endif %}{% endif %}")
SPECIAL = ["<|end|>", "<|im_start|>", "<|im_end|>"]


def build(path, config, texts=(), vocabulary=300, seed=0, template=TEMPLATE):
    """config: of the model's family and shape; its vocabulary size is set here. texts: what the tokenizer learns to
    shorten, as far as the vocabulary goes beyond the 256 bytes."""
    words = tokenizers.Tokenizer(tokenizers.models.BPE())
    words.pre_tokenizer = tokenizers.pre_tokenizers.ByteLevel(add_prefix_space=False)
    words.decoder = tokenizers.decoders.ByteLevel()
    words.train_from_iterator(texts, tokenizers.trainers.BpeTrainer(
        vocab_size=vocabulary, special_tokens=SPECIAL, show_progress=False,
        initial_alphabet=tokenizers.pre_tokenizers.ByteLevel.alphabet()))
    tok = PreTrainedTokenizerFast(tokenizer_object=words, eos_token="<|end|>", chat_template=template)
    config.vocab_size = len(tok)
    config.bos_token_id = config.pad_token_id = None
    config.eos_token_id = tok.eos_token_id
    torch.manual_seed(seed)
    model = AutoModelForCausalLM.from_config(config)
    with torch.no_grad():       # LoRA leaves the output head as it is, and a new one is too flat to prefer any token
        model.get_output_embeddings().weight *= 10
    # what a real model brings along too, and no trainer may fall for: sampling habits, and a second end token
    model.generation_config = GenerationConfig(
        do_sample=True, temperature=0.3, top_k=5, top_p=0.5, repetition_penalty=1.5,
        eos_token_id=[tok.eos_token_id, tok.convert_tokens_to_ids("<|im_end|>")])
    model.save_pretrained(path)
    tok.save_pretrained(path)


def qwen():
    return Qwen3Config(hidden_size=64, intermediate_size=128, num_hidden_layers=2, num_attention_heads=4, head_dim=16,
                       num_key_value_heads=2, max_position_embeddings=16384, attention_dropout=0.1)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import house_training as ht
    examples = ht.sft_examples(Path(__file__).resolve().parents[2] / "datasets" / "sample" / "sft.jsonl", 40)
    build(sys.argv[1], qwen(), [text for messages, reply in examples for text in [reply] + [
        message["content"] for message in messages]], vocabulary=2000)
