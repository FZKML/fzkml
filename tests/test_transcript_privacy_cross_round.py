"""S02-34 (#58): two rounds with overlapping fixed cohorts, fresh noise against reused noise.

Analytic fixture, exact rational arithmetic. Round 1 has cohort {a, b} and round 2 has
{b, c}. Each present client adds unit-variance continuous Gaussian noise to the round sum.
The observer sees both sums, so the covariance is that of the pair (N1, N2):

* fresh: b draws new noise in round 2, and N1 and N2 are independent;
* reused: b adds the same draw in both rounds, and Cov(N1, N2) = 1.

Each round alone looks the same in both designs. Only the joint covariance separates them.
Cohorts are fixed in advance, and presence does not depend on the noise (#59 covers the
rest). This is Gaussian geometry: it gives no DP statement for a discrete or
finite-precision sampler, and it is not an independent review.
"""

from __future__ import annotations

import unittest
from fractions import Fraction as F
from itertools import combinations, product

from fzkml_transcript.algebra import (
    Matrix,
    check_patterns,
    conditional_covariance,
    matrix,
    positive_semidefinite,
    residual_covariance,
    squared_separation,
)

COHORTS = (("a", "b"), ("b", "c"))
Presence = tuple[frozenset[str], frozenset[str]]
FULL: Presence = (frozenset(COHORTS[0]), frozenset(COHORTS[1]))
# Unit changes of one client's contribution: in one round, or in both with either sign.
SHIFTS = {"a": ((1, 0),), "b": ((1, 0), (0, 1), (1, 1), (1, -1)), "c": ((0, 1),)}


def joint(
    present: Presence, reused: frozenset[str], revealed: frozenset[tuple[str, int]] = frozenset()
) -> Matrix:
    """Covariance of (N1, N2) left to an observer who knows the revealed (client, round) draws."""
    loadings: dict[str, Matrix] = {"none": matrix([[0], [0]])}
    known = set()
    for client in sorted(set().union(*present)):
        rounds = [t for t in (0, 1) if client in present[t]]
        # A reused draw is one source that enters every round in which the client is present.
        sources = [rounds] if client in reused else [[t] for t in rounds]
        for source in sources:
            name = f"{client}:{source}"
            loadings[name] = matrix([[int(t in source)] for t in (0, 1)])
            if any((client, t) in revealed for t in source):
                known.add(name)
    return residual_covariance(loadings, frozenset(loadings), frozenset(known), independent=True)


def closed_form(cov: Matrix, shift: tuple[int, int]) -> F:
    """d^T C^-1 d for a nonsingular 2 x 2 matrix by the adjugate, without the solver."""
    (p, q), (_, r) = cov
    x, y = shift
    return F(r * x * x - 2 * q * x * y + p * y * y) / (p * r - q * q)


NONE: frozenset[str] = frozenset()
B = frozenset({"b"})
EVERYONE = frozenset("abc")


class CrossRound(unittest.TestCase):
    def test_marginals_agree_and_only_the_joint_law_separates_the_designs(self) -> None:
        fresh, reused = joint(FULL, NONE), joint(FULL, B)
        self.assertEqual(fresh, matrix([[2, 0], [0, 2]]))
        self.assertEqual(reused, matrix([[2, 1], [1, 2]]))
        for t in (0, 1):
            self.assertEqual(fresh[t][t], reused[t][t])

    def test_adding_round_costs_is_wrong_for_reused_noise(self) -> None:
        fresh, reused = joint(FULL, NONE), joint(FULL, B)
        naive = 2 * F(1, 2)  # each round alone costs 1/2 for a unit shift
        costs = {
            shift: (squared_separation(fresh, shift), squared_separation(reused, shift))
            for shift in SHIFTS["b"]
        }
        self.assertEqual(
            costs,
            {
                (1, 0): (F(1, 2), F(2, 3)),
                (0, 1): (F(1, 2), F(2, 3)),
                (1, 1): (naive, F(2, 3)),
                (1, -1): (naive, F(2)),
            },
        )
        for shift, (a, b) in costs.items():
            self.assertEqual((a, b), (closed_form(fresh, shift), closed_form(reused, shift)))

    def test_a_member_of_one_round_pays_for_the_shared_members_reuse(self) -> None:
        # a and c are in one round each and reuse nothing, but the other round's sum now
        # tells the observer about b's noise in their round.
        for client in ("a", "c"):
            (shift,) = SHIFTS[client]
            self.assertEqual(squared_separation(joint(FULL, NONE), shift), F(1, 2))
            self.assertEqual(squared_separation(joint(FULL, B), shift), F(2, 3))

    def test_conditional_covariance_given_the_other_round(self) -> None:
        self.assertEqual(conditional_covariance(joint(FULL, NONE), [0], [1]), matrix([[2]]))
        self.assertEqual(conditional_covariance(joint(FULL, B), [0], [1]), matrix([[F(3, 2)]]))

    def test_same_cohort_reusing_all_noise_is_singular(self) -> None:
        same: Presence = (frozenset({"a", "b"}), frozenset({"a", "b"}))
        cov = joint(same, EVERYONE)
        self.assertEqual(cov, matrix([[2, 2], [2, 2]]))
        self.assertTrue(positive_semidefinite(cov))
        # The difference of the two sums has no noise: disjoint supports, not zero cost.
        self.assertIsNone(squared_separation(cov, (1, -1)))
        self.assertIsNone(squared_separation(cov, (1, 0)))
        self.assertEqual(squared_separation(cov, (1, 1)), F(1, 2))
        self.assertEqual(squared_separation(joint(same, NONE), (1, -1)), 1)


class Patterns(unittest.TestCase):
    """Every nonempty presence set of each fixed cohort: 3 x 3 patterns."""

    @staticmethod
    def presence() -> dict[str, Presence]:
        rounds = [
            [frozenset(s) for n in (1, 2) for s in combinations(cohort, n)] for cohort in COHORTS
        ]
        return {f"{sorted(p)}/{sorted(q)}": (p, q) for p, q in product(*rounds)}

    def costs(self, reused: frozenset[str], bound: F) -> dict[str, F]:
        patterns = self.presence()
        covariances = {name: joint(p, reused) for name, p in patterns.items()}
        return check_patterns(covariances, frozenset(patterns), SHIFTS["b"], bound)

    def test_fresh_noise_is_bounded_on_every_pattern(self) -> None:
        costs = self.costs(NONE, F(2))
        self.assertEqual(len(costs), 9)
        # Worst when one client is left in each round: unit variance in both.
        self.assertEqual(
            {k for k, v in costs.items() if v == 2}, {k for k in costs if "," not in k}
        )

    def test_reused_noise_fails_where_only_the_shared_member_remains(self) -> None:
        with self.assertRaisesRegex(ValueError, "outside residual support"):
            self.costs(B, F(10**6))
        singular = [n for n, p in self.presence().items() if self.determinant(joint(p, B)) == 0]
        self.assertEqual(singular, ["['b']/['b']"])

    def test_leaving_out_the_failing_pattern_is_refused(self) -> None:
        patterns = self.presence()
        kept = {n: joint(p, B) for n, p in patterns.items() if n != "['b']/['b']"}
        with self.assertRaisesRegex(ValueError, "complete explicit"):
            check_patterns(kept, frozenset(patterns), SHIFTS["b"], F(10**6))

    def test_recovery_in_one_round_exposes_reused_noise_in_the_other(self) -> None:
        # Recovery reveals b's round-2 draw. Round 1 keeps variance 2 with fresh noise, but
        # drops to a's draw alone with reused noise, and to nothing if a also colludes.
        recovered = frozenset({("b", 1)})
        self.assertEqual(joint(FULL, NONE, recovered), matrix([[2, 0], [0, 1]]))
        self.assertEqual(joint(FULL, B, recovered), matrix([[1, 0], [0, 1]]))
        colluding = recovered | {("a", 0)}
        self.assertEqual(squared_separation(joint(FULL, NONE, colluding), (1, 0)), 1)
        self.assertIsNone(squared_separation(joint(FULL, B, colluding), (1, 0)))

    @staticmethod
    def determinant(cov: Matrix) -> F:
        return cov[0][0] * cov[1][1] - cov[0][1] * cov[1][0]


if __name__ == "__main__":
    unittest.main()
