"""Sensitivity of the released integer function (ported S02 slice, issue #197).

`SensitivityTests` is copied unchanged from `tests/test_s02_math.py` at
codex/s02/exact-math-references aba28ea8009b72f88083c171c933ab4a80b28958; the
RNE tie-parity counterexample case is new and uses the existing main oracle.
"""

from __future__ import annotations

import unittest

from python.fzkml_math.arithmetic import rounded
from python.fzkml_math.sensitivity import FixedMean, rounded_change_bound
from reference import numeric


class SensitivityTests(unittest.TestCase):
    def test_rne_odd_translation_tie_requires_extra_lattice_unit(self) -> None:
        self.assertEqual(rounded(1, 2), 0)
        self.assertEqual(rounded(3, 2), 2)
        self.assertEqual(rounded_change_bound(2, 2), 2)
        self.assertEqual(rounded_change_bound(2, 2, "nearest-positive"), 1)
        for d in range(1, 13):
            for change in range(25):
                maximum = max(abs(rounded(s + change, d) - rounded(s, d)) for s in range(-40, 41))
                self.assertEqual(maximum, rounded_change_bound(change, d))

    def test_exact_finite_sensitivity_and_private_denominator_counterexample(self) -> None:
        for weights in ((1, 1), (1, 2, 1)):
            model = FixedMean(2, weights)
            for adjacency in ("add-remove-zero-slot", "replace-slot"):
                actual, pair = model.enumerate_sensitivity(adjacency)
                self.assertEqual(actual, abs(model.release(pair[0]) - model.release(pair[1])))
                self.assertLessEqual(actual, model.bound(adjacency))
        # Four declared slots; substituting the private nonempty count changes the function.
        self.assertEqual(abs(rounded(2, 1) - rounded(0, 2)), 2)
        self.assertEqual(FixedMean(2, (1, 1, 1, 1)).bound("add-remove-zero-slot"), 1)
        with self.assertRaises(ValueError):
            FixedMean(1, (0,))
        with self.assertRaises(ValueError):
            FixedMean(1, [1, 1])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            FixedMean(1, (1, 1)).bound("record-unspecified")


class TieParityCounterexampleTests(unittest.TestCase):
    def test_rne_tie_parity_counterexample_reproduces(self) -> None:
        # Original synthetic case: w=1, local states [1,1,2], weights [1,1,2].
        trace = numeric.evaluate(numeric.encode(1, [0, 0, 8], [0, 0, 8], [1, 1, 2]))
        self.assertEqual(trace["updates"], [1, 1, 2])
        self.assertEqual(trace["numerator"], 6)
        self.assertEqual(trace["denominator"], 4)
        self.assertEqual(trace["output"], 2)
        # Rounding the weighted delta average and adding it to w gives 1, not 2:
        # the odd translation by w changes tie parity under nearest-even rounding.
        delta_path = 1 + rounded(2, 4)
        self.assertEqual(delta_path, 1)
        self.assertNotEqual(delta_path, trace["output"])
        self.assertEqual(rounded(6, 4), 2)
        self.assertEqual(rounded(6 - 4, 4) + 1, 1)


if __name__ == "__main__":
    unittest.main()
