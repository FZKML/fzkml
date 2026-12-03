"""Compare bounded synthetic transmitted updates with dense exact baselines."""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from fzkml_research.compression import CompressionChain, Compressor, Vector, norm_squared
from python.fzkml_math.arithmetic import lift_field, rounded, signed_field

BN254_SCALAR = 21888242871839275222246405745257275088548364400416034343698204186575808495617
UPDATES = ((F(3, 8), F(3, 8)), (F(1, 8), F(3, 8)))
SCALE = 4


def quantize(x: F) -> F:
    scaled = x * SCALE
    return F(rounded(scaled.numerator, scaled.denominator), SCALE)


def total(updates: tuple[Vector, ...]) -> Vector:
    return tuple(sum(col, F(0)) for col in zip(*updates, strict=True))


def momentum(updates: tuple[Vector, ...]) -> Vector:
    assert len(updates) == 2
    return tuple(F(3, 2) * old + new for old, new in zip(*updates, strict=True))


class CompressionTrajectoryTests(unittest.TestCase):
    def test_quantized_compression_and_momentum_boundary(self) -> None:
        dense = tuple(tuple(quantize(x) for x in row) for row in UPDATES)
        self.assertEqual(dense, ((F(1, 2), F(1, 2)), (F(0), F(1, 2))))
        chain = CompressionChain(Compressor("synthetic:v1", "top1-postclip", 2, F(1)), "model")
        initial = chain.snapshot.digest()
        first = chain.step(dense[0], expected_digest=initial, round_id=0, model_lineage="model")
        self.assertEqual(first, (F(1, 2), F(0)))
        self.assertEqual(chain.snapshot.residual, (F(0), F(1, 2)))
        with self.assertRaisesRegex(ValueError, "stale"):
            chain.step(dense[1], expected_digest=initial, round_id=1, model_lineage="model")
        second = chain.step(
            dense[1], expected_digest=chain.snapshot.digest(), round_id=1, model_lineage="model"
        )
        self.assertEqual(second, (F(0), F(1)))
        decoded = (first, second)
        self.assertTrue(all(norm_squared(row) <= 1 for row in decoded))
        self.assertEqual(chain.snapshot.residual, (F(0), F(0)))
        self.assertEqual(total(UPDATES), (F(1, 2), F(3, 4)))
        self.assertEqual(total(dense), total(decoded))
        self.assertEqual(total(decoded), (F(1, 2), F(1)))
        self.assertEqual(momentum(UPDATES), (F(11, 16), F(15, 16)))
        self.assertEqual(momentum(dense), (F(3, 4), F(5, 4)))
        self.assertEqual(momentum(decoded), (F(3, 4), F(1)))
        dense_error = norm_squared(
            tuple(a - b for a, b in zip(momentum(dense), momentum(UPDATES), strict=True))
        )
        compressed_error = norm_squared(
            tuple(a - b for a, b in zip(momentum(decoded), momentum(UPDATES), strict=True))
        )
        self.assertEqual((dense_error, compressed_error), (F(13, 128), F(1, 128)))

    def test_field_and_machine_ranges_are_separate(self) -> None:
        self.assertEqual([quantize(x) for x in [F(-3, 8), F(-1, 8)]], [F(-1, 2), F(0)])
        for value in range(-4, 5):
            self.assertEqual(
                lift_field(signed_field(value, BN254_SCALAR, 4), BN254_SCALAR, 4), value
            )
        with self.assertRaises(ValueError):
            signed_field(5, BN254_SCALAR, 4)
        with self.assertRaises(ValueError):
            signed_field(2**31, BN254_SCALAR, 2**31 - 1)


if __name__ == "__main__":
    unittest.main()
