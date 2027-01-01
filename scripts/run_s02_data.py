#!/usr/bin/env python3
"""Run the S02 data references and write one schema-checked record (#20, #97-#102).

Exit 0: every study ran and every invalid case was refused for the expected reason. Exit 1: not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from python.fzkml_math import data_lineage as dl
from python.fzkml_math import data_run

ROOT = data_run.ROOT
SCHEMA = ROOT / "schemas/s02-data-run-1.0.0.json"
IMPLEMENTATION = (
    "python/fzkml_math/data_run.py",
    "python/fzkml_math/data_lineage.py",
    "python/fzkml_math/join_reference.py",
    "python/fzkml_math/streaming_data.py",
    "python/fzkml_math/summary_cache.py",
    "scripts/research_fixtures.py",
    "scripts/run_s02_data.py",
    "specifications/data_outcomes/reference.py",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def record(repeats: int) -> dict[str, Any]:
    studies = data_run.run(repeats)
    failed = data_run.failures(studies)
    snapshot = dl.snapshot(dl.synthetic_parts(), dl.Policy())
    value = {
        "schema_version": "s02-data-run-1.0.0",
        "status": "failed" if failed else "passed",
        "evidence_class": "synthetic-plaintext-reference",
        "source": {
            "commit": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
        },
        "implementation_sha256": {name: sha(ROOT / name) for name in IMPLEMENTATION},
        "identities": {
            "relation": None,
            "feature_model": dl.digest("feature-model", data_run.MODEL.descriptor),
            "preprocessing": snapshot["manifest"]["preprocessing_digest"],
            "dataset": snapshot["identity"],
        },
        "dataset": {
            "origin": "generated-synthetic",
            "license": "Apache-2.0",
            "external_inputs": [],
        },
        "toolchain": {
            "python": platform.python_version(),
            "lockfile_sha256": sha(ROOT / "uv.lock"),
        },
        "hardware": {
            "system": platform.system(),
            "machine": platform.machine(),
            "logical_cpus": os.cpu_count() or 1,
            "accelerator": "not-used",
        },
        "observer_model": "One trusted local process sees every synthetic row.",
        "excluded_phases": [
            "interpreter start and imports",
            "generating the synthetic rows",
            "running the invalid cases",
        ],
        "studies": studies,
        "failures": failed,
        "assurance": {
            "proof": "not-run",
            "private_join": False,
            "differential_privacy": False,
            "payments_executed": 0,
            "independent_review": None,
        },
        "reproduction": "PYTHONPATH=.:src uv run --locked python scripts/run_s02_data.py "
        f"--repeats {repeats} --output NEW_FILE.json",
    }
    Draft202012Validator(json.loads(SCHEMA.read_text("utf-8"))).validate(value)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="a file that does not exist")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 100:
        parser.error("--repeats must be between 1 and 100")
    value = record(args.repeats)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"status": value["status"], "failures": value["failures"]}))
    return 0 if value["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
