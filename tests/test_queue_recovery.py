"""Queue accounting and real failure/restart probes; no fake proof successes."""

from __future__ import annotations

import copy
import re
import sys
import unittest
from fractions import Fraction as Q

from jsonschema import Draft202012Validator

from fzkml_ci.validate import ROOT, load
from fzkml_models import queue_recovery as qr


class QueueRecoveryTests(unittest.TestCase):
    def test_committed_measurements_and_failed_attempt_remain_distinct(self) -> None:
        base = ROOT / "assets/public/queue-recovery-84"
        completed = load(base / "attempt-02/run.json")
        qr.validate(completed, (base / "attempt-02/proof-bundle.json").read_bytes())
        self.assertEqual(completed["source"]["sha"], "8eeb3ed371f7dd34df1fb02731c74c741cf3a393")
        for lock in ("Cargo.lock", "uv.lock"):
            wrong_lock = copy.deepcopy(completed)
            wrong_lock["source"]["files"][lock] = "0" * 64
            with self.assertRaisesRegex(ValueError, "queue-tested-revision-drift"):
                qr.validate(wrong_lock, (base / "attempt-02/proof-bundle.json").read_bytes())
        failed = load(base / "attempt-01/run.json")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["failure"], "Invalid: queue-recovery-schema")
        with self.assertRaisesRegex(ValueError, "study-incomplete"):
            qr.validate(failed, (base / "attempt-01/proof-bundle.json").read_bytes())

    def test_archived_manifest_allows_only_version_bumps(self) -> None:
        original = (ROOT / "crates/fzkml-models/Cargo.toml").read_text()
        shape = qr.manifest_without_versions(original.encode())
        bumped = re.sub(r'"=(\d+)\.(\d+)\.\d+"', r'"=\1.\2.99"', original)
        self.assertNotEqual(bumped, original)
        self.assertEqual(qr.manifest_without_versions(bumped.encode()), shape)
        changes = [
            original.replace("[dependencies]", '[dependencies]\nextra = "=1.0.0"', 1),
            re.sub(r"(?m)^ark-groth16 .*\n", "", original),
            original.replace("default-features = false", "default-features = true", 1),
            original.replace('name = "fzkml-models"', 'name = "other"', 1),
        ]
        for changed in changes:
            self.assertNotEqual(changed, original)
            self.assertNotEqual(qr.manifest_without_versions(changed.encode()), shape)

    def test_archived_tool_list_allows_only_version_and_hash_changes(self) -> None:
        original = (ROOT / "tools-requirements.txt").read_text()
        shape = qr.bootstrap_without_versions(original.encode())
        self.assertIn("uv==", shape)
        self.assertNotIn("sha256", shape)
        bumped = re.sub(r"uv==[0-9.]+", "uv==9.9.9", original).replace("sha256:0", "sha256:1")
        self.assertNotEqual(bumped, original)
        self.assertEqual(qr.bootstrap_without_versions(bumped.encode()), shape)
        for changed in (
            original + "extra==1.0.0\n",
            original.replace("uv==", "other=="),
            original.replace("uv==", "uv>="),
            original + "--index-url https://example.invalid/simple\n",
        ):
            self.assertNotEqual(changed, original)
            self.assertNotEqual(qr.bootstrap_without_versions(changed.encode()), shape)

    def test_censored_failed_duplicated_or_forged_measurements_reject(self) -> None:
        base = ROOT / "assets/public/queue-recovery-84/attempt-02"
        original = load(base / "run.json")
        payload = (base / "proof-bundle.json").read_bytes()
        mutations = []
        bad = copy.deepcopy(original)
        bad["cpu_runs"][0]["jobs"].pop()
        mutations.append(bad)
        bad = copy.deepcopy(original)
        late = next(r for r in bad["cpu_runs"][0]["jobs"] if r["deadline_missed"])
        late["deadline_missed"] = False
        mutations.append(bad)
        bad = copy.deepcopy(original)
        bad["cpu_runs"][1] = bad["cpu_runs"][0]
        mutations.append(bad)
        bad = copy.deepcopy(original)
        bad["cpu_runs"][0]["summary"]["peak_queue_depth"] = 0
        mutations.append(bad)
        bad = copy.deepcopy(original)
        bad["recovery_runs"][0]["output_records_after"] = 2
        mutations.append(bad)
        bad = copy.deepcopy(original)
        bad["artifact"]["sha256"] = "0" * 64
        mutations.append(bad)
        bad = copy.deepcopy(original)
        bad["publication_review"]["approved"] = True
        mutations.append(bad)
        for bad in mutations:
            with self.assertRaises(ValueError):
                qr.validate(bad, payload)
        with self.assertRaises(ValueError):
            qr.validate(original, b'{"backend":"mock"}')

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
