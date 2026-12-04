"""Bounded operating characteristics and evaluation-observer cases."""

from __future__ import annotations

import unittest
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from math import comb
from unittest.mock import Mock

from fzkml_research.audit import AuditPlan, Trial, audit
from fzkml_research.evaluation import (
    Classifier,
    HoldoutLedger,
    SyntheticRecord,
    private_gap_certificate,
)
from fzkml_research.statistics import lower_bound, upper_bound


class OutcomeTests(unittest.TestCase):
    def test_exact_power_under_a_declared_complete_binomial_design(self) -> None:
        plan = AuditPlan(
            "synthetic:fixed-threshold",
            "synthetic:public",
            "add-remove-zero-slot",
            "synthetic-record",
            "synthetic:binary-event",
            True,
            True,
            (),
            delta=0,
            claimed_epsilon=0,
            power_declaration="Exact binomial model at p=3/4, q=1/4, complete IID ranks per side.",
        )

        def mass(k: int, p: F) -> F:
            return comb(6, k) * p**k * (1 - p) ** (6 - k)

        # For a one-sided exact interval, L(6) is between 1/2 and 3/5,
        # while L(5) < 2/5. Monotonicity and U(y) = 1 - L(6-y)
        # therefore leave only (6, 0) in the strict rejection region.
        self.assertLess(F(1, 2) ** 6, F(1, 40))
        self.assertGreater(F(3, 5) ** 6, F(1, 40))
        self.assertGreater(6 * F(2, 5) ** 5 * F(3, 5) + F(2, 5) ** 6, F(1, 40))
        region = [
            (x, y)
            for x, y in product(range(7), repeat=2)
            if lower_bound(x, 6, 0.025) > upper_bound(y, 6, 0.025)
        ]
        self.assertEqual(region, [(6, 0)])
        self.assertEqual(
            sum(mass(x, F(3, 4)) * mass(y, F(1, 4)) for x, y in region), F(531441, 16777216)
        )
        trials = [
            Trial(f"t{i}", f"run{i}", f"rand{i}", "D" if i < 6 else "D-prime", "completed", i < 6)
            for i in range(12)
        ]
        result = audit(plan, trials)
        self.assertEqual(result["status"], "contradiction-under-assumptions")
        incomplete = [*trials[:-1], replace(trials[-1], status="timed-out", event=None)]
        result = audit(plan, incomplete)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIsNone(result["epsilon_lower_bound"])
        self.assertEqual(result["counts"]["D-prime"], {"invited": 6, "completed": 5, "events": 0})
        duplicate_run = [*trials[:-1], replace(trials[-1], model_run_id=trials[0].model_run_id)]
        with self.assertRaisesRegex(ValueError, "correlated-or-duplicate-run"):
            audit(plan, duplicate_run)

    def test_fairness_missing_denominator_does_not_erase_charges(self) -> None:
        classifier = Classifier((F(1),), F(0))
        holdout = (
            SyntheticRecord("synthetic:a", 0, True, (F(1),)),
            SyntheticRecord("synthetic:b", 0, True, (F(-1),)),
            SyntheticRecord("synthetic:c", 0, False, (F(1),)),
        )
        ledger = HoldoutLedger(
            "synthetic:public",
            "synthetic:holdout-v1",
            "synthetic-record",
            classifier.digest(),
            F(2),
        )
        zero_noise = Mock(return_value=0.0)
        first = ledger.release("synthetic:q1", classifier, holdout, F(1), zero_noise)
        retry = ledger.release("synthetic:q1", classifier, holdout, F(1), zero_noise)
        self.assertEqual(first, retry)
        self.assertEqual(zero_noise.call_count, 4)
        self.assertEqual(first["released_counts"], [1, 2, 0, 0])
        second = ledger.release("synthetic:q2", classifier, holdout, F(1), zero_noise)
        self.assertEqual(second["cumulative_epsilon_charge"], "2")
        self.assertEqual(zero_noise.call_count, 8)
        for ideal in (True, False):
            status = private_gap_certificate(
                (2, 0),
                0,
                epsilon=1,
                alpha=0.04,
                beta=0.01,
                fixed_classifier=True,
                iid_units=True,
                ideal_laplace_assumption=ideal,
            )
            self.assertEqual(status["status"], "inconclusive")
            self.assertIsNone(status["upper_bound"])
            self.assertEqual(status["confidence"], 0.95)
            self.assertIn("denominator" if ideal else "assumption", status["reason"].lower())
        with self.assertRaisesRegex(ValueError, "budget-exhausted"):
            ledger.release("synthetic:q3", classifier, holdout, F(1), zero_noise)
        self.assertEqual(zero_noise.call_count, 8)


if __name__ == "__main__":
    unittest.main()
