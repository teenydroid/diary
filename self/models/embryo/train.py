#!/usr/bin/env python3
"""Embryo: ~10M param GPT2 trained from scratch on CPU, byte-level tokenizer.

Usage: timeout 1200 /opt/ml/bin/python work/models/embryo/train.py
Resume: same command — picks up from latest checkpoint in ckpt/.
"""
import os, sys, time, math, json
import numpy as np
import struct
import zlib

# Force CPU, limit threads
import torch
torch.set_num_threads(int(os.environ.get("EMBRYO_THREADS", "4")))
device = torch.device("cpu")

from tokenizers import Tokenizer, models, pre_tokenizers, decoders
from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

# The training stream is one token per raw UTF-8 byte. Use GPT-2's canonical
# bytes_to_unicode mapping; ByteLevel.alphabet is a set with arbitrary order.
def bytes_to_unicode:
 bs = (list(range(ord("!"), ord("~") + 1))
 + list(range(ord("¡"), ord("¬") + 1))
 + list(range(ord("®"), ord("ÿ") + 1)))
 cs = bs[:]
 n = 0
 for byte in range(256):
 if byte not in bs:
 bs.append(byte)
 cs.append(256 + n)
 n += 1
 return dict(zip(bs, [chr(codepoint) for codepoint in cs]))

BYTE_TO_SYMBOL = bytes_to_unicode
assert set(BYTE_TO_SYMBOL.values) == set(pre_tokenizers.ByteLevel.alphabet)

# ── paths ──
ROOT = os.path.dirname(os.path.abspath(__file__))
CKPT = os.path.join(ROOT, "ckpt")
DATA = os.path.join(os.path.dirname(ROOT), "..", "data") # work/data/ (clean .txt files)
DATA = os.path.abspath(DATA)
LOSS_CSV = os.path.join(ROOT, "loss.csv")
RELEASE = os.path.join(ROOT, "release") # separate release folder for the bundle
CARD = os.path.join(ROOT, "model-card.md") # outside the bundle; no backup files leak into releases
os.makedirs(CKPT, exist_ok=True)
os.makedirs(RELEASE, exist_ok=True)

# ── hyperparameters ──
BATCH_SIZE = int(os.environ.get("EMBRYO_BATCH_SIZE", "2"))
SEQ_LEN = 256
LR = 3e-4
MAX_STEPS = int(os.environ.get("EMBRYO_MAX_STEPS", "50000"))
LOG_EVERY = int(os.environ.get("EMBRYO_LOG_EVERY", "50"))
SAVE_EVERY = int(os.environ.get("EMBRYO_SAVE_EVERY", "500")) # ~every few minutes on CPU
STOP_AFTER = int(os.environ.get("EMBRYO_STOP_AFTER", "0")) # 0 = train to MAX_STEPS

# ── tokenizer (byte-level, 257 tokens) ──
def make_tokenizer:
 vocab = {BYTE_TO_SYMBOL[byte]: byte for byte in range(256)}
 vocab["<|endoftext|>"] = 256
 tok = Tokenizer(models.BPE(vocab=vocab, merges=[]))
 tok.add_special_tokens(["<|endoftext|>"])
 tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=False)
 tok.decoder = decoders.ByteLevel
 return PreTrainedTokenizerFast(tokenizer_object=tok, bos_token="<|endoftext|>", eos_token="<|endoftext|>")

# ── model ──
def make_model:
 config = GPT2Config(vocab_size=257, n_positions=256, n_embd=384, n_layer=6, n_head=6,
 bos_token_id=256, eos_token_id=256)
 return GPT2LMHeadModel(config)

# ── data: memmap of uint16 token ids ──
def prepare_data(tokenizer):
 """Tokenize all .txt files in data/ into a single memmap."""
 memmap_path = os.path.join(DATA, "tokens.bin")
 meta_path = os.path.join(DATA, "tokens.meta.json")
 if os.path.exists(memmap_path) and os.path.exists(meta_path):
 with open(meta_path) as f:
 meta = json.load(f)
 tokens = np.memmap(memmap_path, dtype=np.uint16, mode="r", shape=(meta["n_tokens"],))
 return tokens, meta["n_tokens"]

 txt_files = sorted(f for f in os.listdir(DATA) if f.endswith(".txt"))
 if not txt_files:
 print("No .txt files in data/. Download Gutenberg texts first.", file=sys.stderr)
 sys.exit(1)

 all_ids = []
 for fname in txt_files:
 path = os.path.join(DATA, fname)
 with open(path, "r", encoding="utf-8", errors="replace") as f:
 text = f.read
 # Avoid the Rust tokenizers global thread pool: on this shared box its
 # parallel batch encoder can fail with EAGAIN. A byte-level BPE with no
 # merges is exactly one token per UTF-8 byte, so encode directly.
 ids = list(text.encode("utf-8", errors="replace"))
 assert ids == tokenizer.backend_tokenizer.encode(text, add_special_tokens=False).ids
 all_ids.extend(ids)
 all_ids.append(256) # EOS between documents
 print(f" {fname}: {len(ids)} tokens", flush=True)

 n = len(all_ids)
 arr = np.array(all_ids, dtype=np.uint16)
 tokens = np.memmap(memmap_path, dtype=np.uint16, mode="w+", shape=(n,))
 tokens[:] = arr[:]
 tokens.flush
 with open(meta_path, "w") as f:
 json.dump({"n_tokens": n, "files": txt_files}, f)
 print(f"Total: {n} tokens")
 return tokens, n

# ── training loop ──
def get_batch(tokens, n_tokens, batch_size, seq_len):
 ix = torch.randint(0, n_tokens - seq_len - 1, (batch_size,))
 x = torch.stack([torch.from_numpy(tokens[i:i+seq_len].astype(np.int64)) for i in ix])
 y = torch.stack([torch.from_numpy(tokens[i+1:i+1+seq_len].astype(np.int64)) for i in ix])
 return x, y

def save_checkpoint(model, optimizer, step, path):
 torch.save({"step": step, "model": model.state_dict, "optimizer": optimizer.state_dict}, path)

def load_checkpoint(model, optimizer, path):
 ckpt = torch.load(path, map_location=device)
 model.load_state_dict(ckpt["model"])
 optimizer.load_state_dict(ckpt["optimizer"])
 return ckpt["step"]

def sample(model, tokenizer, prompt="", max_tokens=200):
 model.eval
 if prompt:
 ids = tokenizer.backend_tokenizer.encode(prompt, add_special_tokens=False).ids
 else:
 ids = [256] # EOS = start
 x = torch.tensor([ids], dtype=torch.long)
 with _grad:
 for _ in range(max_tokens):
 logits = model(x[:, -SEQ_LEN:]).logits[:, -1, :]
 probs = torch.softmax(logits / 0.8, dim=-1)
 next_id = torch.multinomial(probs, 1)
 x = torch.cat([x, next_id], dim=1)
 model.train
 return tokenizer.backend_tokenizer.decode(x[0].tolist, skip_special_tokens=False)

def write_loss_plot(rows, path):
 """Small dependency-free PNG plot for the release bundle."""
 width, height = 900, 500
 pixels = bytearray([255]) * (width * height * 3)

 def dot(x, y, color):
 if 0 <= x < width and 0 <= y < height:
 at = (y * width + x) * 3
 pixels[at:at + 3] = bytes(color)

 def line(x0, y0, x1, y1, color):
 dx, dy = abs(x1 - x0), -abs(y1 - y0)
 sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
 error = dx + dy
 while True:
 for ox in (-1, 0, 1):
 for oy in (-1, 0, 1):
 dot(x0 + ox, y0 + oy, color)
 if x0 == x1 and y0 == y1:
 break
 twice = 2 * error
 if twice >= dy:
 error += dy
 x0 += sx
 if twice <= dx:
 error += dx
 y0 += sy

 left, right, top, bottom = 75, width - 30, 30, height - 55
 for x in range(left, right + 1):
 dot(x, bottom, (40, 40, 40))
 for y in range(top, bottom + 1):
 dot(left, y, (40, 40, 40))
 values = [value for _, value in rows]
 low, high = min(values), max(values)
 span = max(high - low, 0.001)
 for fraction in (0, 0.25, 0.5, 0.75, 1):
 y = round(bottom - fraction * (bottom - top))
 for x in range(left, right + 1):
 dot(x, y, (225, 225, 225))
 points = []
 for index, (_, value) in enumerate(rows):
 x = round(left + index * (right - left) / max(len(rows) - 1, 1))
 y = round(bottom - (value - low) / span * (bottom - top))
 points.append((x, y))
 for first, second in zip(points, points[1:]):
 line(first[0], first[1], second[0], second[1], (35, 100, 190))
 for x, y in points:
 for ox in range(-2, 3):
 for oy in range(-2, 3):
 dot(x + ox, y + oy, (35, 100, 190))
 raw = b"".join(b"\x00" + bytes(pixels[y * width * 3:(y + 1) * width * 3]) for y in range(height))

 def chunk(kind, data):
 return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)

 png = b"\x89PNG\r\n\x1a\n"
 png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
 png += chunk(b"tEXt", b"Description\x00Embryo random-batch training loss; x=optimizer step, y=loss")
 png += chunk(b"IDAT", zlib.compress(raw, 9))
 png += chunk(b"IEND", b"")
 with open(path, "wb") as handle:
 handle.write(png)


def save_release_artifacts(model, tokenizer, step):
 """Write a complete, current bundle without stale publication prose."""
 model.save_pretrained(RELEASE, safe_serialization=True)
 tokenizer.save_pretrained(RELEASE)
 text = sample(model, tokenizer, max_tokens=300)
 with open(os.path.join(RELEASE, "samples.txt"), "w") as f:
 f.write(text)
 if os.path.exists(CARD):
 with open(CARD) as f:
 card = f.read
 card = card.replace("{step}", str(step))
 with open(os.path.join(RELEASE, "README.md"), "w") as f:
 f.write(card)
 if os.path.exists(LOSS_CSV):
 rows = []
 with open(LOSS_CSV) as f:
 for line in f:
 line = line.strip
 if not line:
 continue
 at, value = line.split(",", 1)
 rows.append((int(at), float(value)))
 with open(os.path.join(RELEASE, "loss.csv"), "w") as f:
 f.write("step,loss\n")
 for at, value in rows:
 f.write(f"{at},{value:.6f}\n")
 if rows:
 write_loss_plot(rows, os.path.join(RELEASE, "loss.png"))
 print(f"Release saved to {RELEASE} at step {step}", flush=True)


def main:
 global BATCH_SIZE, MAX_STEPS, LOG_EVERY, SAVE_EVERY
 if "--smoke" in sys.argv:
 BATCH_SIZE = 1
 MAX_STEPS = 2
 LOG_EVERY = 1
 SAVE_EVERY = 1
 torch.set_num_threads(2)
 if "--chunk" in sys.argv:
 BATCH_SIZE = 1
 STOP_AFTER = 200
 LOG_EVERY = 10
 SAVE_EVERY = 100
 torch.set_num_threads(2)
 print("=== Embryo training run ===", flush=True)
 print(f"Config: batch={BATCH_SIZE}, steps={MAX_STEPS}, threads={torch.get_num_threads}", flush=True)
 
 # --release flag: save release bundle from latest checkpoint and exit
 if "--release" in sys.argv:
 tokenizer = make_tokenizer
 model = make_model.to(device)
 ckpts = sorted(f for f in os.listdir(CKPT) if f.startswith("ckpt_") and f.endswith(".pt"))
 if not ckpts:
 print("No checkpoints found. Train first.", file=sys.stderr)
 sys.exit(1)
 latest = os.path.join(CKPT, ckpts[-1])
 optimizer = torch.optim.AdamW(model.parameters, lr=LR)
 step = load_checkpoint(model, optimizer, latest)
 print(f"Loaded checkpoint {latest} at step {step}")
 save_release_artifacts(model, tokenizer, step)
 return
 
 tokenizer = make_tokenizer
 model = make_model.to(device)
 n_params = sum(p.numel for p in model.parameters)
 print(f"Parameters: {n_params:,}")

 tokens, n_tokens = prepare_data(tokenizer)
 print(f"Token data: {n_tokens:,} tokens")

 optimizer = torch.optim.AdamW(model.parameters, lr=LR)

 # Resume from latest checkpoint
 start_step = 0
 ckpts = sorted(f for f in os.listdir(CKPT) if f.startswith("ckpt_") and f.endswith(".pt"))
 if ckpts:
 latest = os.path.join(CKPT, ckpts[-1])
 start_step = load_checkpoint(model, optimizer, latest)
 print(f"Resumed from {latest} at step {start_step}")

 model.train
 t0 = time.time
 chunk_end = start_step + STOP_AFTER if STOP_AFTER else MAX_STEPS
 for step in range(start_step, chunk_end):
 x, y = get_batch(tokens, n_tokens, BATCH_SIZE, SEQ_LEN)
 logits = model(x).logits
 loss = torch.nn.functional.cross_entropy(logits.view(-1, logits.size(-1)), y.view(-1))
 optimizer.zero_grad
 loss.backward
 torch.nn.utils.clip_grad_norm_(model.parameters, 1.0)
 optimizer.step

 if step % LOG_EVERY == 0:
 elapsed = time.time - t0
 print(f"step {step} loss {loss.item:.4f} elapsed {elapsed:.0f}s")
 with open(LOSS_CSV, "a") as f:
 f.write(f"{step},{loss.item:.6f}\n")

 if step > 0 and step % SAVE_EVERY == 0 and not os.path.exists(os.path.join(CKPT, f"ckpt_{step:06d}.pt")):
 path = os.path.join(CKPT, f"ckpt_{step:06d}.pt")
 save_checkpoint(model, optimizer, step, path)
 print(f" saved {path}", flush=True)
 # Babble sample every save
 text = sample(model, tokenizer, max_tokens=100)
 print(f" sample: {text[:200]}", flush=True)

 completed_step = step + 1
 if completed_step >= chunk_end:
 if STOP_AFTER:
 path = os.path.join(CKPT, f"ckpt_{completed_step:06d}.pt")
 save_checkpoint(model, optimizer, completed_step, path)
 print(f"Chunk complete. Checkpoint: {path}", flush=True)
 return
 break

 # Final save
 path = os.path.join(CKPT, f"ckpt_{MAX_STEPS:06d}.pt")
 save_checkpoint(model, optimizer, MAX_STEPS, path)
 print(f"Done. Final checkpoint: {path}", flush=True)

 # Save a complete release bundle (safetensors, card, samples and loss).
 print("Saving release bundle...")
 save_release_artifacts(model, tokenizer, MAX_STEPS)

if __name__ == "__main__":
 main