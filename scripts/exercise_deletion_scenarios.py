#!/usr/bin/env python3
"""Run the synthetic deletion scenarios on real fzkml-run processes (#196, #259)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from python.fzkml_math.deletion_scenarios import run_scenarios


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runtime", type=Path, required=True, help="fzkml-run built with fault-injection"
    )
    parser.add_argument("--verifier", type=Path, required=True, help="fzkml-verify")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    # A socket path has at most 107 bytes, so the runs need a short directory.
    with tempfile.TemporaryDirectory(prefix="fzkd-", dir="/tmp") as work:
        try:
            report = run_scenarios(args.runtime.resolve(), args.verifier.resolve(), Path(work))
        except (OSError, ValueError) as error:
            print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
            return 1
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "client_forget": report["client_forget"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
