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
# Initial state, then per client: kind, declared initial state, weight, eligibility of
# each component, local update and carried-over hidden state.
_CLIENTS = (
    ((1, -2), 1, (1, 0), (1, 0), (1, 0)),
    ((1, -2), 1, (1, 1), (2, 1), (0, 2)),
    ((1, -2), 2, (0, 1), (0, -2), (0, 1)),
)


def _message(kind: int) -> tuple[int, ...]:
    rows = [(kind, *s, w, *m, *g, *h) for s, w, m, g, h in _CLIENTS]
    return (1, -2, *(v for row in rows for v in row))


ELIGIBILITY = {"eligibility-delta": _message(0), "eligibility-full-state": _message(1)}
RELATIONS = {
    "median": MEDIAN,
    "inference": INFERENCE,
    "train": TRAIN,
    "eligibility": ELIGIBILITY,
}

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


def eligibility(values: Sequence[int]) -> list[int]:
    """Kind, initial state, then each component's numerator and eligible weight."""
    initial, rows = values[:2], [values[i : i + 10] for i in range(2, 32, 10)]
    if len(values) != 32 or {row[0] for row in rows} != {values[2]}:
        raise ValueError("mixed-message-kind")
    if any(tuple(row[1:3]) != tuple(initial) for row in rows):
        raise ValueError("initial-state")
    output = [values[2], *initial]
    for axis in range(2):
        present = [row for row in rows if row[4 + axis]]
        if any(row[6 + axis] or row[8 + axis] for row in rows if not row[4 + axis]):
            raise ValueError("value-in-absent-component")
        if not present:
            raise ValueError("empty-component-cohort")
        mass = sum(row[3] for row in present)
        total = sum(row[3] * (row[6 + axis] + row[8 + axis]) for row in present)
        output += [total + (0 if values[2] else initial[axis] * mass), mass]
    if any(sum((r[6 + a] + r[8 + a]) ** 2 for a in range(2)) > 16 for r in rows):
        raise ValueError("update-shape-or-norm")
    return output


def zero_padded(values: Sequence[int]) -> list[Fraction]:
    """The different function that counts every client in every component."""
    result = eligibility(values)
    weight = sum(values[i + 3] for i in range(2, 32, 10))
    starts = [0 if values[2] else s for s in values[:2]]
    return [
        starts[a] + Fraction(result[3 + 2 * a] - starts[a] * result[4 + 2 * a], weight)
        for a in range(2)
    ]


def participation() -> dict[str, Any]:
    """Who counts in each component, and what hidden state alone can change (#88)."""
    values = ELIGIBILITY["eligibility-delta"]
    result = eligibility(values)
    rows = [values[i : i + 10] for i in range(2, 32, 10)]
    masses = (result[4], result[6])
    shares = [[Fraction(row[3] * row[4 + a], masses[a]) for a in range(2)] for row in rows]
    # Client 2 keeps its local update and carries over a different hidden state.
    changed = list(values)
    changed[21] = -changed[21]
    other = eligibility(changed)
    largest = max(share for row in shares for share in row)
    return {
        "eligible": [[bool(row[4 + a]) for a in range(2)] for row in rows],
        "clients_refused": 0,
        "excluded_client_rate": [
            str(Fraction(sum(not row[4 + a] for row in rows), len(rows))) for a in range(2)
        ],
        "influence_share": [[str(share) for share in row] for row in shares],
        "component_means": [str(Fraction(result[3 + 2 * a], masses[a])) for a in range(2)],
        "zero_padded_means": [str(value) for value in zero_padded(values)],
        "hidden_state_only": {
            "local_update_change": 0,
            "output_change": [
                str(Fraction(other[3 + 2 * a] - result[3 + 2 * a], masses[a])) for a in range(2)
            ],
            # Replacing one whole delivered message of norm at most 4.
            "whole_client_squared_l2_bound": str((2 * largest * 4) ** 2),
        },
    }


def expected() -> dict[str, dict[str, list[int]]]:
    return {
        "median": {name: median(values) for name, values in MEDIAN.items()},
        "inference": {name: [score(values[:4], values[4])] for name, values in INFERENCE.items()},
        "train": {name: train(values) for name, values in TRAIN.items()},
        "eligibility": {name: eligibility(values) for name, values in ELIGIBILITY.items()},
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
