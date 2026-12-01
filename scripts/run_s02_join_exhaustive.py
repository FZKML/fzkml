#!/usr/bin/env python3
"""Run bounded exhaustive ideal plaintext checks; never an implemented private join."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

from python.fzkml_math.data_lineage import canonical
from python.fzkml_math.join_exhaustive import experiment

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = "tests/vectors/synthetic/join-exhaustive-v1.json"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if a.output.exists():
        p.error("fresh-output-required")
    f = json.loads((ROOT / FIXTURE).read_text())
    for name, d in f["reference_files"].items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != d:
            raise ValueError("PR132-reference-drift")
    expected_profile = {
        "organizations": 3,
        "value_choices": [-1, 1],
        "rows_per_organization": [0, 1, 2],
        "canonical_entity": "synthetic:p0",
        "fixed_contexts": ["empty-background", "fixed-other-person"],
        "K": 2,
        "C": 3,
        "W": 8,
    }
    if f["profile"] != expected_profile:
        raise ValueError("unsupported-enumeration-profile")
    r = experiment()
    if canonical({k: v for k, v in r.items() if k != "catalogs"}) != canonical(f["expected"]):
        raise ValueError("ideal-functionality-golden-drift")
    report = {
        "schema_version": "s02-ideal-join-run-1.0.0",
        "classification": "ideal-plaintext-reference",
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        "digests": {
            n: hashlib.sha256((ROOT / n).read_bytes()).hexdigest()
            for n in (FIXTURE, "python/fzkml_math/join_exhaustive.py", *f["reference_files"])
        },
        "python": platform.python_version(),
        "machine": platform.machine(),
        "result": r,
        "quantity_kind": (
            "exact calculated values and exhaustive finite predicate checks; "
            "no performance or cryptographic security measurements"
        ),
    }
    Draft202012Validator(
        json.loads((ROOT / "schemas/s02-ideal-join-run-1.0.0.json").read_text())
    ).validate(report)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(report, indent=2) + "\n")
    print("Ideal plaintext reference:686 add/remove and235298 ordered replacement pairs checked.")


if __name__ == "__main__":
    main()
