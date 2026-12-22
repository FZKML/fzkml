"""Model-side tests for the CI-24 outcome evaluation allowed by retained #150."""

from __future__ import annotations

import unittest

from fzkml_models.matched_outcomes import HeldOutRow, evaluate

# The ordered synthetic holdout pinned by #150, 49fdbf4.
HELDOUT: tuple[HeldOutRow, ...] = (
    {"id": "ev0", "group": "A", "x": 16, "y": 4},
    {"id": "ev1", "group": "A", "x": -16, "y": -4},
    {"id": "ev2", "group": "B", "x": 16, "y": 12},
    {"id": "ev3", "group": "B", "x": -16, "y": -12},
)


class ModelOutcomeTests(unittest.TestCase):
    def test_paired_scores_use_one_evaluation_and_exact_group_denominators(self) -> None:
        weights = (2, -2)
        left, right = (evaluate(weight, HELDOUT) for weight in weights)
        self.assertEqual(
            left["evaluation_sha256"],
            "420649deebad89a6ba3c19e527acae4253fcb864f1f183d3fb9400c5e1535748",
        )
        self.assertEqual(left["evaluation_sha256"], right["evaluation_sha256"])
        self.assertEqual(left["A"], {"count": 2, "absolute_error": 4})
        self.assertEqual(left["B"], {"count": 2, "absolute_error": 20})
        self.assertEqual(right["A"], {"count": 2, "absolute_error": 12})
        self.assertEqual(right["B"], {"count": 2, "absolute_error": 28})
        reordered = evaluate(weights[0], HELDOUT[::-1])
        self.assertNotEqual(reordered["evaluation_sha256"], left["evaluation_sha256"])
        self.assertEqual(reordered["B"], left["B"])

    def test_empty_group_and_duplicate_records_refuse_metrics(self) -> None:
        with self.assertRaisesRegex(ValueError, "insufficient-subgroup-denominator"):
            evaluate(2, HELDOUT[:2])
        with self.assertRaisesRegex(ValueError, "invalid-heldout-evaluation"):
            evaluate(2, (*HELDOUT, HELDOUT[0]))

    def test_exact_ties_round_to_even_in_both_directions(self) -> None:
        rows: tuple[HeldOutRow, ...] = (
            {"id": "a", "group": "A", "x": 8, "y": 0},
            {"id": "b", "group": "B", "x": -8, "y": 0},
        )
        self.assertEqual(evaluate(1, rows)["A"]["absolute_error"], 0)
        self.assertEqual(evaluate(1, rows)["B"]["absolute_error"], 0)
        self.assertEqual(evaluate(3, rows)["A"]["absolute_error"], 2)
        self.assertEqual(evaluate(3, rows)["B"]["absolute_error"], 2)
