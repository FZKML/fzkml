"""Queue accounting and real failure/restart probes; no fake proof successes."""

from __future__ import annotations

import sys
import unittest
from fractions import Fraction as Q

from jsonschema import Draft202012Validator

from fzkml_ci.validate import ROOT, load
from fzkml_models import queue_recovery as qr


class QueueRecoveryTests(unittest.TestCase):
    def test_simulation_retains_late_work_and_distinguishes_drain_from_deadline(self) -> None:
        config = load(ROOT / qr.CONFIG)
        burst, steady = [qr.simulate(config, name) for name in ["burst", "steady"]]
        self.assertEqual((burst["peak_queue_depth"], steady["peak_queue_depth"]), (11, 0))
        self.assertEqual((burst["completed_work"], steady["completed_work"]), (12, 12))
        self.assertEqual((burst["deadline_timeouts"], steady["deadline_timeouts"]), (7, 0))
        self.assertEqual(Q(burst["recovery_after_last_arrival_seconds"]), Q(6, 25))
        self.assertEqual(Q(steady["recovery_after_last_arrival_seconds"]), Q(1, 50))
        self.assertEqual(burst["classification"], "deterministic-schedule-simulation")

    def test_waiting_depth_excludes_service_and_handles_equal_time_departures(self) -> None:
        self.assertEqual(qr.peak_waiting([(Q(0), Q(0)), (Q(1), Q(2)), (Q(2), Q(3))]), 1)
        self.assertEqual(qr.peak_waiting([(Q(0), Q(2)), (Q(1), Q(3))]), 2)

    def test_successful_process_with_empty_mock_receipt_fails_real_gate(self) -> None:
        config = dict(load(ROOT / qr.CONFIG), jobs=2)
        run = qr.cpu_schedule([sys.executable, "-c", "print('{}')"], b"{}", config, "burst")
        self.assertEqual(run["summary"]["verified_jobs"], 0)
        self.assertEqual(run["summary"]["failed_jobs"], 2)
        self.assertEqual(run["summary"]["completed_work"], 2)
        self.assertTrue(all(row["return_code"] == 0 for row in run["jobs"]))

    def test_hard_timeout_is_killed_retained_and_counted(self) -> None:
        config = dict(
            load(ROOT / qr.CONFIG),
            jobs=1,
            hard_process_timeout_seconds=0.02,
            relative_deadline_seconds=0.001,
        )
        run = qr.cpu_schedule(
            [sys.executable, "-c", "import time; time.sleep(1)"], b"", config, "burst"
        )
        self.assertEqual(run["summary"]["process_timeouts"], 1)
        self.assertEqual(run["summary"]["deadline_timeouts"], 1)
        self.assertEqual(run["summary"]["verified_jobs"], 0)
        self.assertEqual(run["summary"]["completed_work"], 0)
        self.assertIsNotNone(run["jobs"][0]["finish_seconds"])
        self.assertNotEqual(run["jobs"][0]["return_code"], 0)

    def test_actual_precommit_process_abort_and_fresh_process_recovery(self) -> None:
        run = qr.measure_recovery()
        self.assertEqual(run["abort_return_code"], 86)
        self.assertEqual((run["output_records_before"], run["output_records_after"]), (0, 1))
        self.assertEqual(run["released_sum"], 5)
        self.assertTrue(run["same_receipt_after_retry"])
        self.assertTrue(run["conflicting_retry_rejected"])
        self.assertTrue(run["context_drift_rejected"])
        self.assertGreater(run["recovery_wall_seconds"], run["authority_checks_seconds"])
        schema = load(ROOT / qr.SCHEMA)["properties"]["recovery_runs"]["items"]
        record = dict(run, repetition=0)
        self.assertTrue(Draft202012Validator(schema).is_valid(record))
        record["receipt"] = record["receipt"].removeprefix("sha256:")
        self.assertFalse(Draft202012Validator(schema).is_valid(record))
