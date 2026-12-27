"""Measure a two-layer proof certificate against checking each leaf directly (#78)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
VERSION = "fzkml-s05-recursion-1"
PROFILE: dict[str, Any] = {"repetitions": 2, "trees": [[3, 5], [3, 5, 7, 11]]}
CIRCUIT_REFUSALS = {
    "altered_leaf_proof",
    "disconnected_state",
    "duplicate_leaf",
    "mixed_context",
    "wrong_digest",
    "wrong_leaf_key",
    "wrong_sum",
}
VERIFIER_REFUSALS = {
    "missing_data": "missing-data",
    "swapped_digests": "wrong-data",
    "wrong_sum": "root-proof-rejected",
}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def call(tool: Path, *arguments: str) -> dict[str, Any]:
    result = subprocess.run(
        [str(tool), *arguments], capture_output=True, text=True, timeout=300, check=True
    )
    row: dict[str, Any] = json.loads(result.stdout)
    return row


def measure(tool: Path) -> dict[str, Any]:
    return {
        "refusals": call(tool, "refuse"),
        "runs": [
            call(tool, "measure", *(str(value) for value in tree))
            for _ in range(PROFILE["repetitions"])
            for tree in PROFILE["trees"]
        ],
    }


def analyze(raw: dict[str, Any]) -> list[dict[str, Any]]:
    require(set(raw["refusals"]) == CIRCUIT_REFUSALS, "refusal-set")
    require(all(value is True for value in raw["refusals"].values()), "altered-tree-accepted")
    result = []
    for tree in PROFILE["trees"]:
        rows = [row for row in raw["runs"] if row["leaves"] == len(tree)]
        require(len(rows) == PROFILE["repetitions"], "missing-run")
        for row in rows:
            require(row["final_state"] == sum(tree), "final-state")
            require(row["verifier_refuses"] == VERIFIER_REFUSALS, "verifier-control")
        fixed = (
            "leaf_constraints",
            "root_constraints",
            "leaf_proof_bytes_total",
            "root_proof_bytes",
            "root_public_values",
        )
        for name in fixed:
            require(len({row[name] for row in rows}) == 1, "unstable-size")
        timed = [name for name in rows[0] if "_seconds" in name]
        middle = {name: statistics.median(row[name] for row in rows) for name in timed}
        result.append(
            {"leaves": len(tree)}
            | {name: rows[0][name] for name in fixed}
            | middle
            | {
                "peak_rss_bytes": max(row["peak_rss_bytes"] for row in rows),
                "proving_over_leaves_alone": (
                    middle["leaf_prove_seconds_total"] + middle["root_prove_seconds"]
                )
                / middle["leaf_prove_seconds_total"],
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
    command = ["cargo", "build", "--release", "--locked", "--quiet", "--features", "parallel"]
    subprocess.run(
        [*command, "--bin", "recursion"],
        cwd=HERE,
        env=os.environ | {"CARGO_TARGET_DIR": str(target)},
        check=True,
    )
    raw = measure(target / "release/recursion")
    report = {
        "version": VERSION,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": dirty,
        "approved": False,
        "profile": PROFILE,
        "environment": {
            "os": platform.platform(),
            "logical_cpus": os.cpu_count(),
            "kernels": "parallel",
            "rustc": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        },
        "analysis": analyze(raw),
        "raw": raw,
    }
    if options.output:
        options.output.write_text(json.dumps(report, sort_keys=True, indent=1) + "\n")
    print(json.dumps(report["analysis"], indent=1))


if __name__ == "__main__":
    main()
