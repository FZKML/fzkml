"""Conservative comparisons over the shared CI-04 scientific result schema."""

from __future__ import annotations

import statistics
from typing import Any

from .validate import BENCHMARK_RESOURCES, require, validate_result

PHASES = {"setup", "witness", "prove", "aggregate", "verify", "transfer", "total"}
# Placeholder hardware values. Two rows that both say "not-run" are not a matched pair.
UNRECORDED = {"", "not-run", "unknown", "any", "*"}


def declaration(
    workload_digest: str,
    *,
    phases: dict[str, str],
    resources: dict[str, str],
    otherwise: str,
    setup_amortization: str,
    cached_work: str,
    quality_threshold: str,
) -> dict[str, Any]:
    """Build a result 1.2.0 declaration; anything not named is unavailable with a reason."""
    require(set(phases) <= PHASES, "benchmark-phase-coverage")
    require(resources.keys() <= BENCHMARK_RESOURCES.keys(), "benchmark-resource-declaration")
    return {
        "workload_digest": workload_digest,
        "warmups": 0,
        "setup_amortization": setup_amortization,
        "cached_work": cached_work,
        "quality_threshold": quality_threshold,
        "phases": {p: phases.get(p, f"unavailable: {otherwise}") for p in sorted(PHASES)},
        "resources": {
            name: resources.get(name, f"unavailable: {otherwise}") for name in BENCHMARK_RESOURCES
        },
    }


def compare(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    for row in [left, right]:
        validate_result(row)
        require("benchmark" in row, "benchmark-declarations-required")
        require(row["outcome"]["status"] == "successful", "benchmark-outcome")
        # A failed or timed-out repetition censors the distribution: timing only the
        # survivors would bias it, so the comparison is refused rather than summarized.
        require(
            all(r["status"] == "successful" and not r["timeout"] for r in row["repetitions"]),
            "benchmark-censored-repetitions",
        )
        hardware = row["provenance"]["hardware"]
        require(
            str(hardware.get("cpu", "")).strip().lower() not in UNRECORDED
            and str(hardware.get("os", "")).strip().lower() not in UNRECORDED
            and hardware.get("memory_bytes", 0) > 0,
            "unmatched-hardware-unrecorded",
        )
        plan = row["benchmark"]
        require(set(plan["phases"]) == PHASES, "benchmark-phase-coverage")
        require(
            all(r["quality"] == "pass" for r in row["repetitions"] if r["status"] == "successful"),
            "benchmark-quality-threshold",
        )
        for phase, availability in plan["phases"].items():
            if availability == "measured":
                require(
                    all(
                        any(
                            m["phase"] == phase and m["quantity"] == "time"
                            for m in r["measurements"]
                        )
                        for r in row["repetitions"]
                        if r["status"] == "successful"
                    ),
                    "benchmark-phase-missing",
                )
        # Required resource declarations include a reason when measurement is unavailable.
        for name, quantity in BENCHMARK_RESOURCES.items():
            declaration = plan["resources"][name].strip()
            require(
                declaration == "measured"
                or (declaration.startswith("unavailable:") and len(declaration) > 13),
                "benchmark-resource-declaration",
            )
            if declaration == "measured":
                require(
                    all(
                        any(m["quantity"] == quantity for m in r["measurements"])
                        for r in row["repetitions"]
                        if r["status"] == "successful"
                    ),
                    "benchmark-resource-missing",
                )
    fields = [
        "statement",
        "relation_version",
        "numerical_semantics",
        "security_mode",
        "parameters_digest",
        "model",
        "dataset",
    ]
    require(
        all(left["scenario"][k] == right["scenario"][k] for k in fields),
        "unmatched-scientific-workload",
    )
    require(left["provenance"]["hardware"] == right["provenance"]["hardware"], "unmatched-hardware")
    require(left["benchmark"] == right["benchmark"], "unmatched-benchmark-policy")
    distributions = []
    for row in [left, right]:
        raw = [
            m["value"]
            for r in row["repetitions"]
            if r["status"] == "successful" and not r["excluded"]
            for m in r["measurements"]
            if m["phase"] == "total" and m["quantity"] == "time"
        ]
        require(len(raw) >= 2, "benchmark-repetitions-required")
        distributions.append(
            {
                "raw_seconds": raw,
                "mean_seconds": statistics.mean(raw),
                "variance_seconds2": statistics.variance(raw),
                "failures": sum(r["status"] != "successful" for r in row["repetitions"]),
                "excluded": sum(r["excluded"] for r in row["repetitions"]),
            }
        )
    return {
        "status": "diagnostic",
        "distributions": distributions,
        "limitations": [
            "Shared runner timings do not enforce performance regressions.",
            "One workload and machine do not establish global fastest performance.",
        ],
    }
