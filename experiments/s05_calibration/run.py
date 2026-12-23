"""Calibration and group error when rows, sites and label quality vary separately (#103)."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PLAN: dict[str, Any] = json.loads((HERE / "plan-v1.json").read_bytes())
ENDPOINTS = ("brier", "calibration_error", "worst_group_brier", "worst_site_brier")
# Site-specific link between the third feature and the label. It does not transfer.
SHORTCUT = (1.5, -1.5, 0.75, -0.75, 0.0, 0.0)
Row = tuple[tuple[float, float, float], int, str, int]


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sigmoid(value: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, value))))


def entity(source: random.Random, site: int) -> Row:
    group = "A" if source.random() < 0.7 else "B"
    first, second = source.gauss(0, 1), source.gauss(0.3 * (site % 3), 1)
    label = int(source.random() < sigmoid(1.5 * first - second + (0.5 if group == "B" else 0)))
    third = SHORTCUT[site] * (2 * label - 1) + source.gauss(0, 1)
    return (first, second, third), label, group, site


def rows(seed: int, name: str) -> tuple[list[Row], int]:
    """Training rows and the number of distinct entities behind them."""
    condition = PLAN["conditions"][name]
    result = []
    for site in condition["sites"]:
        # One stream per site, so a larger condition extends a smaller one.
        source = random.Random(f"{seed}:train:{site}")
        result += [entity(source, site) for _ in range(condition["entities_per_site"])]
    flips = random.Random(f"{seed}:flip")
    changed = set(flips.sample(range(len(result)), round(condition["flipped"] * len(result))))
    result = [(x, 1 - y if i in changed else y, g, s) for i, (x, y, g, s) in enumerate(result)]
    return result * condition["copies"], len(result)


def held_out(seed: int) -> list[Row]:
    result = []
    for site in PLAN["evaluation"]["held_out_sites"]:
        source = random.Random(f"{seed}:test:{site}")
        result += [entity(source, site) for _ in range(PLAN["evaluation"]["entities_per_site"])]
    return result


def predict(weights: list[float], features: tuple[float, float, float]) -> float:
    return sigmoid(weights[3] + sum(w * x for w, x in zip(weights, features, strict=False)))


def train(data: list[Row]) -> list[float]:
    weights = [float(PLAN["training"]["start"])] * 4
    for _ in range(PLAN["training"]["steps"]):
        gradient = [0.0] * 4
        for features, label, _, _ in data:
            residual = predict(weights, features) - label
            for i, x in enumerate((*features, 1.0)):
                gradient[i] += residual * x
        weights = [
            w - PLAN["training"]["rate"] * g / len(data)
            for w, g in zip(weights, gradient, strict=True)
        ]
    return weights


def brier(pairs: list[tuple[float, int]]) -> float:
    return statistics.fmean((p - y) ** 2 for p, y in pairs)


def calibration_error(pairs: list[tuple[float, int]]) -> float:
    """Expected gap between predicted and observed rates, over equal-width bins."""
    bins = PLAN["evaluation"]["calibration_bins"]
    total = 0.0
    for index in range(bins):
        members = [(p, y) for p, y in pairs if min(int(p * bins), bins - 1) == index]
        if members:
            total += abs(sum(p - y for p, y in members))
    return total / len(pairs)


def evaluate(weights: list[float], data: list[Row]) -> dict[str, float]:
    scored = [(predict(weights, x), y, g, s) for x, y, g, s in data]

    def split(key: int, value: Any) -> list[tuple[float, int]]:
        return [(row[0], row[1]) for row in scored if row[key] == value]

    pairs = [(row[0], row[1]) for row in scored]
    evaluation = PLAN["evaluation"]
    return {
        "brier": brier(pairs),
        "calibration_error": calibration_error(pairs),
        "worst_group_brier": max(brier(split(2, group)) for group in evaluation["groups"]),
        "worst_site_brier": max(brier(split(3, site)) for site in evaluation["held_out_sites"]),
    }


def measure() -> list[dict[str, Any]]:
    result = []
    for seed in PLAN["seeds"]:
        test = held_out(seed)
        for name in PLAN["conditions"]:
            data, entities = rows(seed, name)
            row: dict[str, Any] = {"seed": seed, "condition": name}
            row |= {"rows": len(data), "unique_entities": entities}
            try:
                row |= {"status": "completed"} | evaluate(train(data), test)
            except (ArithmeticError, ValueError) as error:
                row |= {"status": "failed", "reason": type(error).__name__}
            result.append(row)
    return result


def interval(differences: list[float]) -> list[float]:
    middle = statistics.fmean(differences)
    spread = statistics.stdev(differences) / math.sqrt(len(differences))
    half = PLAN["interval"]["critical_value"] * spread
    return [middle, middle - half, middle + half]


def analyze(raw: list[dict[str, Any]]) -> dict[str, Any]:
    table = {(row["seed"], row["condition"]): row for row in raw}
    expected = {(seed, name) for seed in PLAN["seeds"] for name in PLAN["conditions"]}
    require(table.keys() == expected and len(raw) == len(expected), "missing-or-repeated-run")
    failed = [[*key] for key, row in table.items() if row["status"] != "completed"]
    if failed:
        return {"failed": failed, "primary": "no conclusion: a planned run failed"}
    counts = {}
    for name in PLAN["conditions"]:
        sizes = {(table[s, name]["rows"], table[s, name]["unique_entities"]) for s in PLAN["seeds"]}
        require(len(sizes) == 1, "unequal-counts-across-seeds")
        counts[name] = dict(zip(("rows", "unique_entities"), sizes.pop(), strict=True))
    first, second = PLAN["primary"]["contrast"]
    require(counts[first] == counts[second], "primary-contrast-not-matched")

    def difference(a: str, b: str, endpoint: str) -> list[float]:
        return interval([table[s, a][endpoint] - table[s, b][endpoint] for s in PLAN["seeds"]])

    pairs = ((first, second), ("copies", "local"), ("count", "local"), ("diversity_noisy", first))
    contrasts = {f"{a} - {b}": {e: difference(a, b, e) for e in ENDPOINTS} for a, b in pairs}
    main = contrasts[f"{first} - {second}"][PLAN["primary"]["endpoint"]]
    return {
        "failed": [],
        "counts": counts,
        "means": {
            name: {e: statistics.fmean(table[s, name][e] for s in PLAN["seeds"]) for e in ENDPOINTS}
            for name in PLAN["conditions"]
        },
        "contrasts": contrasts,
        "primary": "supported here" if main[2] < 0 else "falsified here",
    }


def rounded(value: Any) -> Any:
    """Nine decimals, so the last bits of `exp` on another machine do not matter."""
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    return [rounded(item) for item in value] if isinstance(value, list) else value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    raw = rounded(measure())
    report = {"plan": PLAN["version"], "approved": False, "analysis": rounded(analyze(raw))}
    if options.output:
        options.output.write_text(json.dumps(report | {"raw": raw}, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
