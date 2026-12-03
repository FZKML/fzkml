#!/usr/bin/env python3
"""One bounded replay command for S01 CI-22; failure/unsupported never exits successfully."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, ValidationError

from python.fzkml_math.data_lineage import digest
from python.fzkml_math.snapshot_replay import (
    FIXTURE,
    FIXTURE_SCHEMA,
    RESULT_SCHEMA,
    ROOT,
    load_fixture,
    replay,
    sha,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, default=ROOT / FIXTURE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-real-proof", action="store_true")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("fresh-output-file-required; do not reuse a prior result or fixture")
    relative = (
        args.fixture.resolve().relative_to(ROOT)
        if args.fixture.resolve().is_relative_to(ROOT)
        else args.fixture.name
    )
    report: dict[str, Any] = {
        "schema_version": "s02-snapshot-replay-result-1.0.0",
        "status": "failed",
        "claim_ids": ["FZK-R059", "FZK-R061", "CI-22"],
        "source": {
            "commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip(),
            "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
            "ref": subprocess.check_output(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, text=True
            ).strip(),
        },
        "fixture": {
            "path": str(relative),
            "schema_version": "s02-snapshot-replay-1.0.0",
            "sha256": sha(args.fixture),
        },
        "implementation_digests": {
            p: sha(ROOT / p)
            for p in (
                "python/fzkml_math/snapshot_replay.py",
                "scripts/replay_s02_snapshot.py",
                str(FIXTURE_SCHEMA),
                str(RESULT_SCHEMA),
            )
        },
        "runtime": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "os": platform.system(),
            "machine": platform.machine(),
            "GPU": "not-used",
        },
        "outcomes": [],
        "logical_replay_digest": None,
        "failures": [],
        "proof_status": "not-run",
        "DP_guarantee": False,
        "limitations": [
            "Trusted plaintext local reference, not a ZK proof or authenticated source.",
            "Every exact release remains explicitly unprotected; four slots are not a DP budget.",
            (
                "Fixture-relative completeness establishes neither real-population "
                "completeness nor rights."
            ),
            (
                "Restart is checked; PR132 has separate process-crash cases, "
                "not power-loss/Byzantine durability."
            ),
            (
                "Logical ticks/versions are synthetic; real environment and "
                "wall-clock authenticity are not checked."
            ),
        ],
    }
    try:
        fixture = load_fixture(args.fixture)
        if args.require_real_proof:
            report["status"] = "unsupported"
            raise ValueError("matching-snapshot-stream-proof-unavailable")
        report["outcomes"] = replay(fixture)
        report["logical_replay_digest"] = digest(
            "snapshot-stream-replay-outcomes", report["outcomes"]
        )
        report["status"] = "passed"
    except (ValueError, KeyError, TypeError, OSError, ValidationError) as error:
        report["failures"].append({"kind": type(error).__name__, "message": str(error)[:500]})
    Draft202012Validator(json.loads((ROOT / RESULT_SCHEMA).read_text())).validate(report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(report["status"] + ": " + str(args.output))
    return {"passed": 0, "failed": 1, "unsupported": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
