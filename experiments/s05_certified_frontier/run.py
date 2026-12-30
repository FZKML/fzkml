"""Simulate certified progress and compare complete checks with sampled audits (#80)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from python.fzkml_math.progress import pipeline, trace_assurance  # noqa: E402

ROUNDS = 16
FIELDS = (
    "window",
    "time_to_certified_quality_seconds",
    "certified_per_second",
    "p50_certificate_delay_seconds",
    "p95_certificate_delay_seconds",
    "backpressure_seconds",
    "maximum_speculative_depth",
    "rollback_count",
    "discarded_computations",
    "issued_proof_jobs",
    "proving_work_worker_seconds",
)


def observe() -> dict[str, Any]:
    runs = []
    excluded = None
    for fail_height in (None, 1, 4, 16):
        for window in (1, 2, 4, 8):
            result = pipeline(window, fail_height=fail_height, rounds=ROUNDS)
            excluded = result["excluded_clients"]
            runs.append(
                {"injected_invalid_height": fail_height, **{name: result[name] for name in FIELDS}}
            )
    return {
        "version": "fzkml-s05-certified-frontier-v1",
        "claim": "FZK-R042",
        "kind": "exact-discrete-event-simulation",
        "measured_on_hardware": False,
        "genuine_proofs": 0,
        "rounds": ROUNDS,
        "capacity_upper_bound_per_second": "4",
        "runs": runs,
        "excluded_clients": excluded,
        "trace_checks": [
            {"total_steps": ROUNDS, "fixed_bad_steps": bad, **trace_assurance(ROUNDS, bad, k)}
            for bad in (0, 1, 2)
            for k in (1, 4, 8, ROUNDS)
        ],
        "approved": False,
    }


if __name__ == "__main__":
    print(json.dumps(observe(), indent=1, sort_keys=True))
