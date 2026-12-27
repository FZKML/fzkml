"""OS-31 (#218), #235: multi-process round profile, report projection, gate and CI job."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from fzkml_ci import research
from fzkml_ci.multiprocess import (
    PRIVATE,
    REPORT,
    WORK,
    check_demo_report,
    keys,
    oracle,
    project,
    verify_demo_report,
)
from fzkml_ci.research import PROFILES, initialize, profile, reconcile, run, write
from fzkml_ci.s04 import COMMANDS, journal
from fzkml_ci.validate import ROOT, Invalid

WORKFLOW = ROOT / ".github/workflows/research.yml"


def job() -> dict[str, Any]:
    jobs: dict[str, Any] = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)[
        "jobs"
    ]
    return dict(jobs["multiprocess-round"])


def internal() -> dict[str, Any]:
    """The shape `fzkml-run demo` writes (crates/fzkml-run/src/demo.rs DemoReport)."""
    return {
        "version": "fzkml-demo-report-v1",
        "variant": "A",
        "run_id": "ab" * 32,
        "outcome": "released",
        "release_id": "cd" * 32,
        "model": 9,
        "weighted_sum": 36,
        "denominator": 4,
        "verifier": {"accepted": True, "model": 9, "weighted_sum": 36, "denominator": 4},
        "verifier_exit": 0,
        "mutations": [
            {"name": n, "exit": 3, "code": "receipt-" + n}
            for n in (
                "changed_model",
                "removed_contribution",
                "swapped_share",
                "wrong_verifying_key",
                "foreign_permit",
            )
        ],
        "per_process": [
            {
                "role": "coordinator",
                "pid": 11,
                "peak_rss_kb": 2048,
                "socket_bytes_sent": 100,
                "socket_bytes_received": 50,
                "wall_seconds": 4.5,
            },
            {
                "role": "recipient-1",
                "pid": 12,
                "peak_rss_kb": 1024,
                "socket_bytes_sent": 10,
                "socket_bytes_received": 5,
                "wall_seconds": 3.0,
            },
        ],
        "socket_bytes": 110,
        "receipt_bytes": 43700,
        "wall_seconds": 7.8,
        "steps": ["1 setup"],
        "limitations": ["One host, one user, synthetic inputs."],
    }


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


def two_rounds() -> dict[str, Any]:
    """`fzkml-run demo --rounds 2` adds per-round entries and the chain check (#217)."""
    value = internal()
    value["rounds"] = [
        {
            "round": i,
            "weighted_sum": w,
            "denominator": 4,
            "model": m,
            "oracle_match": True,
            "certificate_id": "ef" * 32,
            "per_process": [],
        }
        for i, (w, m) in enumerate([(36, 9), (40, 10)])
    ]
    value["chain"] = {
        "verifier_exit": 0,
        "mutations": [
            {"name": n, "exit": 3, "code": "receipt-chain-" + n}
            for n in (
                "reordered_receipts",
                "round2_with_stale_parent",
                "receipt2_without_certificate1",
                "receipt2_linking_other_ledger_certificate",
                "released_model_outside_next_context_range",
            )
        ],
    }
    return value


# Set from local release runs (see the PR): build plus demo, with headroom.
PROFILE_TIMEOUT_SECONDS = 900
JOB_TIMEOUT_MINUTES = 25


class MultiprocessCiTests(unittest.TestCase):
    def test_multiprocess_profile_is_allowlisted_and_bounded(self) -> None:
        self.assertIn("multiprocess-round", PROFILES)
        config = profile("multiprocess-round")
        self.assertLessEqual(config["timeout_seconds"], PROFILE_TIMEOUT_SECONDS)
        self.assertLess(config["timeout_seconds"], JOB_TIMEOUT_MINUTES * 60)
        self.assertLessEqual(config["threads"], 2)
        self.assertEqual(config["repetitions"], 1)
        # #235: the profile runs the adapter, which runs scripts/demo-multiprocess
        # (OS-13, #201) and projects its internal report into the gate's shape.
        self.assertEqual(config["task"], "multiprocess")
        self.assertEqual(COMMANDS["multiprocess"], ["./scripts/research", "multiprocess-demo"])
        self.assertTrue((ROOT / "scripts/demo-multiprocess").exists())
        self.assertIn(".tools/", (ROOT / ".gitignore").read_text(encoding="utf-8").split())
        self.assertEqual(WORK.parts[0], ".tools")

    def test_unavailable_profile_fails_and_journal_validates(self) -> None:
        unavailable = dict(profile("multiprocess-round"), task="unavailable")
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(research, "profile", return_value=unavailable),
        ):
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
                verify_demo_report(root, "1" * 40)
            write(root / REPORT, project(two_rounds(), "1" * 40))
            self.assertEqual(
                verify_demo_report(root, "1" * 40),
                "completed source_sha=" + "1" * 40 + " rounds=2 models=9,10 "
                "mutations_rejected=10/10 chain_mutations=5",
            )

    def test_lane_report_needs_both_rounds_chain_and_checked_out_sha(self) -> None:
        # #218: a one-round report, a two-round report without chain mutations, or a
        # report naming another commit passes check_demo_report but fails the lane.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write(root / REPORT, project(internal(), "1" * 40))
            with self.assertRaisesRegex(Invalid, "demo-report-round-count"):
                verify_demo_report(root, "1" * 40)
            no_chain = two_rounds()
            no_chain["chain"]["mutations"] = []
            value = project(no_chain, "1" * 40)
            value["mutations"] = [m for m in value["mutations"] if m["verdict"] == "rejected"]
            write(root / REPORT, value)
            with self.assertRaisesRegex(Invalid, "chain-mutations-missing"):
                verify_demo_report(root, "1" * 40)
            for substitute_duplicate in (False, True):
                with self.subTest(substitute_duplicate=substitute_duplicate):
                    source = two_rounds()
                    mutations = source["chain"]["mutations"]
                    mutations.pop()
                    if substitute_duplicate:
                        mutations.append(mutations[0])
                    write(root / REPORT, project(source, "1" * 40))
                    with self.assertRaisesRegex(Invalid, "chain-mutations-missing"):
                        verify_demo_report(root, "1" * 40)
            write(root / REPORT, project(two_rounds(), "2" * 40))
            with self.assertRaisesRegex(Invalid, "demo-report-source-sha-differs"):
                verify_demo_report(root, "1" * 40)
            with patch.dict(os.environ, {"GITHUB_SHA": "2" * 40}):
                self.assertTrue(verify_demo_report(root).startswith("completed "))

    def test_timed_out_round_recorded_as_timed_out(self) -> None:
        value = report()
        value["rounds"][0]["status"] = "timed-out"
        value["status"] = "failed"
        with self.assertRaisesRegex(Invalid, "timed-out-round-not-recorded-as-timed-out"):
            check_demo_report(value)
        value["status"] = "timed-out"
        with self.assertRaisesRegex(Invalid, "multiprocess-round-timed-out"):
            check_demo_report(value)

    def test_profile_timeout_replaces_stale_report_and_fails_gate(self) -> None:
        # #218: a round killed at the profile timeout must not leave an earlier passing
        # report for the gate; the gate fails with the timed-out code instead.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ["ci/profiles/multiprocess-round.json", "assets/public/numeric-v1.json"]:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes((ROOT / name).read_bytes())
            stale = report()
            stale["source_sha"] = "5" * 40
            write(root / REPORT, stale)
            self.assertEqual(check_demo_report(stale), "completed")
            output = root / "research/journal.json"
            with (
                patch.object(research, "ROOT", root),
                patch("fzkml_ci.research.subprocess.check_output", return_value="5" * 40),
                patch("fzkml_ci.research.execute", return_value=("timed-out", 900.0)),
            ):
                initialize("multiprocess-round", output)
                self.assertEqual(run("multiprocess-round", output), 1)
            state = json.loads(output.read_text())
            self.assertEqual([r["status"] for r in state["repetitions"]], ["timed-out"])
            written = json.loads((root / REPORT).read_text())
            self.assertEqual((written["status"], written["source_sha"]), ("timed-out", "5" * 40))
            with self.assertRaisesRegex(Invalid, "multiprocess-round-timed-out"):
                verify_demo_report(root, "5" * 40)
            # A round that fails to start at all leaves no report, which also fails.
            write(root / REPORT, stale)
            output.unlink()
            with (
                patch.object(research, "ROOT", root),
                patch("fzkml_ci.research.subprocess.check_output", return_value="5" * 40),
                patch("fzkml_ci.research.execute", side_effect=OSError("no demo")),
            ):
                initialize("multiprocess-round", output)
                self.assertEqual(run("multiprocess-round", output), 1)
            with self.assertRaisesRegex(Invalid, "demo-report-missing"):
                verify_demo_report(root, "5" * 40)

    def test_failed_attempts_are_kept_in_the_job_summary(self) -> None:
        # #38: a failed round uploads no report, so the summary step is its only
        # retained record and must run whatever the earlier steps did.
        summary = [
            step
            for step in job()["steps"]
            if step.get("name") == "Retain every attempt outcome in job summary"
        ]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0].get("if"), "always()")
        self.assertEqual(summary[0]["run"], './scripts/research summary >> "$GITHUB_STEP_SUMMARY"')

    def test_receipt_path_absent_from_upload_list(self) -> None:
        spec = job()
        uploads = [s for s in spec["steps"] if "upload-artifact" in s.get("uses", "")]
        # #38: journal before and after execution, the reproducer on failure, then the report.
        self.assertEqual(
            [u["with"]["path"] for u in uploads],
            [
                "research/journal.json",
                "research/journal.json",
                "research/reproducer.json",
                str(REPORT),
            ],
        )
        for upload in uploads:
            self.assertEqual(upload["with"]["if-no-files-found"], "error")
        self.assertNotRegex(json.dumps(spec["steps"]), r"receipt\S*\.json|\.tools")
        self.assertEqual(spec["concurrency"]["group"], "research-multiprocess-round")
        self.assertLessEqual(int(spec["timeout-minutes"]), JOB_TIMEOUT_MINUTES)
        self.assertEqual(spec["permissions"], {"contents": "read"})
        for private in ("receipt", "accepted_envelopes", "aggregate_shares", "weighted_sum"):
            with self.subTest(private=private):
                value = copy.deepcopy(report())
                value["rounds"][0][private] = "x"
                with self.assertRaisesRegex(Invalid, "contains-private-field"):
                    check_demo_report(value)

    def test_job_is_active_on_main_schedule_and_dispatch_only(self) -> None:
        spec = job()
        self.assertIn("github.ref == 'refs/heads/main'", spec["if"])
        self.assertIn("workflow_dispatch", spec["if"])
        commands = [s.get("run", "") for s in spec["steps"]]
        self.assertIn('./scripts/research run "$PROFILE"', commands)
        self.assertIn("./scripts/research verify-demo-report", commands)
        gate = next(s for s in spec["steps"] if s.get("id") == "public")
        self.assertEqual(gate["run"], "./scripts/research verify-demo-report")
        self.assertEqual(gate["if"], "always()")
        self.assertFalse((ROOT / "ci/proposed/research-multiprocess-job.yml").exists())

    def test_workflow_digest_matches_research_yml(self) -> None:
        digests = json.loads((ROOT / "ci/workflow-digests.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(WORKFLOW.read_bytes()).hexdigest(), digests["research.yml"])

    def test_projection_of_real_demo_report_passes_gate(self) -> None:
        value = project(internal(), "1" * 40)
        self.assertEqual(check_demo_report(value), "completed")
        self.assertEqual(
            value["rounds"], [{"round": 0, "status": "released", "model": 9, "oracle_match": True}]
        )
        self.assertEqual(len(value["mutations"]), 5)
        self.assertEqual(
            value["processes"][0],
            {
                "role": "coordinator",
                "wall_seconds": 4.5,
                "peak_rss_bytes": 2048 * 1024,
                "socket_bytes": 150,
            },
        )

    def test_projection_drops_every_private_field(self) -> None:
        value = project(internal(), "1" * 40)
        self.assertFalse({k for k in keys(value) if PRIVATE.search(k)})
        text = json.dumps(value)
        for private in ("weighted_sum", "receipt_bytes", "verifier", "release_id", "run_id"):
            with self.subTest(private=private):
                self.assertNotIn(private, text)

    def test_two_round_chain_is_projected_and_gated(self) -> None:
        source = two_rounds()
        value = project(source, "1" * 40)
        self.assertEqual(check_demo_report(value), "completed")
        self.assertEqual([r["model"] for r in value["rounds"]], [9, 10])
        self.assertEqual(len([m for m in value["mutations"] if m["name"].startswith("chain:")]), 5)
        self.assertTrue({"certificate", "certificate_id"}.isdisjoint(keys(value)))
        self.assertNotIn("ef" * 32, json.dumps(value))
        accepted = two_rounds()
        accepted["chain"]["mutations"][0]["exit"] = 0
        with self.assertRaisesRegex(
            Invalid, "verifier-mutation-accepted: chain:reordered_receipts"
        ):
            check_demo_report(project(accepted, "1" * 40))
        rejected = two_rounds()
        rejected["chain"]["verifier_exit"] = 3
        with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
            check_demo_report(project(rejected, "1" * 40))
        wrong = two_rounds()
        wrong["rounds"][1]["model"] = 11
        with self.assertRaisesRegex(Invalid, "oracle-mismatch"):
            check_demo_report(project(wrong, "1" * 40))

    def test_projected_accepted_mutation_fails_gate(self) -> None:
        source = internal()
        source["mutations"][2]["exit"] = 0
        with self.assertRaisesRegex(Invalid, "verifier-mutation-accepted: swapped_share"):
            check_demo_report(project(source, "1" * 40))

    def test_projected_wrong_model_fails_oracle(self) -> None:
        self.assertEqual(oracle(36, 4, 0), 9)
        self.assertEqual(oracle(40, 4, 1), 10)
        self.assertIsNone(oracle(37, 4, 0))
        source = internal()
        source["model"] = 10
        with self.assertRaisesRegex(Invalid, "oracle-mismatch"):
            check_demo_report(project(source, "1" * 40))
        source = internal()
        source["weighted_sum"] = 40
        with self.assertRaisesRegex(Invalid, "oracle-mismatch"):
            check_demo_report(project(source, "1" * 40))

    def test_projected_failed_demo_fails_gate(self) -> None:
        source = internal()
        source["outcome"] = "aborted-without-disclosure"
        source["model"] = None
        with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
            check_demo_report(project(source, "1" * 40))

    def test_demo_without_internal_report_writes_failed_public_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls: list[list[str]] = []

            def demo(command: list[str], **_: Any) -> int:
                calls.append(command)
                return 1

            with (
                patch("fzkml_ci.multiprocess.subprocess.check_output", return_value="2" * 40),
                patch("fzkml_ci.multiprocess.subprocess.call", side_effect=demo),
            ):
                from fzkml_ci.multiprocess import run_multiprocess

                with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
                    run_multiprocess(root)
            self.assertEqual(
                calls, [["./scripts/demo-multiprocess", str(root / WORK), "--rounds", "2"]]
            )
            written = json.loads((root / REPORT).read_text())
            self.assertEqual(written["status"], "failed")
            self.assertEqual(written["source_sha"], "2" * 40)
            with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
                verify_demo_report(root)

    def test_long_checkout_path_fails_before_the_demo_starts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / ("d" * 60)
            root.mkdir()
            calls: list[list[str]] = []
            with (
                patch("fzkml_ci.multiprocess.subprocess.check_output", return_value="4" * 40),
                patch("fzkml_ci.multiprocess.subprocess.call", side_effect=calls.append),
            ):
                from fzkml_ci.multiprocess import run_multiprocess

                with self.assertRaisesRegex(Invalid, "multiprocess-work-path-too-long"):
                    run_multiprocess(root)
            self.assertEqual(calls, [])
            written = json.loads((root / REPORT).read_text())
            self.assertEqual(written["status"], "failed")
            self.assertIn("too long", written["limitations"][0])
            with self.assertRaisesRegex(Invalid, "multiprocess-round-failed"):
                verify_demo_report(root, "4" * 40)

    def test_demo_success_writes_projected_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def demo(command: list[str], **_: Any) -> int:
                Path(command[1]).mkdir(parents=True, exist_ok=True)
                (Path(command[1]) / "demo-report.json").write_text(json.dumps(two_rounds()))
                return 0

            with (
                patch("fzkml_ci.multiprocess.subprocess.check_output", return_value="3" * 40),
                patch("fzkml_ci.multiprocess.subprocess.call", side_effect=demo),
            ):
                from fzkml_ci.multiprocess import run_multiprocess

                self.assertEqual(run_multiprocess(root), 0)
            line = verify_demo_report(root, "3" * 40)
            self.assertTrue(line.startswith("completed source_sha=" + "3" * 40 + " rounds=2 "))
            self.assertIsNone(re.search(r"weighted_sum", (root / REPORT).read_text()))

    def test_runner_lost_job_reconciled_as_incomplete(self) -> None:
        lost = {"jobs": [{"id": 7, "status": "completed", "conclusion": None}]}
        result = reconcile(lost, None)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["jobs"][0]["repetitions"], "unknown-without-journal")


class NativeReplaySourceTests(unittest.TestCase):
    """#111: the native replay report names its checkout and the binaries it ran."""

    def test_source_records_commit_dirty_flag_and_binary_digests(self) -> None:
        path = ROOT / "scripts/replay_native_round.py"
        spec = importlib.util.spec_from_file_location("replay_native_round", path)
        assert spec is not None and spec.loader is not None
        replay = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(replay)
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "fzkml-run"
            verifier = Path(directory) / "fzkml-verify"
            runtime.write_bytes(b"synthetic runtime\x00" * 4096)
            verifier.write_bytes(b"synthetic verifier")
            source = replay.source(runtime, verifier)
            without_verifier = replay.source(runtime, None)
            # A bare --runtime name is hashed from PATH, the file subprocess runs.
            runtime.chmod(0o755)
            with patch.dict(os.environ, {"PATH": directory}):
                on_path = replay.source(Path("fzkml-run"), None)
        self.assertEqual(set(source), {"commit", "dirty", "runtime_sha256", "verifier_sha256"})
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        )
        if head.returncode == 0:
            self.assertEqual(source["commit"], head.stdout.strip())
            porcelain = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
            self.assertIs(source["dirty"], bool(porcelain.strip()))
        else:
            self.assertIsNone(source["commit"])
            self.assertIsNone(source["dirty"])
        self.assertEqual(
            source["runtime_sha256"],
            hashlib.sha256(b"synthetic runtime\x00" * 4096).hexdigest(),
        )
        self.assertEqual(
            source["verifier_sha256"], hashlib.sha256(b"synthetic verifier").hexdigest()
        )
        self.assertNotEqual(source["runtime_sha256"], source["verifier_sha256"])
        self.assertIsNone(without_verifier["verifier_sha256"])
        self.assertEqual(without_verifier["runtime_sha256"], source["runtime_sha256"])
        self.assertEqual(on_path["runtime_sha256"], source["runtime_sha256"])


if __name__ == "__main__":
    unittest.main()
