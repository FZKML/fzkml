"""Finite trajectories, independent exact recurrence and certificate boundary checks."""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from python.fzkml_math.arithmetic import rounded
from python.fzkml_math.multivariate_refinement import (
    SCALES,
    TARGET,
    checked,
    gradient,
    objective,
    run,
)


class MultivariateTests(unittest.TestCase):
    def test_exact_analytic_modes_and_every_step_budget(self) -> None:
        self.assertEqual(objective(TARGET), 0)
        self.assertEqual(gradient(TARGET), (0, 0))
        for scale in SCALES:
            r = run(scale)
            for row in r["trace"]:
                t = row["step"]
                # Independent eigenbasis: Hessian eigenvalues1 and1/3.
                a, b = F(1) - TARGET[0], F(-1) - TARGET[1]
                plus = (a + b) * F(3, 4) ** t / 2
                minus = (a - b) * F(11, 12) ** t / 2
                self.assertEqual(
                    [F(v) for v in row["exact_parameters"]],
                    [TARGET[0] + plus + minus, TARGET[1] + plus - minus],
                )
                self.assertTrue(row["within_bound"])
                self.assertLessEqual(
                    F(row["parameter_linf_error"]), F(row["derived_parameter_bound"])
                )
                self.assertLessEqual(
                    F(row["absolute_objective_gap"]), F(row["derived_objective_gap_bound"])
                )
            self.assertLessEqual(
                r["max_observed_abs_integer_intermediate"], r["conservative_abs_integer_bound"]
            )
            self.assertFalse(r["boundary_classifier"]["certified_unchanged"])
            self.assertTrue(r["large_margin_classifier"]["certified_unchanged"])

    def test_rounding_overflow_and_unsupported_profiles_reject(self) -> None:
        self.assertEqual([rounded(n, 2) for n in (-3, -1, 1, 3)], [-2, 0, 0, 2])
        for value in (2**63, -(2**63) - 1):
            with self.assertRaises(ValueError):
                checked(value)
        for scale in (True, 3, 64):
            with self.assertRaises(ValueError):
                run(scale)
        with self.assertRaises(ValueError):
            run(16, 65)


if __name__ == "__main__":
    unittest.main()
