"""Attention error bound, precision allocation and proven classes (#85)."""

from __future__ import annotations

import importlib.util
import math
import random
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest import mock

PATH = Path(__file__).resolve().parents[1] / "experiments/s05_attention_error/run.py"
SPEC = importlib.util.spec_from_file_location("s05_attention_error", PATH)
assert SPEC and SPEC.loader
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)


class AttentionErrorTests(unittest.TestCase):
    def test_reported_numbers(self) -> None:
        report = run.run()
        rows = {row["scale"]: row for row in report["scales"]}
        self.assertEqual(
            [(s, rows[s]["certified_unchanged"], rows[s]["observed_unchanged"]) for s in (8, 128)],
            [(8, 0, 190), (128, 170, 200)],
        )
        separate, equal = (report["allocation"][name] for name in ("separate", "equal"))
        self.assertEqual((separate["scale"], separate["weight_scale"]), (128, 1024))
        self.assertEqual((separate["bits"], equal["bits"]), (296, 316))
        self.assertGreater(
            report["outside_domain"]["largest_error"], report["outside_domain"]["bound"]
        )

    def test_reference_agrees_with_floating_point(self) -> None:
        query, keys, values = sample = run.head(random.Random(1))
        scores = [sum(float(a * b) for a, b in zip(query, key, strict=True)) / 2 for key in keys]
        total = sum(map(math.exp, scores))
        for c, value in enumerate(run.exact(sample)):
            direct = sum(
                math.exp(s) / total * float(v[c]) for s, v in zip(scores, values, strict=True)
            )
            self.assertAlmostEqual(float(value), direct, places=12)

    def test_weights_move_no_more_than_the_scores(self) -> None:
        source = random.Random(2)
        for _ in range(100):
            scores = [F(source.randint(-3000, 3000), 1000) for _ in range(4)]
            shift = [F(source.choice((-1, 1)), 10) for _ in range(4)]
            moved = run.softmax([a + b for a, b in zip(scores, shift, strict=True)])
            change = sum(abs(a - b) for a, b in zip(run.softmax(scores), moved, strict=True))
            self.assertLessEqual(change, F(1, 10) + run.SLACK)

    def test_a_bound_that_is_too_small_is_caught(self) -> None:
        honest = run.bound
        with (
            mock.patch.object(run, "bound", lambda s, t: honest(s, t) / 5),
            self.assertRaisesRegex(ValueError, "bound-violated"),
        ):
            run.run()
        with self.assertRaisesRegex(ValueError, "no-feasible-precision"):
            run.allocate(F(1, 10**6))


if __name__ == "__main__":
    unittest.main()
