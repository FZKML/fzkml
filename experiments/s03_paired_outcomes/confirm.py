"""Run the preregistered confirmatory diversity contrasts (#103). Two of four arms exist."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import run  # noqa: E402

from specifications.data_outcomes.design import classify_gain_reference  # noqa: E402

PLAN = HERE / "confirmatory-plan-v1.json"
CELLS = [(count, label) for count in (8, 32) for label in ("exact", "quarter-corrupted")]
METRICS = ("site", "future", "worst_site")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def one_seed(seed: int) -> list[dict[str, Any]]:
    rows = []
    for count, label in CELLS:
        attempts = {}
        for diversity in (1, 4):
            cell = {
                "consumed_records": count,
                "source_diversity": diversity,
                "label_quality": label,
            }
            train, test = run.population(cell, seed)
            local, federated = (run.run_arm(arm, seed, train, test) for arm in ("L", "F"))
            run.pair(local, federated)
            attempts[diversity] = {"L": local, "F": federated}
        if attempts[1]["F"]["split_sha256"] != attempts[4]["F"]["split_sha256"]:
            raise ValueError("evaluation-population-drift")
        for arm in ("L", "F"):
            pair = [attempts[diversity][arm] for diversity in (1, 4)]
            complete = all(row["status"] == "completed" for row in pair)
            gains = None
            if complete:
                one, four = (row["quality"] for row in pair)
                gains = [
                    one["site"]["mse"] - four["site"]["mse"],
                    one["future"]["mse"] - four["future"]["mse"],
                    one["site"]["worst_site_mse"] - four["site"]["worst_site_mse"],
                ]
            rows.append({"cell": [count, label], "arm": arm, "gains": gains})
    return rows


def summarize(results: list[list[dict[str, Any]]], plan: dict[str, Any]) -> list[dict[str, Any]]:
    critical = statistics.NormalDist().inv_cdf(1 - 0.05 / len(CELLS) / 2)
    output = []
    for index in range(len(CELLS) * 2):
        rows = [seed_rows[index] for seed_rows in results]
        complete = [row["gains"] for row in rows if row["gains"] is not None]
        for column, metric in enumerate(METRICS):
            values = [gains[column] for gains in complete]
            mean = statistics.fmean(values)
            half = critical * statistics.stdev(values) / math.sqrt(len(values))
            row = {
                "records": rows[0]["cell"][0],
                "label_quality": rows[0]["cell"][1],
                "arm": rows[0]["arm"],
                "metric": metric,
                "planned_pairs": len(rows),
                "complete_pairs": len(values),
                "mean_gain": round(mean, 6),
                "low": round(mean - half, 6),
                "high": round(mean + half, 6),
            }
            if rows[0]["arm"] == "F" and metric == "site":
                row["decision"] = classify_gain_reference(
                    mean,
                    mean - half,
                    mean + half,
                    plan["minimum_useful_gain_mse"],
                    len(values) == len(rows),
                    True,
                )
            output.append(row)
    return output


def execute(seeds: list[int], workers: int) -> dict[str, Any]:
    plan = json.loads(PLAN.read_bytes())
    if plan["extends_sha256"] != sha(ROOT / plan["extends"]) or plan["generator_sha256"] != sha(
        HERE / "run.py"
    ):
        raise ValueError("plan-pin-mismatch")
    os.chdir(ROOT)
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(one_seed, seeds, chunksize=25))
    raw = [
        [None if row["gains"] is None else [round(g, 12) for g in row["gains"]] for row in rows]
        for rows in results
    ]
    return {
        "version": plan["version"],
        "plan_sha256": sha(PLAN),
        "seeds": len(seeds),
        "attempts": len(seeds) * len(CELLS) * 4,
        "failed_attempt_pairs": sum(row["gains"] is None for rows in results for row in rows),
        "raw_gains_sha256": hashlib.sha256(json.dumps(raw).encode()).hexdigest(),
        "contrasts": summarize(results, plan),
        "arms_not_run": {"P": "no protected batch relation", "Z": "no protected batch relation"},
        "scope": "one synthetic scalar regression generator; no field, privacy or proof result",
        "approved": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()
    count = json.loads(PLAN.read_bytes())["seeds"]["count"]
    report = execute([1001 * k for k in range(1, count + 1)], args.workers)
    print(json.dumps(report, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
