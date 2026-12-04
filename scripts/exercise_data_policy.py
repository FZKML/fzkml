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
from python.fzkml_math.run_data_policy import exercise_run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=POLICY_PATH)
    parser.add_argument("--workdir", type=Path, help="existing empty directory to keep the run")
    parser.add_argument(
        "--run", type=Path, help="exercise a copy of a real fzkml-run directory (OS-13 layout)"
    )
    parser.add_argument("--verifier", type=Path, help="fzkml-verify binary for the receipt")
    args = parser.parse_args()
    if args.run is not None:
        return exercise_real(args)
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


def exercise_real(args: argparse.Namespace) -> int:
    """Run the deletion exercise on a copy of a real run; the original is not modified."""
    try:
        document = load_policy(args.policy)
        check_history(document, read_json(HISTORY_PATH))
        with tempfile.TemporaryDirectory(prefix="fzkml-data-policy-run-") as scratch:
            base = args.workdir if args.workdir is not None else Path(scratch)
            report = exercise_run(document, args.run, base, args.verifier)
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = report["receipt"]
    verified = receipt != "not-run" and all(
        r["exit"] == 0 and r["accepted"] for r in receipt["results"]
    )
    residual = report["deleted_secret_bytes"]["present_after_purge"]
    print(
        json.dumps({"ok": residual == 0, "receipt_verified": verified, "output": str(args.output)})
    )
    return 0 if residual == 0 and (receipt == "not-run" or verified) else 2


if __name__ == "__main__":
    raise SystemExit(main())
