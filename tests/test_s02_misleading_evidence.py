"""Evidence that looks complete but misleads (#60, #102). Synthetic numbers only.

* A utility table can have every entry and still be false. The structural checks pass, because
  they see only the table. A comparison with measured utilities finds it.
* A join bound holds only if large values are clipped. Small test values never reach the clip.
* A theorem name is no sampler, so it changes nothing.
* A list of contradictions is only as good as the number of tests that was declared.

The expected values are derived here, from orderings and binomial sums, not from the code
under test. This says nothing about real utilities, payments or attacks.
"""

from __future__ import annotations

import itertools
import math
import unittest
from fractions import Fraction as F
from typing import Literal

from fzkml_research.audit import AuditPlan, Trial, audit
from fzkml_transcript.sampling import amplification_status
from python.fzkml_math.data_lineage import ORGS, Row
from python.fzkml_math.join_reference import JoinPolicy, authorized_join
from specifications.data_outcomes.reference import coalitions, shapley, surrogate_bound

PLAYERS = ("A", "B", "C")
Table = dict[frozenset[str], F]
TRUE: Table = {s: F(len(s) ** 2, 9) for s in coalitions(PLAYERS)}


def by_orderings(table: Table) -> dict[str, F]:
    """Mean marginal gain over all orderings, without the repository's formula."""
    total = dict.fromkeys(PLAYERS, F(0))
    for order in itertools.permutations(PLAYERS):
        for i, player in enumerate(order):
            total[player] += table[frozenset(order[: i + 1])] - table[frozenset(order[:i])]
    return {p: t / math.factorial(len(PLAYERS)) for p, t in total.items()}


def changed(*entries: tuple[str, F]) -> Table:
    return TRUE | {frozenset(s): TRUE[frozenset(s)] + d for s, d in entries}


class MisleadingUtilityTables(unittest.TestCase):
    def test_a_false_complete_table_passes_the_structural_checks(self) -> None:
        false = changed(("AB", F(1, 5)), ("AC", F(1, 5)))
        honest, moved = shapley(PLAYERS, TRUE), shapley(PLAYERS, false)
        self.assertEqual((honest, moved), (by_orderings(TRUE), by_orderings(false)))
        self.assertEqual(sum(moved.values()), sum(honest.values()))
        # Each entry gives A 1/6 of 1/5. B and C each gain 1/6 and lose 1/3 of it.
        change = {p: moved[p] - honest[p] for p in PLAYERS}
        self.assertEqual(change, {"A": F(1, 15), "B": F(-1, 30), "C": F(-1, 30)})

    def test_measured_utilities_find_every_single_false_entry(self) -> None:
        for coalition in coalitions(PLAYERS):
            for error in (F(1, 50), F(-1, 50)):
                false = changed(("".join(sorted(coalition)), error))
                with self.assertRaisesRegex(ValueError, "uniform-error-bound-not-established"):
                    surrogate_bound(PLAYERS, TRUE, false, F(1, 100))
                shapley(PLAYERS, false)

    def test_equal_allocations_do_not_show_that_the_table_is_true(self) -> None:
        every_pair = [(pair, F(1, 5)) for pair in ("AB", "AC", "BC")]
        false = changed(*every_pair)
        self.assertNotEqual(false, TRUE)
        self.assertEqual(shapley(PLAYERS, false), shapley(PLAYERS, TRUE))
        with self.assertRaisesRegex(ValueError, "uniform-error-bound-not-established"):
            surrogate_bound(PLAYERS, TRUE, false, F(1, 100))

    def test_swapped_labels_move_the_allocation_to_another_player(self) -> None:
        table = changed(("A", F(1, 9)))
        swap = {"A": "B", "B": "A", "C": "C"}
        swapped = {frozenset(swap[p] for p in s): v for s, v in table.items()}
        before, after = shapley(PLAYERS, table), shapley(PLAYERS, swapped)
        self.assertGreater(before["A"], before["B"])
        self.assertEqual(after, {swap[p]: v for p, v in before.items()})


class JoinContribution(unittest.TestCase):
    def output(self, counts: tuple[int, ...], value: int) -> F:
        """Joined sum when one entity has `counts` rows per organization, all with `value`."""
        rows = tuple(
            Row(f"synthetic:{org}-{j}", "synthetic:p0", org, 1, value, 0, "cm", "train")
            for org, count in zip(ORGS, counts, strict=True)
            for j in range(count)
        )
        policy = JoinPolicy()
        result = authorized_join(rows, policy, recipient=policy.recipient, purpose=policy.purpose)
        return F(result["public_output"]["value"])

    def test_extreme_rows_reach_the_bound_and_never_pass_it(self) -> None:
        # Two matches of at most 3, over a fixed denominator of 8.
        outputs = {
            self.output(counts, value)
            for counts in itertools.product(range(4), repeat=len(ORGS))
            for value in (-32, -2, -1, 0, 1, 2, 32)
        }
        self.assertEqual((min(outputs), max(outputs)), (F(-6, 8), F(6, 8)))
        policy = JoinPolicy()
        self.assertEqual(policy.sensitivity("add-remove-entity"), max(map(abs, outputs)))
        self.assertEqual(policy.sensitivity("replace-entity"), max(outputs) - min(outputs))


class NamedTheorem(unittest.TestCase):
    def test_naming_a_theorem_gives_no_amplification(self) -> None:
        with self.assertRaisesRegex(ValueError, "applies no amplification"):
            amplification_status(fixed_cohort=True, theorem_reference="any-theorem")


RUNS = 20  # per side


def contradicts(hits: int, other: int, declared: int) -> bool:
    plan = AuditPlan(
        *("synthetic",) * 5, True, True, (), registered_tests=declared, delta=0.0, claimed_epsilon=0
    )
    sides: tuple[tuple[Literal["D", "D-prime"], int], ...] = (("D", hits), ("D-prime", other))
    rows = [
        Trial(f"t{side}{i}", f"m{side}{i}", f"r{side}{i}", side, "completed", i < events)
        for side, events in sides
        for i in range(RUNS)
    ]
    status: str = audit(plan, rows)["status"]
    return status == "contradiction-under-assumptions"


def false_rate(declared: int) -> F:
    """Exact chance that a test without any effect (event rate 1/2 on both sides) is reported."""
    mass = [F(math.comb(RUNS, k), 2**RUNS) for k in range(RUNS + 1)]
    pairs = itertools.product(range(RUNS + 1), repeat=2)
    return sum((mass[x] * mass[y] for x, y in pairs if contradicts(x, y, declared)), F(0))


def false_discovery_rate(nulls: int, rate: F, real: int) -> F:
    """E[false / reported] with `real` effects that are always reported."""
    return sum(
        (
            math.comb(nulls, v) * rate**v * (1 - rate) ** (nulls - v) * F(v, v + real)
            for v in range(1, nulls + 1)
        ),
        F(0),
    )


class FalseDiscoveryRate(unittest.TestCase):
    def test_declared_count_controls_the_rate_and_a_hidden_count_does_not(self) -> None:
        nulls, real = 200, 1
        self.assertTrue(contradicts(RUNS, 0, nulls + real))
        declared, hidden = false_rate(nulls + real), false_rate(1)
        self.assertLessEqual(hidden, F(1, 20))
        self.assertLessEqual(false_discovery_rate(nulls, declared, real), F(1, 20))
        self.assertGreater(false_discovery_rate(nulls, hidden, real), F(1, 20))

    def test_shared_runs_keep_the_bound(self) -> None:
        # All tests read the same runs: one false report means that all of them are false.
        family = 20
        self.assertLessEqual(false_rate(family) * family, F(1, 20))


if __name__ == "__main__":
    unittest.main()
