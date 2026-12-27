"""FZK-R027 (#55): discrete Laplace noise matched to the pilot-a1 released function.

Exact-law conformance checks. None of them is a proof of differential privacy; the proof
and its conditions are in specs/privacy/mechanism-pilot-a1-v1.md. Reference calculation;
independent mathematical review is pending.
"""

from __future__ import annotations

import copy
import math
import unittest
from collections.abc import Iterator
from fractions import Fraction as F

from fzkml_protocol.geometric import Geometric
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps
from python.fzkml_math.distributions import cyclic_geometric, hockey_stick, law

DELTA = 200  # #54: weighted-sum sensitivity, w = -32, c = (1, 1, 4)
# Same calibration rule with b = 256 and a modulus just above 2 * 408: exact laws stay cheap.
DEMO = pm.Mechanism(pm.calibrate(DELTA, F(1), 256), 256, 1025)


def replay(draws: list[int]) -> pm.Uniform:
    it: Iterator[int] = iter(draws)

    def uniform(bound: int) -> int:
        return next(it)

    return uniform


def witness_sums(w: int, weights: tuple[int, int, int]) -> tuple[int, int]:
    """The two weighted sums of #54's maximizing neighbouring pair at (w, weights)."""
    row = ps.sensitivity(w, weights)
    i, rest = row["witness"]["client"], row["witness"]["rest"]
    updates = ps.reachable(w)
    return weights[i] * updates[0] + rest, weights[i] * updates[-1] + rest


class SamplerLaw(unittest.TestCase):
    def test_exhaustive_draw_tree_matches_discrete_laplace(self) -> None:
        # Every draw sequence up to depth 14 for p = 2/3: mass found per output never
        # exceeds the closed form, and the gap is at most the unexplored mass.
        mech = pm.Mechanism(2, 3, 101)
        found: dict[int, F] = {}
        unexplored = F(0)
        stack: list[list[int]] = [[]]
        while stack:
            seq = stack.pop()
            try:
                value = mech.noise(replay(seq))
            except StopIteration:
                if len(seq) >= 14:
                    unexplored += F(1, 3 ** len(seq))
                else:
                    stack.extend(seq + [d] for d in range(3))
                continue
            found[value] = found.get(value, F(0)) + F(1, 3 ** len(seq))
        self.assertLess(unexplored, F(1, 10))
        for k in range(-13, 14):
            self.assertLessEqual(found.get(k, F(0)), mech.pmf_z(k))
            self.assertLessEqual(mech.pmf_z(k) - found.get(k, F(0)), unexplored)
        self.assertEqual(sum(found.values()) + unexplored, 1)

    def test_folded_law_agrees_with_two_independent_references(self) -> None:
        for a, b, m in ((2, 3, 5), (2, 3, 7), (5, 7, 33), (255, 256, 33)):
            mech = pm.Mechanism(a, b, m)
            mine = tuple(mech.pmf_folded(r) for r in range(m))
            self.assertEqual(mine, Geometric(a, b, m).pmf())  # closed form, PR #70
            self.assertEqual(mine, tuple(cyclic_geometric(a, b, m).values()))  # convolution
            self.assertEqual(sum(mine), 1)

    def test_tail_is_exact(self) -> None:
        mech = pm.Mechanism(5, 7, 101)
        for t in range(0, 30):
            inside = sum((mech.pmf_z(k) for k in range(-t, t + 1)), F(0))
            self.assertEqual(mech.tail(t), 1 - inside)

    def test_parameters_and_source_contract(self) -> None:
        for args in ((3, 3, 5), (0, 3, 5), (2, 3, 4), (2, 2**16 + 1, 5), (2, 3, 2**20 + 1)):
            with self.assertRaisesRegex(ValueError, "unsupported-finite-mechanism"):
                pm.Mechanism(*args)
        with self.assertRaisesRegex(ValueError, "integer-mechanism-parameters"):
            pm.Mechanism(2, 3, 5.0)  # type: ignore[arg-type]
        for bad in (3, -1, 0.5):
            with self.assertRaisesRegex(ValueError, "uniform-source-contract"):
                pm.Mechanism(2, 3, 5).noise(lambda n, v=bad: v)  # type: ignore[misc]


class PrivacyConformance(unittest.TestCase):
    left: dict[int, F]
    right: dict[int, F]

    @classmethod
    def setUpClass(cls) -> None:
        s, s2 = witness_sums(-32, (1, 1, 4))
        assert abs(s2 - s) == DELTA
        cls.left, cls.right = DEMO.output_law(s), DEMO.output_law(s2)

    def test_worst_case_pair_meets_the_bound(self) -> None:
        bound = DEMO.exp_epsilon(DELTA)
        self.assertEqual(hockey_stick(self.left, self.right, bound), 0)
        self.assertEqual(hockey_stick(self.right, self.left, bound), 0)

    def test_bound_is_tight_on_z(self) -> None:
        s, s2 = witness_sums(-32, (1, 1, 4))
        k = max(s, s2) + 5
        ratio = DEMO.pmf_z(k - min(s, s2)) / DEMO.pmf_z(k - max(s, s2))
        self.assertEqual(ratio, 1 / DEMO.exp_epsilon(DELTA))

    def test_model_sensitivity_on_the_sum_is_too_small(self) -> None:
        # Calibrating to the model's sensitivity 34 but adding noise to S fails.
        self.assertGreater(hockey_stick(self.left, self.right, DEMO.exp_epsilon(34)), 0)

    def test_truncated_noise_breaks_support(self) -> None:
        s, s2 = witness_sums(-32, (1, 1, 4))
        t = 300

        def truncated(center: int) -> dict[int, F]:
            out: dict[int, F] = {}
            for k in range(-t, t + 1):
                out[center + k] = DEMO.pmf_z(k)
            out[center + t] += DEMO.tail(t) / 2
            out[center - t] += DEMO.tail(t) / 2
            return law(out)

        self.assertGreater(hockey_stick(truncated(s), truncated(s2), DEMO.exp_epsilon(DELTA)), 0)

    def test_v2_abort_on_the_clean_model_is_not_covered(self) -> None:
        split = ps.abort_splits(-32, (1, 1, 1))
        assert split is not None
        updates = ps.reachable(-32)
        statuses = []
        for u in (updates[0], updates[-1]):
            a, b = next((a, b) for a in updates for b in updates if a + b == split["rest"])
            total, d, model = ps.decode((1, 1, 1), (u, a, b))
            statuses.append({"released" if -32 <= model <= 32 else "aborted": F(1)})
        # The clean abort is a deterministic function of the record: no noise covers it.
        self.assertEqual(hockey_stick(statuses[0], statuses[1], F(10**9)), 1)

    def test_release_clamps_the_noisy_model_and_never_aborts(self) -> None:
        records = ((16, 16), (-8, -16), (24, 8))
        # Noise G1 - G2 = 0 - 500: draws below a five hundred times, then one stop.
        stop = DEMO.a
        # The small DEMO modulus can wrap, which `release` refuses.
        with self.assertRaisesRegex(ValueError, "modulus-wrap-bound"):
            pm.release(DEMO, 8, (1, 2, 1), records, replay([stop, stop]))
        wide = pm.Mechanism(DEMO.a, DEMO.b, pm.DEMO_MODULUS)
        far = pm.release(wide, 8, (1, 2, 1), records, replay([stop] + [0] * 500 + [stop]))
        self.assertEqual(far["noisy_weighted_sum"], 36 - 500)
        self.assertEqual((far["model"], far["clamped"]), (-32, True))
        near = pm.release(wide, 8, (1, 2, 1), records, replay([stop, stop]))
        self.assertEqual(
            (near["noisy_weighted_sum"], near["model"], near["clamped"]), (36, 9, False)
        )

    def test_modulus_wrap(self) -> None:
        demo = pm.Mechanism(DEMO.a, DEMO.b, pm.DEMO_MODULUS)
        self.assertLess(demo.wrap_bound(), F(1, 2**64))
        self.assertEqual(demo.wrap_bound(), demo.tail(pm.DEMO_MODULUS // 2 - 408))
        with self.assertRaisesRegex(ValueError, "modulus-below-sum-range"):
            pm.Mechanism(DEMO.a, DEMO.b, 801).wrap_bound()
        self.assertEqual(DEMO.center(DEMO.modulus // 2 + 1), -(DEMO.modulus // 2))


class Accounting(unittest.TestCase):
    def test_rational_epsilon_upper_bound(self) -> None:
        for a, b in ((2, 3), (DEMO.a, DEMO.b), (1, 2**16)):
            mech = pm.Mechanism(a, b, 5)
            self.assertGreaterEqual(float(mech.epsilon_upper(DELTA)), DELTA * math.log(b / a))
            self.assertEqual(mech.epsilon_upper(DELTA, 3), 3 * mech.epsilon_upper(DELTA))
        with self.assertRaisesRegex(ValueError, "release-count"):
            DEMO.epsilon_upper(DELTA, 0)

    def test_calibration_is_minimal(self) -> None:
        for cap in (F(1), F(4), F(16), F(1, 3)):
            a = pm.calibrate(DELTA, cap)
            self.assertLessEqual(F(DELTA * (2**16 - a), a), cap)
            self.assertGreater(F(DELTA * (2**16 - a + 1), a - 1), cap)
        with self.assertRaisesRegex(ValueError, "epsilon-cap"):
            pm.calibrate(DELTA, F(0))

    def test_clean_sum_observers_are_not_protected(self) -> None:
        exposed = pm.exposed_observers()
        self.assertEqual(
            set(exposed), {"auditor", "authority", "client-j", "coordinator", "operator"}
        )
        self.assertNotIn("public", exposed)
        self.assertNotIn("recipient-j", exposed)


class Record(unittest.TestCase):
    def test_record_matches_recomputation(self) -> None:
        record = pm.load_record()
        self.assertEqual(record["results"], pm.summary())
        self.assertEqual(record["theorem"], pm.THEOREM)
        pm.require_compatible(record)

    def test_changed_released_function_is_refused(self) -> None:
        record = copy.deepcopy(pm.load_record())
        record["released_function_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "sensitivity-extension-required"):
            pm.require_compatible(record)


if __name__ == "__main__":
    unittest.main()
