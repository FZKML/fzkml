"""#54: the private-denominator counterexample as a function.

`tests/test_s02_sensitivity.py` asserts the counterexample on literals
(`rounded(2, 1) - rounded(0, 2)`). This case builds both released functions over the same
four public slots (cap 2, zero slot = absent record) and enumerates add/remove-zero-slot
neighbours: the public denominator D = 4 meets `FixedMean.bound` = 1, while dividing by the
private non-empty count reaches 2. Synthetic, exhaustive (5^4 rows), conformance only.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable
from itertools import product

from python.fzkml_math.arithmetic import rounded
from python.fzkml_math.sensitivity import FixedMean

CAP, SLOTS = 2, 4
PUBLIC = FixedMean(CAP, (1,) * SLOTS)


def private_count_mean(values: tuple[int, ...]) -> int:
    present = [v for v in values if v != 0]
    return rounded(sum(present), max(1, len(present)))


Row = tuple[int, ...]


def add_remove_sensitivity(release: Callable[[Row], int]) -> tuple[int, tuple[Row, Row]]:
    best = 0
    witness: tuple[Row, Row] = ((), ())
    for row in product(range(-CAP, CAP + 1), repeat=SLOTS):
        for i in range(SLOTS):
            other = (*row[:i], 0, *row[i + 1 :])
            change = abs(release(row) - release(other))
            if change > best:
                best, witness = change, (row, other)
    return best, witness


class PrivateDenominator(unittest.TestCase):
    def test_public_denominator_meets_the_fixed_mean_bound(self) -> None:
        actual, _ = add_remove_sensitivity(PUBLIC.release)
        self.assertEqual(actual, 1)
        self.assertEqual(PUBLIC.bound("add-remove-zero-slot"), 1)

    def test_private_count_exceeds_the_public_bound(self) -> None:
        actual, (row, other) = add_remove_sensitivity(private_count_mean)
        self.assertEqual(actual, 2)
        self.assertGreater(actual, PUBLIC.bound("add-remove-zero-slot"))
        self.assertEqual(abs(private_count_mean(row) - private_count_mean(other)), 2)
        # The same neighbouring pair stays within the bound under the public denominator.
        self.assertLessEqual(abs(PUBLIC.release(row) - PUBLIC.release(other)), 1)


if __name__ == "__main__":
    unittest.main()
