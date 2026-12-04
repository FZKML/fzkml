#!/usr/bin/env python3
"""Synthetic OS-08 deletion exercise: delete what the policy allows, report what remains."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from python.fzkml_math.data_policy import (
    HISTORY_PATH,
    POLICY_PATH,
    check_history,
    execute,
    load_policy,
    make_synthetic_run,
    read_json,
    validate_report,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=POLICY_PATH)
    parser.add_argument("--workdir", type=Path, help="existing empty directory to keep the run")
    args = parser.parse_args()
    try:
        document = load_policy(args.policy)
        check_history(document, read_json(HISTORY_PATH))
        with tempfile.TemporaryDirectory(prefix="fzkml-data-policy-") as scratch:
            base = args.workdir if args.workdir is not None else Path(scratch)
            run = base / "run"
            make_synthetic_run(run)
            report = execute(document, run, base / "deletion-log.jsonl")
        validate_report(report)
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "deleted": len(report["deleted"]), "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
