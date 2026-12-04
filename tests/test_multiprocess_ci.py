"""OS-31 (#218): multi-process round profile, report gate and proposed CI job."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from fzkml_ci.multiprocess import REPORT, check_demo_report, verify_demo_report
from fzkml_ci.research import PROFILES, initialize, profile, reconcile, run, write
from fzkml_ci.s04 import COMMANDS, journal
from fzkml_ci.validate import ROOT, Invalid

JOB = ROOT / "ci/proposed/research-multiprocess-job.yml"


def report() -> dict[str, Any]:
    return {
        "version": 1,
        "profile": "pilot-a1",
        "source_sha": "1" * 40,
        "status": "completed",
        "rounds": [{"round": 0, "status": "released", "model": 9, "oracle_match": True}],
        "mutations": [
            {"name": "model-byte", "exit_code": 3, "verdict": "rejected", "code": "x"},
            {"name": "signature-byte", "exit_code": 3, "verdict": "rejected", "code": "y"},
        ],
        "processes": [
            {"role": "coordinator", "wall_seconds": 1.0, "peak_rss_bytes": 1, "socket_bytes": 1}
        ],
        "limitations": ["Synthetic unit fixture."],
    }


class MultiprocessCiTests(unittest.TestCase):
    def test_multiprocess_profile_is_allowlisted_and_bounded(self) -> None:
        self.assertIn("multiprocess-round", PROFILES)
        config = profile("multiprocess-round")
        self.assertLessEqual(config["timeout_seconds"], 900)
        self.assertLessEqual(config["threads"], 2)
        self.assertEqual(config["repetitions"], 1)
        self.assertIn("multiprocess", COMMANDS)
        # OS-13 (#201) added scripts/demo-multiprocess, but it takes OUTPUT_DIR as its
        # first argument (not --output) and writes the fzkml-run demo-report.json, not
        # this gate's report shape. The profile stays unavailable until an adapter
        # exists (OS-31 follow-up, #235).
        self.assertEqual(config["task"], "unavailable")
        self.assertTrue((ROOT / "scripts/demo-multiprocess").exists())

    def test_unavailable_profile_fails_and_journal_validates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("multiprocess-round", path)
            self.assertEqual(run("multiprocess-round", path), 1)
            state = json.loads(path.read_text())
            journal(state)
            self.assertEqual(state["status"], "unavailable")

    def test_complete_report_passes(self) -> None:
        self.assertEqual(check_demo_report(report()), "completed")

    def test_report_with_accepted_mutation_fails_job(self) -> None:
        for change in [{"verdict": "accepted"}, {"exit_code": 0}]:
            with self.subTest(change=change):
                value = report()
                value["mutations"][1].update(change)
                with self.assertRaisesRegex(Invalid, "verifier-mutation-accepted"):
                    check_demo_report(value)
        value = report()
        value["mutations"] = []
        with self.assertRaisesRegex(Invalid, "verifier-mutations-missing"):
            check_demo_report(value)

    def test_failed_round_fails_job(self) -> None:
        value = report()
        value["rounds"][0]["status"] = "aborted"
        value["status"] = "failed"
        with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
            check_demo_report(value)
        value = report()
        value["rounds"][0]["oracle_match"] = False
        with self.assertRaisesRegex(Invalid, "oracle-mismatch"):
            check_demo_report(value)

    def test_missing_demo_report_fails_and_is_not_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(Invalid, "demo-report-missing"):
                verify_demo_report(root)
            write(root / REPORT, report())
            self.assertEqual(verify_demo_report(root), "completed")

    def test_timed_out_round_recorded_as_timed_out(self) -> None:
        value = report()
        value["rounds"][0]["status"] = "timed-out"
        value["status"] = "failed"
        with self.assertRaisesRegex(Invalid, "timed-out-round-not-recorded-as-timed-out"):
            check_demo_report(value)
        value["status"] = "timed-out"
        with self.assertRaisesRegex(Invalid, "multiprocess-round-timed-out"):
            check_demo_report(value)

    def test_receipt_path_absent_from_upload_list(self) -> None:
        job = yaml.load(JOB.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)[
            "multiprocess-round"
        ]
        uploads = [s for s in job["steps"] if "upload-artifact" in s.get("uses", "")]
        self.assertEqual([u["with"]["path"] for u in uploads], [str(REPORT)])
        self.assertEqual(uploads[0]["with"]["if-no-files-found"], "error")
        self.assertNotRegex(JOB.read_text(encoding="utf-8").split("steps:")[1], r"receipt\S*\.json")
        self.assertEqual(job["concurrency"]["group"], "research-multiprocess-round")
        self.assertLessEqual(int(job["timeout-minutes"]), 15)
        self.assertEqual(job["permissions"], {"contents": "read"})
        for private in ("receipt", "accepted_envelopes", "aggregate_shares", "weighted_sum"):
            with self.subTest(private=private):
                value = copy.deepcopy(report())
                value["rounds"][0][private] = "x"
                with self.assertRaisesRegex(Invalid, "contains-private-field"):
                    check_demo_report(value)

    def test_proposed_job_not_active_until_entry_conditions_hold(self) -> None:
        workflow = (ROOT / ".github/workflows/research.yml").read_text(encoding="utf-8")
        self.assertNotIn("multiprocess-round", workflow)

    def test_runner_lost_job_reconciled_as_incomplete(self) -> None:
        lost = {"jobs": [{"id": 7, "status": "completed", "conclusion": None}]}
        result = reconcile(lost, None)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["jobs"][0]["repetitions"], "unknown-without-journal")


if __name__ == "__main__":
    unittest.main()
