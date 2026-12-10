"""#146: independent derivation of one-coalition Shapley deltas.

Uses no repository Shapley code for the derivation: allocations come from direct
enumeration of player orderings, and the prediction is the closed form for any n.
The repository runner is then checked against both.
"""

from __future__ import annotations

import itertools
import json
import math
import unittest
from collections.abc import Callable
from fractions import Fraction as F

from scripts.s02_coalition_value import FIXTURE, compare

Game = Callable[[frozenset[str]], F]


def by_orderings(players: tuple[str, ...], v: Game) -> dict[str, F]:
    """Average marginal contribution over all n! orderings."""
    total = dict.fromkeys(players, F(0))
    orders = list(itertools.permutations(players))
    for order in orders:
        before: frozenset[str] = frozenset()
        for p in order:
            total[p] += v(before | {p}) - v(before)
            before = before | {p}
    return {p: t / len(orders) for p, t in total.items()}


def closed_form(players: tuple[str, ...], s: frozenset[str], delta: F) -> dict[str, F]:
    """A member gains delta*(k-1)!(n-k)!/n!; an outsider loses delta*k!(n-k-1)!/n!."""
    n, k = len(players), len(s)
    member = F(math.factorial(k - 1) * math.factorial(n - k), math.factorial(n))
    outsider = F(math.factorial(k) * math.factorial(n - k - 1), math.factorial(n))
    return {p: delta * member if p in s else -delta * outsider for p in players}


def additive(n: int) -> Game:
    return lambda s: F(len(s), n)


def altered(base: Game, s: frozenset[str], value: F) -> Game:
    return lambda t: value if t == s else base(t)


def intermediate(players: tuple[str, ...]) -> list[frozenset[str]]:
    return [
        frozenset(c) for k in range(1, len(players)) for c in itertools.combinations(players, k)
    ]


class IndependentDerivation(unittest.TestCase):
    def test_fixture_case_from_first_principles(self) -> None:
        players = ("A", "B", "C")
        base = additive(3)
        ab = frozenset("AB")
        before = by_orderings(players, base)
        after = by_orderings(players, altered(base, ab, F(5, 6)))
        change = {p: after[p] - before[p] for p in players}
        self.assertEqual(change, {"A": F(1, 36), "B": F(1, 36), "C": F(-1, 18)})
        self.assertEqual(change, closed_form(players, ab, F(5, 6) - F(2, 3)))
        self.assertEqual(sum(change.values()), 0)
        report = compare(json.loads(FIXTURE.read_text()))
        self.assertEqual(report["observed_change"], {p: str(v) for p, v in change.items()})
        self.assertEqual(report["predicted_change"], report["observed_change"])

    def test_every_intermediate_coalition_and_perturbation_n3_n4(self) -> None:
        for players in (("A", "B", "C"), ("A", "B", "C", "D")):
            base = additive(len(players))
            before = by_orderings(players, base)
            for s in intermediate(players):
                for value in (F(0), F(1, 7), base(s), F(5, 6), F(1)):
                    with self.subTest(n=len(players), s="".join(sorted(s)), value=value):
                        after = by_orderings(players, altered(base, s, value))
                        change = {p: after[p] - before[p] for p in players}
                        self.assertEqual(change, closed_form(players, s, value - base(s)))
                        self.assertEqual(sum(change.values()), 0)
                        if value == base(s):
                            self.assertEqual(set(change.values()), {F(0)})

    def test_repository_runner_matches_for_all_n3_coalitions(self) -> None:
        players = ("A", "B", "C")
        base = additive(3)
        before = by_orderings(players, base)
        fixture = json.loads(FIXTURE.read_text())
        for s in intermediate(players):
            label = "".join(sorted(s))
            for value in (F(0), F(1, 7), base(s), F(1)):
                with self.subTest(s=label, value=value):
                    report = compare(
                        fixture
                        | {
                            "declared_coalition": label,
                            "reported_coalition": label,
                            "reported_utility": str(value),
                        }
                    )
                    after = by_orderings(players, altered(base, s, value))
                    self.assertEqual(
                        report["observed_change"],
                        {p: str(after[p] - before[p]) for p in players},
                    )

    def test_mislabeled_coalition_gives_a_different_prediction(self) -> None:
        """The label matters: no other intermediate label predicts the AB change."""
        players = ("A", "B", "C")
        base = additive(3)
        ab = frozenset("AB")
        delta = F(5, 6) - base(ab)
        before = by_orderings(players, base)
        after = by_orderings(players, altered(base, ab, F(5, 6)))
        observed = {p: after[p] - before[p] for p in players}
        for wrong in intermediate(players):
            if wrong != ab:
                with self.subTest(label="".join(sorted(wrong))):
                    self.assertNotEqual(closed_form(players, wrong, delta), observed)


if __name__ == "__main__":
    unittest.main()
