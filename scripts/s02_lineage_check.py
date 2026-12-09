#!/usr/bin/env python3
"""Bounded S02 lineage check (#117, #98). Exit 0 passed, 1 failed; never reports failure as pass."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from python.fzkml_math.lineage_check import (
    CHECK_FIXTURE,
    CLAIMS,
    RESULT_SCHEMA,
    run,
    seed_fixture,
)
from python.fzkml_math.snapshot_replay import ROOT, sha

IMPLEMENTATION = (
    "python/fzkml_math/lineage_check.py",
    "python/fzkml_math/data_lineage.py",
    "python/fzkml_math/streaming_data.py",
    "python/fzkml_math/snapshot_replay.py",
    "python/fzkml_math/join_reference.py",
    "python/fzkml_math/join_exhaustive.py",
    "scripts/s02_lineage_check.py",
    str(RESULT_SCHEMA),
)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, default=ROOT / CHECK_FIXTURE)
    parser.add_argument("--claim", choices=CLAIMS, default="honest")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write-fixture", action="store_true", help="regenerate the fixture")
    args = parser.parse_args()
    if args.write_fixture:
        args.fixture.write_text(json.dumps(seed_fixture(), indent=2) + "\n")
        print(f"wrote {args.fixture}")
        return 0
    if args.output is None:
        parser.error("--output required")
    if args.output.exists() or args.output.is_symlink():
        parser.error("fresh-output-file-required")
    fixture: dict[str, Any] = json.loads(args.fixture.read_text())
    expected_failure = fixture.get("expected_failures", {}).get(args.claim)
    report: dict[str, Any] = {
        "schema_version": "s02-lineage-check-result-1.0.0",
        "status": "failed",
        "claim_ids": ["FZK-R059", "FZK-R060", "FZK-R061", "CI-22"],
        "claim": args.claim,
        "expected_failure": expected_failure,
        "source": {
            "commit": git("rev-parse", "HEAD"),
            "ref": git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
        },
        "fixture": {
            "path": args.fixture.resolve().relative_to(ROOT).as_posix()
            if args.fixture.resolve().is_relative_to(ROOT)
            else args.fixture.name,
            "sha256": sha(args.fixture),
        },
        "implementation_digests": {p: sha(ROOT / p) for p in IMPLEMENTATION},
        "runtime": {
            "python": platform.python_version(),
            "os": platform.system(),
            "machine": platform.machine(),
            "GPU": "not-used",
        },
        "checks": None,
        "failures": [],
        "proof_status": "not-run",
        "DP_guarantee": False,
        "limitations": [
            "Trusted plaintext synthetic reference; no ZK proof, PSI or authenticated source.",
            "Snapshot completeness is relative to the fixture inventory, not a real population.",
            "Join is the ideal plaintext join; entity bounds assume the fixed entity map.",
            "Exact releases are explicitly unprotected; no DP budget is spent or checked.",
        ],
    }
    try:
        report["checks"] = run(fixture, args.claim)
        report["status"] = "passed"
    except (ValueError, KeyError, TypeError, OSError) as error:
        report["failures"].append({"kind": type(error).__name__, "message": str(error)[:500]})
    Draft202012Validator(json.loads((ROOT / RESULT_SCHEMA).read_text())).validate(report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"{report['status']}: {args.output}")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
