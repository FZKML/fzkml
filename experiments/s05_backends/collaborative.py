"""Time three-party joint proving against a single prover on the same circuit (#81)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
VERSION = "fzkml-s05-collaborative-1"
PROFILE = {"repetitions": 3, "n": [1022, 4094, 16382], "delay_ms": [0, 10, 50], "delay_n": 1022}
FAULTS = {"corrupt": "rejected", "missing": "incomplete"}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def attempt(tool: Path, n: int, delay: int, fault: str = "none") -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as directory:
        result = subprocess.run(
            [str(tool), "run", str(n), str(delay), fault, directory],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
    row: dict[str, Any] = json.loads(result.stdout)
    return row


def cells(profile: dict[str, Any]) -> list[tuple[int, int]]:
    sizes = [(n, 0) for n in profile["n"]]
    return sizes + [(profile["delay_n"], d) for d in profile["delay_ms"] if d]


def measure(tool: Path, profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "runs": [
            attempt(tool, n, delay)
            for _ in range(profile["repetitions"])
            for n, delay in cells(profile)
        ],
        "faults": {fault: attempt(tool, 1022, 0, fault) for fault in FAULTS},
    }


def analyze(raw: dict[str, Any], profile: dict[str, Any]) -> list[dict[str, Any]]:
    for fault, status in FAULTS.items():
        row = raw["faults"][fault]
        require(row["fault"] == fault and row["status"] == status, f"{fault}-control")
    require(
        not any(party["accepted"] for party in raw["faults"]["corrupt"]["parties"]),
        "corrupt-share-accepted",
    )
    result = []
    for n, delay in cells(profile):
        rows = [r for r in raw["runs"] if (r["n"], r["injected_delay_ms_per_round"]) == (n, delay)]
        require(len(rows) == profile["repetitions"], "missing-run")
        for row in rows:
            require(row["status"] == "verified" and row["fault"] == "none", "joint-proof")
            require([p["party"] for p in row["parties"]] == [0, 1, 2], "party-set")
            require(len({p["proof"] for p in row["parties"]}) == 1, "parties-disagree")
        require(len({r["parties"][0]["proof"] for r in rows}) == len(rows), "blinder-reuse")

        def slowest(field: str, rows: list[dict[str, Any]] = rows) -> float:
            return float(statistics.median(max(p[field] for p in r["parties"]) for r in rows))

        single = statistics.median(r["single_prover_seconds"] for r in rows)
        joint = slowest("online_seconds")
        result.append(
            {
                "n": n,
                "delay_ms_per_round": delay,
                "constraints": rows[0]["constraints"],
                "setup_seconds": statistics.median(r["setup_seconds"] for r in rows),
                "single_prover_seconds": single,
                "preprocessing_seconds": slowest("preprocessing_seconds"),
                "joint_seconds": joint,
                "joint_over_single": joint / single,
                "rounds": rows[0]["parties"][0]["rounds"],
                "party_payload_bytes": sum(p["payload_bytes_sent"] for p in rows[0]["parties"]),
                "dealer_bytes": rows[0]["dealer_bytes"],
                "party_peak_rss_bytes": slowest("peak_rss_bytes"),
            }
        )
    return result


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    dirty = bool(git("status", "--porcelain"))
    target = Path(os.environ.get("CARGO_TARGET_DIR", HERE / "target"))
    subprocess.run(
        ["cargo", "build", "--release", "--locked", "--quiet", "--bin", "collaborative"],
        cwd=HERE,
        env=os.environ | {"CARGO_TARGET_DIR": str(target)},
        check=True,
    )
    raw = measure(target / "release/collaborative", PROFILE)
    report = {
        "version": VERSION,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": dirty,
        "approved": False,
        "profile": PROFILE,
        "environment": {
            "os": platform.platform(),
            "logical_cpus": os.cpu_count(),
            "rustc": subprocess.check_output(["rustc", "--version"], text=True).strip(),
            "network": "TCP on one host; delay is a sleep before each round's receives",
        },
        "analysis": analyze(raw, PROFILE),
        "raw": raw,
    }
    if options.output:
        options.output.write_text(json.dumps(report, sort_keys=True, indent=1) + "\n")
    print(json.dumps(report["analysis"], indent=1))


if __name__ == "__main__":
    main()
