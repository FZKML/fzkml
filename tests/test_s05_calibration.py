"""Calibration study: retained result, falsifier and refused changes (#103)."""

from __future__ import annotations

import copy
import importlib.util
import json
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "experiments/s05_calibration"
SPEC = importlib.util.spec_from_file_location("s05_calibration", HERE / "run.py")
assert SPEC and SPEC.loader
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
KEYS = ("seed", "condition", "rows", "unique_entities", "status")


class CalibrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = json.loads((HERE / "observed-v1.json").read_bytes())
        self.raw = self.report["raw"]

    def test_a_fresh_run_gives_the_retained_result(self) -> None:
        fresh = run.rounded(run.measure())
        for new, old in zip(fresh, self.raw, strict=True):
            self.assertEqual({k: new[k] for k in KEYS}, {k: old[k] for k in KEYS})
            for endpoint in run.ENDPOINTS:
                self.assertAlmostEqual(new[endpoint], old[endpoint], places=7)
        self.assertEqual(run.rounded(run.analyze(self.raw)), self.report["analysis"])
        self.assertEqual(self.report["analysis"]["primary"], "supported here")

    def test_the_primary_claim_can_be_falsified(self) -> None:
        raw = copy.deepcopy(self.raw)
        count = {row["seed"]: row for row in raw if row["condition"] == "count"}
        for row in raw:
            if row["condition"] == "diversity":
                row["brier"] = count[row["seed"]]["brier"] + (0.01 if row["seed"] % 2 else -0.01)
        self.assertEqual(run.analyze(raw)["primary"], "falsified here")

    def test_missing_failed_or_unmatched_runs_are_not_hidden(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing-or-repeated-run"):
            run.analyze(self.raw[:-1])
        with self.assertRaisesRegex(ValueError, "missing-or-repeated-run"):
            run.analyze([*self.raw, self.raw[0]])
        failed = copy.deepcopy(self.raw)
        failed[0]["status"] = "failed"
        self.assertEqual(run.analyze(failed)["failed"], [[1000, "local"]])
        self.assertIn("no conclusion", run.analyze(failed)["primary"])
        unmatched = copy.deepcopy(self.raw)
        for row in unmatched:
            if row["condition"] == "count":
                row["unique_entities"] = 40
        with self.assertRaisesRegex(ValueError, "primary-contrast-not-matched"):
            run.analyze(unmatched)

    def test_calibration_error_by_hand(self) -> None:
        # Bin 0.2 predicts 0.25 and sees 0.5. Bin 0.9 predicts 0.95 and sees 1.
        pairs = [(0.25, 0), (0.25, 1), (0.95, 1), (0.95, 1)]
        self.assertAlmostEqual(run.calibration_error(pairs), (0.25 + 0.05) / 2)
        self.assertAlmostEqual(run.brier(pairs), (0.0625 + 0.5625 + 0.005) / 4)


if __name__ == "__main__":
    unittest.main()
