"""The retained two-arm outcome receipts of #183 regenerate, and their gaps stay visible."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "experiments/s03_paired_outcomes"
sys.path.insert(0, str(FOLDER))
import confirm  # noqa: E402
import run  # noqa: E402

from specifications.data_outcomes.design import classify_gain_reference  # noqa: E402

# Clocks and host identity change between runs. Every other value must not.
VOLATILE = {
    "observed_training_plus_evaluation_cpu_ns",
    "observed_training_plus_evaluation_wall_ns",
    "source_commit",
    "source_dirty",
    "environment",
}


def stable(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: stable(v) for key, v in value.items() if key not in VOLATILE}
    return [stable(v) for v in value] if isinstance(value, list) else value


def load(name: str) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((FOLDER / name).read_bytes())
    return value


class PairedOutcomeTests(unittest.TestCase):
    def test_both_receipts_regenerate_from_source(self) -> None:
        for mode, name in (
            ("baseline", "baseline-v1.json"),
            ("factorial", "factorial-observations-v1.json"),
        ):
            with self.subTest(mode=mode):
                fresh = json.loads(json.dumps(run.report(mode)))
                self.assertEqual(stable(fresh), stable(load(name)))

    def test_every_planned_attempt_is_retained_and_matched(self) -> None:
        report = load("factorial-observations-v1.json")
        self.assertEqual(report["paired_seeds"], list(range(20)))
        self.assertEqual(len(report["cells"]), 8)
        for cell in report["cells"]:
            seeds = {arm: [a["seed"] for a in cell["attempts"] if a["arm"] == arm] for arm in "LF"}
            self.assertEqual(seeds["L"], seeds["F"])
            self.assertEqual(seeds["L"], report["paired_seeds"])

    def test_missing_arms_and_undecided_diversity_are_not_presented_as_findings(self) -> None:
        report = load("factorial-observations-v1.json")
        self.assertEqual(
            report["all_arm_status"],
            {"L": "executed", "F": "executed", "P": "unavailable", "Z": "unavailable"},
        )
        self.assertFalse(report["publication_approved"])
        self.assertEqual(report["interruption_control"]["status"], "incomplete")
        self.assertIsNone(report["interruption_control"]["quality"])

    def test_preregistered_rule_leaves_every_diversity_contrast_undecided(self) -> None:
        # factorial-v1.json: refuted if the upper bound is below 0.01, supported if the
        # lower bound is above it, otherwise inconclusive.
        contrasts = load("factorial-observations-v1.json")["diversity_contrasts"]
        self.assertEqual(len(contrasts), 16)
        for row in contrasts:
            gain = row["diversity1_minus_diversity4_mse"]
            # Twenty seeds were a descriptive pilot, so power is not established.
            decision = classify_gain_reference(
                gain["mean"], gain["low"], gain["high"], 0.01, True, False
            )
            self.assertEqual(decision, "inconclusive")
            if row["arm"] == "F":
                self.assertTrue(gain["low"] < 0 < 0.01 < gain["high"])


class ConfirmatoryTests(unittest.TestCase):
    def test_seeds_are_new_and_their_streams_never_collide(self) -> None:
        count = json.loads(confirm.PLAN.read_bytes())["seeds"]["count"]
        seeds = [1001 * k for k in range(1, count + 1)]
        self.assertFalse(set(seeds) & set(range(20)))
        streams = [seed + offset for seed in seeds for offset in (0, 200, 500, 501)]
        self.assertEqual(len(streams), len(set(streams)))
        self.assertEqual({sum(s % 4 == r for s in seeds) for r in range(4)}, {count // 4})

    def test_a_lost_pair_makes_the_contrast_inconclusive(self) -> None:
        plan = json.loads(confirm.PLAN.read_bytes())
        rows = [confirm.one_seed(seed) for seed in (1001, 2002, 3003)]
        for seed_rows in rows:
            for row in seed_rows:
                row["gains"] = [0.5 + 0.001 * seed_rows.index(row)] * 3
        supported = confirm.summarize(rows, plan)
        self.assertIn("supports-scoped-minimum-gain", {r.get("decision") for r in supported})
        for row in rows[0]:
            row["gains"] = None
        lost = [r for r in confirm.summarize(rows, plan) if "decision" in r]
        self.assertEqual({r["decision"] for r in lost}, {"inconclusive"})
        self.assertEqual({(r["planned_pairs"], r["complete_pairs"]) for r in lost}, {(3, 2)})


    def test_retained_result_regenerates_from_the_committed_plan(self) -> None:
        count = json.loads(confirm.PLAN.read_bytes())["seeds"]["count"]
        fresh = confirm.execute([1001 * k for k in range(1, count + 1)], 2)
        self.assertEqual(fresh, load("confirmatory-result-v1.json"))
        decisions = [row["decision"] for row in fresh["contrasts"] if "decision" in row]
        self.assertEqual(decisions, ["inconclusive"] * 4)


if __name__ == "__main__":
    unittest.main()
