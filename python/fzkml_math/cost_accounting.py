"""Unit costs over retained attempt outcomes."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

Outcome = Literal["successful", "rejected", "skipped", "timed-out", "failed"]
OUTCOMES: tuple[Outcome, ...] = ("successful", "rejected", "skipped", "timed-out", "failed")


@dataclass(frozen=True)
class Attempt:
    outcome: Outcome
    wall_ns: int
    cpu_ns: int
    accepted_contributions: int = 0
    certified_results: int = 0

    def __post_init__(self) -> None:
        counts = (self.wall_ns, self.cpu_ns, self.accepted_contributions, self.certified_results)
        if (
            self.outcome not in OUTCOMES
            or any(type(n) is not int or n < 0 for n in counts)
            or (self.outcome != "successful" and self.certified_results)
            or (self.outcome == "skipped" and self.accepted_contributions)
        ):
            raise ValueError("invalid attempt outcome, work or denominator")


def unit_costs(attempts: list[Attempt]) -> dict[str, object]:
    """Use disjoint attempt work for cost rates, with an explicit survivor diagnostic."""
    if not attempts:
        raise ValueError("attempt inventory required")
    groups = {
        "all_attempts": attempts,
        "successful_only": [a for a in attempts if a.outcome == "successful"],
    }
    comparison = {}
    for label, rows in groups.items():
        cost = {"wall_ns": sum(a.wall_ns for a in rows), "cpu_ns": sum(a.cpu_ns for a in rows)}
        divisors = {
            "per_accepted_contribution": sum(a.accepted_contributions for a in rows),
            "per_certified_result": sum(a.certified_results for a in rows),
        }
        comparison[label] = {
            "attempt_count": len(rows),
            "certified_attempt_fraction": (
                str(Fraction(sum(a.certified_results > 0 for a in rows), len(rows)))
                if rows
                else None
            ),
            "totals": cost,
            "denominators": divisors,
            "costs": {
                key: {metric: str(Fraction(n, d)) if d else None for metric, n in cost.items()}
                for key, d in divisors.items()
            },
        }
    counts = Counter(a.outcome for a in attempts)
    return {"status_counts": {key: counts[key] for key in OUTCOMES}, **comparison}
