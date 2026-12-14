"""S02-048 (#56): dropout sensitivity of the residual-covariance gate.

Bounded synthetic case. A dropped contributor's noise is never added, so it must not count
towards the residual covariance even when it is not revealed to the coalition. The
regression this distinguishes: treating every non-revealed contributor as surviving
(`name not in revealed`), which overstates the noise left after dropout. Reference check
only; not a privacy claim and not independent review.
"""

from __future__ import annotations

import unittest
from fractions import Fraction as F

from fzkml_transcript.algebra import matrix, residual_covariance
from fzkml_transcript.entropy import EntropyPolicy, require_residual_noise

POLICY = EntropyPolicy("synthetic:independent-secret-source", True, True, True, True, True)
LOADINGS = {"a": matrix([[1], [0]]), "b": matrix([[0], [1]]), "c": matrix([[1], [1]])}
SHIFTS = ((F(1), F(0)), (F(0), F(1)))


class DropoutResidual(unittest.TestCase):
    def test_dropped_share_is_not_residual_noise(self) -> None:
        full = residual_covariance(LOADINGS, frozenset(LOADINGS), frozenset(), independent=True)
        self.assertEqual(full, matrix([[2, 1], [1, 2]]))
        dropped = residual_covariance(
            LOADINGS, frozenset({"a", "b"}), frozenset(), independent=True
        )
        self.assertEqual(dropped, matrix([[1, 0], [0, 1]]))

    def test_dropout_plus_collusion_leaves_singular_residual(self) -> None:
        # c dropped, a revealed: only b's noise remains, so direction (1, 0) is unprotected.
        left = residual_covariance(
            LOADINGS, frozenset({"a", "b"}), frozenset({"a"}), independent=True
        )
        self.assertEqual(left, matrix([[0, 0], [0, 1]]))
        with self.assertRaisesRegex(ValueError, "insufficient surviving unknown noise"):
            require_residual_noise(
                POLICY, LOADINGS, frozenset({"a", "b"}), frozenset({"a"}), SHIFTS, F(10)
            )

    def test_all_dropped_leaves_no_noise(self) -> None:
        none = residual_covariance(LOADINGS, frozenset(), frozenset(), independent=True)
        self.assertEqual(none, matrix([[0, 0], [0, 0]]))
        with self.assertRaisesRegex(ValueError, "insufficient surviving unknown noise"):
            require_residual_noise(POLICY, LOADINGS, frozenset(), frozenset(), SHIFTS, F(10**6))


if __name__ == "__main__":
    unittest.main()
