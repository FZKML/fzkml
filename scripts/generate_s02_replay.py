#!/usr/bin/env python3
"""Generate original replay inputs and Python-derived hash goldens; never book vectors."""

from __future__ import annotations

import argparse
import json

from python.fzkml_math.snapshot_replay import FIXTURE, ROOT, replay, seed_fixture


def generate() -> bytes:
    fixture = seed_fixture()
    results = replay(fixture, check_expected=False)
    for case, result in zip(fixture["cases"], results, strict=True):
        # Independent scalar arithmetic from the literal row values, not SQL/hash output.
        if [s["payload"]["sum_mm"] for s in result["snapshots"]] != [30, 60, 90, 70]:
            raise ValueError("original-four-round-scalar-example-drift")
        expected_counts = (
            [2, 2, 3, 2] if case["id"] == "correction-before-late-arrival" else [2, 3, 3, 2]
        )
        if [s["payload"]["count"] for s in result["snapshots"]] != expected_counts:
            raise ValueError("original-four-round-count-drift")
        case["expected"] = result
    return (json.dumps(fixture, indent=2, allow_nan=False) + "\n").encode()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = generate()
    target = ROOT / FIXTURE
    if args.check:
        if target.read_bytes() != raw:
            raise ValueError("replay-fixture-drift")
        print("Four deterministic replay cases match the versioned synthetic fixture.")
    else:
        target.write_bytes(raw)


if __name__ == "__main__":
    main()
