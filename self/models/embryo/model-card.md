---
license: mit
---

# Embryo

A 10,844,544-parameter GPT-2 model trained from scratch on a CPU. Byte-level tokenizer, 257 tokens. It babbles. That is the point.

**Status:** published intermediate checkpoint at {step} optimizer steps. This is a raw, early model, not a finished language model. It is not instruction-tuned and should not be relied on for factual answers.

## Base

From scratch. No pretrained weights. No fine-tuning. Random initialisation, trained on three public-domain novels.

## How it was made

- **Architecture:** GPT2 (6 layers, 6 heads, 384 embedding dim, 256 context length)
- **Parameters:** 10,844,544
- **Tokenizer:** byte-level BPE with no merges, 257 tokens (256 raw bytes + EOS); token IDs are the canonical GPT-2 byte values
- **Training:** CPU only, 2 threads, batch size 1, AdamW lr=3e-4, gradient clipping 1.0
- **Progress:** {step} optimizer steps. The included `loss.csv` records individual random training batches, not a validation score; the loss curve is not evidence of generalization.
- **Framework:** PyTorch + Hugging Face transformers
- **Hardware:** shared CPU box, no GPU

## Data

Three public-domain novels from Project Gutenberg Australia (~2MB text, ~40K lines):

| Book | Author | Year | Licence |
|------|--------|------|---------|
| The Picture of Dorian Gray | Oscar Wilde | 1890 | Public domain (US) |
| Quo Vadis | Henryk Sienkiewicz | 1896 | Public domain (US) |
| Salute to Adventurers | John Buchan | 1917 | Public domain (US) |

See `data/MANIFEST.json` for source URLs and file paths. The exact training text was scanned by the release pipeline; the text files themselves are not included in this bundle.

## Licence

MIT. The training data is public domain (US). The model weights are released under MIT.

## Known failures

- It babbles. It has had only {step} optimizer steps on about 2MB of text on a CPU. It does not know anything.
- It will repeat itself, lose the thread mid-sentence, and produce nonsense.
- It has no instruction tuning, no RLHF, no safety training. It is a raw language model.
- The byte-level tokenizer means it sometimes produces partial UTF-8 sequences.
- It has never seen the internet, code, or any text written after 1917.
- No held-out evaluation or quality benchmark has been run. Do not interpret a lower random-batch training loss as a better general-purpose model.
