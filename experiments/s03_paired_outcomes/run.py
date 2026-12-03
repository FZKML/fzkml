"""CPU paired local/federated regression on the preregistered factorial cells."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import platform
import random
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from specifications.data_outcomes.design import check_split, validate_factorial

PLAN = Path("specifications/data_outcomes/factorial-v1.json")
ROUNDS, RATE, CLIENTS = 6, 0.25, 4
BOOTSTRAP, BOOTSTRAP_SEED = 2000, 103148
SELECTED = {"consumed_records": 32, "source_diversity": 4, "label_quality": "exact"}


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def population(cell: dict, seed: int) -> tuple[list[dict], dict[str, list[dict]]]:
    count, diversity = cell["consumed_records"], cell["source_diversity"]
    rng = random.Random(seed)
    skew = (0.65, -0.65, 0.25, -0.25)
    bad_indices = (
        set(rng.sample(range(count), count // 4)) if cell["label_quality"] != "exact" else set()
    )
    rng = random.Random(seed + 200)
    train = []
    for i in range(count):
        client = i % CLIENTS
        source = seed % CLIENTS if diversity == 1 else i % CLIENTS
        x = rng.uniform(-1, 1)
        target = 0.3 + (1.2 + skew[source]) * x + rng.uniform(-0.05, 0.05)
        train.append(
            {
                "entity": f"train-{i}",
                "duplicate_cluster": f"train-{i}",
                "site": client,
                "time": 0,
                "source": source,
                "route": client,
                "x": x,
                "y": target + (1.5 if i in bad_indices else 0),
                "corrupted": i in bad_indices,
            }
        )
    # Fixed test substreams are independent of count, diversity and treatment labels.
    test = {}
    for offset, name in enumerate(("future", "site")):
        rng = random.Random(seed + 500 + offset)
        rows = []
        for i in range(24):
            x = rng.uniform(-1, 1)
            entity = f"{name}-{i}"
            rows.append(
                {
                    "entity": entity,
                    "duplicate_cluster": entity,
                    "time": 1,
                    "site": i % 4 if name == "future" else 4 + i % 2,
                    "source": i % 4,
                    "route": i % 4,
                    "x": x,
                    "y": 0.3 + (1.2 + skew[i % 4]) * x + rng.uniform(-0.05, 0.05),
                }
            )
        test[name] = rows
        check_split(train, rows, held_out_site=name == "site")
    return train, test


def train_step(weights: tuple[float, float], rows: list[dict]) -> tuple[float, float]:
    errors = [weights[0] + weights[1] * row["x"] - row["y"] for row in rows]
    return (
        weights[0] - RATE * math.fsum(errors) / len(rows),
        weights[1]
        - RATE * math.fsum(e * r["x"] for e, r in zip(errors, rows, strict=True)) / len(rows),
    )


def quality(weights: list[tuple[float, float]], test: dict[str, list[dict]]) -> dict:
    output = {}
    for split, rows in test.items():
        residuals = []
        by_site: dict[int, list[float]] = {}
        for row in rows:
            w = weights[row["route"]] if len(weights) > 1 else weights[0]
            error = w[0] + w[1] * row["x"] - row["y"]
            residuals.append(error)
            by_site.setdefault(row["site"], []).append(error * error)
        mse = {
            str(site): {"rows": len(errors), "mse": statistics.fmean(errors)}
            for site, errors in sorted(by_site.items())
        }
        output[split] = {
            "mse": statistics.fmean(e * e for e in residuals),
            "mean_signed_residual": statistics.fmean(residuals),
            "held_out_entities": len(rows),
            "mse_by_site": mse,
            "worst_site_mse": max(entry["mse"] for entry in mse.values()),
        }
    return output


def run_arm(
    arm: str,
    seed: int,
    train: list[dict],
    test: dict[str, list[dict]],
    participants: tuple[int, ...] = (0, 1, 2, 3),
    interrupt: bool = False,
) -> dict:
    require(
        len(participants) == CLIENTS and len(set(participants)) == CLIENTS,
        "duplicate-or-missing-participant",
    )
    require(participants == tuple(range(CLIENTS)), "noncanonical-participant-order")
    require(set(participants) == {row["route"] for row in train}, "partition-coverage")
    shards = [[row for row in train if row["route"] == p] for p in participants]
    require(len({row["entity"] for row in train}) == len(train), "duplicate-training-entity")
    for split, rows in test.items():
        check_split(train, rows, held_out_site=split == "site")
    local = [(0.0, 0.0)] * CLIENTS
    global_ = (0.0, 0.0)
    start, cpu = time.perf_counter_ns(), time.process_time_ns()
    completed = 0
    metrics = None
    status, reason = "completed", None
    try:
        for _ in range(ROUNDS):
            if arm == "L":
                local = [train_step(w, rows) for w, rows in zip(local, shards, strict=True)]
            elif arm == "F":
                fitted = [train_step(global_, rows) for rows in shards]
                global_ = tuple(
                    math.fsum(w[j] * len(shard) for w, shard in zip(fitted, shards, strict=True))
                    / len(train)
                    for j in (0, 1)
                )
            else:
                raise ValueError("unsupported-arm")
            completed += 1
            if interrupt and completed == 2:
                raise InterruptedError("deliberate-stop-after-two-rounds")
        metrics = quality(local if arm == "L" else [global_], test)
    except InterruptedError as error:
        status, reason = "incomplete", str(error)
    except (ArithmeticError, KeyboardInterrupt):
        status, reason = "failed", "arithmetic-or-external-interruption"
    return {
        "arm": arm,
        "seed": seed,
        "attempt": 2 if interrupt else 1,
        "status": status,
        "reason": reason,
        "participants": list(participants),
        "partition_sizes": [len(shard) for shard in shards],
        "train_entities": len(train),
        "realized_source_counts": {
            str(p): sum(row["source"] == p for row in train)
            for p in sorted({row["source"] for row in train})
        },
        "corrupted_labels": sum(row["corrupted"] for row in train),
        "train_sha256": digest(train),
        "split_sha256": {k: digest(v) for k, v in test.items()},
        "budget": {
            "local_steps_per_participant": ROUNDS,
            "learning_rate": RATE,
            "planned_row_gradients": len(train) * ROUNDS,
            "planned_holdout_predictions": sum(len(rows) for rows in test.values()),
            "roster_sha256": digest(participants),
        },
        "completed_steps_per_participant": completed,
        "consumed_row_gradients": completed * len(train),
        "holdout_predictions": sum(len(rows) for rows in test.values()) if metrics else 0,
        "observed_training_plus_evaluation_wall_ns": time.perf_counter_ns() - start,
        "observed_training_plus_evaluation_cpu_ns": time.process_time_ns() - cpu,
        "quality": metrics,
    }


def pair(local: dict, federated: dict) -> None:
    require(
        (local["arm"], federated["arm"]) == ("L", "F") and local["seed"] == federated["seed"],
        "unmatched-seed-or-arm",
    )
    require(local["split_sha256"] == federated["split_sha256"], "paired-split-mismatch")
    require(local["train_sha256"] == federated["train_sha256"], "paired-train-mismatch")
    require(local["budget"] == federated["budget"], "paired-budget-mismatch")
    for row in (local, federated):
        if row["status"] == "completed":
            require(
                row["consumed_row_gradients"] == row["budget"]["planned_row_gradients"]
                and row["holdout_predictions"] == row["budget"]["planned_holdout_predictions"],
                "realized-budget-mismatch",
            )


def expect_rejection(fn, reason: str) -> str:
    try:
        fn()
    except ValueError as error:
        require(str(error) == reason, f"wrong-rejection:{reason}")
        return reason
    raise ValueError(f"negative-control-accepted:{reason}")


def negatives(train: list[dict], test: dict, local: dict, fed: dict) -> list[str]:
    changed_split = copy.deepcopy(fed)
    changed_split["split_sha256"]["site"] = "0" * 64
    changed_budget = copy.deepcopy(fed)
    changed_budget["budget"]["planned_row_gradients"] += 1
    leaked = copy.deepcopy(test)
    leaked["site"][0]["entity"] = train[0]["entity"]
    return [
        expect_rejection(lambda: pair(local, changed_split), "paired-split-mismatch"),
        expect_rejection(lambda: pair(local, changed_budget), "paired-budget-mismatch"),
        expect_rejection(
            lambda: run_arm("F", 0, train, test, (0, 1, 1, 3)), "duplicate-or-missing-participant"
        ),
        expect_rejection(lambda: run_arm("F", 0, train, leaked), "entity-overlap"),
    ]


def interval(deltas: list[float]) -> dict:
    rng = random.Random(BOOTSTRAP_SEED)
    draws = sorted(statistics.fmean(rng.choices(deltas, k=len(deltas))) for _ in range(BOOTSTRAP))
    return {
        "mean": statistics.fmean(deltas),
        "low": draws[50],
        "high": draws[1949],
        "complete_seed_pairs": len(deltas),
        "replications": BOOTSTRAP,
        "coverage": "descriptive-95-percentile-whole-seed-bootstrap",
    }


def report(mode: str) -> dict:
    plan_bytes = PLAN.read_bytes()
    plan = json.loads(plan_bytes)
    validate_factorial(plan)
    cells = (SELECTED,) if mode == "baseline" else tuple(plan["cells"])
    seeds = plan["seeds"][:4] if mode == "baseline" else plan["seeds"]
    artifacts = []
    for cell in cells:
        attempts = []
        for seed in seeds:
            train, test = population(cell, seed)
            local, fed = (run_arm(arm, seed, train, test) for arm in ("L", "F"))
            pair(local, fed)
            attempts.extend((local, fed))
        pairs = [
            (a, b)
            for a, b in zip(attempts[::2], attempts[1::2], strict=True)
            if a["status"] == b["status"] == "completed"
        ]
        summaries = {
            arm: {
                state: sum(rec["arm"] == arm and rec["status"] == state for rec in attempts)
                for state in ("completed", "failed", "incomplete")
            }
            for arm in ("L", "F")
        }
        for arm in ("L", "F"):
            for split in ("future", "site"):
                values = [
                    rec["quality"][split]["mse"]
                    for rec in attempts
                    if rec["arm"] == arm and rec["status"] == "completed"
                ]
                summaries[arm][f"{split}_mean_mse"] = statistics.fmean(values) if values else None
        contrast = {
            split: interval(
                [a["quality"][split]["mse"] - b["quality"][split]["mse"] for a, b in pairs]
            )
            if pairs
            else None
            for split in ("future", "site")
        }
        artifacts.append(
            {
                "cell": cell,
                "attempts": attempts,
                "arms": summaries,
                "paired_local_minus_federated_mse": contrast,
            }
        )
    for rows in zip(*(group["attempts"] for group in artifacts), strict=True):
        require(
            len({r["split_sha256"]["site"] for r in rows}) == 1
            and len({r["split_sha256"]["future"] for r in rows}) == 1,
            "factorial-evaluation-population-drift",
        )
    by_key = {
        (
            c["cell"]["consumed_records"],
            c["cell"]["label_quality"],
            c["cell"]["source_diversity"],
        ): c["attempts"]
        for c in artifacts
    }
    gain = []
    if mode == "factorial":
        for count in (8, 32):
            for label in ("exact", "quarter-corrupted"):
                same = by_key[count, label, 1]
                diverse = by_key[count, label, 4]
                for arm in ("L", "F"):
                    comparable = [
                        (a, b)
                        for a, b in zip(same, diverse, strict=True)
                        if a["arm"] == arm and a["status"] == b["status"] == "completed"
                    ]
                    for split in ("future", "site"):
                        analysis = (
                            interval(
                                [
                                    a["quality"][split]["mse"] - b["quality"][split]["mse"]
                                    for a, b in comparable
                                ]
                            )
                            if comparable
                            else None
                        )
                        gain.append(
                            {
                                "records": count,
                                "label_quality": label,
                                "arm": arm,
                                "split": split,
                                "diversity1_minus_diversity4_mse": analysis,
                            }
                        )
    train, test = population(SELECTED, 0)
    local, fed = (run_arm(arm, 0, train, test) for arm in ("L", "F"))
    stopped = run_arm("F", 0, train, test, interrupt=True)
    require(stopped["status"] == "incomplete" and stopped["quality"] is None, "interruption-lost")
    return {
        "schema_version": "s03-paired-outcomes-1.0.0",
        "mode": mode,
        "claim_ids": [],
        "publication_approved": False,
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
        "environment": {
            "execution_kind": "local",
            "workflow_run_id": None,
            "gpu": False,
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
        "data": {"license": "Apache-2.0", "origin": "formula-generated synthetic single-process"},
        "all_arm_status": {
            "L": "executed",
            "F": "executed",
            "P": "unavailable",
            "Z": "unavailable",
        },
        "unavailable_reason": "No protected/proof backend for this batch workload",
        "power_status": "not-established; descriptive pilot; four-arm decision inconclusive",
        "paired_seeds": seeds,
        "cells": artifacts,
        "diversity_contrasts": gain,
        "negative_controls": negatives(train, test, local, fed),
        "interruption_control": stopped,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "factorial"))
    args = parser.parse_args()
    print(json.dumps(report(args.mode), sort_keys=True, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
