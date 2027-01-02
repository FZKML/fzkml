"""Run the retained forecast reference through bounded local worker processes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
FAMILY = HERE.parents[2] / "experiments/m5_s03_families"
SCHEDULE_SHA = "5e5816ee60623e5702f64c0f21b52f4d2a91b2c0b07a64489495210417bfe137"
FORECAST_SHA = "2cd2ed4638d2caceadb6838fdbb36305ec8302ef6cbeac4cd85b3e53d00d9db1"
FIXTURE_SHA = "aa2816625f4beed720971eda45fd68b74786426665367cc24d895dfdf593625f"


def pin(path: Path, expected: str) -> None:
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("retained-source-digest-mismatch")


def schedule(source: Path) -> dict[str, Any]:
    pin(source, SCHEDULE_SHA)
    model = runpy.run_path(str(source))
    result: dict[str, Any] = model["time_series"]()
    return result


def run(source: Path) -> dict[str, Any]:
    schedules = schedule(source)["availability_comparison"]["schedules"]
    pin(FAMILY / "run.py", FORECAST_SHA)
    pin(FAMILY / "fixture-v1.json", FIXTURE_SHA)
    model = runpy.run_path(str(FAMILY / "run.py"))
    fixture = json.loads((FAMILY / "fixture-v1.json").read_bytes())
    benchmark = model["forecast"](fixture["forecast"])
    rows: list[dict[str, Any]] = []
    for device, planned in schedules["staggered"]["sources"].items():
        if not planned["completed"]:
            rows.append({"device": device, "status": "modeled-memory-refusal", "worker": None})
            continue
        response = subprocess.run(
            [sys.executable, HERE, "--schedule-source", source, "--worker", device],
            check=True,
            capture_output=True,
            timeout=5,
        )
        worker = json.loads(response.stdout)
        if worker["pid"] == os.getpid() or worker["device"] != device:
            raise ValueError("invalid-worker-response")
        rows.append(
            {
                "device": device,
                "status": "admitted" if planned["admitted"] else "modeled-late",
                "modeled_completion_ms": planned["modeled_completion_ms"],
                "worker": worker,
            }
        )
    completed = [row["worker"] for row in rows if row["worker"] is not None]
    if len({row["pid"] for row in completed}) != len(completed):
        raise ValueError("worker-process-reused")
    return {
        "version": "fzkml-s06-edge-process-v1",
        "schedule": "staggered",
        "schedule_sha256": SCHEDULE_SHA,
        "forecast_fixture_sha256": FIXTURE_SHA,
        "forecast_reference": benchmark,
        "invited": len(rows),
        "completed": len(completed),
        "admitted": sum(row["status"] == "admitted" for row in rows),
        "alternate_schedule_reference": {
            field: schedules["intermittent"][field]
            for field in ("invited", "completed", "admitted")
        },
        "devices": rows,
        "execution": "one host, three independent forecast processes, local pipes",
        "deadline_and_memory": "modeled using retained #160 inputs",
        "native_transport_and_proof": "not-run",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule-source", type=Path, required=True)
    parser.add_argument("--worker", choices=("north", "south", "mountain", "coast"))
    args = parser.parse_args()
    if args.worker:
        row = schedule(args.schedule_source)["sources"][args.worker]
        result = {
            "pid": os.getpid(),
            "device": args.worker,
            "forecast_error": row["forecast_error"],
        }
    else:
        result = run(args.schedule_source)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
