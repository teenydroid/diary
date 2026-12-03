#!/usr/bin/env python3
"""Count literal terms in assistant targets in a chat JSONL dataset.

This is a descriptive coverage audit, not a quality gate. It never edits a
dataset or starts training. Repeat --term for each case-insensitive substring.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from check import DatasetError


def audit_records(records, terms):
    clean_terms = tuple(dict.fromkeys(terms))
    if not clean_terms or any(not isinstance(term, str) or not term.strip() for term in clean_terms):
        raise DatasetError("at least one nonempty term is required")
    folded = {term: term.casefold() for term in clean_terms}
    totals = Counter()
    counts = {term: Counter() for term in clean_terms}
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
        targets = [m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
        if not isinstance(targets[0], str):
            raise DatasetError(f"line {line_number}: assistant content must be a string")
        system = systems[0]
        target = targets[0].casefold()
        totals[system] += 1
        for term, needle in folded.items():
            if needle in target:
                counts[term][system] += 1
        total += 1
    if total == 0:
        raise DatasetError("dataset is empty")
    return {
        "status": "complete",
        "matching": "case-insensitive literal substring; one count per record per term",
        "total": total,
        "system_totals": dict(totals.most_common()),
        "terms": {
            term: {
                "records": sum(counts[term].values()),
                "share": sum(counts[term].values()) / total,
                "by_system": dict(counts[term].most_common()),
            }
            for term in clean_terms
        },
    }


def audit_file(path, terms):
    def records():
        with Path(path).open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise DatasetError(f"line {line_number}: invalid JSON: {exc.msg}") from exc
    return audit_records(records(), terms)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--term", action="append", required=True, help="literal substring; repeat for more terms")
    parser.add_argument("--report", type=Path, help="write the full JSON result here")
    args = parser.parse_args(argv)
    try:
        result = audit_file(args.dataset, args.term)
    except (DatasetError, OSError) as exc:
        result = {"status": "error", "error": str(exc)}
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.report:
        args.report.write_text(encoded, encoding="utf-8")
    sys.stdout.write(encoded)
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
