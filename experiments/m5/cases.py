"""Independent reference for the proved cases, and what each proof leaves open (#53).

No Rust or repository imports. Every value is an original synthetic integer.
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction
from typing import Any

MEDIAN = {
    "median-retained": (1, 0, 1, 1, 0, 1, 1, 0, -4, 0),
    "median-opposing-positive": (3, 2, 3, 2, -3, -2, -3, -2, 3, 2),
    "median-opposing-negative": (3, 2, 3, 2, -3, -2, -3, -2, -3, -2),
}
INFERENCE = {"inference-retained": (1, 1, -2, 1, 2)}
TRAIN = {
    "train-retained": (1, 1, -2, 1, 2, 1),
    "train-zero-relu": (0, 1, 2, 1, 2, 1),
    "train-clean-label": (1, 2, -1, 2, 1, 1),
    "train-flipped-label": (1, 2, -1, 2, 1, -1),
}
RELATIONS = {"median": MEDIAN, "inference": INFERENCE, "train": TRAIN}

# Held-out rows and the linear task are fixed here, before either update.
HELDOUT = ((1, 1), (2, 1), (-1, -1), (-2, -1))
LINEAR_TARGET = (3, 2)


def median(values: Sequence[int]) -> list[int]:
    pairs = list(zip(values[::2], values[1::2], strict=True))
    if len(pairs) != 5 or any(x * x + y * y > 16 for x, y in pairs):
        raise ValueError("update-shape-or-norm")
    return [sorted(axis)[2] for axis in zip(*pairs, strict=True)]


def score(weights: Sequence[int], x: int) -> int:
    a, b, c, d = weights
    return max(0, a * x) * c + max(0, b * x) * d


def train(values: Sequence[int]) -> list[int]:
    *weights, x, y = values
    a, b, c, d = weights
    error = score(weights, x) - y
    gradient = (
        error * c * x if a * x > 0 else 0,
        error * d * x if b * x > 0 else 0,
        error * max(0, a * x),
        error * max(0, b * x),
    )
    # Fraction rounds to the nearest integer with ties to even.
    return [w - round(Fraction(g, 4)) for w, g in zip(weights, gradient, strict=True)]


def expected() -> dict[str, dict[str, list[int]]]:
    return {
        "median": {name: median(values) for name, values in MEDIAN.items()},
        "inference": {name: [score(values[:4], values[4])] for name, values in INFERENCE.items()},
        "train": {name: train(values) for name, values in TRAIN.items()},
    }


def quality(weights: Sequence[int]) -> dict[str, str | int]:
    errors = [score(weights, x) - y for x, y in HELDOUT]
    return {
        "heldout_half_squared_error": str(Fraction(sum(e * e for e in errors), 2)),
        "heldout_correct": sum((score(weights, x) >= 0) == (y > 0) for x, y in HELDOUT),
        "heldout_total": len(HELDOUT),
    }


def harmful() -> dict[str, Any]:
    """Pairs that satisfy the same relation and lead to different learning outcomes."""
    clean, flipped = TRAIN["train-clean-label"], TRAIN["train-flipped-label"]
    positive = MEDIAN["median-opposing-positive"]
    negative = MEDIAN["median-opposing-negative"]

    def linear_loss(model: Sequence[int]) -> int:
        return sum((m - t) ** 2 for m, t in zip(model, LINEAR_TARGET, strict=True))

    return {
        "opposing_updates": {
            "changed_client_squared_norms": [
                sum(v * v for v in c[8:]) for c in (positive, negative)
            ],
            "both_satisfy_norm_bound": 16,
            "squared_error_to_target": {
                "before": linear_loss((0, 0)),
                "positive": linear_loss(median(positive)),
                "negative": linear_loss(median(negative)),
            },
        },
        "label_poisoning": {
            "changed_input": "one training label, 1 to -1",
            "before": quality(clean[:4]),
            "clean_step": quality(train(clean)),
            "poisoned_step": quality(train(flipped)),
        },
        # Four different questions. One answer never supplies another.
        "findings": {
            "validity": "Proved: each output follows from its committed input under the relation.",
            "statistical_utility": "Measured on four synthetic held-out rows; no population claim.",
            "byzantine_tolerance": (
                "Not established. Two of five clients already sit at the opposing value, so one "
                "more client moves the median from one extreme to the other."
            ),
            "source_authenticity": (
                "Not established. Nothing binds a label or update to a real record or client."
            ),
        },
    }
