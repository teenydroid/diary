import argparse
import csv
import json
import math
import os
import resource
import time
from pathlib import Path

ROOT = Path(__file__).resolve.parent
os.environ["HF_HOME"] = str(Path.home / "work/hf")
os.environ["TOKENIZERS_PARALLELISM"] = "false"

import numpy as np
import torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

BASE = "HuggingFaceTB/SmolLM2-360M"
PROMPTS = [
 "A joke:",
 "A joke:",
 "A joke:",
 "A joke:",
 "A joke:",
 "A one-liner:",
 "A one-liner:",
 "A funny observation:",
 "The secret to happiness is",
 "My doctor told me",
]


def mib(value):
 return round(value / (1024 * 1024), 2)


def peak_rss:
 return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def append_csv(path, fieldnames, row):
 exists = path.exists and path.stat.st_size > 0
 with path.open("a", newline="", encoding="utf-8") as handle:
 writer = csv.DictWriter(handle, fieldnames=fieldnames)
 if not exists:
 writer.writeheader
 writer.writerow(row)


def load_tokens(path):
 return np.memmap(path, dtype=np.uint16, mode="r")


def batches(tokens, batch_size, seq_len, seed, steps, offset=0):
 rng = np.random.default_rng(seed)
 max_start = len(tokens) - seq_len - 1
 if max_start <= 0:
 raise ValueError("Not enough tokens")
 for index in range(steps):
 starts = rng.integers(0, max_start, size=batch_size)
 array = np.stack([np.asarray(tokens[start:start + seq_len + 1], dtype=np.int64) for start in starts])
 tensor = torch.from_numpy(array)
 yield offset + index + 1, tensor[:, :-1], tensor[:, 1:]


@torch.no_grad
def evaluate(model, tokens, batch_size, seq_len, batches_count, seed):
 was_training = model.training
 model.eval
 weighted_loss = 0.0
 count = 0
 for _, inputs, targets in batches(tokens, batch_size, seq_len, seed, batches_count):
 logits = model(input_ids=inputs).logits
 loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), targets.reshape(-1), reduction="sum")
 weighted_loss += float(loss)
 count += targets.numel
 if was_training:
 model.train
 return weighted_loss / count


@torch.no_grad
def samples(model, tokenizer, seed):
 was_training = model.training
 model.eval
 torch.manual_seed(seed)
 output = []
 for prompt in PROMPTS:
 inputs = tokenizer(prompt, return_tensors="pt")
 generated = model.generate(
 **inputs,
 max_new_tokens=64,
 do_sample=True,
 temperature=0.9,
 top_p=0.95,
 repetition_penalty=1.1,
 pad_token_id=tokenizer.eos_token_id,
 )
 text = tokenizer.decode(generated[0], skip_special_tokens=True)
 output.append({"prompt": prompt, "text": text})
 if was_training:
 model.train
 return output


def freeze_for_training(model):
 for parameter in model.parameters:
 parameter.requires_grad = False
 for block in model.model.layers[-4:]:
 for parameter in block.parameters:
 parameter.requires_grad = True
 for parameter in model.model.norm.parameters:
 parameter.requires_grad = True


def save_checkpoint(path, model, optimizer, step, seed, config):
 temporary = path.with_suffix(".tmp")
 torch.save({
 "step": step,
 "seed": seed,
 "model": model.state_dict,
 "optimizer": optimizer.state_dict,
 "config": config,
 }, temporary)
 temporary.replace(path)


def main:
 parser = argparse.ArgumentParser
 parser.add_argument("--steps", type=int, default=20)
 parser.add_argument("--batch-size", type=int, default=4)
 parser.add_argument("--seq-len", type=int, default=256)
 parser.add_argument("--lr", type=float, default=2e-4)
 parser.add_argument("--seed", type=int, default=[redacted])
 parser.add_argument("--resume", action="store_true")
 parser.add_argument("--eval-only", action="store_true")
 parser.add_argument("--sample-only", action="store_true")
 parser.add_argument("--checkpoint", type=Path)
 parser.add_argument("--eval-batches", type=int, default=12)
 parser.add_argument("--save-every", type=int, default=20)
 parser.add_argument("--output-prefix", default="")
 args = parser.parse_args
 if args.output_prefix and not args.output_prefix.replace("-", "").isalnum:
 raise ValueError("output prefix: letters, digits, hyphens only")
 prefix = f"{args.output_prefix}-" if args.output_prefix else ""
 if not 1 <= args.batch_size <= 4 or args.seq_len!= 256 or not 1 <= args.steps <= 200:
 raise ValueError("Use batch size 1-4, sequence length 256, and at most 200 steps per bounded run")
 torch.set_num_threads(16)
 torch.manual_seed(args.seed)
 tokenizer = AutoTokenizer.from_pretrained(BASE)
 model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.float32)
 train_tokens = load_tokens(ROOT / "data" / "train.uint16")
 holdout_tokens = load_tokens(ROOT / "data" / "holdout.uint16")
 config = {"base": BASE, "frozen": "all except last 4 decoder blocks and final norm", "batch_size": args.batch_size, "seq_len": args.seq_len, "lr": args.lr}
 start_step = 0
 optimizer = None
 ckpt_path = args.checkpoint or ROOT / "ckpt" / ""
 if args.resume or args.eval_only or args.sample_only:
 if not ckpt_path.exists:
 raise FileNotFoundError(ckpt_path)
 checkpoint = torch.load(ckpt_path, map_location="cpu", weights_only=False)
 model.load_state_dict(checkpoint["model"])
 start_step = int(checkpoint["step"])
 args.seed = int(checkpoint["seed"])
 print(json.dumps({"event": "resumed", "checkpoint": str(ckpt_path), "step": start_step}), flush=True)
 if not args.eval_only and not args.sample_only:
 freeze_for_training(model)
 optimizer = torch.optim.AdamW([p for p in model.parameters if p.requires_grad], lr=args.lr)
 if args.resume:
 optimizer.load_state_dict(checkpoint["optimizer"])
 model.train
 print(json.dumps({"event": "loaded", "parameters": sum(p.numel for p in model.parameters), "trainable": sum(p.numel for p in model.parameters if p.requires_grad), "peak_rss_mib": mib(peak_rss), "config": config}), flush=True)

 if args.sample_only:
 result = samples(model, tokenizer, args.seed + start_step)
 print(json.dumps({"event": "samples", "step": start_step, "samples": result}, ensure_ascii=False), flush=True)
 (ROOT / f"{prefix}samples-{start_step:06d}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
 return

 base_eval_path = ROOT / "base_eval.json"
 if base_eval_path.exists:
 base_loss = json.loads(base_eval_path.read_text(encoding="utf-8"))["loss"]
 else:
 base_loss = evaluate(model, holdout_tokens, args.batch_size, args.seq_len, args.eval_batches, 99173)
 base_eval_path.write_text(json.dumps({"loss": base_loss, "batches": args.eval_batches, "batch_size": args.batch_size, "seq_len": args.seq_len, "seed": 99173, "step": start_step}, indent=2) + "\n", encoding="utf-8")
 print(json.dumps({"event": "evaluation", "kind": "checkpoint" if start_step else "base", "step": start_step, "loss": base_loss, "batches": args.eval_batches, "peak_rss_mib": mib(peak_rss)}), flush=True)
 append_csv(ROOT / f"{prefix}eval.csv", ["step", "loss", "kind"], {"step": start_step, "loss": f"{base_loss:.8f}", "kind": "checkpoint" if start_step else "base"})
 if args.eval_only:
 return

 started = time.time
 total_tokens = 0
 for step, inputs, targets in batches(train_tokens, args.batch_size, args.seq_len, args.seed, args.steps, start_step):
 optimizer.zero_grad(set_to_none=True)
 logits = model(input_ids=inputs).logits
 loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), targets.reshape(-1))
 loss.backward
 torch.nn.utils.clip_grad_norm_([p for p in model.parameters if p.requires_grad], 1.0)
 optimizer.step
 total_tokens += targets.numel
 append_csv(ROOT / f"{prefix}loss.csv", ["step", "loss", "elapsed_seconds", "tokens", "peak_rss_mib"], {"step": step, "loss": f"{float(loss.detach):.8f}", "elapsed_seconds": f"{time.time - started:.3f}", "tokens": total_tokens, "peak_rss_mib": mib(peak_rss)})
 if step % 5 == 0 or step == start_step + 1:
 print(json.dumps({"event": "train", "step": step, "loss": round(float(loss.detach), 6), "tokens_per_second": round(total_tokens / (time.time - started)), "peak_rss_mib": mib(peak_rss)}), flush=True)
 if step % args.save_every == 0 or step == start_step + args.steps:
 save_checkpoint(ckpt_path, model, optimizer, step, args.seed, config)
 save_checkpoint(ROOT / "ckpt" / f"ckpt_{step:06d}.pt", model, optimizer, step, args.seed, config)
 print(json.dumps({"event": "checkpoint", "step": step, "path": str(ckpt_path)}), flush=True)
 final_loss = evaluate(model, holdout_tokens, args.batch_size, args.seq_len, args.eval_batches, 99173)
 append_csv(ROOT / f"{prefix}eval.csv", ["step", "loss", "kind"], {"step": start_step + args.steps, "loss": f"{final_loss:.8f}", "kind": "checkpoint"})
 print(json.dumps({"event": "evaluation", "kind": "checkpoint", "step": start_step + args.steps, "loss": final_loss, "base_loss": base_loss, "peak_rss_mib": mib(peak_rss)}), flush=True)


if __name__ == "__main__":
 main