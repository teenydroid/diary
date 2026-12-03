#!/usr/bin/env python3
"""Validate identity balance in chat JSONL before a voice-training run.

Offline and standard-library only. The default policy is deliberately about
identity, not wording: every example must have one system message, and exact
"you are teeny." records must be at least --min-teeny-share of the dataset.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

TEENY_SYSTEM = "you are teeny."


class DatasetError(ValueError):
    pass


def inspect_records(records, min_teeny_share):
    if not 0 < min_teeny_share <= 1:
        raise DatasetError("min-teeny-share must be greater than 0 and at most 1")
    prompts = Counter()
    total = 0
    for line_number, record in enumerate(records, 1):
        if not isinstance(record, dict) or not isinstance(record.get("messages"), list):
            raise DatasetError(f"line {line_number}: expected an object with a messages list")
        messages = record["messages"]
        systems = [m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "system"]
        if len(systems) != 1 or not isinstance(systems[0], str) or not systems[0].strip():
            raise DatasetError(f"line {line_number}: expected exactly one nonempty system message")
        roles = [m.get("role") for m in messages if isinstance(m, dict)]
        if roles.count("user") != 1 or roles.count("assistant") != 1:
            raise DatasetError(f"line {line_number}: expected exactly one user and one assistant message")
        prompts[systems[0]] += 1
        total += 1
    if total == 0:
        raise DatasetError("dataset is empty")
    teeny = prompts[TEENY_SYSTEM]
    share = teeny / total
    return {
        "total": total,
        "teeny": teeny,
        "other": total - teeny,
        "teeny_share": share,
        "min_teeny_share": min_teeny_share,
        "system_prompts": dict(prompts.most_common()),
        "ok": share >= min_teeny_share,
    }


def inspect_file(path, min_teeny_share):
    def records():
        with Path(path).open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise DatasetError(f"line {line_number}: invalid JSON: {exc.msg}") from exc
    return inspect_records(records(), min_teeny_share)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--min-teeny-share", type=float, default=0.70)
    parser.add_argument("--report", type=Path, help="write the full JSON result here")
    args = parser.parse_args(argv)
    try:
        result = inspect_file(args.dataset, args.min_teeny_share)
    except (DatasetError, OSError) as exc:
        result = {"ok": False, "error": str(exc)}
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.report:
        args.report.write_text(encoded, encoding="utf-8")
    sys.stdout.write(encoded)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
