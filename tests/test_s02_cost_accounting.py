from __future__ import annotations

import unittest
from typing import Any

from python.fzkml_math.cost_accounting import Attempt, unit_costs


class UnitCostTests(unittest.TestCase):
    def test_full_inventory_and_successful_only_have_different_denominators(self) -> None:
        report: dict[str, Any] = unit_costs(
            [
                Attempt("successful", 100, 80, 3, 1),
                Attempt("rejected", 50, 40),
                Attempt("skipped", 0, 0),
                Attempt("timed-out", 20, 0),
                Attempt("failed", 30, 10, 1),
            ]
        )
        whole, survivors = report["all_attempts"], report["successful_only"]
        self.assertEqual(whole["totals"], {"wall_ns": 200, "cpu_ns": 130})
        self.assertEqual(
            whole["costs"]["per_accepted_contribution"], {"wall_ns": "50", "cpu_ns": "65/2"}
        )
        self.assertEqual(
            whole["costs"]["per_certified_result"], {"wall_ns": "200", "cpu_ns": "130"}
        )
        self.assertEqual(
            survivors["costs"]["per_accepted_contribution"], {"wall_ns": "100/3", "cpu_ns": "80/3"}
        )
        self.assertEqual(
            (whole["certified_attempt_fraction"], survivors["certified_attempt_fraction"]),
            ("1/5", "1"),
        )

    def test_empty_denominator_and_impossible_outcomes(self) -> None:
        report: dict[str, Any] = unit_costs([Attempt("timed-out", 5, 1)])
        self.assertEqual(
            report["all_attempts"]["costs"]["per_certified_result"],
            {"wall_ns": None, "cpu_ns": None},
        )
        self.assertIsNone(report["successful_only"]["certified_attempt_fraction"])
        with self.assertRaises(ValueError):
            Attempt("failed", 5, 1, 1, 1)
        with self.assertRaises(ValueError):
            Attempt("successful", -5, 1)
