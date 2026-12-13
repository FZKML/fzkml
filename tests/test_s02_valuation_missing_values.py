"""#102 exact reward calculation and missing coalition values.

Exercises `specifications.data_outcomes.reference` valuation functions on main, which have
no test on main (the S03 tests in PR #141/#156 landed on a session branch). Public
synthetic tables only; exact fractions; no payment, utility or fairness claim.
"""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from specifications.data_outcomes.reference import (
    coalitions,
    shapley,
    surrogate_bound,
    valuation_examples,
)

PLAYERS = ("A", "B", "C")


def additive() -> dict[frozenset[str], F]:
    return {s: F(len(s), 3) for s in coalitions(PLAYERS)}


class ExactReward(unittest.TestCase):
    def test_historical_table_allocation_errors_and_replication(self) -> None:
        result = valuation_examples()
        self.assertEqual(result["allocation"], {"A": "13/30", "B": "1/3", "C": "2/15"})
        self.assertEqual(
            result["observed_reference_errors"], {"A": "1/60", "B": "1/300", "C": "1/300"}
        )
        self.assertEqual(
            (result["uniform_eta"], result["allocation_error_bound"]), ("1/100", "1/50")
        )
        self.assertEqual(
            (result["original_entity_allocation"], result["cloned_entity_allocation"]),
            ("1/2", "2/3"),
        )
        self.assertEqual(result["payments_executed"], 0)
        self.assertEqual(result["economic_fairness"], "not-established")


class MissingValues(unittest.TestCase):
    def test_every_single_missing_entry_is_refused(self) -> None:
        for missing in coalitions(PLAYERS):
            with self.subTest(missing="".join(sorted(missing))):
                table = additive()
                del table[missing]
                with self.assertRaisesRegex(ValueError, "incomplete-coalition-table"):
                    shapley(PLAYERS, table)

    def test_extra_or_foreign_entry_is_refused(self) -> None:
        table = additive() | {frozenset({"A", "Z"}): F(1)}
        with self.assertRaisesRegex(ValueError, "incomplete-coalition-table"):
            shapley(PLAYERS, table)

    def test_surrogate_with_missing_entry_is_refused_not_zero_filled(self) -> None:
        original = additive()
        surrogate = dict(original)
        del surrogate[frozenset({"A", "B"})]
        with self.assertRaisesRegex(ValueError, "uniform-coalition-premise"):
            surrogate_bound(PLAYERS, original, surrogate, F(1, 100))
        # Zero-filling the gap would be an error of 2/3 on AB, far above eta.
        filled = surrogate | {frozenset({"A", "B"}): F(0)}
        with self.assertRaisesRegex(ValueError, "uniform-error-bound-not-established"):
            surrogate_bound(PLAYERS, original, filled, F(1, 100))

    def test_complete_table_control(self) -> None:
        self.assertEqual(shapley(PLAYERS, additive()), dict.fromkeys(PLAYERS, F(1, 3)))


if __name__ == "__main__":
    unittest.main()
