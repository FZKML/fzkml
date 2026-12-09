"""Independent checks for the retained bounded #89 and #90 relation inputs."""

from __future__ import annotations

import json
import unittest
from fractions import Fraction
from itertools import combinations_with_replacement
from pathlib import Path

VECTOR_PATH = Path(__file__).resolve().parents[1] / "experiments/s06_robust_neural/vectors-v1.json"


class RobustNeuralVectorTests(unittest.TestCase):
    def test_coordinate_median_and_replace_one_geometry(self) -> None:
        fixture = json.loads(VECTOR_PATH.read_text())["median"]

        def median(values: list[int] | tuple[int, ...]) -> int:
            return sorted(values)[2]

        def coordinates(vectors: tuple[tuple[int, int], ...]) -> tuple[int, int]:
            x, y = zip(*vectors, strict=True)
            return median(x), median(y)

        self.assertEqual(
            coordinates(tuple(tuple(row) for row in fixture["coordinates"])),
            tuple(fixture["output"]),
        )
        first, second = fixture["same_sum"]
        self.assertEqual(sum(first), sum(second))
        self.assertEqual([median(first), median(second)], fixture["different_medians"])
        first, second = fixture["adjacent_axis"]
        self.assertEqual(sum(a != b for a, b in zip(first, second, strict=True)), 1)
        self.assertEqual((median(first) - median(second)) ** 2, fixture["l2_sensitivity_squared"])
        alpha = Fraction(1, 5)
        geometric_bound = 2 * (1 - alpha) / (1 - 2 * alpha)
        self.assertEqual(geometric_bound, Fraction(fixture["geometric_distance_bound"]))
        self.assertLessEqual(abs(median(fixture["geometric_scalar"])), geometric_bound)

        # Four shared records plus one replacement. This finite slice also
        # includes witnesses for attainability of the declared L1/L2 bounds.
        disk = ((0, 0), (-4, 0), (4, 0), (0, -4), (0, 4), (-3, -2), (3, 2))
        max_l1, max_l2_squared = 0, 0
        for shared in combinations_with_replacement(disk, 4):
            outputs = [coordinates((*shared, record)) for record in disk]
            for left, right in combinations_with_replacement(outputs, 2):
                differences = [abs(a - b) for a, b in zip(left, right, strict=True)]
                max_l1 = max(max_l1, sum(differences))
                max_l2_squared = max(max_l2_squared, sum(d * d for d in differences))
        self.assertEqual((max_l1, max_l2_squared), (10, 64))

    def test_forward_and_both_layers_with_exact_frozen_branch_derivative(self) -> None:
        def score(candidate: list[Fraction], x: int, active: list[bool]) -> Fraction:
            return sum(
                (candidate[k] * x * candidate[k + 2] for k in range(2) if active[k]),
                Fraction(0),
            )

        def loss(candidate: list[Fraction], x: int, y: int, active: list[bool]) -> Fraction:
            return (score(candidate, x, active) - y) ** 2 / 2

        for case in json.loads(VECTOR_PATH.read_text())["neural"]:
            *weights, x, y = case["input"]
            active = [weight * x > 0 for weight in weights[:2]]
            start = [Fraction(value) for value in weights]
            self.assertEqual(score(start, x, active), case["score"])
            eps = Fraction(1, 32)
            gradient = []
            for j in range(len(start)):
                upper, lower = start.copy(), start.copy()
                upper[j] += eps
                lower[j] -= eps
                # With a fixed activation mask, loss is quadratic in this
                # single coordinate, so the symmetric difference is exact.
                gradient.append((loss(upper, x, y, active) - loss(lower, x, y, active)) / (2 * eps))
            self.assertEqual(gradient, case["gradient"])
            self.assertEqual(
                [w - round(g / 4) for w, g in zip(weights, gradient, strict=True)],
                case["weights_after"],
            )
