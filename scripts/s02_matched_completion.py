"""Exhaustively replay matched invitation masks under modeled resource differences."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from typing import Any

from fzkml_transcript.sampling import dependent_variance, inclusion_probabilities, weighted_moments

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "experiments/s02-matched-completion/fixture-v1.json"


def arm(fixture: dict[str, Any], factors: list[str]) -> dict[str, Any]:
    clients = fixture["clients"]
    environments = fixture["environments"]
    names = [row["id"] for row in clients]
    if not 1 <= len(clients) <= 8 or not 1 <= len(environments) <= 16:
        raise ValueError("bounded experiment size required")
    if len(set(names)) != len(names) or any(
        row["work"] <= 0 or row["capacity"] <= 0 or row["latency"] < 0 for row in clients
    ):
        raise ValueError("invalid participant roster or workload")
    deadline = fixture["deadline_ticks"] - int("short_deadline" in factors)
    vectors = {row["id"]: [row["gradient"]] for row in clients}
    target_weight = F(1, len(clients))
    weights = dict.fromkeys(names, target_weight)
    invitation = dict.fromkeys(names, F(1, 2))
    early: Counter[str] = Counter()
    counts: Counter[frozenset[str]] = Counter()
    trace = []
    for mask, environment_number in product(range(2 ** len(clients)), range(len(environments))):
        environment = environments[environment_number]
        statuses = []
        accepted = set()
        for i, row in enumerate(clients):
            client = row["id"]
            capacity = row["capacity"] if "capacity" in factors else row["work"]
            work_ticks = (row["work"] + capacity - 1) // capacity
            latency = row["latency"] + environment["jitter"] if "latency" in factors else 0
            if not mask & (1 << i):
                status = "N"
            elif "dropout" in factors and client in environment["dropout"]:
                status = "D"
            elif work_ticks + latency > deadline:
                status = "T"
            else:
                early[client] += 1
                if "admission" in factors and client in environment["reject"]:
                    status = "R"
                else:
                    status = "A"
                    accepted.add(client)
            statuses.append(status)
        counts[frozenset(accepted)] += 1
        trace.append("".join(statuses))

    cells = len(trace)
    law = {subset: F(n, cells) for subset, n in counts.items()}
    completion = {name: F(early[name], cells) for name in names}
    final = inclusion_probabilities(names, law)
    rate = F(fixture["learning_rate"])
    target = sum((weights[name] * vectors[name][0] for name in names), F(0))

    def estimate(probabilities: dict[str, F]) -> dict[str, Any]:
        if any(p <= 0 for p in probabilities.values()):
            return {"status": "unsupported-zero-positivity"}
        mean, variance = weighted_moments(
            vectors, weights, law, declared_probabilities=probabilities
        )
        bounds = [
            p
            for subset, p in law.items()
            if abs(
                sum((weights[c] * vectors[c][0] / probabilities[c] for c in subset), F(0)) - target
            )
            <= 1
        ]
        return {
            "mean_gradient": str(mean[0]),
            "bias": str(mean[0] - target),
            "variance": str(variance),
            "prob_error_at_most_one": str(sum(bounds, F(0))),
            "mean_parameter_after_step": str(-rate * mean[0]),
            "mean_excess_target_loss": str(rate**2 * (variance + (mean[0] - target) ** 2) / 2),
        }

    corrected = estimate(final)
    if all(final.values()):
        assert str(dependent_variance(vectors, weights, law)) == corrected["variance"]
    nonempty = 1 - law.get(frozenset(), F(0))
    survivor = (
        sum(
            (
                p * F(sum(vectors[c][0] for c in subset), len(subset))
                for subset, p in law.items()
                if subset
            ),
            F(0),
        )
        / nonempty
        if nonempty
        else None
    )

    def share(numerator: F, total: F) -> str | None:
        return str(numerator / total) if total else None

    fast = [row["id"] for row in clients if row["stratum"] == "fast"]
    return {
        "deadline_ticks": deadline,
        "cells": cells,
        "trace_by_mask_then_environment": trace,
        "invited_and_selected_probability": {name: str(p) for name, p in invitation.items()},
        "completion_probability": {name: str(p) for name, p in completion.items()},
        "acceptance_and_release_probability": {name: str(p) for name, p in final.items()},
        "target_fast_share": str(len(fast) * target_weight),
        "completion_fast_share": share(
            sum((completion[c] for c in fast), F(0)), sum(completion.values(), F(0))
        ),
        "released_fast_share": share(
            sum((final[c] for c in fast), F(0)), sum(final.values(), F(0))
        ),
        "empty_release_probability": str(1 - nonempty),
        "target_gradient": str(target),
        "survivor_gradient_conditional_on_nonempty": str(survivor)
        if survivor is not None
        else None,
        "using_intended_invitation": estimate(invitation),
        "using_completion": estimate(completion),
        "using_final_inclusion": corrected,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text())
    with args.output.open("x") as output:
        json.dump(
            {
                "version": fixture["version"],
                "tested_sha": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                ).strip(),
                "tracked_dirty": bool(
                    subprocess.check_output(
                        ["git", "status", "--porcelain", "--untracked-files=no"],
                        cwd=ROOT,
                        text=True,
                    )
                ),
                "fixture": fixture,
                "status_key": {
                    "N": "not invited",
                    "D": "dropout",
                    "T": "deadline",
                    "R": "completed but rejected",
                    "A": "accepted and released",
                },
                "arms": {name: arm(fixture, factors) for name, factors in fixture["arms"].items()},
            },
            output,
            indent=2,
        )
        output.write("\n")


if __name__ == "__main__":
    main()
