"""Exact held-out subgroup metrics for the bounded #150 reference workload."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from fractions import Fraction
from typing import Literal, TypedDict

from .algebra import rne

RULE = "fixed16-rne-absolute-error-v1"
GROUPS = ("A", "B")


class HeldOutRow(TypedDict):
    id: str
    group: Literal["A", "B"]
    x: int
    y: int


class SubgroupError(TypedDict):
    count: int
    absolute_error: int


class Quality(TypedDict):
    evaluation_sha256: str
    A: SubgroupError
    B: SubgroupError


def evaluate(weight: int, heldout: Sequence[HeldOutRow]) -> Quality:
    """Compute integer scores and bind the metric to the exact ordered rows."""
    if (
        type(weight) is not int
        or not heldout
        or len({row["id"] for row in heldout}) != len(heldout)
        or any(
            not row["id"]
            or row["group"] not in GROUPS
            or type(row["x"]) is not int
            or type(row["y"]) is not int
            for row in heldout
        )
    ):
        raise ValueError("invalid-heldout-evaluation")
    encoded = (
        json.dumps(
            {"rule": RULE, "rows": list(heldout)},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        + b"\n"
    )

    def subgroup(name: str) -> SubgroupError:
        rows = [row for row in heldout if row["group"] == name]
        if not rows:
            raise ValueError("insufficient-subgroup-denominator")
        return {
            "count": len(rows),
            "absolute_error": sum(abs(rne(Fraction(weight * r["x"], 16)) - r["y"]) for r in rows),
        }

    return {
        "evaluation_sha256": hashlib.sha256(encoded).hexdigest(),
        "A": subgroup("A"),
        "B": subgroup("B"),
    }
