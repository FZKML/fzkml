"""Cost accounting rules and the retained performance run (#63, #76, #85)."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "experiments/s05_performance"
sys.path.insert(0, str(ROOT))
from experiments.s05_performance import run  # noqa: E402
from python.fzkml_math.cost_profile import (  # noqa: E402
    Event,
    LiveSample,
    QualityEvent,
    amdahl,
    batch_cost,
    summarize,
)


class CostProfileTests(unittest.TestCase):
    def test_retry_shared_setup_and_joint_memory_count_once(self) -> None:
        events = [
            Event("setup", "setup", "a", "setup", 0, 2, 1, setup_mode="cold"),
            Event("bad", "try1", "a", "prove", 2, 6, 3, status="failed", reuse_cost_ids=("setup",)),
            Event("good", "try2", "b", "prove", 2, 8, 5, reuse_cost_ids=("setup",)),
            Event("release", "try2", "b", "release", 8, 10, 1, bytes_sent=12),
        ]
        samples = [LiveSample(3, "a", 7, 1, None), LiveSample(4, "b", 5, 2, None)]
        good = [QualityEvent(10, F(1, 10), True, True)]
        result = summarize(events, samples, good, budget_ns=20, quality_target=F(1, 5))
        self.assertEqual((result["wall_ns"], result["aggregate_worker_occupied_ns"]), (10, 14))
        self.assertEqual((result["aggregate_cpu_ns"], result["retries"]), (10, 1))
        self.assertEqual((result["setup_cold_ns"], result["failed_cost_ids"]), (2, ["bad"]))
        self.assertEqual(result["sampled_joint_live_peaks"]["ram_bytes"], 12)
        self.assertEqual(result["time_to_certified_quality"]["time_ns"], 10)
        for quality, status in (
            ([], "not-evaluated"),
            ([QualityEvent(10, F(1), True, True)], "right-censored"),
            ([QualityEvent(10, F(0), False, True)], "right-censored"),
        ):
            result = summarize(events, samples, quality, budget_ns=20, quality_target=F(1, 5))
            self.assertEqual(result["time_to_certified_quality"]["status"], status)

    def test_double_counting_and_unreleased_quality_are_refused(self) -> None:
        event = Event("a", "one", "worker", "train", 0, 10, 8)
        overlap = Event("b", "one", "worker", "prove", 5, 12, None)
        for events, quality, reason in (
            ([event, event], [], "duplicate-cost-id"),
            ([event, overlap], [], "overlapping-worker-costs"),
            ([event], [QualityEvent(10, F(0), True, True)], "without-authorized-release"),
        ):
            with self.assertRaisesRegex(ValueError, reason):
                summarize(events, [], quality, budget_ns=20, quality_target=F(0))

    def test_hand_worked_amdahl_and_batch_examples(self) -> None:
        # Three quarters of the time made three times faster halves the total.
        self.assertEqual(amdahl(F(3, 4), F(3)), 2)
        self.assertEqual(amdahl(F(0), F(100)), 1)
        # Setup 12, 3 per proof, one arrival every 2: four proofs take 24, waiting averages 3.
        cost = batch_cost(F(12), F(3), 4, F(2))
        self.assertEqual((cost["compute"], cost["amortized_compute"]), (24, 6))
        self.assertEqual((cost["mean_filling"], cost["mean_completion"]), (3, 27))


class ExecuteTests(unittest.TestCase):
    @unittest.skipUnless(Path("/proc/self/status").exists(), "needs Linux /proc")
    def test_peak_memory_excludes_the_parent(self) -> None:
        ballast = b"x" * (64 << 20)
        row = run.execute(["sleep", "0.1"])
        self.assertEqual((row["outcome"], len(ballast)), ("completed", 64 << 20))
        self.assertLess(row["peak_rss_bytes"], 16 << 20)

    def test_timeout_and_failure_keep_their_cost(self) -> None:
        row = run.execute(["sleep", "5"], timeout=0.05)
        self.assertEqual(row["outcome"], "timed-out")
        self.assertGreaterEqual(row["wall_seconds"], 0.05)
        self.assertEqual(run.execute(["false"])["outcome"], "failed")


class RetainedRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report: dict[str, Any] = json.loads((HERE / "observed-v1.json").read_bytes())

    def test_analysis_recomputes_from_raw_runs(self) -> None:
        analysis = json.loads(json.dumps(run.analyze(self.report["raw"])))
        self.assertEqual(analysis, self.report["analysis"])
        self.assertEqual(self.report["profile"], run.FULL)
        self.assertFalse(self.report["source_dirty"])
        self.assertFalse(self.report["approved"])

    def test_altered_runs_are_refused(self) -> None:
        def case(raw: dict[str, Any]) -> dict[str, Any]:
            found: dict[str, Any] = raw["memory"]["cases"][-1]["runs"][0]
            return found

        def statement(raw: dict[str, Any]) -> None:
            case(raw)["report"]["statement_sha256"] = "0" * 64

        def failure(raw: dict[str, Any]) -> None:
            case(raw)["outcome"] = "failed"

        def corrupt(raw: dict[str, Any]) -> None:
            raw["memory"]["faults"]["corrupted"] = raw["memory"]["faults"]["resumed"]

        def output(raw: dict[str, Any]) -> None:
            raw["precision"][0]["report"][5]["output"][0] += 1

        for change, reason in (
            (statement, "strategy-changed-statement"),
            (failure, "memory-case-failed"),
            (corrupt, "fault-corrupted"),
            (output, "precision-reference"),
        ):
            raw = copy.deepcopy(self.report["raw"])
            change(raw)
            with self.assertRaisesRegex(ValueError, reason):
                run.analyze(raw)


if __name__ == "__main__":
    unittest.main()
