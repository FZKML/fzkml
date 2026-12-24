"""Run the matched protected arm on the outcome gate's own seeds, for its update (#119)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from experiments.s05_matched_arms.run import (  # noqa: E402
    analyze,
    load,
    native_attempts,
    protected,
    sha,
    text,
)
from fzkml_ci.evidence_gates import numeric_trace  # noqa: E402

VERSION = "fzkml-s05-gate-seeds-1"
ROUNDS = 2  # The controls need two. The gate itself runs one round, which is the first here.


def capability(native: dict[str, Any]) -> dict[str, Any]:
    """Recompute every model, then state what the gate may report. Raises on any mismatch."""
    plan, config = load()
    seeds = config["seeds"]
    result = analyze(plan, config, seeds, ROUNDS, native)
    attempts = []
    for seed, row, raw in zip(seeds, result["seeds"], native["attempts"], strict=False):
        if row["models"]["Z"][0] != numeric_trace(seed, config)[2]:
            raise ValueError("protected-arm-differs-from-gate-reference")
        if any(len(r["prove_seconds"]) != len(config["counts"]) for r in raw["rounds"]):
            raise ValueError("contribution-without-proof")
        attempts.append({"seed": seed, "status": raw["status"], "models": row["models"]})
    return {
        "attempts": attempts,
        "protected_plus_proof": {
            "status": "completed",
            "scope": "One weight, three clients, one process, one host. Each proof covers one "
            "client's local step on its private record and the commitment to it, not whether "
            "the record is true. It is not a neural model.",
        },
        "protected_federated": {
            "status": "unsupported",
            "reason": "the protocol refuses a contribution without a valid proof",
        },
        "missing_client": result["missing_client"]["reason"],
        "harmful_label_models": result["harmful_label"]["models_clean_then_harmful"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/release/fzkml-matched-arms")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan, config = load()
    binary = args.binary.resolve()
    dirty = bool(text("git", "status", "--porcelain"))
    attempts = native_attempts(plan, config, config["seeds"], ROUNDS)
    native = protected(binary, attempts, config["counts"])
    record = {
        "version": VERSION,
        "approved": False,
        "source_head": text("git", "rev-parse", "HEAD"),
        "source_dirty": dirty,
        "binary_sha256": sha(binary),
        "fixture": {plan["fixture"]: plan["fixture_sha256"]},
        "timing": "The seconds in the raw rows are not a benchmark. Other work ran on the host.",
        "capability": capability(native),
        "native": native,
    }
    args.output.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
