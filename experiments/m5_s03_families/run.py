"""Bounded exact synthetic workload references with per-workload measurements."""

from __future__ import annotations

import copy
import hashlib
import json
import platform
import subprocess
import time
import tracemalloc
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def rows(value: list, types: tuple[type, ...]) -> None:
    require(type(value) is list and 0 < len(value) <= 16, "row-count")
    for row in value:
        require(
            type(row) is list
            and len(row) == len(types)
            and all(type(x) is t for x, t in zip(row, types, strict=True)),
            "row-type",
        )
        require(
            all((abs(x) <= 32 if type(x) is int else 0 < len(x) <= 24) for x in row), "value-domain"
        )


def split(train: list, held_out: list) -> None:
    require(not {r[0] for r in train} & {r[0] for r in held_out}, "entity-overlap")


def mse(predictions: list, targets: list) -> Q:
    return sum((Q(a) - b) ** 2 for a, b in zip(predictions, targets, strict=True)) / len(targets)


def correspondence(data: dict) -> dict:
    views = data["train_views"]
    target = data["paired_targets"]
    permuted = data["permuted_targets"]
    held_out = data["held_out"]
    for items in (views, target, permuted):
        rows(items, (str, int))
    rows(held_out, (str, int, int))
    split(views, held_out)
    ids = [r[0] for r in views]
    require(
        len(set(ids)) == len(ids) and ids == [r[0] for r in target] == [r[0] for r in permuted],
        "alignment-manifest",
    )
    require(Counter(y for _, y in target) == Counter(y for _, y in permuted), "marginal-drift")
    squared = sum(x * x for _, x in views)
    require(squared > 0, "zero-visible-variation")
    slopes = [
        Q(sum(x * y for (_, x), (_, y) in zip(views, labels, strict=True)), squared)
        for labels in (target, permuted)
    ]
    ys = [y for _, _, y in held_out]
    return {
        "train_pairs": len(views),
        "held_out_pairs": len(held_out),
        "masking": "predict the masked target view from a scalar visible view; no class labels",
        "paired_slopes": slopes,
        "marginal_histograms_equal": True,
        "held_out_mse": {
            "unpaired_marginal_mean": mse(
                [Q(sum(y for _, y in target), len(target))] * len(ys), ys
            ),
            "paired": mse([slopes[0] * x for _, x, _ in held_out], ys),
            "permuted": mse([slopes[1] * x for _, x, _ in held_out], ys),
        },
        "boundary": "authorized synthetic pair IDs at one cleartext trainer; no alignment proof",
    }


def recommendation(data: dict) -> dict:
    train, test = data["train"], data["held_out"]
    for group in (train, test):
        rows(group, (str, str, str))
    split(train, test)
    require(
        all(len({row[0] for row in group}) == len(group) for group in (train, test)),
        "one-interaction-per-user",
    )
    require(
        all(
            item in data["items"] and data["items"][item] in data["allowed_item_tags"]
            for _, _, item in train + test
        ),
        "unauthorized-item-link",
    )
    counts = Counter((context, data["items"][item]) for _, context, item in train)
    allowed = sorted(data["allowed_item_tags"])
    baseline = max(allowed, key=lambda tag: sum(v for (_, t), v in counts.items() if t == tag))
    correct = sum(
        max(allowed, key=lambda tag: counts[context, tag]) == data["items"][item]
        for _, context, item in test
    )
    return {
        "train_users": len(train),
        "held_out_users": len(test),
        "recommendation": "item tag",
        "hit_at_1": {
            "global_popularity": Q(sum(baseline == data["items"][x[2]] for x in test), len(test)),
            "context_counts": Q(correct, len(test)),
        },
        "boundary": "one link per synthetic user, public item tags, allow-listed links only",
        "embedding_negative_sampling_message_passing": "unsupported",
    }


def forecast(data: dict) -> dict:
    train, test = data["train"], data["held_out"]
    for group in (train, test):
        rows(group, (str, int, int, int))
    split(train, test)
    for group in (train, test):
        timestamps = [t for _, t, _, _ in group]
        require(timestamps == sorted(set(timestamps)), "timestamp-order")
    require(max(r[1] for r in train) < min(r[1] for r in test), "future-training-row")
    grouped = [[y for _, _, phase, y in train if phase == p] for p in (0, 1)]
    require(all(grouped) and all(row[2] in (0, 1) for row in train + test), "phase-domain")
    estimates = [Q(sum(group), len(group)) for group in grouped]
    y = [r[3] for r in test]
    return {
        "train_rows": len(train),
        "held_out_rows": len(test),
        "cutoff_after_event": max(r[1] for r in train),
        "resource_profile": "host CPU; no device or network emulation in this experiment",
        "held_out_mse": {
            "global_train_mean": mse([Q(sum(r[3] for r in train), len(train))] * len(test), y),
            "phase_mean": mse([estimates[r[2]] for r in test], y),
        },
        "boundary": "new entities and strictly later observations; row-wise no window overlap",
    }


def denoising(data: dict) -> dict:
    train, test = data["train"], data["held_out"]
    for group in (train, test):
        rows(group, (str, int, int))
    split(train, test)
    squared = sum(x * x for _, x, _ in train)
    require(squared > 0, "zero-signal-variation")
    coefficient = Q(sum(x * y for _, x, y in train), squared)
    x = [Q(r[1]) for r in test]
    y = [r[2] for r in test]
    path = [mse(x, y)]
    for _ in range(3):
        x = [coefficient * value for value in x]
        path.append(mse(x, y))
    return {
        "train_pairs": len(train),
        "held_out_pairs": len(test),
        "fit": coefficient,
        "held_out_mse_per_step": path,
        "denoiser_calls": 3 * len(test),
        "boundary": "one fitted linear shrinkage, repeated three times; no image sampling",
    }


ENVIRONMENT = {
    ("low", "stay"): ("low", 0),
    ("low", "advance"): ("high", 1),
    ("high", "stay"): ("high", 3),
    ("high", "advance"): ("low", 0),
}


def world(data: dict) -> dict:
    transitions, test = data["transitions"], data["held_out"]
    rows(transitions, (str, str, str, int))
    rows(test, (str, str, int))
    require(len({(s, a) for s, a, _, _ in transitions}) == len(transitions), "duplicate-transition")
    require(
        all(
            s in ("low", "high") and terminal in ("low", "high") and (s, a) in ENVIRONMENT
            for s, a, terminal, _ in transitions
        ),
        "state-action-domain",
    )
    require(
        all(state in ("low", "high") and 1 <= horizon <= 4 for _, state, horizon in test),
        "rollout-domain",
    )
    table = {(s, a): (end, reward) for s, a, end, reward in transitions}
    require(table.keys() == ENVIRONMENT.keys(), "missing-state-action")

    def evaluate(adapted: bool) -> list[int]:
        totals = []
        for _, state, steps in test:
            total = 0
            for _ in range(steps):
                action = (
                    max(("advance", "stay"), key=lambda a: table[state, a][1])
                    if adapted
                    else "stay"
                )
                state, reward = ENVIRONMENT[state, action]
                total += reward
            totals.append(total)
        return totals

    return {
        "training_transitions": len(transitions),
        "held_out_episodes": len(test),
        "total_environment_steps": 2 * sum(row[2] for row in test),
        "return_by_episode": {"always_stay": evaluate(False), "learned_greedy": evaluate(True)},
        "boundary": "synthetic finite simulator; training rows cover all transitions",
    }


def invalid_case(data: dict, key: str, handler, change, reason: str) -> dict:
    changed = copy.deepcopy(data[key])
    change(changed)
    try:
        handler(changed)
    except ValueError as exc:
        require(str(exc) == reason, f"wrong-rejection:{key}")
        return {"reason": reason, "rejected": True}
    raise ValueError(f"invalid-input-accepted:{key}")


def main() -> None:
    raw = (HERE / "fixture-v1.json").read_bytes()
    data = json.loads(raw)
    cases = (
        (
            "correspondence",
            correspondence,
            lambda d: d["paired_targets"][0].__setitem__(0, "z"),
            "alignment-manifest",
        ),
        (
            "recommendation",
            recommendation,
            lambda d: d["held_out"][0].__setitem__(2, "unknown"),
            "unauthorized-item-link",
        ),
        ("forecast", forecast, lambda d: d["train"][-1].__setitem__(1, 9), "future-training-row"),
        ("denoising", denoising, lambda d: d["held_out"][0].__setitem__(0, "a"), "entity-overlap"),
        ("world", world, lambda d: d["transitions"].pop(), "missing-state-action"),
    )
    require(
        data["version"] == "s03-family-fixture-1"
        and data["license"] == "Apache-2.0"
        and set(data) == {"version", "license", "provenance", *(case[0] for case in cases)},
        "fixture-schema",
    )
    records = {}
    for key, handler, change, reason in cases:
        start = time.process_time_ns()
        tracemalloc.start()
        outcome = handler(data[key])
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        records[key] = {
            "outcome": outcome,
            "process_cpu_ns": time.process_time_ns() - start,
            "peak_traced_python_bytes": peak,
            "invalid_fixture": invalid_case(data, key, handler, change, reason),
            "evidence": {
                "reference": "executed",
                "training_or_inference_proof": "unproved",
                "privacy_proof": "unsupported",
            },
        }
    report = {
        "fixture_sha256": hashlib.sha256(raw).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "schema_version": "s03-family-observations-1",
        "license": data["license"],
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "records": records,
    }
    print(json.dumps(report, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
