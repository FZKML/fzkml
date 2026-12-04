"""Finite folded-geometric law checks (ported S02 slice, issue #197).

The first two cases are copied unchanged from `PrivacyMathTests` in
`tests/test_s02_math.py` at codex/s02/exact-math-references
aba28ea8009b72f88083c171c933ab4a80b28958. The remaining cases are new.
"""

from __future__ import annotations

import unittest
from collections import Counter
from collections.abc import Callable, Iterator
from fractions import Fraction as F

from fzkml_protocol import geometric
from fzkml_protocol.geometric import Geometric
from fzkml_protocol.integer import FixedSlotQuery
from python.fzkml_math.distributions import (
    conditioned,
    cyclic_geometric,
    exact_uniform_cdf,
    hockey_stick,
    law,
    postprocess,
)
from python.fzkml_math.privacy_reference import ReleaseProfile


class PrivacyMathTests(unittest.TestCase):
    def test_independent_pmf_convolution_and_exact_test_draws(self) -> None:
        for modulus in (3, 5, 7):
            p = cyclic_geometric(2, 3, modulus)
            ref = Geometric(2, 3, modulus).pmf()
            self.assertEqual(tuple(p.values()), ref)

            def shift(k: int, m: int = modulus) -> int:
                return (k + 1) % m

            shifted = postprocess(p, shift)
            self.assertEqual(hockey_stick(p, shifted, F(3, 2)), 0)
            self.assertEqual(hockey_stick(shifted, p, F(3, 2)), 0)
        p = {0: F(1, 3), 1: F(2, 3)}
        counts = Counter(exact_uniform_cdf(p, i) for i in range(3))
        self.assertEqual(counts, {0: 1, 1: 2})
        with self.assertRaises(ValueError):
            exact_uniform_cdf(p, 3)
        with self.assertRaises(ValueError):
            law({0: F(1, 2)})
        # Truncated shifts have support mismatch even when continuous intuition looks harmless.
        self.assertEqual(
            hockey_stick({0: F(1, 2), 1: F(1, 2)}, {1: F(1, 2), 2: F(1, 2)}, F(2)), F(1, 2)
        )

    def test_conditioning_is_not_postprocessing_and_transcript_is_not_marginal(self) -> None:
        p = {-1: F(1, 3), 0: F(1, 3), 1: F(1, 3)}
        self.assertNotEqual(conditioned(p, lambda x: x >= 0), postprocess(p, lambda x: max(0, x)))
        marginal = {0: F(1, 2), 1: F(1, 2)}
        self.assertEqual(hockey_stick(marginal, marginal, F(1)), 0)
        left = {(0, 0): F(1, 2), (1, 1): F(1, 2)}
        right = {(0, 1): F(1, 2), (1, 0): F(1, 2)}
        self.assertEqual(hockey_stick(left, right, F(1)), 1)


def counter_source() -> Callable[[int], int]:
    """A public, fully predictable 'uniform' source: 0, 1, 2, ... modulo the bound."""
    state: Iterator[int] = iter(range(10**9))

    def draw(bound: int) -> int:
        return next(state) % bound

    return draw


class FrequencyIsNotProofTests(unittest.TestCase):
    def test_empirical_frequency_test_is_not_labelled_dp_proof(self) -> None:
        g = Geometric(2, 3, 5)
        total = sum(g.weights())
        # Exhaustive enumeration of every public draw pair reproduces the
        # closed-form law exactly: a perfect empirical frequency test.
        observed: Counter[int] = Counter()
        for first in range(total):
            for second in range(total):
                draws = iter((first, second))

                def replay(bound: int, d: Iterator[int] = draws) -> int:
                    return next(d)

                observed[g._noise(replay)] += 1
        expected = g.pmf()
        self.assertEqual(
            tuple(F(observed[r], total * total) for r in range(g.modulus)),
            expected,
        )
        # Yet the same predictable source makes the released value a point mass
        # once its state is known, so neighbouring inputs are fully distinguishable.
        a, b = counter_source(), counter_source()
        left = {(1 + g._noise(a)) % g.modulus: F(1)}
        right = {(0 + g._noise(b)) % g.modulus: F(1)}
        self.assertEqual(hockey_stick(left, right, F(10**6)), 1)
        # The accountant's epsilon comes from declared sensitivity and parameters,
        # never from observed frequencies, and the module disclaims a DP protocol.
        epsilon, delta = g.account(FixedSlotQuery(), "add-remove-zero-slot")
        self.assertIsInstance(epsilon, F)
        self.assertEqual(delta, 0)
        self.assertIn("not a distributed DP protocol", geometric.__doc__ or "")


class UnsupportedSamplerTests(unittest.TestCase):
    def test_unsupported_sampler_rejected(self) -> None:
        for args in ((3, 3, 5), (0, 3, 5), (2, 3, 4), (2, 3, 259), (2, 300, 5)):
            with self.assertRaisesRegex(ValueError, "unsupported-finite-mechanism"):
                Geometric(*args)
        with self.assertRaisesRegex(ValueError, "integer-mechanism-parameters"):
            Geometric(2, 3, 5.0)  # type: ignore[arg-type]
        g = Geometric(2, 3, 5)
        total = sum(g.weights())
        for bad in (lambda n: n, lambda n: -1, lambda n: 0.5):
            with self.assertRaisesRegex(ValueError, "uniform-source-contract"):
                g._noise(bad)  # type: ignore[arg-type]
        self.assertIn(g._noise(lambda n: total - 1), range(g.modulus))
        with self.assertRaisesRegex(ValueError, "folded-geometric profile required"):
            ReleaseProfile(
                ("synthetic:a", "synthetic:b", "synthetic:c", "synthetic:d"),
                "add-remove-zero-slot",
                object(),  # type: ignore[arg-type]
            )


if __name__ == "__main__":
    unittest.main()
