"""FZK-R031 (#59): capped and self-normalised weights estimate something else.

Everything is recomputed from the acceptance trace of the matched-completion sweep, without
its estimator. Exact finite probabilities of a synthetic design; no DP amplification and no
deployment result follows.
"""

from __future__ import annotations

import importlib
import json
import unittest
from collections import Counter
from collections.abc import Callable
from fractions import Fraction as F
from typing import Any

from fzkml_transcript.sampling import weighted_moments

# By name: a static import would give mypy two names for this script once scripts/ is on its path.
script: Any = importlib.import_module("scripts.s02_matched_completion")
FIXTURE, arm = script.FIXTURE, script.arm

Subset = tuple[int, ...]


class WeightDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        self.stress = arm(fixture, fixture["arms"]["matched_stress"])
        self.gradients = [F(row["gradient"]) for row in fixture["clients"]]
        trace = self.stress["trace_by_mask_then_environment"]
        outcomes = Counter(tuple(i for i, s in enumerate(cell) if s == "A") for cell in trace)
        self.law = {subset: F(n, len(trace)) for subset, n in outcomes.items()}
        self.inclusion = [
            sum((p for subset, p in self.law.items() if i in subset), F(0)) for i in range(4)
        ]
        self.share = F(1, 4)
        self.target = sum((self.share * g for g in self.gradients), F(0))

    def moments(self, estimate: Callable[[Subset], F]) -> tuple[F, F]:
        mean = sum((p * estimate(s) for s, p in self.law.items()), F(0))
        return mean, sum((p * (estimate(s) - mean) ** 2 for s, p in self.law.items()), F(0))

    def weighted(self, weights: list[F]) -> Callable[[Subset], F]:
        return lambda subset: sum(
            (self.share * self.gradients[i] * weights[i] for i in subset), F(0)
        )

    def test_trace_gives_the_reported_inclusion_and_unbiased_estimate(self) -> None:
        self.assertEqual(self.inclusion, [F(3, 8), F(1, 4), F(1, 4), F(1, 8)])
        self.assertEqual(self.target, 0)
        mean, variance = self.moments(self.weighted([1 / p for p in self.inclusion]))
        self.assertEqual((mean, variance), (0, 10))
        reported = self.stress["using_final_inclusion"]
        self.assertEqual((reported["bias"], reported["variance"]), ("0", "10"))

    def test_capped_weights_lower_variance_and_move_the_estimand(self) -> None:
        cap = F(4)
        capped = [min(1 / p, cap) for p in self.inclusion]
        self.assertEqual(capped, [F(8, 3), 4, 4, 4])
        mean, variance = self.moments(self.weighted(capped))
        # Only the last client is capped. It then counts for cap * p = 1/2 of its share.
        self.assertEqual(mean - self.target, self.share * self.gradients[3] * (cap / 8 - 1))
        self.assertEqual(mean - self.target, F(1, 2))
        self.assertLess(variance, 10)
        # What the capped estimator is unbiased for: a target with unequal client shares.
        shares = [self.share * w * p for w, p in zip(capped, self.inclusion, strict=True)]
        self.assertEqual(shares, [F(1, 4), F(1, 4), F(1, 4), F(1, 8)])
        self.assertEqual(sum((s * g for s, g in zip(shares, self.gradients, strict=True))), mean)
        # The reference reports the same bias when it is told the capped probabilities.
        names = ["f0", "f1", "s0", "s1"]
        reference_mean, reference_variance = weighted_moments(
            {n: [g] for n, g in zip(names, self.gradients, strict=True)},
            dict.fromkeys(names, self.share),
            {frozenset(names[i] for i in s): p for s, p in self.law.items()},
            declared_probabilities={n: 1 / w for n, w in zip(names, capped, strict=True)},
        )
        self.assertEqual((reference_mean[0], reference_variance), (mean, variance))

    def test_self_normalised_weights_are_biased_with_correct_probabilities(self) -> None:
        weights = [1 / p for p in self.inclusion]

        def ratio(subset: Subset) -> F:
            total = sum((weights[i] for i in subset), F(0))
            return sum((weights[i] * self.gradients[i] for i in subset), F(0)) / total

        nonempty = {s: p for s, p in self.law.items() if s}
        coverage = sum(nonempty.values(), F(0))
        self.assertLess(coverage, 1)
        mean = sum((p * ratio(s) for s, p in nonempty.items()), F(0)) / coverage
        self.assertEqual(coverage, F(39, 64))
        # By hand, with weights 2:3:3:6 and gradients 2, 4, -2, -4: cells times ratio.
        by_hand = [
            *(9 * F(2), 5 * F(4), 5 * F(16, 5), 5 * F(-2), 5 * F(-2, 5)),  # 0, 1, 01, 2, 02
            *(F(1), F(5, 4), F(-4), F(-5, 2), F(-4, 3)),  # 12, 012, 3, 03, 13
            *(F(-8, 11), F(-10, 3), F(-26, 11), F(-3, 2), F(-1)),  # 013, 23, 023, 123, 0123
        ]
        self.assertEqual(mean, sum(by_hand, F(0)) / 39)
        self.assertEqual(mean - self.target, F(3629, 5148))
        # Even a round that includes everyone misses the equal-share target of 0.
        self.assertEqual(ratio((0, 1, 2, 3)), -1)

    def test_uncapped_correction_needs_positive_inclusion(self) -> None:
        names = ["a", "b"]
        with self.assertRaisesRegex(ValueError, "positive final inclusion"):
            weighted_moments(
                {n: [F(1)] for n in names},
                dict.fromkeys(names, F(1, 2)),
                {frozenset({"a"}): F(1)},
            )


if __name__ == "__main__":
    unittest.main()
