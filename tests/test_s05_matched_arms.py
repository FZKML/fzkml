"""The retained matched-arm run recomputes, and altered runs are refused (#119, #106)."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "experiments/s05_matched_arms"
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from experiments.s05_matched_arms import run  # noqa: E402
from fzkml_ci.evidence_gates import numeric_trace  # noqa: E402


class MatchedArmTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report: dict[str, Any] = json.loads((HERE / "observed-v1.json").read_bytes())
        self.plan, self.config = run.load()

    def analyze(self, native: dict[str, Any]) -> dict[str, Any]:
        return run.analyze(self.plan, self.config, self.plan["seeds"], self.plan["rounds"], native)

    def test_retained_analysis_recomputes_from_raw_rounds(self) -> None:
        self.assertEqual(self.analyze(self.report["native"]), self.report["analysis"])
        self.assertEqual(self.report["plan_sha256"], run.sha(run.PLAN))
        self.assertFalse(self.report["source_dirty"])
        self.assertFalse(self.report["approved"])
        self.assertEqual(self.report["physical_processes"], 1)
        self.assertEqual(list(self.report["arms_not_run"]), ["P"])

    def test_altered_model_mock_proof_and_dropped_seed_are_refused(self) -> None:
        native = self.report["native"]
        changed = copy.deepcopy(native)
        changed["attempts"][4]["rounds"][5]["model"] += 1
        with self.assertRaisesRegex(ValueError, "protected-arm-differs"):
            self.analyze(changed)
        changed = copy.deepcopy(native)
        changed["proof_mode"] = "mock"
        with self.assertRaisesRegex(ValueError, "proof-mode"):
            self.analyze(changed)
        # Dropping the censored seed would leave only successes.
        changed = copy.deepcopy(native)
        del changed["attempts"][2]
        with self.assertRaisesRegex(ValueError, "missing-or-extra-seed"):
            self.analyze(changed)
        changed = copy.deepcopy(native)
        changed["attempts"][-1]["status"] = "completed"
        with self.assertRaisesRegex(ValueError, "missing-client-control"):
            self.analyze(changed)

    def test_censored_seed_is_counted_and_reference_matches_ci24(self) -> None:
        summary = self.report["analysis"]["seconds_to_certified_useful"]
        self.assertEqual((summary["reached"], summary["censored"]), (9, 1))
        for seed in self.config["seeds"]:
            _, local, average = numeric_trace(seed, self.config)
            history = run.reference(self.config, run.records(self.config, seed), 1)
            self.assertEqual((history["L"], history["F"]), ([local[0]], [average]))


if __name__ == "__main__":
    unittest.main()
