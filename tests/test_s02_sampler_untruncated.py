"""#55: the reference sampler has no truncation allowance.

`specs/privacy/mechanism-pilot-a1-v1.md` (Support row) states the noise has full support on
Z and that truncating it breaks the bound, so the v1 theorem mapping carries no truncation
allowance (delta = 0). `test_truncated_noise_breaks_support` checks an inline truncated law,
not the sampler in `pilot_mechanism`. A bounded-loop sampler (a plausible "fixed-time"
regression, cf. the S01 request) with a cap above 500 draws passes every existing test.
This case drives the real sampler with synthetic replayed draws far past any such cap.
Conformance check only; it proves no privacy.
"""

from __future__ import annotations

import unittest
from collections.abc import Iterator
from fractions import Fraction as F

from python.fzkml_math import pilot_mechanism as pm

LONG_RUNS = (0, 1, 1025, 4096, 20000)


def replay(draws: Iterator[int]) -> pm.Uniform:
    def uniform(bound: int) -> int:
        return next(draws)

    return uniform


def run_of(length: int, below: int, stop: int) -> Iterator[int]:
    for _ in range(length):
        yield below
    yield stop


class SamplerIsNotTruncated(unittest.TestCase):
    def setUp(self) -> None:
        # The epsilon-cap-1 profile of the record (b = 2^16); synthetic draws only.
        self.mech = pm.Mechanism(pm.calibrate(200, F(1)), 2**16, pm.DEMO_MODULUS)

    def test_geometric_returns_the_full_run_length(self) -> None:
        for n in LONG_RUNS:
            got = self.mech.geometric(replay(run_of(n, 0, self.mech.a)))
            self.assertEqual(got, n, n)

    def test_noise_reaches_both_long_tails(self) -> None:
        for n in LONG_RUNS:
            first = list(run_of(n, self.mech.a - 1, self.mech.b - 1))
            second = list(run_of(0, 0, self.mech.a))
            self.assertEqual(self.mech.noise(replay(iter(first + second))), n)
            self.assertEqual(self.mech.noise(replay(iter(second + first))), -n)

    def test_a_cap_would_need_an_allowance_at_the_calibrated_ratio(self) -> None:
        # P[G >= 1024] = p^1024 is far above 2^-64 at the epsilon-cap-1 ratio, so a capped
        # sampler is a different mechanism (delta > 0), not a finite-precision detail.
        self.assertGreater(self.mech.p**1024, F(1, 2**64))
        self.assertGreater(self.mech.p**1024, F(1, 1000))


if __name__ == "__main__":
    unittest.main()
