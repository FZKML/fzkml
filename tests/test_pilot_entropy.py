"""FZK-R028 (#56): honest entropy, noise thresholds and selective abort for pilot-a1.

Exact-law counterexamples and accounting checks for the #55 mechanism. None of them proves
that a sampler is honest; the derivations are in specs/privacy/entropy-pilot-a1-v1.md.
Reference calculation; independent mathematical review is pending.
"""

from __future__ import annotations

import copy
import math
import unittest
from collections.abc import Iterator
from fractions import Fraction as F

from fzkml_transcript.entropy import (
    EntropyPolicy,
    EntropyUseRegistry,
    half_normal_delta_floor,
    select_nonnegative,
)
from python.fzkml_math import pilot_entropy as pe
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math.distributions import hockey_stick

DEMO = pe.DEMO
POLICY = EntropyPolicy("synthetic:independent-secret-source", True, True, True, True, True)


def replay(draws: list[int]) -> pm.Uniform:
    it: Iterator[int] = iter(draws)
    return lambda bound: next(it)


def draws_for(mech: pm.Mechanism, noise: int) -> list[int]:
    """Uniform draws that make the sampler return exactly `noise` (G1 - G2)."""
    g1, g2 = max(noise, 0), max(-noise, 0)
    return [0] * g1 + [mech.a] + [0] * g2 + [mech.a]


def both(p: dict, q: dict, bound: F) -> F:  # type: ignore[type-arg]
    return max(hockey_stick(p, q, bound), hockey_stick(q, p, bound))


class SelectiveRetry(unittest.TestCase):
    s: int
    s2: int
    d: int

    @classmethod
    def setUpClass(cls) -> None:
        cls.s, cls.s2, cls.d = pe.witness()
        assert abs(cls.s2 - cls.s) == 200

    def test_continuous_half_normal_counterexample_reproduced(self) -> None:
        # Existing continuous reference (#73): retry until the Gaussian noise is >= 0.
        self.assertAlmostEqual(half_normal_delta_floor(0.1), 0.07965567455405796, places=14)
        self.assertEqual(select_nonnegative((-0.3, -0.1, 0.2)), (0.2, 3))

    def test_discrete_half_laplace_delta_is_one_minus_p_to_delta(self) -> None:
        mech = pm.Mechanism(2, 3, 5)
        for delta in (1, 2, 5):
            left, right = pe.half_laplace_laws(mech, 0, delta, depth=40)
            floor = pe.half_laplace_delta_floor(mech, delta)
            self.assertEqual(floor, 1 - F(2, 3) ** delta)
            # Any finite epsilon: the gap on [S, S + Delta) is never covered.
            for bound in (F(1), mech.exp_epsilon(delta), F(10**12)):
                self.assertEqual(hockey_stick(left, right, bound), floor)
        # Equals 1 - e^(-epsilon) whatever the calibration.
        for cap in pm.PROFILES:
            mech = pm.Mechanism(pm.calibrate(200, cap), 2**16, pm.DEMO_MODULUS)
            eps = 200 * math.log(mech.b / mech.a)
            self.assertAlmostEqual(
                float(pe.half_laplace_delta_floor(mech, 200)), 1 - math.exp(-eps)
            )

    def test_retry_until_model_in_range_breaks_the_bound(self) -> None:
        accept = pe.in_model_range(self.d)
        left, right = pe.retry_law(DEMO, self.s, accept), pe.retry_law(DEMO, self.s2, accept)
        bound = DEMO.exp_epsilon(200)
        self.assertGreater(both(left, right, bound), 0)
        # Conditioning on an output event at most doubles epsilon (spec, derivation 1).
        self.assertEqual(both(left, right, bound * bound), 0)
        # The acceptance probability itself differs: a visible retry count leaks.
        self.assertNotEqual(
            pe.acceptance(DEMO, self.s, accept), pe.acceptance(DEMO, self.s2, accept)
        )

    def test_one_shot_decisions_are_post_processing(self) -> None:
        accept = pe.in_model_range(self.d)
        bound = DEMO.exp_epsilon(200)
        clamp = (pe.clamp_law(DEMO, self.s, self.d), pe.clamp_law(DEMO, self.s2, self.d))
        filt = (
            pe.one_shot_filter_law(DEMO, self.s, accept),
            pe.one_shot_filter_law(DEMO, self.s2, accept),
        )
        self.assertEqual(both(*clamp, bound), 0)
        self.assertEqual(both(*filt, bound), 0)

    def test_rejection_loop_samples_the_conditioned_law(self) -> None:
        accept = pe.in_model_range(self.d)
        # First draw lands out of range (noise -300), the second in range (noise +10).
        draws = draws_for(DEMO, -300) + draws_for(DEMO, 10)
        out, attempts = pe.release_with_retry(DEMO, self.s2, accept, replay(draws), limit=5)
        self.assertEqual((out, attempts), (self.s2 + 10, 2))
        self.assertTrue(accept(out))
        self.assertGreater(pe.retry_law(DEMO, self.s2, accept)[out], 0)
        with self.assertRaisesRegex(ValueError, "retry-limit"):
            pe.release_with_retry(DEMO, self.s2, accept, replay(draws_for(DEMO, -300)), 1)


class ResidualNoise(unittest.TestCase):
    # Small exact profile: sensitivity 2, modulus 33.
    noisy = pm.Mechanism(2, 3, 33)  # ln(3/2) per unit
    light = pm.Mechanism(1, 3, 33)  # ln 3 per unit: less noise, weaker privacy
    shares = {"authority": (2, 3), "client-0": (2, 3), "client-1": (1, 3), "client-2": (2, 3)}

    def law(self, mechs: tuple[pm.Mechanism, ...], s: int) -> dict[int, F]:
        return pe.folded_sum_law(33, mechs, s)

    def test_central_sampler_corrupt_or_known_leaves_no_noise(self) -> None:
        central = {"authority": (2, 3)}
        r = pe.residual(central, frozenset(central), frozenset(central), independent=True)
        self.assertEqual((r["unknown"], r["variance"], r["unit_exp_epsilon"]), ([], 0, None))
        self.assertEqual(both(self.law((), 0), self.law((), 2), F(10**9)), 1)

    def test_one_unknown_share_carries_the_bound(self) -> None:
        r = pe.residual(
            self.shares,
            survivors=frozenset({"client-0", "client-1", "client-2"}),  # authority dropped
            colluding=frozenset({"client-1", "client-2"}),
            independent=True,
        )
        self.assertEqual(r["unknown"], ["client-0"])
        self.assertEqual(r["unit_exp_epsilon"], F(3, 2))
        self.assertEqual(r["variance"], pe.dl_variance(2, 3))
        bound = F(3, 2) ** 2
        self.assertEqual(both(self.law((self.noisy,), 0), self.law((self.noisy,), 2), bound), 0)

    def test_extra_unknown_share_is_post_processing(self) -> None:
        r = pe.residual(
            self.shares,
            survivors=frozenset({"client-0", "client-1"}),
            colluding=frozenset(),
            independent=True,
        )
        self.assertEqual(r["unknown"], ["client-0", "client-1"])
        self.assertEqual(r["unit_exp_epsilon"], F(3, 2))  # the noisiest unknown share
        pair = (self.law((self.noisy, self.light), 0), self.law((self.noisy, self.light), 2))
        self.assertEqual(both(*pair, F(3, 2) ** 2), 0)
        # The light share alone does not meet that bound: the noisy share carries it.
        alone = (self.law((self.light,), 0), self.law((self.light,), 2))
        self.assertGreater(both(*alone, F(3, 2) ** 2), 0)
        r2 = pe.residual(self.shares, frozenset({"client-1"}), frozenset(), independent=True)
        self.assertEqual(r2["unit_exp_epsilon"], F(3))

    def test_summing_shares_does_not_lower_pure_epsilon(self) -> None:
        mech = pm.Mechanism(2, 3, 5)
        # Closed form agrees with the convolution of two discrete Laplace laws.
        for k in range(-6, 7):
            conv = sum((mech.pmf_z(j) * mech.pmf_z(k - j) for j in range(-120, 121)), F(0))
            self.assertLess(abs(float(pe.sum_of_two_pmf(mech, k) - conv)), 1e-15)
        # The tail ratio tends to (b/a)^Delta: two shares are no more private in the pure sense.
        delta, bound = 2, mech.exp_epsilon(2)
        ratios = [
            pe.sum_of_two_pmf(mech, k) / pe.sum_of_two_pmf(mech, k + delta) for k in (0, 10, 400)
        ]
        self.assertTrue(all(r < bound for r in ratios))
        self.assertGreater(ratios[-1], F(99, 100) * bound)

    def test_independence_must_be_declared(self) -> None:
        with self.assertRaisesRegex(ValueError, "explicit independent-noise model required"):
            pe.residual(self.shares, frozenset(self.shares), frozenset(), independent=False)
        with self.assertRaisesRegex(ValueError, "unknown noise contributor"):
            pe.residual(self.shares, frozenset({"x"}), frozenset(), independent=True)

    def test_reused_share_is_known_to_the_coalition(self) -> None:
        # Two contributors seeded identically add the same noise: knowing one cancels both.
        draws = draws_for(DEMO, 37)
        known = DEMO.noise(replay(draws))
        other = DEMO.noise(replay(draws))
        self.assertEqual(other - known, 0)


class SeedReuseAndGrinding(unittest.TestCase):
    def test_reused_seed_reveals_the_difference_of_sums(self) -> None:
        draws = draws_for(DEMO, -123)
        first = DEMO.release_sum(-203, replay(draws))
        second = DEMO.release_sum(-3, replay(draws))
        self.assertEqual(DEMO.center(second - first), 200)

    def test_registry_refuses_instance_reuse(self) -> None:
        registry = EntropyUseRegistry(POLICY)
        registry.bind("reservation-1", "ctx-1", "entropy-1")
        registry.bind("reservation-1", "ctx-1", "entropy-1")  # idempotent re-bind
        with self.assertRaisesRegex(ValueError, "reused across releases"):
            registry.bind("reservation-2", "ctx-2", "entropy-1")
        with self.assertRaisesRegex(ValueError, "cannot change context or entropy"):
            registry.bind("reservation-1", "ctx-1", "entropy-9")

    def test_grinding_law_is_exact(self) -> None:
        mech = pm.Mechanism(2, 3, 5)
        for k_cand in (1, 2, 3):
            total = sum((pe.ground_pmf(mech, k, k_cand) for k in range(-80, 81)), F(0))
            self.assertLess(1 - total, F(1, 10**10))
        # Brute force over pairs of draws on a truncated support for K = 2 (ties: first).
        t = 60
        brute: dict[int, F] = {}
        for x in range(-t, t + 1):
            for y in range(-t, t + 1):
                pick = x if abs(x) <= abs(y) else y
                brute[pick] = brute.get(pick, F(0)) + mech.pmf_z(x) * mech.pmf_z(y)
        missing = 2 * mech.tail(t)  # mass of pairs with a draw outside the support
        for k in range(-5, 6):
            gap = pe.ground_pmf(mech, k, 2) - brute[k]
            self.assertTrue(0 <= gap <= missing)

    def test_grinding_multiplies_pure_epsilon(self) -> None:
        mech = pm.Mechanism(2, 3, 5)
        delta = 2
        for k_cand in (1, 2, 4):
            ratio = pe.ground_pmf(mech, 3, k_cand) / pe.ground_pmf(mech, 3 + delta, k_cand)
            self.assertEqual(ratio, mech.exp_epsilon(delta) ** k_cand)


class EntropyGate(unittest.TestCase):
    def test_each_counterexample_is_blocked_by_its_assumption(self) -> None:
        POLICY.require_available()
        self.assertEqual(
            set(pe.GATE.values()), set(POLICY.__dataclass_fields__) - {"source_reference"}
        )
        for name, field in pe.GATE.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, "assumption unavailable"):
                pe.violated(POLICY, field).require_available()
        with self.assertRaisesRegex(ValueError, "assumption unavailable"):
            EntropyUseRegistry(pe.violated(POLICY, "retry_rule"))

    def test_unnamed_source_blocks(self) -> None:
        with self.assertRaisesRegex(ValueError, "assumption unavailable"):
            EntropyPolicy("", True, True, True, True, True).require_available()


class Record(unittest.TestCase):
    def test_record_matches_recomputation(self) -> None:
        record = pe.load_record()
        self.assertEqual(record["results"], pe.summary())
        self.assertEqual(record["mechanism_version"], pm.VERSION)
        pm.require_compatible(pm.load_record())

    def test_changed_results_are_detected(self) -> None:
        record = copy.deepcopy(pe.load_record())
        record["results"]["selective_retry"]["hockey_stick_at_exp_epsilon"] = 0.0
        self.assertNotEqual(record["results"], pe.summary())


if __name__ == "__main__":
    unittest.main()
