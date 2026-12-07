"""Paired local and ordinary federated baseline on one preregistered cell (#148).

Executes arms L (local-only) and F (ordinary federation) of the #103 factorial
preregistration on one count/diversity/label cell, on CPU, with the same
synthetic population, splits, paired seeds and declared budgets. Arms P
(protected aggregation) and Z (P with proofs) are recorded as unexecuted. This
measures two arms; it does not decide the four-arm hypothesis or the
diversity contrast.

The generator, the two training loops and the split checks are adapted from
`experiments/s03_paired_outcomes/run.py` at commit 39d82b9 and
`specifications/data_outcomes/design.py` (#128), both Apache-2.0 with DCO
sign-off, on `codex/s03/authoritative-research-registry`.

Usage (repository root):
  PYTHONPATH=src uv run --locked python experiments/s03_paired_cell/paired_cell.py run \
      --output DIR/cell.json
  PYTHONPATH=src uv run --locked python experiments/s03_paired_cell/paired_cell.py check
Exit codes: 0 success, 1 rejected or not reproduced, 2 usage or input/output error.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PLAN = "specifications/data_outcomes/factorial-v1.json"
# SHA-256 of the preregistration bytes as committed in 62404a6 (#128); blob a4470ae.
PLAN_SHA256 = "ddb3b17e3cbbbc3d37fc297620ca1b60d9851439389dcb1e878ffacd572b32ba"
INITIAL_STATE = "specs/models/initial-state-s03-paired-cell.json"
EVIDENCE = "experiments/s03_paired_cell/cell-v1.json"
REPRODUCE = (
    "PYTHONPATH=src uv run --locked python experiments/s03_paired_cell/paired_cell.py "
    "run --output <new-dir>/cell.json"
)
SELECTED = {"consumed_records": 32, "source_diversity": 4, "label_quality": "exact"}
ARMS = ("L", "F", "P", "Z")
EXECUTED = ("L", "F")
CLIENTS, STEPS, RATE, HOLDOUT_ROWS = 4, 6, 0.25, 24
# Preregistration v0.1: whole-seed paired bootstrap, 10,000 resamples, seed 20261124.
BOOTSTRAP, BOOTSTRAP_SEED = 10_000, 20261124
SPLITS = ("future", "site")
# Deliberate interruption: (arm, seed, attempt) -> stop after this many steps.
INTERRUPTIONS: dict[tuple[str, int, int], int] = {("F", 0, 1): 2}
SKEW = (0.65, -0.65, 0.25, -0.25)
UTILITY_METRIC = "held-out-future-time-mse-mean-over-paired-seeds"
UNEXECUTED_REASON = {
    "P": (
        "unexecuted in this pilot: no versioned protected batch-aggregation backend for this "
        "workload; a clear simulator is never labelled protected federation"
    ),
    "Z": (
        "unexecuted in this pilot: no genuine proof relation for this batch workload; a mock "
        "or development proof never satisfies the proof-backed arm"
    ),
}
INTENTIONAL_DIFFERENCES = [
    "L keeps four separate per-client models and predicts each held-out row with the model "
    "of its public, fixed route; F broadcasts one model and predicts every row with it.",
    "F count-weights one update per client into a global model after every step "
    "(six aggregations); L performs no aggregation. Row gradients and held-out predictions "
    "per completed attempt are equal.",
    "F seed 0 attempt 1 is deliberately interrupted after 2 of 6 steps and retained as "
    "incomplete; attempt 2 reruns it from the same initial state within the preregistered "
    "two-attempt limit. L has no interrupted attempt.",
]
Row = dict[str, Any]
Weights = tuple[float, float]


class PilotError(ValueError):
    pass


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise PilotError(reason)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def read_json(relative: str) -> Any:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def preregistration() -> dict[str, Any]:
    """The #128 plan, pinned by hash; the selected cell and seeds must be in it."""
    data = (ROOT / PLAN).read_bytes()
    require(hashlib.sha256(data).hexdigest() == PLAN_SHA256, "preregistration-hash-differs")
    plan: dict[str, Any] = json.loads(data)
    require(plan["arms"] == list(ARMS), "preregistered-arms-differ")
    require(plan["seeds"] == list(range(20)), "preregistered-seeds-differ")
    require(SELECTED in plan["cells"], "cell-not-preregistered")
    require(
        plan["budget"]["gpu"] is False and plan["budget"]["attempts_per_seed"] == 2,
        "preregistered-budget-differs",
    )
    return plan


def initial_state() -> dict[str, Any]:
    state: dict[str, Any] = read_json(INITIAL_STATE)
    require(
        state["model"] == {"intercept": 0, "slope": 0}
        and state["steps_per_participant"] == STEPS
        and Fraction(state["learning_rate"]) == Fraction(RATE),
        "initial-state-differs-from-pilot",
    )
    return state


def check_split(
    train: Sequence[Mapping[str, Any]], test: Sequence[Mapping[str, Any]], site: bool
) -> None:
    """Held-out entity, duplicate, future-time and (site split) site checks from #128."""
    require(bool(train) and bool(test), "empty-evaluation-split")
    require(not {r["entity"] for r in train} & {r["entity"] for r in test}, "entity-overlap")
    require(
        not {r["duplicate_cluster"] for r in train} & {r["duplicate_cluster"] for r in test},
        "duplicate-cluster-overlap",
    )
    require(max(r["time"] for r in train) < min(r["time"] for r in test), "future-time-leakage")
    if site:
        require(not {r["site"] for r in train} & {r["site"] for r in test}, "site-overlap")


def population(cell: Mapping[str, Any], seed: int) -> tuple[list[Row], dict[str, list[Row]]]:
    """Formula-generated scalar regressions with four source slopes (Apache-2.0)."""
    count, diversity = cell["consumed_records"], cell["source_diversity"]
    rng = random.Random(seed)
    corrupted = (
        set(rng.sample(range(count), count // 4)) if cell["label_quality"] != "exact" else set()
    )
    rng = random.Random(seed + 200)
    train: list[Row] = []
    for i in range(count):
        client = i % CLIENTS
        source = seed % CLIENTS if diversity == 1 else i % CLIENTS
        x = rng.uniform(-1, 1)
        target = 0.3 + (1.2 + SKEW[source]) * x + rng.uniform(-0.05, 0.05)
        train.append(
            {
                "entity": f"train-{i}",
                "duplicate_cluster": f"train-{i}",
                "site": client,
                "time": 0,
                "source": source,
                "route": client,
                "x": x,
                "y": target + (1.5 if i in corrupted else 0),
                "corrupted": i in corrupted,
            }
        )
    # Holdout substreams depend on the seed only, not on the cell or the arm.
    test: dict[str, list[Row]] = {}
    for offset, name in enumerate(SPLITS):
        rng = random.Random(seed + 500 + offset)
        rows = []
        for i in range(HOLDOUT_ROWS):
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
                    "y": 0.3 + (1.2 + SKEW[i % 4]) * x + rng.uniform(-0.05, 0.05),
                }
            )
        test[name] = rows
        check_split(train, rows, site=name == "site")
    return train, test


def budget(train: Sequence[Row], test: Mapping[str, Sequence[Row]]) -> dict[str, Any]:
    return {
        "participants": CLIENTS,
        "steps_per_participant": STEPS,
        "learning_rate": str(Fraction(RATE)),
        "planned_row_gradients": len(train) * STEPS,
        "planned_holdout_predictions": sum(len(rows) for rows in test.values()),
        "roster_digest": digest(list(range(CLIENTS))),
    }


def train_step(weights: Weights, rows: Sequence[Row]) -> Weights:
    errors = [weights[0] + weights[1] * row["x"] - row["y"] for row in rows]
    return (
        weights[0] - RATE * math.fsum(errors) / len(rows),
        weights[1]
        - RATE * math.fsum(e * r["x"] for e, r in zip(errors, rows, strict=True)) / len(rows),
    )


def quality(models: Sequence[Weights], test: Mapping[str, Sequence[Row]]) -> dict[str, Any]:
    output = {}
    for split, rows in test.items():
        residuals = []
        by_site: dict[int, list[float]] = {}
        for row in rows:
            w = models[row["route"]] if len(models) > 1 else models[0]
            error = w[0] + w[1] * row["x"] - row["y"]
            residuals.append(error)
            by_site.setdefault(row["site"], []).append(error * error)
        sites = {
            str(site): {"rows": len(errors), "mse": statistics.fmean(errors)}
            for site, errors in sorted(by_site.items())
        }
        output[split] = {
            "mse": statistics.fmean(e * e for e in residuals),
            "mean_signed_residual": statistics.fmean(residuals),
            "held_out_entities": len({row["entity"] for row in rows}),
            "mse_by_site": sites,
            "worst_site_mse": max(entry["mse"] for entry in sites.values()),
        }
    return output


class Interrupted(Exception):
    pass


def run_attempt(
    arm: str,
    seed: int,
    attempt: int,
    train: list[Row],
    test: dict[str, list[Row]],
    participants: tuple[int, ...] = tuple(range(CLIENTS)),
    stop_after: int | None = None,
) -> tuple[dict[str, Any], float]:
    """One attempt; returns its deterministic record and its wall time in seconds."""
    require(arm in EXECUTED, "unexecutable-arm")
    require(
        sorted(participants) == list(range(CLIENTS)) and len(participants) == CLIENTS,
        "duplicate-or-missing-participant",
    )
    require(len({row["entity"] for row in train}) == len(train), "duplicate-training-entity")
    for split, rows in test.items():
        check_split(train, rows, site=split == "site")
    shards = [[row for row in train if row["route"] == p] for p in participants]
    local: list[Weights] = [(0.0, 0.0)] * CLIENTS
    shared: Weights = (0.0, 0.0)
    started = time.perf_counter()
    completed, status, reason, metrics = 0, "completed", None, None
    try:
        for _ in range(STEPS):
            if stop_after is not None and completed == stop_after:
                raise Interrupted(f"deliberate-stop-after-{completed}-of-{STEPS}-steps")
            if arm == "L":
                local = [train_step(w, rows) for w, rows in zip(local, shards, strict=True)]
            else:
                fitted = [train_step(shared, rows) for rows in shards]
                shared = (
                    math.fsum(w[0] * len(s) for w, s in zip(fitted, shards, strict=True))
                    / len(train),
                    math.fsum(w[1] * len(s) for w, s in zip(fitted, shards, strict=True))
                    / len(train),
                )
            completed += 1
        models = local if arm == "L" else [shared]
        if not all(math.isfinite(v) for w in models for v in w):
            raise ArithmeticError("non-finite-model")
        metrics = quality(models, test)
    except Interrupted as stop:
        status, reason = "incomplete", str(stop)
    except (ArithmeticError, ValueError) as error:  # overflow, or inf - inf inside math.fsum
        status, reason, metrics = "failed", type(error).__name__ + ": " + str(error), None
    models = local if arm == "L" else [shared]
    record = {
        "arm": arm,
        "seed": seed,
        "attempt": attempt,
        "status": status,
        "reason": reason,
        "participants": list(participants),
        "partition_sizes": [len(shard) for shard in shards],
        "train_sha256": digest(train),
        "split_sha256": {name: digest(rows) for name, rows in test.items()},
        "budget": budget(train, test),
        "completed_steps_per_participant": completed,
        "consumed_row_gradients": completed * len(train),
        "holdout_predictions": (
            sum(len(rows) for rows in test.values()) if metrics is not None else 0
        ),
        "final_models": [list(w) for w in models] if status == "completed" else None,
        "quality": metrics,
    }
    return record, time.perf_counter() - started


def pair(local: Mapping[str, Any], federated: Mapping[str, Any]) -> None:
    """A paired comparison exists only for matched seed, splits, population and budget."""
    require(
        (local["arm"], federated["arm"]) == ("L", "F") and local["seed"] == federated["seed"],
        "unmatched-seed-or-arm",
    )
    require(local["split_sha256"] == federated["split_sha256"], "paired-split-mismatch")
    require(local["train_sha256"] == federated["train_sha256"], "paired-train-mismatch")
    require(local["budget"] == federated["budget"], "paired-budget-mismatch")
    for row in (local, federated):
        require(row["status"] == "completed", "paired-attempt-not-completed")
        require(
            row["consumed_row_gradients"] == row["budget"]["planned_row_gradients"]
            and row["holdout_predictions"] == row["budget"]["planned_holdout_predictions"],
            "realized-budget-mismatch",
        )


def interval(deltas: Sequence[float]) -> dict[str, Any]:
    rng = random.Random(BOOTSTRAP_SEED)
    draws = sorted(statistics.fmean(rng.choices(deltas, k=len(deltas))) for _ in range(BOOTSTRAP))
    return {
        "mean": statistics.fmean(deltas),
        "median": statistics.median(deltas),
        "low": draws[BOOTSTRAP // 40],
        "high": draws[BOOTSTRAP - 1 - BOOTSTRAP // 40],
        "complete_seed_pairs": len(deltas),
        "resamples": BOOTSTRAP,
        "analysis_seed": BOOTSTRAP_SEED,
        "coverage": "descriptive 95% percentile bootstrap over whole paired seeds",
    }


def expect_rejection(action: Callable[[], object], reason: str) -> str:
    try:
        action()
    except PilotError as error:
        require(str(error) == reason, "wrong-rejection:" + reason)
        return reason
    raise PilotError("negative-control-accepted:" + reason)


def negative_controls(
    train: list[Row], test: dict[str, list[Row]], local: dict[str, Any], fed: dict[str, Any]
) -> list[str]:
    split = copy.deepcopy(fed)
    split["split_sha256"]["site"] = digest("drifted")
    population_ = copy.deepcopy(fed)
    population_["train_sha256"] = digest("drifted")
    budget_ = copy.deepcopy(fed)
    budget_["budget"]["planned_row_gradients"] += 1
    stopped = run_attempt("F", fed["seed"], 2, train, test, stop_after=2)[0]
    leaked = copy.deepcopy(test)
    leaked["site"][0]["entity"] = train[0]["entity"]
    return [
        expect_rejection(lambda: pair(local, split), "paired-split-mismatch"),
        expect_rejection(lambda: pair(local, population_), "paired-train-mismatch"),
        expect_rejection(lambda: pair(local, budget_), "paired-budget-mismatch"),
        expect_rejection(lambda: pair(local, stopped), "paired-attempt-not-completed"),
        expect_rejection(
            lambda: run_attempt("F", 0, 1, train, test, (0, 1, 1, 3)),
            "duplicate-or-missing-participant",
        ),
        expect_rejection(lambda: run_attempt("F", 0, 1, train, leaked), "entity-overlap"),
        expect_rejection(lambda: run_attempt("P", 0, 1, train, test), "unexecutable-arm"),
    ]


def execute(
    seeds: Sequence[int] | None = None,
    interruptions: Mapping[tuple[str, int, int], int] | None = None,
    populate: Callable[[Mapping[str, Any], int], tuple[list[Row], dict[str, list[Row]]]]
    | None = None,
) -> tuple[dict[str, Any], dict[str, float]]:
    """Run the cell; returns the deterministic result and per-attempt wall seconds."""
    plan = preregistration()
    state = initial_state()
    seeds = list(plan["seeds"]) if seeds is None else list(seeds)
    require(set(seeds) <= set(plan["seeds"]), "seed-not-preregistered")
    stops = INTERRUPTIONS if interruptions is None else interruptions
    populate = population if populate is None else populate
    attempts: list[dict[str, Any]] = []
    wall: dict[str, float] = {}
    pairs: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    realized: list[dict[str, Any]] = []
    for seed in seeds:
        train, test = populate(SELECTED, seed)
        realized.append(
            {
                "seed": seed,
                "train_entities": len({row["entity"] for row in train}),
                "train_rows": len(train),
                "duplicate_clusters": len({row["duplicate_cluster"] for row in train}),
                "sources": {
                    str(s): sum(row["source"] == s for row in train)
                    for s in sorted({row["source"] for row in train})
                },
                "corrupted_labels": sum(row["corrupted"] for row in train),
                "held_out_entities": {
                    name: len({row["entity"] for row in rows}) for name, rows in test.items()
                },
                "train_sha256": digest(train),
                "split_sha256": {name: digest(rows) for name, rows in test.items()},
            }
        )
        chosen: dict[str, dict[str, Any]] = {}
        for arm in EXECUTED:
            for attempt in (1, 2):
                record, seconds = run_attempt(
                    arm, seed, attempt, train, test, stop_after=stops.get((arm, seed, attempt))
                )
                attempts.append(record)
                wall[f"{arm}-{seed}-{attempt}"] = seconds
                if record["status"] == "completed":
                    chosen[arm] = record
                    break
        same = {
            (r["train_sha256"], canonical(r["split_sha256"])) for r in attempts if r["seed"] == seed
        }
        require(len(same) == 1, "attempt-population-drift")
        if set(chosen) != set(EXECUTED):
            missing.append(
                {
                    "seed": seed,
                    "completed_arms": sorted(chosen),
                    "reason": "no completed attempt within two attempts; quality not imputed",
                }
            )
            continue
        pair(chosen["L"], chosen["F"])
        pairs.append(
            {
                "seed": seed,
                "attempts": {"L": chosen["L"]["attempt"], "F": chosen["F"]["attempt"]},
                "split_sha256": chosen["L"]["split_sha256"],
                "local_minus_federated_mse": {
                    split: chosen["L"]["quality"][split]["mse"]
                    - chosen["F"]["quality"][split]["mse"]
                    for split in SPLITS
                },
            }
        )
    arms: dict[str, Any] = {}
    for arm in EXECUTED:
        rows = [r for r in attempts if r["arm"] == arm]
        done = [r for r in rows if r["status"] == "completed"]
        arms[arm] = {
            "status": "executed",
            "attempts": {
                state_: sum(r["status"] == state_ for r in rows)
                for state_ in ("completed", "failed", "incomplete")
            },
            "seeds_with_completed_attempt": sorted({r["seed"] for r in done}),
            "consumed_row_gradients": sum(r["consumed_row_gradients"] for r in rows),
        }
        for split in SPLITS:
            arms[arm][f"{split}_mean_mse"] = (
                statistics.fmean(r["quality"][split]["mse"] for r in done) if done else None
            )
            arms[arm][f"{split}_mean_worst_site_mse"] = (
                statistics.fmean(r["quality"][split]["worst_site_mse"] for r in done)
                if done
                else None
            )
    for arm in ARMS:
        if arm not in EXECUTED:
            arms[arm] = {"status": "unexecuted", "reason": UNEXECUTED_REASON[arm], "attempts": 0}
    federated = sorted(
        (r for r in attempts if r["arm"] == "F" and r["status"] == "completed"),
        key=lambda r: int(r["seed"]),
    )
    release = digest(
        {
            "cell": SELECTED,
            "arm": "F",
            "model_id": state["model_id"],
            "model_version": "1",
            "seeds": [r["seed"] for r in federated],
            "final_models": [r["final_models"] for r in federated],
        }
    ).removeprefix("sha256:")
    mean_future = arms["F"]["future_mean_mse"]
    train0, test0 = populate(SELECTED, seeds[0])
    reference = {arm: run_attempt(arm, seeds[0], 1, train0, test0)[0] for arm in EXECUTED}
    result = {
        "schema": "s03-paired-cell-result-1",
        "issue": 148,
        "plan": {"path": PLAN, "sha256": PLAN_SHA256, "version": plan["version"]},
        "cell": SELECTED,
        "paired_seeds": seeds,
        "model": {
            "model_id": state["model_id"],
            "model_version": "1",
            "optimizer": state["optimizer"],
            "initialization_digest": digest(state),
        },
        "declared_budget": {
            **budget(train0, test0),
            "attempts_per_seed": plan["budget"]["attempts_per_seed"],
            "per_attempt_seconds": plan["budget"]["per_attempt_seconds"],
            "cpu_workers": 1,
            "gpu": False,
        },
        "intentional_differences": INTENTIONAL_DIFFERENCES,
        "realized_population": realized,
        "arms": arms,
        "attempts": attempts,
        "pairs": pairs,
        "missing_pairs": missing,
        "paired_local_minus_federated_mse": {
            split: interval([p["local_minus_federated_mse"][split] for p in pairs])
            if pairs
            else None
            for split in SPLITS
        },
        "negative_controls": negative_controls(train0, test0, reference["L"], reference["F"]),
        "utility": {
            "arm": "F",
            "release_id": release,
            "metric": UTILITY_METRIC,
            "value": None if mean_future is None else str(Fraction(mean_future)),
            "value_binary64": mean_future,
        },
        "scope": (
            "Measures the local (L) and ordinary federated (F) arms of one preregistered cell. "
            "P and Z are unexecuted. It does not decide the four-arm hypothesis, the "
            "diversity contrast or any claim; the intervals are descriptive."
        ),
        "reproduce": REPRODUCE,
    }
    return result, wall


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def file_digest(relative: str) -> str:
    return "sha256:" + hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()


def result_bundle(result: dict[str, Any], wall: Mapping[str, float], commit: str) -> Any:
    """The same attempts as #15 result-1.1.0 rows: one row per arm and paired seed."""
    common: dict[str, Any] = {
        "schema_version": "1.1.0",
        "claim_ids": [],
        "provenance": {
            "source_commit": commit,
            "workflow_path": None,
            "workflow_run": None,
            "toolchain": "python-" + platform.python_version(),
            "dependency_digest": file_digest("uv.lock"),
            "hardware": {
                "cpu": platform.machine() or "unknown",
                "memory_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
                "accelerator": "none",
                "os": platform.system() or "unknown",
                "runner_image_revision": "unavailable",
            },
            "execution_kind": "local",
        },
        "limitations": [
            "Synthetic formula-generated data; one preregistered cell; descriptive only.",
            "No proof key or circuit exists for ordinary training: key and circuit digests are "
            "zero.",
            "Held-out MSE is in the pilot result (cell-v1.json); the result-1.1.0 quality "
            "quantity is a [0,1] ratio and cannot carry MSE (preregistration v0.1).",
        ],
        "publication_review": {
            "approved": False,
            "review_id": "synthetic:s03-paired-cell-review-pending",
        },
    }
    zero = "sha256:" + "0" * 64
    rows = []
    for arm in ARMS:
        for seed in result["paired_seeds"]:
            records = [r for r in result["attempts"] if r["arm"] == arm and r["seed"] == seed]
            executed = arm in EXECUTED
            row = copy.deepcopy(common)
            row["run_id"] = f"synthetic:s03-paired-cell-{arm}-seed-{seed}"
            row["scenario"] = {
                "id": f"s03-paired-cell-{arm}",
                "statement": "issue-148-paired-local-federated-cell",
                "relation_version": "not-applicable",
                "numerical_semantics": "ieee754-binary64-fsum",
                "backend": "cpu-python-reference" if executed else "unavailable",
                "security_mode": "synthetic-test",
                "parameters_digest": digest(result["declared_budget"]),
                "key_digest": zero,
                "program_digest": file_digest("experiments/s03_paired_cell/paired_cell.py"),
                "circuit_digest": zero,
                "model": {
                    "id": "synthetic:s03-paired-cell-linear",
                    "version": "1",
                    "digest": result["model"]["initialization_digest"],
                    "license": "Apache-2.0",
                    "publication": "permitted",
                },
                "dataset": {
                    "id": "synthetic:s03-paired-cell-population",
                    "version": "1",
                    "digest": digest(result["realized_population"]),
                    "license": "Apache-2.0",
                    "publication": "permitted",
                },
            }
            row["randomness"] = {
                "public_experiment_seed": seed,
                "protocol_randomness": "not-applicable",
                "dp_randomness": "not-applicable",
            }
            reps = [
                {
                    "id": f"{arm}-seed-{seed}-attempt-{r['attempt']}",
                    "attempt": r["attempt"],
                    "status": {
                        "completed": "successful",
                        "incomplete": "inconclusive",
                        "failed": "failed",
                    }[r["status"]],
                    "timeout": False,
                    "excluded": r["status"] != "completed",
                    "reason": r["reason"] or "completed all declared steps and predictions",
                    "measurements": [
                        {
                            "phase": "end-to-end",
                            "quantity": "time",
                            "unit": "s",
                            "value": wall[f"{arm}-{seed}-{r['attempt']}"],
                        }
                    ],
                    "quality": "not-measured",
                }
                for r in records
            ]
            row["repetitions"] = reps
            row["metrics"] = []
            if not executed:
                outcome = {"status": "not-run", "reason": UNEXECUTED_REASON[arm]}
            elif any(r["status"] == "successful" for r in reps):
                outcome = {"status": "successful", "reason": "a completed attempt is retained"}
            elif all(r["status"] == "failed" for r in reps):
                outcome = {"status": "failed", "reason": "every attempt failed"}
            else:
                outcome = {"status": "inconclusive", "reason": "no completed attempt"}
            row["outcome"] = outcome
            rows.append(row)
    return {"schema_version": "1.1.0", "results": rows}


def validate_result_bundle(bundle: Any) -> None:
    from fzkml_ci.validate import load, validate_bundle

    validate_bundle(bundle, load(ROOT / "claims/registry.json"))


def report() -> dict[str, Any]:
    started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    clock, cpu = time.perf_counter(), time.process_time()
    result, wall = execute()
    elapsed, cpu_seconds = time.perf_counter() - clock, time.process_time() - cpu
    commit = git("rev-parse", "HEAD")
    bundle = result_bundle(result, wall, commit)
    validate_result_bundle(bundle)
    return {
        "result": result,
        "result_digest": digest(result),
        "run": {
            "started_at": started_at,
            "source_commit": commit,
            "source_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "gpu": False,
            "wall_seconds": elapsed,
            "cpu_seconds": cpu_seconds,
            "note": "Only `result` is deterministic and digest-bound; this block is not.",
        },
        "result_1_1_0": bundle,
    }


def summary(document: Mapping[str, Any]) -> dict[str, Any]:
    result = document["result"]
    return {
        "result_digest": document["result_digest"],
        "arms": {
            arm: {k: v for k, v in body.items() if k != "seeds_with_completed_attempt"}
            for arm, body in result["arms"].items()
        },
        "utility": result["utility"],
        "missing_pairs": len(result["missing_pairs"]),
        "wall_seconds": document["run"]["wall_seconds"],
    }


def check(path: Path) -> dict[str, Any]:
    """Recompute the deterministic result and compare with the checked-in evidence."""
    evidence = json.loads(path.read_text(encoding="utf-8"))
    require(digest(evidence["result"]) == evidence["result_digest"], "evidence-digest-differs")
    result, _ = execute()
    require(digest(result) == evidence["result_digest"], "evidence-not-reproduced")
    validate_result_bundle(evidence["result_1_1_0"])
    return {"reproduced": True, "result_digest": evidence["result_digest"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--output", type=Path)
    verify = commands.add_parser("check")
    verify.add_argument("--evidence", type=Path, default=ROOT / EVIDENCE)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            document = report()
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(
                    json.dumps(document, indent=1, sort_keys=True, allow_nan=False) + "\n",
                    encoding="utf-8",
                )
            output = summary(document)
        else:
            output = check(args.evidence)
    except (OSError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        print("paired cell input error: " + str(error), file=sys.stderr)
        return 2
    except (PilotError, ValueError, KeyError, TypeError) as error:
        print("paired cell rejected: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
