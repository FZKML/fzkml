"""Exact block-randomization analysis for the unlaunched #105 offer study.

Each block holds six independently authorizing institutions, two per offer. The
primary contrast compares verified-protected with locality-only. Conditional on
which two units received the third offer, every split of the other four is
equally likely. Under the sharp null of no effect the positives in the verified
arm are therefore hypergeometric within a block and independent across blocks.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from math import comb, exp, lgamma, pi, sqrt
from typing import Any

from specifications.data_outcomes.reference import require

OFFERS = ("locality-only", "secure-aggregate", "verified-protected")
CONTROL, _, TREATED = OFFERS
PER_OFFER = 2
ALPHA = Fraction(1, 20)

# Units in the contrast, treated units, and positives among them.
Block = tuple[int, int, int]


@dataclass(frozen=True)
class Unit:
    """One authorizing body. Its sites are not separate units."""

    authority: str
    block: str
    offer: str
    outcome: bool | None  # The composite A*T*V by day 90. None is unknown, never zero.


def check_roster(units: Sequence[Unit]) -> dict[str, list[Unit]]:
    require(bool(units), "empty-roster")
    require(len({u.authority for u in units}) == len(units), "shared-authority-is-one-unit")
    require(all(u.outcome is None or type(u.outcome) is bool for u in units), "outcome-not-boolean")
    blocks: dict[str, list[Unit]] = defaultdict(list)
    for unit in units:
        blocks[unit.block].append(unit)
    for members in blocks.values():
        require(
            Counter(u.offer for u in members) == dict.fromkeys(OFFERS, PER_OFFER),
            "incomplete-block",
        )
    return blocks


@cache
def _null(blocks: tuple[Block, ...]) -> tuple[int, ...]:
    """Number of equally likely assignments for each total of treated positives."""
    ways = [1]
    for size, treated, positive in blocks:
        row = [comb(positive, x) * comb(size - positive, treated - x) for x in range(treated + 1)]
        total = [0] * (len(ways) + treated)
        for i, count in enumerate(ways):
            for j, value in enumerate(row):
                total[i + j] += count * value
        ways = total
    return tuple(ways)


def p_value(blocks: Iterable[Block], observed: int) -> Fraction:
    """Twice the smaller tail. With equal arms the law is symmetric and nothing is lost."""
    ways = _null(tuple(sorted(blocks)))
    total = sum(ways)
    require(0 <= observed < len(ways) and ways[observed] > 0, "impossible-treated-total")
    tail = min(sum(ways[observed:]), sum(ways[: observed + 1]))
    return min(Fraction(1), Fraction(2 * tail, total))


def t_quantile(probability: float, degrees: int) -> float:
    """Upper Student t quantile, by bisection on Simpson integration of the density."""
    require(0.5 < probability < 1 and degrees >= 2, "t-quantile-domain")
    scale: float = exp(lgamma((degrees + 1) / 2) - lgamma(degrees / 2)) / sqrt(degrees * pi)

    def below(x: float) -> float:
        steps = 400
        h = x / steps
        values = [
            float((1 + (i * h) ** 2 / degrees) ** (-(degrees + 1) / 2)) for i in range(steps + 1)
        ]
        odd, even = sum(values[1:-1:2]), sum(values[2:-1:2])
        return 0.5 + scale * h / 3 * (values[0] + values[-1] + 4 * odd + 2 * even)

    low, high = 0.0, 100.0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if below(middle) < probability else (low, middle)
    return high


def interval(differences: Sequence[Fraction]) -> tuple[float, float] | None:
    """95% t interval over block differences. None when it cannot be estimated."""
    count = len(differences)
    if count < 3 or len(set(differences)) == 1:
        return None
    mean = sum(differences, Fraction(0)) / count
    variance = sum((d - mean) ** 2 for d in differences) / (count - 1)
    margin = t_quantile(1 - float(ALPHA) / 2, count - 1) * sqrt(variance / count)
    return max(-1.0, float(mean) - margin), min(1.0, float(mean) + margin)


def _completed(blocks: dict[str, list[Unit]], favour_treated: bool) -> dict[str, Any]:
    """Fill every unknown outcome with the value that most favours one direction."""
    rows: list[Block] = []
    treated_total, differences = 0, []
    for name in sorted(blocks):
        positives = {CONTROL: 0, TREATED: 0}
        for unit in blocks[name]:
            if unit.offer in positives:
                fill = favour_treated == (unit.offer == TREATED)
                positives[unit.offer] += fill if unit.outcome is None else unit.outcome
        rows.append((2 * PER_OFFER, PER_OFFER, sum(positives.values())))
        treated_total += positives[TREATED]
        differences.append(Fraction(positives[TREATED] - positives[CONTROL], PER_OFFER))
    return {
        "difference": sum(differences, Fraction(0)) / len(differences),
        "p": p_value(rows, treated_total),
        "interval95": interval(differences),
    }


def analyze(units: Sequence[Unit]) -> dict[str, Any]:
    """The one primary analysis. Denominators follow assignment.

    Setting a treated unknown to true, or a control unknown to false, never
    raises the upper-tail probability. The two fillings below therefore bound
    the test over every possible completion of the missing outcomes.
    """
    blocks = check_roster(units)
    lowest, highest = _completed(blocks, False), _completed(blocks, True)
    if lowest["difference"] > 0 and lowest["p"] <= ALPHA:
        decision = "supports-increase"
    elif highest["difference"] < 0 and highest["p"] <= ALPHA:
        decision = "supports-decrease"
    else:
        decision = "inconclusive"
    return {
        "blocks": len(blocks),
        "arms": {
            offer: {
                "assigned": len(rows),
                "positive": sum(u.outcome is True for u in rows),
                "zero": sum(u.outcome is False for u in rows),
                "missing": sum(u.outcome is None for u in rows),
            }
            for offer in OFFERS
            for rows in [[u for u in units if u.offer == offer]]
        },
        "lowest_completion": lowest,
        "highest_completion": highest,
        "decision": decision,
    }


def power_curve(control: float, treated: float, max_blocks: int) -> list[float]:
    """Exact power for 0 to `max_blocks` blocks when outcomes are independent.

    A block matters only through its positives among four: one or three (an
    informative half step), two (a possible whole step) or none and four (no
    information). The test depends on the number of blocks of the first two kinds.
    """
    law: dict[tuple[int, int], float] = defaultdict(float)
    for x in range(PER_OFFER + 1):
        for y in range(PER_OFFER + 1):
            chance = comb(2, x) * control**x * (1 - control) ** (2 - x)
            chance *= comb(2, y) * treated**y * (1 - treated) ** (2 - y)
            law[(x + y, y - x)] += chance
    half = {1: law[(1, 1)] + law[(3, 1)], -1: law[(1, -1)] + law[(3, -1)]}
    whole = {step: law[(2, step)] for step in (-2, 0, 2)}

    def spread(row: Mapping[int, float], steps: Mapping[int, float]) -> dict[int, float]:
        result: dict[int, float] = defaultdict(float)
        for value, chance in row.items():
            for step, weight in steps.items():
                result[value + step] += chance * weight
        return result

    def rejects(null: dict[int, float], actual: dict[int, float]) -> float:
        # 1/20 is not a multiple of any 1/(2^a 3^b), so rounding cannot decide a tie.
        tail, chosen = 0.0, 0.0
        for value in sorted((v for v in null if v > 0), reverse=True):
            tail += 2 * null[value]
            if tail > float(ALPHA):
                break
            chosen += actual.get(value, 0.0) + actual.get(-value, 0.0)
        return chosen

    silent = 1 - sum(half.values()) - sum(whole.values())
    power = [0.0] * (max_blocks + 1)
    # `actual` is unnormalized: it already carries the chance of its block kinds.
    null_row, actual_row = {0: 1.0}, {0: 1.0}
    for halves in range(max_blocks + 1):
        null, actual = null_row, actual_row
        for wholes in range(max_blocks + 1 - halves):
            chance = rejects(null, actual)
            informative = halves + wholes
            if chance > 0:
                ways = comb(informative, halves)
                for blocks in range(max(informative, 1), max_blocks + 1):
                    idle = blocks - informative
                    power[blocks] += chance * ways * comb(blocks, idle) * silent**idle
            null = spread(null, {-2: 1 / 6, 0: 4 / 6, 2: 1 / 6})
            actual = spread(actual, whole)
        null_row = spread(null_row, {-1: 0.5, 1: 0.5})
        actual_row = spread(actual_row, half)
    return power


def blocks_needed(power: Sequence[float], target: float) -> int | None:
    """Smallest count from which every larger tabulated count also reaches the target."""
    needed = None
    for blocks in range(len(power) - 1, 0, -1):
        if power[blocks] < target:
            break
        needed = blocks
    return needed


def launch_blockers(registration: dict[str, Any]) -> list[str]:
    """Requirements that still block launch. A claim without evidence is an error."""
    analysis = registration["primary_analysis"]
    require(
        (analysis["treated"], analysis["control"]) == (TREATED, CONTROL)
        and Fraction(analysis["two_sided_alpha"]) == ALPHA
        and analysis["block"] == dict.fromkeys(OFFERS, PER_OFFER),
        "registration-differs-from-analysis-code",
    )
    unmet = []
    for row in registration["launch_requirements"]:
        require(row["met"] == bool(row["evidence"]), "requirement-and-evidence-disagree")
        if not row["met"]:
            unmet.append(row["id"])
    size = registration["sample_size"]
    if None in (size["minimum_useful_difference"], size["blocks"]):
        unmet.append("sample-size-decision")
    if unmet:
        require(
            registration["status"] == "draft-not-registered"
            and registration["recruitment_authorized"] is False
            and registration["observed_institutions"] == 0
            and registration["observations"] == [],
            "study-started-with-unmet-requirements",
        )
    return unmet
