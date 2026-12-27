"""Whole-domain checks of `fzknum-1.0.0` (#26, #34); see docs/NUMERIC-DOMAIN-CHECK.md."""

from __future__ import annotations

import itertools
import json
import math
import re
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_numeric_domain_digests as domain  # noqa: E402

from reference.numeric import quantize  # noqa: E402

# (divisor, max_d) of each division in `proof.rs`, with the largest |numerator| per divisor.
DIVISIONS = [(16, 16, 3072), (4, 4, 192), *((d, 12, 80 * d) for d in range(3, 13))]


def decomposed(value: int, low: int, high: int) -> bool:
    """`proof.rs::bound`: both differences are sums of `width` bits."""
    width = (high - low).bit_length()
    return all(0 <= part < 1 << width for part in (value - low, high - value))


def increments(d: int, max_d: int, r: int, odd: bool) -> set[int]:
    """Every quotient increment `proof.rs::rounded` admits for a remainder `r`."""
    if not (decomposed(r, 0, max_d - 1) and decomposed(d - 1 - r, 0, max_d - 1)):
        return set()
    delta = 2 * r - d
    found = set()
    for less, equal, greater in itertools.product((0, 1), repeat=3):
        for gap in range(-1, 17):
            if (
                less + equal + greater == 1
                and decomposed(gap, 0, max_d - 1)
                and (delta + 1 + gap) * less == 0
                and delta * equal == 0
                and (delta - 1 - gap) * greater == 0
            ):
                found.add(greater | (equal & odd))
    return found


class NumericDomainTests(unittest.TestCase):
    def test_digests_are_a_fresh_oracle_generation(self) -> None:
        self.assertEqual(json.loads(domain.OUTPUT.read_text(encoding="utf-8")), domain.build())

    def test_reached_values_stay_inside_the_published_ledger(self) -> None:
        reached = json.loads(domain.OUTPUT.read_text(encoding="utf-8"))["local_update"]["reached"]
        contract = (ROOT / "specs/NUMERIC-CONTRACT.md").read_text(encoding="utf-8")
        rows = {
            name: [int(low), int(high)]
            for name, low, high in re.findall(r"\| ([^|]+) \| \[(-?\d+),(-?\d+)\] \|", contract)
        }
        for name, row, tight in [
            ("predictions", "prediction", True),
            ("gradients", "gradient", True),
            ("updates", "local updated weight", False),  # sufficient, not reached: 34 < 80
        ]:
            low, high = rows[row]
            self.assertTrue(low <= reached[name][0] and reached[name][1] <= high)
            self.assertEqual(reached[name] == [low, high], tight, name)

    def test_rounding_constraints_admit_exactly_one_result(self) -> None:
        """Over the integers, for every numerator in the ledger and every divisor used."""
        for d, max_d, limit in DIVISIONS:
            admitted = {
                (r, odd): increments(d, max_d, r, odd)
                for r in range(-max_d - 1, 2 * max_d + 2)
                for odd in (False, True)
            }
            for n in range(-limit, limit + 1):
                results = {
                    q + step
                    for q in range(n // d - 3, n // d + 4)
                    if decomposed(q, -1024, 1024)
                    for step in admitted.get((n - d * q, q % 2 == 1), set())
                }
                self.assertEqual(results, {round(Fraction(n, d))}, (n, d))

    def test_quantization_at_every_grid_point_and_tie(self) -> None:
        for k in range(-32, 33):
            self.assertEqual(quantize(k / 16), k)
        for k in range(-32, 32):
            tie = (2 * k + 1) / 32  # exact in binary64
            self.assertEqual(quantize(tie), k if k % 2 == 0 else k + 1)
            self.assertEqual(quantize(math.nextafter(tie, -math.inf)), k)
            self.assertEqual(quantize(math.nextafter(tie, math.inf)), k + 1)
        self.assertEqual(quantize(-0.0), 0)
        self.assertEqual(quantize(5e-324), 0)
        for value in (math.nextafter(2.0, 3.0), math.nextafter(-2.0, -3.0), math.inf, math.nan):
            with self.assertRaisesRegex(ValueError, "nonfinite-or-out-of-range"):
                quantize(value)


if __name__ == "__main__":
    unittest.main()
