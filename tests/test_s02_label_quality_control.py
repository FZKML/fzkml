"""S02 audit (#103, S02-078): the label-quality factor changes only training labels.

Bounded synthetic check over the #148 generator on main. At matched count, diversity
and seed, the quarter-corrupted cell must equal the exact cell except for exactly
count // 4 training labels shifted by +1.5, and both held-out splits must stay
byte-identical (clean evaluation). A regression that drops the shift, corrupts a
different fraction, or leaks corruption into a holdout fails here.

S02-42 adds a negative case for every rule of `validate_factorial`, each a single edit of
the checked-in preregistration. They test the plan's checker, not a learning result.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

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


class FactorialNegatives(unittest.TestCase):
    """One edit of the valid plan per case; the refusal must name that edit's rule."""

    def setUp(self) -> None:
        self.plan: dict[str, Any] = json.loads((ROOT / cell.PLAN).read_text(encoding="utf-8"))
        validate_factorial(self.plan)

    def refused(self, code: str, **edit: Any) -> None:
        with (
            self.subTest(code=code, edit=sorted(edit)),
            self.assertRaisesRegex(ValueError, f"^{code}$"),
        ):
            validate_factorial(copy.deepcopy(self.plan) | edit)

    def test_a_plan_with_results_is_not_a_preregistration(self) -> None:
        self.refused("unexecuted-factorial-overclaim", status="completed")
        self.refused("unexecuted-factorial-overclaim", training_runs_executed=1)

    def test_all_eight_cells_are_required_once(self) -> None:
        cells = self.plan["cells"]
        self.refused("incomplete-factorial", cells=cells[:-1])
        self.refused("incomplete-factorial", cells=[*cells[:-1], cells[0]])
        self.refused("incomplete-factorial", cells=[*cells, cells[0]])
        for factor, value in (("consumed_records", 16), ("source_diversity", 2)):
            self.refused("incomplete-factorial", cells=[cells[0] | {factor: value}, *cells[1:]])

    def test_arms_and_seeds_are_paired_exactly(self) -> None:
        code = "unmatched-arms-or-seeds"
        for arms in (["L", "F", "P"], ["L", "F", "Z", "P"], ["L", "F", "P", "Z", "Z"]):
            self.refused(code, arms=arms)
        seeds = self.plan["seeds"]
        for changed in (seeds[:-1], [*seeds[:-1], seeds[0]], [*seeds[:-1], 20], [*seeds, 20]):
            self.refused(code, seeds=changed)

    def test_each_control_is_required(self) -> None:
        code = "missing-controls-or-unsupported-batch-relation"
        required = {
            "same-honest-trace-F-P-Z",
            "P-Z-same-privacy-mechanism",
            "held-out-entity-time",
            "held-out-site",
            "source-fixed-count",
            "count-fixed-source",
            "eligible-population-denominator",
        }
        self.assertLessEqual(required, set(self.plan["controls"]))
        for control in sorted(required):
            self.refused(code, controls=[c for c in self.plan["controls"] if c != control])
        self.refused(code, batch_relation_status="supported")

    def test_outcome_and_failure_rules_are_required(self) -> None:
        code = "missing-outcome-definition"
        self.refused(code, unique_entity_counts_required=False)
        self.refused(code, falsification_rule="")
        self.refused(code, missing_failure_policy="")


if __name__ == "__main__":
    unittest.main()
