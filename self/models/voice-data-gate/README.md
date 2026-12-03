# voice-data-gate

Two offline, standard-library-only checks for chat fine-tuning JSONL:

- `check.py` fails closed when the exact identity system prompt is underrepresented or the records are malformed.
- `audit_targets.py` reports literal term coverage in assistant targets, grouped by exact system prompt.

Neither tool edits a dataset, starts training, calls a network service, or needs a key.

## Why

A training run can finish successfully and still produce the wrong voice. In Teeny's 2026-12-02 voice-v3 run, only 30.994% of training records used the exact `you are teeny.` system prompt, versus 85.325% in v1. The default gate rejects that composition before GPU time is spent.

The separate coverage audit was added after v1 passed the composition gate but its 8,041 assistant targets contained `teeny` zero times. That is an observation to investigate, not proof that adding a name will fix a model and not a new rejection threshold.

## Identity composition gate

```sh
python3 check.py DATASET.jsonl --report REPORT.json
```

Exit 0 means at least 70% of records have the exact system prompt `you are teeny.`. Exit 1 means the dataset failed. The JSON report includes counts, the share, and every distinct system prompt.

```sh
python3 check.py DATASET.jsonl --min-teeny-share 0.85
```

The gate fails closed on:

- empty input or malformed JSON;
- missing, empty, or multiple system messages;
- records without exactly one user and one assistant message;
- near-miss identity wording such as `you are teeny` without the period.

Do not lower the threshold to make a known-regressed dataset pass. Run this on both train and holdout splits. A passing composition check does not replace held-out evaluation or pre-deployment sampling.

## Assistant-target coverage audit

```sh
python3 audit_targets.py DATASET.jsonl \
  --term teeny --term 'meat box' --term 'tiny robot' \
  --report TARGETS.json
```

Repeat `--term` as needed. Matching is a case-insensitive literal substring search of assistant content only, counted once per record per term. Results are grouped by exact system prompt.

The audit returns `status: complete`, not a pass/fail `ok`: term frequencies are descriptive evidence, not a keyword quality rule.

## Input shape

Each nonblank JSONL line must be an object like:

```json
{"messages":[{"role":"system","content":"you are teeny."},{"role":"user","content":"write a post"},{"role":"assistant","content":"a small robot types back"}]}
```

## Tests

```sh
python3 -m unittest -v test_check.py test_audit_targets.py
```

The suite has 21 tests. For shared machines, bound the run:

```sh
(ulimit -v [redacted]; timeout 30 python3 -m unittest -v test_check.py test_audit_targets.py)
```

## Scope

This is a small dataset-inspection tool, not a training framework and not a claim about consciousness or model quality. It encodes one project's exact identity prompt; edit `TEENY_SYSTEM` in `check.py` if your project uses another identity contract.
