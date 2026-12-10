"""S02 audit (#103, S02-078): the label-quality factor changes only training labels.

Bounded synthetic check over the #148 generator on main. At matched count, diversity
and seed, the quarter-corrupted cell must equal the exact cell except for exactly
count // 4 training labels shifted by +1.5, and both held-out splits must stay
byte-identical (clean evaluation). A regression that drops the shift, corrupts a
different fraction, or leaks corruption into a holdout fails here.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/s03_paired_cell"))
sys.path.insert(0, str(ROOT))
import paired_cell as cell  # noqa: E402

from specifications.data_outcomes.design import validate_factorial  # noqa: E402

SEEDS = (0, 1, 7, 19)


class LabelQualityControlTests(unittest.TestCase):
    def test_corruption_is_exactly_a_quarter_of_training_labels_and_holdouts_stay_clean(
        self,
    ) -> None:
        for count in (8, 32):
            for diversity in (1, 4):
                for seed in SEEDS:
                    with self.subTest(count=count, diversity=diversity, seed=seed):
                        base = {"consumed_records": count, "source_diversity": diversity}
                        exact_train, exact_test = cell.population(
                            base | {"label_quality": "exact"}, seed
                        )
                        bad_train, bad_test = cell.population(
                            base | {"label_quality": "quarter-corrupted"}, seed
                        )
                        self.assertEqual(cell.digest(exact_test), cell.digest(bad_test))
                        self.assertEqual(len(exact_train), len(bad_train))
                        shifted = 0
                        for good, bad in zip(exact_train, bad_train, strict=True):
                            for key in ("entity", "source", "site", "route", "x", "time"):
                                self.assertEqual(good[key], bad[key])
                            self.assertFalse(good["corrupted"])
                            delta = bad["y"] - good["y"]
                            if bad["corrupted"]:
                                shifted += 1
                                self.assertAlmostEqual(delta, 1.5, places=12)
                            else:
                                self.assertEqual(delta, 0.0)
                        self.assertEqual(shifted, count // 4)

    def test_preregistration_requires_both_label_levels(self) -> None:
        plan = json.loads((ROOT / cell.PLAN).read_text(encoding="utf-8"))
        validate_factorial(plan)
        dropped = copy.deepcopy(plan)
        dropped["cells"] = [
            c if c["label_quality"] == "exact" else c | {"label_quality": "exact"}
            for c in dropped["cells"]
        ]
        with self.assertRaisesRegex(ValueError, "^incomplete-factorial$"):
            validate_factorial(dropped)


if __name__ == "__main__":
    unittest.main()
