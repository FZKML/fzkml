from __future__ import annotations

import importlib
import json
import unittest
from typing import Any

# By name: a static import would give mypy two names for this script once scripts/ is on its path.
script: Any = importlib.import_module("scripts.s02_matched_completion")
FIXTURE, arm = script.FIXTURE, script.arm


class MatchedCompletionTests(unittest.TestCase):
    def test_matched_population_and_exact_estimator_costs(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        result = {name: arm(fixture, factors) for name, factors in fixture["arms"].items()}
        ideal, stress = result["ideal"], result["matched_stress"]
        self.assertEqual(ideal["cells"], 64)
        self.assertEqual(
            ideal["invited_and_selected_probability"], stress["invited_and_selected_probability"]
        )
        self.assertEqual(
            result["capacity"]["trace_by_mask_then_environment"],
            result["latency"]["trace_by_mask_then_environment"],
        )
        self.assertEqual(ideal["released_fast_share"], "1/2")
        self.assertEqual(stress["completion_fast_share"], "2/3")
        self.assertEqual(stress["released_fast_share"], "5/8")
        self.assertEqual(stress["completion_probability"]["f1"], "3/8")
        self.assertEqual(stress["acceptance_and_release_probability"]["f1"], "1/4")
        self.assertEqual(stress["using_intended_invitation"]["bias"], "3/8")
        self.assertEqual(stress["using_completion"]["bias"], "-1/3")
        self.assertEqual(stress["using_final_inclusion"]["bias"], "0")
        self.assertEqual(stress["using_final_inclusion"]["variance"], "10")
        self.assertEqual(ideal["using_final_inclusion"]["variance"], "5/2")
        self.assertEqual(stress["using_final_inclusion"]["prob_error_at_most_one"], "15/32")
        self.assertEqual(stress["using_final_inclusion"]["mean_excess_target_loss"], "5/16")
        self.assertEqual(stress["survivor_gradient_conditional_on_nonempty"], "12/13")
        self.assertEqual(
            result["no_positivity"]["using_final_inclusion"]["status"],
            "unsupported-zero-positivity",
        )

    def test_all_dropouts_do_not_create_a_survivor_estimate(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        fixture["environments"] = [
            {
                "jitter": 0,
                "dropout": [row["id"] for row in fixture["clients"]],
                "reject": [],
            }
        ]
        result = arm(fixture, ["dropout"])
        self.assertEqual(result["empty_release_probability"], "1")
        self.assertIsNone(result["released_fast_share"])
        self.assertIsNone(result["survivor_gradient_conditional_on_nonempty"])
