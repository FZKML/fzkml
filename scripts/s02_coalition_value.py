"""Exact one-entry perturbation of the existing synthetic three-player game."""

from __future__ import annotations

import argparse
import json
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from specifications.data_outcomes.reference import coalitions, shapley

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "experiments/s02-coalition-value/fixture-v1.json"


def compare(fixture: dict[str, Any]) -> dict[str, Any]:
    players = ("A", "B", "C")
    if fixture["version"] != "s02-coalition-value-1.0.0" or fixture["players"] != list(players):
        raise ValueError("unsupported-roster-or-fixture")
    subsets = coalitions(players)
    labels = {"".join(sorted(s)): s for s in subsets}
    label = fixture["declared_coalition"]
    if label not in labels or not 0 < len(labels[label]) < len(players):
        raise ValueError("intermediate-coalition-required")
    if fixture["reported_coalition"] != label:
        raise ValueError("coalition-label-mismatch")
    text = fixture["reported_utility"]
    if type(text) is not str:
        raise ValueError("exact-utility-string-required")
    reported = Fraction(text)
    if not 0 <= reported <= 1:
        raise ValueError("utility-out-of-domain")

    # Reuse the original normalized synthetic utility rule in the upstream test.
    original = {s: Fraction(len(s), len(players)) for s in subsets}
    selected = labels[label]
    altered = original | {selected: reported}
    perturbation = reported - original[selected]

    # In a uniform ordering, a member receives the perturbation when S is
    # exactly the prefix ending at that player. An outsider loses it when S
    # is exactly the prefix before them.
    size = len(selected)
    weight = (Fraction(1, 3), Fraction(1, 6), Fraction(1, 3))
    predicted = {
        p: perturbation * (weight[size - 1] if p in selected else -weight[size]) for p in players
    }
    before = shapley(players, original)
    after = shapley(players, altered)
    observed = {p: after[p] - before[p] for p in players}
    if observed != predicted or sum(observed.values()) != 0:
        raise ValueError("prediction-or-conservation-mismatch")
    return {
        "original_utility": {key: str(original[s]) for key, s in labels.items()},
        "altered_utility": {key: str(altered[s]) for key, s in labels.items()},
        "perturbation": str(perturbation),
        "before": {p: str(v) for p, v in before.items()},
        "after": {p: str(v) for p, v in after.items()},
        "predicted_change": {p: str(v) for p, v in predicted.items()},
        "observed_change": {p: str(v) for p, v in observed.items()},
        "net_change": str(sum(observed.values())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text())
    result = compare(fixture)
    if result["observed_change"] != fixture["expected_change"]:
        raise ValueError("golden-coalition-mismatch")
    with args.output.open("x") as stream:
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
                "result": result,
                "limits": ("Trusted original table and public finite-game allocation."),
            },
            stream,
            indent=2,
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
