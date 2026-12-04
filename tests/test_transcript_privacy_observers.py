"""Exact synthetic checks for separate and pooled observer views."""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from fzkml_transcript.algebra import conditional_covariance, matrix, squared_separation


class ObserverGeometryTests(unittest.TestCase):
    def test_marginal_and_joint_observers(self) -> None:
        covariance = matrix([[1, F(1, 2)], [F(1, 2), 1]])
        for index, shift in enumerate((1, -1)):
            marginal = matrix([[covariance[index][index]]])
            self.assertEqual(squared_separation(marginal, [shift]), 1)
        self.assertEqual(squared_separation(covariance, [1, -1]), 4)

    def test_joint_observer_conditioning(self) -> None:
        covariance = matrix([[1, F(1, 2)], [F(1, 2), 1]])
        residual = conditional_covariance(covariance, [0], [1])
        self.assertEqual(residual, matrix([[F(3, 4)]]))
        self.assertEqual(squared_separation(residual, [1]), F(4, 3))
