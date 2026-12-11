#!/usr/bin/env python3
"""Execute the fixed synthetic workload; all numeric results are exact calculated values."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

from python.fzkml_math.multivariate_refinement import experiment

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = "tests/vectors/synthetic/multivariate-refinement-v1.json"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        p.error("fresh-output-file-required")
    result = experiment()
    fixture = json.loads((ROOT / FIXTURE).read_text())
    actual = [
        {"scale": r["scale"], "last": r["trace"][-1], "boundary": r["boundary_classifier"]}
        for r in result["runs"]
    ]
    if actual != fixture["expected_final"]:
        raise ValueError("numerical-fixture-drift")
    report = {
        "schema_version": "s02-refinement-run-1.0.0",
        "status": "completed",
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "digests": {
            n: hashlib.sha256((ROOT / n).read_bytes()).hexdigest()
            for n in (
                FIXTURE,
                "specs/numeric-contract-v1.json",
                "python/fzkml_math/arithmetic.py",
                "python/fzkml_math/refinement.py",
                "python/fzkml_math/multivariate_refinement.py",
            )
        },
        "result": result,
        "quantity_kind": (
            "exact calculated rational values and finite observed predicate checks; no timings"
        ),
        "proof_circuit_cost": None,
        "privacy_claim": False,
    }
    Draft202012Validator(
        json.loads((ROOT / "schemas/s02-refinement-run-1.0.0.json").read_text())
    ).validate(report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print("144 step budgets checked; exact trajectory and six precisions retained.")


if __name__ == "__main__":
    main()
