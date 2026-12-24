"""The exact noise-arm law agrees with the mechanism it describes (#119, #106)."""

from __future__ import annotations

import json
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.s05_matched_arms.run import (  # noqa: E402
    groups,
    load,
    local_step,
    records,
)
from experiments.s05_noise_arm.run import (  # noqa: E402
    HERE,
    HIGH,
    LOW,
    PLAN,
    SOURCES,
    STATES,
    analyze,
    last_sum,
    next_model_law,
    noisy_arm,
    same,
    sha,
)
from python.fzkml_math.pilot_mechanism import (  # noqa: E402
    DEMO_MODULUS,
    Mechanism,
    calibrate,
    release,
)
from python.fzkml_math.pilot_sensitivity import local_update, rne  # noqa: E402


class NoiseArmTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record = json.loads((HERE / "observed-v1.json").read_bytes())
        self.analysis = self.record["analysis"]

    def test_retained_analysis_reproduces(self) -> None:
        self.assertTrue(
            same(json.loads(json.dumps(analyze(json.loads(PLAN.read_bytes())))), self.analysis)
        )
        self.assertFalse(self.record["source_dirty"] or self.record["approved"])
        self.assertEqual(self.record["source_files"], {name: sha(ROOT / name) for name in SOURCES})

    def test_rounding_boundary_agrees_with_the_mechanism_rounding(self) -> None:
        for denominator in (3, 4, 12, 192):
            for model in (-32, -3, -2, -1, 0, 1, 2, 31):
                edge = last_sum(model, denominator)
                self.assertLessEqual(round(Fraction(edge, denominator)), model)
                self.assertGreater(round(Fraction(edge + 1, denominator)), model)
        # The mechanism's own rounding, over the denominators it accepts.
        for total in range(-400, 401):
            self.assertEqual(rne(total, 3), round(Fraction(total, 3)))

    def test_law_equals_an_exact_sum_over_noise_values(self) -> None:
        mechanism = Mechanism(1, 2, DEMO_MODULUS)
        for total, denominator in ((22, 3), (-7, 4), (90, 3)):
            exact = [Fraction(0)] * len(STATES)
            for k in range(-400, 401):
                model = max(LOW, min(HIGH, rne(total + k, denominator)))
                exact[model - LOW] += mechanism.pmf_z(k)
            for a, b in zip(next_model_law(total, denominator, 0.5), exact, strict=True):
                self.assertAlmostEqual(a, float(b), places=12)

    def test_sampled_mechanism_agrees_with_the_computed_law(self) -> None:
        matched, config = load()
        rows = records(config, 0)
        mechanism = Mechanism(calibrate(50, Fraction(16)), 2**16, DEMO_MODULUS)
        generator = random.Random(119)
        useful, runs = 0, 4000
        for _ in range(runs):
            w = config["initial_w"]
            for _ in range(matched["rounds"]):
                pairs = tuple((x, y) for x, y in rows)
                w = release(mechanism, w, (1, 1, 1), pairs, generator.randrange)["model"]
            useful += max(groups(config, w).values()) <= matched["useful_quality"]
        law = noisy_arm(config, rows, matched["rounds"], float(mechanism.p), 1, 10)
        # Five standard errors at the largest possible variance.
        self.assertLess(abs(useful / runs - law["useful_at_last_round"]), 2.5 / runs**0.5)

    def test_local_step_is_the_one_the_sensitivity_was_proved_for(self) -> None:
        _, config = load()
        for seed in range(10):
            for w in STATES:
                for x, y in records(config, seed):
                    self.assertEqual(local_step(w, x, y), local_update(w, x, y))

    def test_vanishing_noise_gives_the_noiseless_arm(self) -> None:
        matched, config = load()
        arms = [
            noisy_arm(config, records(config, s), matched["rounds"], 1e-12, 1, 10)
            for s in matched["seeds"]
        ]
        for key, expected in self.analysis["without_noise"].items():
            self.assertAlmostEqual(sum(a[key] for a in arms) / len(arms), expected, places=9)

    def test_negative_result_and_scope_are_retained(self) -> None:
        clean = self.analysis["without_noise"]["useful_at_last_round"]
        for arm in self.analysis["with_noise"]:
            if arm["clients"] == 3:
                self.assertLess(arm["mean"]["useful_at_last_round"], 0.6 * clean)
            self.assertEqual(arm["epsilon_total_at_most"], 6 * arm["epsilon_per_round_at_most"])
        self.assertIn("authority", " ".join(self.analysis["roles_that_still_see_the_clean_sum"]))


if __name__ == "__main__":
    unittest.main()
