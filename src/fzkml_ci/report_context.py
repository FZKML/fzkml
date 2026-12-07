"""Optional CI-04 report context bound to existing raw result records."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from .publication import canonical_digest
from .validate import ROOT, Invalid, load, public_tree, require, validate_bundle

UNAVAILABLE = {"failed", "not-run", "unsupported", "inconclusive"}
ADDITIVE = {
    "wall": ("time", "s"),
    "cpu": ("time", "s"),
    "socket_sent": ("communication", "byte"),
    "socket_received": ("communication", "byte"),
    "payload": ("communication", "byte"),
}


def observer_scope(observer: dict[str, Any]) -> None:
    require(
        isinstance(observer, dict)
        and set(observer) == {"status", "audience", "scope"}
        and observer["status"] in {"declared", "unavailable"}
        and (
            observer["audience"] is None
            if observer["status"] == "unavailable"
            else isinstance(observer["audience"], str) and bool(observer["audience"].strip())
        )
        and isinstance(observer["scope"], str)
        and bool(observer["scope"].strip()),
        "report-observer-scope",
    )


def uncertainty(result: dict[str, Any], record: dict[str, Any]) -> None:
    require(isinstance(record, dict), "report-uncertainty-record")
    status = record.get("status")
    if status in UNAVAILABLE:
        require(
            set(record) == {"status", "reason"}
            and isinstance(record["reason"], str)
            and bool(record["reason"].strip()),
            "report-uncertainty-unavailable",
        )
        return
    successful = sum(
        r["status"] == "successful" and not r["excluded"] for r in result["repetitions"]
    )
    require(
        status == "estimated"
        and result["outcome"]["status"] == "successful"
        and set(record) == {"status", "method", "unit", "lower", "upper", "sample_count"}
        and isinstance(record["method"], str)
        and bool(record["method"].strip())
        and record["unit"] in {"s", "byte", "ratio", "count"}
        and type(record["sample_count"]) is int
        and 2 <= record["sample_count"] <= successful
        and type(record["lower"]) in (int, float)
        and type(record["upper"]) in (int, float)
        and record["lower"] <= record["upper"],
        "report-uncertainty-estimate",
    )


def event_costs(result: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    repetitions = {r["id"]: r for r in result["repetitions"]}
    counted: dict[str, tuple[str, dict[str, Any]]] = {}
    seen_ids: set[str] = set()
    seen_positions: set[tuple[str, int]] = set()
    totals: dict[tuple[str, str, str, str, str, bool], int | float] = defaultdict(int)
    for event in events:
        require(
            isinstance(event, dict)
            and set(event) == {"id", "repetition", "measurement_index", "reuse_of", "basis"}
            and isinstance(event["id"], str)
            and bool(event["id"].strip())
            and event["id"] not in seen_ids
            and isinstance(event["repetition"], str)
            and event["repetition"] in repetitions
            and type(event["measurement_index"]) is int,
            "report-cost-event-identity",
        )
        repetition = repetitions[event["repetition"]]
        index = event["measurement_index"]
        position = (event["repetition"], index)
        require(
            0 <= index < len(repetition["measurements"]) and position not in seen_positions,
            "report-cost-measurement-reference",
        )
        seen_ids.add(event["id"])
        seen_positions.add(position)
        measurement = repetition["measurements"][index]
        basis = event["basis"]
        require(
            isinstance(basis, str)
            and ADDITIVE.get(basis) == (measurement["quantity"], measurement["unit"]),
            "report-cost-basis",
        )
        origin = event["reuse_of"]
        if origin is not None:
            require(
                isinstance(origin, str) and counted.get(origin) == (basis, measurement),
                "report-cost-reuse-reference",
            )
            continue
        counted[event["id"]] = (basis, measurement)
        key = (
            measurement["phase"],
            basis,
            measurement["quantity"],
            measurement["unit"],
            repetition["status"],
            repetition["excluded"],
        )
        totals[key] += measurement["value"]
    return [
        {
            "phase": phase,
            "basis": basis,
            "quantity": quantity,
            "unit": unit,
            "repetition_status": status,
            "excluded": excluded,
            "value": value,
        }
        for (phase, basis, quantity, unit, status, excluded), value in sorted(totals.items())
    ]


def summarize(
    bundle: dict[str, Any], context: dict[str, Any], claims: dict[str, Any]
) -> list[dict[str, Any]]:
    validate_bundle(bundle, claims)
    public_tree(context)
    require(
        isinstance(context, dict)
        and set(context) == {"version", "bundle_digest", "runs"}
        and type(context["version"]) is int
        and context["version"] == 1
        and context["bundle_digest"] == canonical_digest(bundle)
        and isinstance(context["runs"], list),
        "report-context-bundle",
    )
    results = {r["run_id"]: r for r in bundle["results"]}
    seen: set[str] = set()
    summaries = []
    for record in context["runs"]:
        require(
            isinstance(record, dict)
            and set(record) == {"run_id", "observer", "uncertainty", "events"}
            and isinstance(record["run_id"], str)
            and record["run_id"] in results
            and record["run_id"] not in seen
            and isinstance(record["events"], list),
            "report-context-run",
        )
        result = results[record["run_id"]]
        seen.add(result["run_id"])
        observer_scope(record["observer"])
        uncertainty(result, record["uncertainty"])
        summaries.append(
            {
                "run_id": result["run_id"],
                "source_commit": result["provenance"]["source_commit"],
                "outcome": result["outcome"],
                "observer": record["observer"],
                "uncertainty": record["uncertainty"],
                "reused_events": [
                    {"id": event["id"], "origin": event["reuse_of"]}
                    for event in record["events"]
                    if event["reuse_of"] is not None
                ],
                "event_costs_by_phase_and_unit": event_costs(result, record["events"]),
            }
        )
    return summaries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("context", type=Path)
    args = parser.parse_args()
    try:
        output = summarize(
            load(args.bundle), load(args.context), load(ROOT / "claims/registry.json")
        )
    except (OSError, Invalid, KeyError, TypeError):
        print("report context verification failed", file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
