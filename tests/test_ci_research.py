"""Synthetic control fixtures only: these tests never establish a real proof."""

from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zipfile import ZipFile

import yaml
from test_s04_ci import fake_receipt, synthetic_policy

from fzkml_ci.benchmark import compare
from fzkml_ci.inventory import EXTRACTED_LICENSES, generate
from fzkml_ci.publication import authorize, load_policy, policy_digest, preflight
from fzkml_ci.release import RUST_STD_NOTICES, build, inventory, sha, source_archive, verify
from fzkml_ci.release_input import (
    PRODUCER_PATHS,
    REPORT_WORKFLOW,
    digest,
    read_evidence,
    retrieve,
    stage,
    verify_approval,
)
from fzkml_ci.report import render
from fzkml_ci.research import (
    UNAVAILABLE_REPORT,
    check_outcome,
    classify,
    declared_unavailable,
    execute,
    initialize,
    main,
    profile,
    proof_command,
    proof_results,
    reconcile,
    reconcile_run,
    reconcile_summary,
    run,
    verify_reproducer,
    write,
)
from fzkml_ci.s04 import artifact_tree, summary
from fzkml_ci.validate import ROOT, Invalid, load
from fzkml_ci.workflow import check_research_workflow


def proof_fixture() -> dict[str, Any]:
    # Made-up successful records exercise validators; no cryptographic execution.
    value: dict[str, Any] = load(ROOT / "examples" / "results.json")
    value["results"] = value["results"][:3]
    for row in value["results"]:
        row["outcome"] = {"status": "successful", "reason": "Synthetic unit fixture only."}
        row["scenario"]["security_mode"] = "research"
        row["scenario"]["backend"] = "test-fixture"
        for field in ["program_digest", "circuit_digest", "parameters_digest", "key_digest"]:
            row["scenario"][field] = "sha256:" + "1" * 64
        row["provenance"].update(
            source_commit="1" * 40, workflow_run=1, dependency_digest="sha256:" + "1" * 64
        )
        row["repetitions"] = [
            {
                "id": "fixture",
                "attempt": 1,
                "status": "successful",
                "timeout": False,
                "excluded": False,
                "reason": "unit fixture",
                "measurements": [],
                "quality": "pass",
            }
        ]
    return value


class ProofGateTests(unittest.TestCase):
    def test_placeholder_and_missing_adapter_fail(self) -> None:
        with patch("fzkml_ci.research.load", return_value={"version": 1, "status": "unavailable"}):
            with self.assertRaises(Invalid):
                proof_command()
        with self.assertRaises(Invalid):
            proof_results(load(ROOT / "examples" / "results.json"))

    def test_mandatory_cases_and_mode(self) -> None:
        value = proof_fixture()
        proof_results(value)
        for mode in ["synthetic-test", "production-declared"]:
            bad = copy.deepcopy(value)
            bad["results"][0]["scenario"]["security_mode"] = mode
            with self.assertRaises(Invalid):
                proof_results(bad)
        value["results"].pop()
        with self.assertRaises(Invalid):
            proof_results(value)

    def test_skips_timeouts_mock_and_zero_identity_fail(self) -> None:
        for field, value in [("excluded", True), ("timeout", True), ("status", "failed")]:
            bad = proof_fixture()
            bad["results"][0]["repetitions"][0][field] = value
            with self.assertRaises(Invalid):
                proof_results(bad)
        for field, value in [("backend", "mock"), ("program_digest", "sha256:" + "0" * 64)]:
            bad = proof_fixture()
            bad["results"][0]["scenario"][field] = value
            with self.assertRaises(Invalid):
                proof_results(bad)


class JournalTests(unittest.TestCase):
    def test_initial_manifest_and_unavailable_repetitions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initial = initialize("protocol-invariants", path)
            self.assertEqual([r["status"] for r in initial["repetitions"]], ["not-started"])
            self.assertEqual(run("protocol-invariants", path), 1)
            self.assertEqual([r["status"] for r in load(path)["repetitions"]], ["not-run"])

    def test_failure_retained_with_bounded_reproducer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("contract", path)
            with patch(
                "fzkml_ci.research.execute",
                side_effect=[("completed", 1.0), ("failed", 2.0), ("timed-out", 3.0)],
            ):
                self.assertEqual(run("contract", path), 1)
            final = load(path)
            self.assertEqual(
                [r["status"] for r in final["repetitions"]], ["completed", "failed", "timed-out"]
            )
            self.assertLess((path.parent / "reproducer.json").stat().st_size, 1000)
            record = load(path.parent / "reproducer.json")
            verify_reproducer(final, record)
            argv = ["verify-reproducer", "--output", str(path)]
            self.assertEqual(run_cli(argv, path.parent)[0], 0)
            # A completed repetition, another commit, another profile or free text is refused.
            refused: list[tuple[dict[str, Any], str]] = [
                ({"repetition": 0}, "reproducer-not-from-this-journal"),
                ({"source_sha": "0" * 40}, "reproducer-not-from-this-journal"),
                (
                    {"profile": "conformance", "command": "./scripts/research run conformance"},
                    "reproducer-not-from-this-journal",
                ),
                ({"stderr": "free text"}, "reproducer-fields"),
            ]
            for change, code in refused:
                with self.subTest(change=change), self.assertRaisesRegex(Invalid, code):
                    verify_reproducer(final, dict(record, **change))
            (path.parent / "reproducer.json").unlink()
            self.assertEqual(run_cli(argv, path.parent)[0], 1)

    def test_partial_journal_survives_interrupted_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("contract", path)
            with patch(
                "fzkml_ci.research.execute", side_effect=[("completed", 1.0), KeyboardInterrupt]
            ):
                with self.assertRaises(KeyboardInterrupt):
                    run("contract", path)
            self.assertEqual(
                [r["status"] for r in load(path)["repetitions"]],
                ["completed", "running", "not-started"],
            )

    def test_timeout_and_failure_are_real_process_results(self) -> None:
        self.assertEqual(execute([sys.executable, "-c", "raise SystemExit(1)"], 1, 1)[0], "failed")
        self.assertEqual(
            execute([sys.executable, "-c", "import time; time.sleep(5)"], 0.05, 1)[0], "timed-out"
        )

    def test_reconciliation_never_infers_repetitions(self) -> None:
        jobs = {
            "jobs": [
                {"id": i, "status": "completed", "conclusion": c}
                for i, c in enumerate(["success", "cancelled", "timed_out", "failure", "skipped"])
            ]
        }
        value = reconcile(jobs, None)
        self.assertEqual(value["status"], "inconclusive")
        self.assertEqual(len(value["jobs"]), 5)
        self.assertTrue(all(j["repetitions"] == "unknown-without-journal" for j in value["jobs"]))

    def unavailable_journal(self, directory: Path) -> tuple[Path, int]:
        path = directory / "journal.json"
        initialize("protocol-invariants", path)
        return path, run("protocol-invariants", path)

    def test_declared_unavailable_report_accepts_only_expected_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, code = self.unavailable_journal(Path(temporary))
            self.assertEqual(code, 1)
            declared_unavailable("protocol-invariants", code, load(path))

    def test_declared_unavailable_report_rejects_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, _ = self.unavailable_journal(Path(temporary))
            with self.assertRaisesRegex(Invalid, "unexpected-exit"):
                declared_unavailable("protocol-invariants", 0, load(path))
            # A profile that actually runs and exits 0 is not a declared placeholder.
            contract = Path(temporary) / "contract.json"
            initialize("contract", contract)
            with patch("fzkml_ci.research.execute", return_value=("completed", 1.0)):
                self.assertEqual(run("contract", contract), 0)
            with self.assertRaisesRegex(Invalid, "profile-has-task"):
                declared_unavailable("contract", 0, load(contract))

    def test_declared_unavailable_report_rejects_failed_status(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, code = self.unavailable_journal(Path(temporary))
            for status, repetition in [
                ("failed", "failed"),
                ("completed", "completed"),
                ("unavailable", "completed"),
            ]:
                state = load(path)
                state["status"] = status
                state["repetitions"][0]["status"] = repetition
                with self.assertRaises(Invalid):
                    declared_unavailable("protocol-invariants", code, state)
            state = load(path)
            state["profile"] = "integration"
            with self.assertRaises(Invalid):
                declared_unavailable("protocol-invariants", code, state)

    def test_summary_never_prints_passed_for_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, _ = self.unavailable_journal(Path(temporary))
            text = summary(path)
            self.assertIn(UNAVAILABLE_REPORT, text)
            self.assertNotIn("passed", text.replace("not passed", ""))
            self.assertNotIn("success", text.lower().replace("do not establish success", ""))

    def test_reconcile_keeps_unavailable_distinct_from_success(self) -> None:
        jobs = {
            "jobs": [
                {"id": 1, "name": "integration (integration)", "status": "completed"}
                | {"conclusion": "success"},
                {
                    "id": 2,
                    "name": "declared-unavailable (protocol-invariants, not run, not passed)",
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "id": 3,
                    "name": "declared-unavailable (protocol-invariants, not run, not passed)",
                    "status": "completed",
                    "conclusion": "failure",
                },
            ]
        }
        value = reconcile(jobs, None)
        states = [job["reported_state"] for job in value["jobs"]]
        self.assertEqual(
            states,
            ["success", "unavailable-not-run-not-passed", "declared-unavailable-check-failure"],
        )
        self.assertEqual(value["status"], "inconclusive")
        self.assertTrue(all(j["repetitions"] == "unknown-without-journal" for j in value["jobs"]))

    def test_protocol_invariants_is_reported_outside_the_integration_matrix(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/language.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(
            workflow["jobs"]["integration"]["strategy"]["matrix"]["profile"], ["integration"]
        )
        job = workflow["jobs"]["declared-unavailable"]
        self.assertEqual(job["if"], workflow["jobs"]["integration"]["if"])
        self.assertNotIn("continue-on-error", job)
        for forbidden in ["CI-16", "CI-17", "pass"]:
            self.assertNotIn(forbidden, job["name"].replace("not passed", ""))
        script = "\n".join(step.get("run", "") for step in job["steps"])
        self.assertIn("./scripts/research run protocol-invariants", script)
        self.assertIn(
            './scripts/research declared-unavailable protocol-invariants --run-exit "$code"',
            script,
        )

    def test_allowlist_and_budget(self) -> None:
        with self.assertRaises(Invalid):
            profile("../../arbitrary")
        with patch(
            "fzkml_ci.research.load", return_value=dict(profile("contract"), repetitions=500)
        ):
            with self.assertRaises(Invalid):
                profile("contract")


def weekly_tree(directory: Path, approved: bool = False) -> None:
    """A structurally valid synthetic weekly-proof tree; no proof is executed."""
    with patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"}):
        state = initialize("weekly-proof", directory / "journal.json")
    state["source_sha"] = "1" * 40
    state["status"] = "completed"
    for repetition in state["repetitions"]:
        repetition.update(status="completed", seconds=1.0)
    write(directory / "journal.json", state)
    receipt = fake_receipt()
    receipt["workflow_run"] = 1
    write(directory / "proof-check.json", receipt)
    results = proof_fixture()
    # Schema 1.1.0 is what the hosted producer writes; it allows an unapproved row.
    results["schema_version"] = "1.1.0"
    for row in results["results"]:
        row["schema_version"] = "1.1.0"
        row["provenance"].update(
            execution_kind="github-actions", workflow_path=".github/workflows/language.yml"
        )
        row["publication_review"] = {"approved": approved, "review_id": "synthetic:unit-fixture"}
    for name in ["proof-results.json"] + [f"rep-{i}-proof-results.json" for i in range(3)]:
        write(directory / name, results)


def run_cli(argv: list[str], scratch: Path, run_id: str = "1") -> tuple[int, str, str]:
    """Run the research CLI with private GITHUB_OUTPUT/GITHUB_STEP_SUMMARY files."""
    output, step_summary = scratch / "github-output", scratch / "step-summary.md"
    output.write_text("")
    step_summary.write_text("")
    environment = {
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(step_summary),
        "GITHUB_RUN_ID": run_id,
        "GITHUB_RUN_ATTEMPT": "1",
    }
    with (
        patch.dict(os.environ, environment),
        patch("sys.argv", ["research", *argv]),
        patch("sys.stdout", new_callable=io.StringIO),
        patch("sys.stderr", new_callable=io.StringIO),
    ):
        code = main()
    return code, output.read_text(), step_summary.read_text()


class OutcomeTests(unittest.TestCase):
    """Computation, journal validity and publication eligibility stay separate axes."""

    def classify_cli(self, tree: Path) -> tuple[int, dict[str, Any], str, str]:
        scratch = tree.parent / "scratch"
        scratch.mkdir(exist_ok=True)
        outcome = scratch / "research-outcome.json"
        argv = ["classify-artifacts", "--output", str(tree / "journal.json")]
        code, output, step_summary = run_cli([*argv, "--outcome", str(outcome)], scratch)
        value = load(outcome)
        check_outcome(value)
        return code, value, output, step_summary

    def tree(self, temporary: str, approved: bool = False) -> Path:
        directory = Path(temporary) / "research"
        directory.mkdir()
        weekly_tree(directory, approved)
        return directory

    def test_valid_unapproved_tree_is_withheld_and_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary)
            code, value, output, step_summary = self.classify_cli(tree)
            self.assertEqual(code, 0)
            self.assertEqual(value["publication"], "withheld:publication-review-pending")
            self.assertIs(value["upload"], False)
            self.assertEqual(value["journal"], "valid")
            self.assertEqual(
                value["computation"],
                {"status": "completed", "repetitions": ["completed"] * 3},
            )
            self.assertEqual(
                (value["profile"], value["source_sha"], value["workflow_run"], value["attempt"]),
                ("weekly-proof", "1" * 40, "1", "1"),
            )
            self.assertTrue(value["limitations"])
            self.assertEqual(
                output, "publication=withheld:publication-review-pending\nupload=false\n"
            )
            self.assertIn(
                "| Publication eligibility | withheld:publication-review-pending |", step_summary
            )
            self.assertIn("it is not uploaded and this step succeeds", step_summary)
            # The strict check keeps refusing the same tree, with the same code.
            with self.assertRaisesRegex(Invalid, "^publication-review-pending$"):
                artifact_tree(tree)

    def test_bare_approved_rows_without_policy_approval_are_withheld(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary, approved=True)
            code, value, output, _ = self.classify_cli(tree)
            self.assertEqual(code, 0)
            self.assertEqual(
                value["publication"], "withheld:publication-policy-human-review-pending"
            )
            self.assertIs(value["upload"], False)
            self.assertIn("upload=false", output)
            # Strict verify-artifacts no longer accepts a bare approved=true row.
            with self.assertRaisesRegex(Invalid, "^publication-policy-human-review-pending$"):
                artifact_tree(tree)
            code, _, _ = run_cli(
                ["verify-artifacts", "--output", str(tree / "journal.json")], Path(temporary)
            )
            self.assertEqual(code, 1)

    def test_approved_rows_under_approved_policy_are_eligible(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary, approved=True)
            policy_root = Path(temporary) / "policy"
            policy_root.mkdir()
            policy = synthetic_policy(policy_root)
            # Synthetic approval in the test process only; the checked-in policy stays proposed.
            with patch(
                "fzkml_ci.s04.preflight", side_effect=lambda: preflight(policy, policy_root)
            ):
                code, value, output, step_summary = self.classify_cli(tree)
                self.assertEqual(artifact_tree(tree), "eligible")
            self.assertEqual((code, value["publication"], value["upload"]), (0, "eligible", True))
            self.assertEqual(output, "publication=eligible\nupload=true\n")
            self.assertIn("Evidence upload: allowed", step_summary)

    def test_wrong_source_commit_is_malformed_not_review_pending(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary)
            stale = load(tree / "rep-1-proof-results.json")
            stale["results"][0]["provenance"]["source_commit"] = "2" * 40
            write(tree / "rep-1-proof-results.json", stale)
            code, value, output, step_summary = self.classify_cli(tree)
            self.assertEqual(code, 1)
            self.assertEqual(value["publication"], "malformed:stale-journal-proof-results")
            self.assertEqual(value["journal"], "valid")
            self.assertIs(value["upload"], False)
            self.assertIn("upload=false", output)
            self.assertIn("this step fails", step_summary)

    def test_extra_file_is_malformed_whatever_its_name_sorts_to(self) -> None:
        for name in ["aaa-extra.json", "zzz-extra.json"]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                tree = self.tree(temporary)
                (tree / name).write_text("{}")
                code, value, _, _ = self.classify_cli(tree)
                self.assertEqual(code, 1)
                self.assertEqual(value["publication"], "malformed:journal-artifact-allowlist")

    def test_missing_or_invalid_journal_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary)
            (tree / "journal.json").unlink()
            code, value, _, _ = self.classify_cli(tree)
            self.assertEqual(code, 1)
            self.assertEqual(value["journal"], "missing")
            self.assertEqual(value["publication"], "malformed:initial-journal-required")
            self.assertEqual(value["computation"]["status"], "unknown-without-journal")
            self.assertIsNone(value["profile"])
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary)
            state = load(tree / "journal.json")
            state["status"] = "passed"
            write(tree / "journal.json", state)
            code, value, _, _ = self.classify_cli(tree)
            self.assertEqual(code, 1)
            # The schema rejects the status before the field-level check does.
            self.assertEqual(value["journal"], "invalid:ci-run-schema-invalid")
            self.assertEqual(value["publication"], "malformed:ci-run-schema-invalid")

    def test_tree_without_result_files_is_not_applicable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "research"
            initialize("integration", tree / "journal.json")
            code, value, output, step_summary = self.classify_cli(tree)
            self.assertEqual(
                (code, value["publication"], value["upload"]), (0, "not-applicable", True)
            )
            self.assertEqual(output, "publication=not-applicable\nupload=true\n")
            self.assertIn("no result rows and no proof receipt", step_summary)
            self.assertEqual(artifact_tree(tree), "not-applicable")

    def test_receipt_without_result_rows_is_withheld_not_applicable(self) -> None:
        # A failed repetition after the receipt was written leaves a verified
        # receipt without proof-results; it has no approval and is not uploaded.
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.tree(temporary)
            for path in tree.glob("*proof-results.json"):
                path.unlink()
            state = load(tree / "journal.json")
            state["status"] = "failed"
            state["repetitions"][-1].update(status="failed")
            write(tree / "journal.json", state)
            code, value, output, step_summary = self.classify_cli(tree)
            self.assertEqual(code, 0)
            self.assertEqual(value["publication"], "withheld:proof-receipt-review-pending")
            self.assertIs(value["upload"], False)
            self.assertEqual(
                output, "publication=withheld:proof-receipt-review-pending\nupload=false\n"
            )
            self.assertNotIn("operational journal and reproducer files only", step_summary)
            with self.assertRaisesRegex(Invalid, "^proof-receipt-review-pending$"):
                artifact_tree(tree)

    def test_unavailable_outcome_is_never_reported_as_passed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "research"
            initialize("protocol-invariants", tree / "journal.json")
            self.assertEqual(run("protocol-invariants", tree / "journal.json"), 1)
            code, value, _, step_summary = self.classify_cli(tree)
            self.assertEqual(code, 0)
            self.assertEqual(
                value["computation"], {"status": "unavailable", "repetitions": ["not-run"]}
            )
            self.assertIn(UNAVAILABLE_REPORT, step_summary)
            self.assertNotIn("passed", step_summary.replace("not passed", ""))

    def test_outcome_checker_rejects_upload_without_eligibility(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            value = classify(self.tree(temporary))
        check_outcome(value)
        for field, replacement in [
            ("upload", True),
            ("publication", "withheld:Free text from a record"),
            ("publication", "published"),
            ("journal", "valid; trust me"),
            ("workflow_run", "1; rm"),
        ]:
            bad = copy.deepcopy(value)
            bad[field] = replacement
            with self.subTest(field=field, replacement=replacement), self.assertRaises(Invalid):
                check_outcome(bad)
        with self.assertRaises(Invalid):
            check_outcome(dict(value, extra="field"))


FIXTURES = ROOT / "tests/fixtures/ci_research"


def history(name: str) -> dict[str, Any]:
    value: dict[str, Any] = load(FIXTURES / f"{name}.json")
    return value


def reconcile_fixture(
    value: dict[str, Any], run_id: Any = None, attempt: Any = None, sha: Any = None
) -> dict[str, Any]:
    source = value["run"]
    return reconcile_run(
        {"jobs": value["jobs"]},
        source,
        value["producer_workflow"],
        str(source["id"] if run_id is None else run_id),
        str(source["run_attempt"] if attempt is None else attempt),
        source["head_sha"] if sha is None else sha,
    )


def by_name(value: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {job["name"]: job for job in value["jobs"]}


class ReconcileV2Tests(unittest.TestCase):
    """Committed public jobs metadata from real runs, trimmed; never artifacts."""

    def test_weekly_failures_keep_computation_and_journal_apart_from_the_gate(self) -> None:
        for name, head in [
            ("weekly-2026-12-07", "585f7400f6e9d65bcab9cf5f52e8602305f3824a"),
            ("weekly-2026-11-30", "1a8192fb1552ae4e124ef305841e81f540079d43"),
        ]:
            with self.subTest(name=name):
                value = reconcile_fixture(history(name))
                self.assertEqual((value["version"], value["status"]), (2, "inconclusive"))
                weekly = by_name(value)["weekly"]
                self.assertEqual(weekly["termination"], "completed")
                self.assertEqual(weekly["reported_state"], "failure")
                self.assertEqual(weekly["computation"], "completed(success)")
                self.assertEqual(weekly["journal"], "valid-retained")
                self.assertEqual(weekly["publication"], "gate-failed (code not in metadata)")
                self.assertEqual(weekly["timeout_minutes"], 15)
                self.assertEqual(weekly["repetitions"], "unknown-without-journal")
                producer = value["provenance"]["producer"]
                self.assertEqual(
                    (producer["head_sha"], producer["path"], producer["event"]),
                    (head, ".github/workflows/language.yml", "schedule"),
                )
                self.assertEqual(producer["conclusion"], "failure")
                self.assertEqual(value["producer_outcome"]["failed_jobs"], ["weekly"])
                revision = value["provenance"]["reconciliation"]["revision"]
                self.assertEqual(
                    revision,
                    subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                    ).strip(),
                )
        skipped = by_name(reconcile_fixture(history("weekly-2026-12-07")))
        placeholder = skipped["declared-unavailable (protocol-invariants, not run, not passed)"]
        self.assertEqual(placeholder["reported_state"], "declared-unavailable-check-skipped")
        # A skipped job has no steps, so its computation is not in metadata.
        self.assertEqual(placeholder["computation"], "declared-unavailable-check-not-in-metadata")

    def test_nightly_success_is_published(self) -> None:
        value = reconcile_fixture(history("nightly-2026-12-09"))
        jobs = by_name(value)
        self.assertEqual(jobs["nightly"]["computation"], "completed(success)")
        self.assertEqual(jobs["nightly"]["journal"], "valid-retained")
        self.assertEqual(jobs["nightly"]["publication"], "published")
        self.assertEqual(jobs["multiprocess-round"]["publication"], "projected-report-published")
        self.assertEqual({j["termination"] for j in value["jobs"]}, {"completed"})
        self.assertEqual(value["producer_outcome"]["failed_jobs"], [])

    def test_timeout_is_inferred_and_concurrency_cancel_is_not(self) -> None:
        timed_out = by_name(reconcile_fixture(history("timed-out-step-cancelled")))["validate"]
        self.assertEqual(
            (timed_out["termination"], timed_out["timeout_minutes"]), ("timed-out-inferred", 15)
        )
        self.assertGreaterEqual(timed_out["elapsed_seconds"], 15 * 60)
        self.assertEqual(timed_out["reported_state"], "cancelled")
        cancelled = reconcile_fixture(history("cancelled-concurrency"))
        for name in ["validate", "proof", "conformance"]:
            self.assertEqual(by_name(cancelled)[name]["termination"], "cancelled")
            self.assertEqual(by_name(cancelled)[name]["reported_state"], "cancelled")
        # Every step succeeded, yet the job hit its 25-minute limit: never upgraded.
        first = by_name(reconcile_fixture(history("rerun-attempt2-attempt1")))["validate"]
        self.assertEqual(first["termination"], "timed-out-inferred")
        self.assertEqual(first["reported_state"], "cancelled")

    def test_rerun_attempts_are_bound_to_their_own_attempt(self) -> None:
        first, second = history("rerun-attempt2-attempt1"), history("rerun-attempt2-attempt2")
        self.assertEqual(reconcile_fixture(first)["provenance"]["producer"]["run_attempt"], 1)
        value = reconcile_fixture(second)
        self.assertEqual(value["provenance"]["producer"]["run_attempt"], 2)
        self.assertEqual(by_name(value)["validate"]["reported_state"], "success")
        with self.assertRaisesRegex(Invalid, "reconcile-provenance-mismatch"):
            reconcile_fixture(first, attempt=2)
        mixed = copy.deepcopy(second)
        mixed["jobs"].append(first["jobs"][1])
        with self.assertRaisesRegex(Invalid, "reconcile-provenance-mismatch"):
            reconcile_fixture(mixed)

    def test_in_progress_and_declared_unavailable(self) -> None:
        value = reconcile_fixture(history("in-progress-null-conclusions"))
        jobs = by_name(value)
        integration = jobs["integration (integration)"]
        self.assertEqual(integration["timeout_minutes"], 30)
        for field in ["termination", "reported_state", "computation", "journal", "publication"]:
            self.assertEqual(integration[field], "in-progress")
        placeholder = jobs["declared-unavailable (protocol-invariants, not run, not passed)"]
        self.assertEqual(placeholder["reported_state"], "unavailable-not-run-not-passed")
        # Its Execute step succeeding means the profile was NOT run: never completed(success).
        self.assertEqual(placeholder["computation"], "unavailable-not-run")
        self.assertIsNone(value["provenance"]["producer"]["conclusion"])
        rows = [
            line
            for line in reconcile_summary(value).splitlines()
            if line.startswith("| declared-unavailable")
        ]
        self.assertEqual(len(rows), 1)
        self.assertNotIn("success", rows[0])
        self.assertIn(UNAVAILABLE_REPORT, rows[0])

    def test_provenance_mismatch_is_refused(self) -> None:
        value = history("weekly-2026-12-07")
        cases: list[dict[str, Any]] = [{"sha": "0" * 40}, {"attempt": 2}, {"run_id": 1}]
        for case in cases:
            with (
                self.subTest(case=case),
                self.assertRaisesRegex(Invalid, "reconcile-provenance-mismatch"),
            ):
                reconcile_fixture(value, **case)
        foreign = copy.deepcopy(value)
        foreign["jobs"][1]["run_id"] = 46458551274
        with self.assertRaisesRegex(Invalid, "reconcile-provenance-mismatch"):
            reconcile_fixture(foreign)
        moved = copy.deepcopy(value)
        moved["jobs"][0]["head_sha"] = "1a8192fb1552ae4e124ef305841e81f540079d43"
        with self.assertRaisesRegex(Invalid, "reconcile-provenance-mismatch"):
            reconcile_fixture(moved)

    def new_format_weekly(self, evidence: str, journal: str = "success") -> dict[str, Any]:
        """Synthetic step metadata in the named-upload format; derived from Dec 7."""
        value = copy.deepcopy(history("weekly-2026-12-07"))
        steps = value["jobs"][0]["steps"]
        names = {8: "Upload initial journal", 12: "Upload operational journal"}
        for step in steps:
            step["name"] = names.get(step["number"], step["name"])
            if step["number"] == 12:
                step["conclusion"] = journal
            if step["number"] == 13:
                step["conclusion"] = "success"
            if step["number"] == 14:
                step.update(name="Upload evidence tree", number=16, conclusion=evidence)
        steps.append(
            {"number": 15, "name": "Upload outcome record", "status": "completed"}
            | {"conclusion": "success"}
        )
        return value

    def test_new_format_withheld_published_and_missing_journal(self) -> None:
        for evidence, expected in [("skipped", "withheld"), ("success", "published")]:
            weekly = by_name(reconcile_fixture(self.new_format_weekly(evidence)))["weekly"]
            self.assertEqual(weekly["publication"], expected)
            self.assertEqual(weekly["journal"], "valid-retained")
        missing = by_name(reconcile_fixture(self.new_format_weekly("skipped", "failure")))
        self.assertEqual(missing["weekly"]["journal"], "missing")
        malformed = self.new_format_weekly("skipped")
        malformed["jobs"][0]["steps"][12]["conclusion"] = "failure"
        self.assertEqual(
            by_name(reconcile_fixture(malformed))["weekly"]["publication"],
            "malformed (code in outcome record)",
        )

    def test_outcome_record_counts_only_when_its_upload_succeeded(self) -> None:
        def outcome_step(value: dict[str, Any]) -> dict[str, Any]:
            steps = value["jobs"][0]["steps"]
            step: dict[str, Any] = next(s for s in steps if s["name"] == "Upload outcome record")
            return step

        for gate, record, expected in [
            ("failure", "skipped", "gate-failed (no outcome record)"),
            ("failure", "failure", "gate-failed (no outcome record)"),
            ("success", "failure", "withheld (outcome record missing)"),
            ("success", "skipped", "withheld (outcome record missing)"),
        ]:
            with self.subTest(gate=gate, record=record):
                value = self.new_format_weekly("skipped")
                value["jobs"][0]["steps"][12]["conclusion"] = gate
                outcome_step(value)["conclusion"] = record
                weekly = by_name(reconcile_fixture(value))["weekly"]
                self.assertEqual(weekly["publication"], expected)

    def test_run_free_text_never_aborts_reconcile(self) -> None:
        # head_commit.message and display_title are never read; a squash-merge body
        # over 1000 characters with tabs and CRs must not abort reconciliation.
        value = history("weekly-2026-12-07")
        with tempfile.TemporaryDirectory() as temporary:
            scratch = Path(temporary)
            source = value["run"]
            message = "Squash merge\r\n\n" + "\t* change line\n" * 90
            self.assertGreater(len(message), 1000)
            run = dict(source, display_title=message, head_commit={"message": message})
            (scratch / "run.json").write_text(json.dumps(run))
            write(scratch / "jobs.json", {"jobs": value["jobs"]})
            (scratch / "workflow.yml").write_text(value["producer_workflow"])
            argv = [
                "reconcile",
                "--jobs",
                str(scratch / "jobs.json"),
                "--run",
                str(scratch / "run.json"),
                "--producer-workflow",
                str(scratch / "workflow.yml"),
                "--expected-run-id",
                str(source["id"]),
                "--expected-attempt",
                str(source["run_attempt"]),
                "--expected-sha",
                source["head_sha"],
                "--output",
                str(scratch / "reconciliation.json"),
            ]
            code, _, step_summary = run_cli(argv, scratch)
            self.assertEqual(code, 0)
            record = load(scratch / "reconciliation.json")
            self.assertEqual(record["provenance"]["producer"]["run_id"], source["id"])
            self.assertNotIn("change line", json.dumps(record) + step_summary)
            # The projected fields stay under the public string policy.
            (scratch / "run.json").write_text(json.dumps(dict(source, name="x" * 1001)))
            self.assertEqual(run_cli(argv, scratch)[0], 1)
            (scratch / "run.json").write_text("[]")
            self.assertEqual(run_cli(argv, scratch)[0], 1)

    def test_cli_reconciles_every_committed_fixture(self) -> None:
        names = sorted(path.stem for path in FIXTURES.glob("*.json"))
        self.assertEqual(len(names), 8)
        for name in names:
            value = history(name)
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                scratch = Path(temporary)
                write(scratch / "jobs.json", {"jobs": value["jobs"]})
                write(scratch / "run.json", value["run"])
                (scratch / "workflow.yml").write_text(value["producer_workflow"])
                source = value["run"]
                argv = [
                    "reconcile",
                    "--jobs",
                    str(scratch / "jobs.json"),
                    "--run",
                    str(scratch / "run.json"),
                    "--producer-workflow",
                    str(scratch / "workflow.yml"),
                    "--expected-run-id",
                    str(source["id"]),
                    "--expected-attempt",
                    str(source["run_attempt"]),
                    "--expected-sha",
                    source["head_sha"],
                    "--output",
                    str(scratch / "reconciliation.json"),
                ]
                code, _, step_summary = run_cli(argv, scratch)
                self.assertEqual(code, 0)
                self.assertEqual(load(scratch / "reconciliation.json")["version"], 2)
                self.assertIn(f"run {source['id']} attempt {source['run_attempt']}", step_summary)
                self.assertEqual(run_cli(argv[:3] + argv[-2:], scratch)[0], 1)


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()

    def source(self, path: str) -> bytes:
        return subprocess.check_output(["git", "show", f"{self.commit}:{path}"], cwd=ROOT)

    def bundle(self, directory: Path) -> None:
        receipt = fake_receipt()
        receipt.update(source_commit=self.commit, workflow_run=17)
        fixture = (
            "sha256:" + hashlib.sha256(self.source("assets/public/numeric-v1.json")).hexdigest()
        )
        for key, path in [
            ("contract_digest", "specs/numeric-contract-v1.json"),
            ("program_digest", "crates/fzkml-core/src/lib.rs"),
            ("circuit_digest", "crates/fzkml-core/src/proof.rs"),
        ]:
            receipt[key] = "sha256:" + hashlib.sha256(self.source(path)).hexdigest()
        results = proof_fixture()
        results["schema_version"] = "1.1.0"
        for row in results["results"]:
            row["schema_version"] = "1.1.0"
            row["provenance"].update(
                execution_kind="github-actions",
                source_commit=self.commit,
                workflow_run=17,
                workflow_path=".github/workflows/reports.yml",
                dependency_digest="sha256:"
                + hashlib.sha256(self.source("Cargo.lock") + self.source("uv.lock")).hexdigest(),
            )
            row["scenario"].update(
                statement="public-exact-linear-three-client",
                relation_version="fzknum-1.0.0",
                backend=receipt["backend"],
                **{
                    key: receipt[key]
                    for key in (
                        "program_digest",
                        "circuit_digest",
                        "parameters_digest",
                        "key_digest",
                    )
                },
            )
            for kind in ("model", "dataset"):
                row["scenario"][kind] = dict(
                    id=f"synthetic:s04-{kind}",
                    version="numeric-v1",
                    digest=fixture,
                    license="Apache-2.0",
                    publication="permitted",
                )
        (directory / "libfzkml_core.rlib").write_bytes(b"dummy library for metadata tests")
        (directory / "REPRODUCE.md").write_bytes(self.source("docs/REPRODUCE.md"))
        (directory / "source.tar.gz").write_bytes(gzip.compress(source_archive(self.commit)))
        (directory / "dependencies.json").write_text(json.dumps(generate()))
        (directory / "proof-check.json").write_text(json.dumps(receipt))
        (directory / "results.json").write_text(json.dumps(results))
        (directory / "manifest.json").write_text(
            json.dumps(inventory(directory, self.commit, "v0.0.0"))
        )

    def rehash(self, directory: Path, filename: str) -> None:
        manifest = load(directory / "manifest.json")
        manifest["files"][filename] = sha(directory / filename)
        (directory / "manifest.json").write_text(json.dumps(manifest))

    def pilot_evidence(
        self, directory: Path
    ) -> tuple[dict[str, Any], dict[str, bytes], dict[str, Any], Path]:
        legacy = directory / "fixture"
        legacy.mkdir()
        self.bundle(legacy)
        candidate = load(legacy / "results.json")
        for row in candidate["results"]:
            row["publication_review"] = {"approved": False, "review_id": "synthetic:release-test"}
        # This approval exists only in the test process and covers fixture bytes.
        policy = load(ROOT / "ci/publication-policy.json")
        policy["status"] = "approved"
        policy["human_approval"] = {
            "reviewer": "Synthetic test fixture approver",
            "date": "2026-12-06",
            "scope": policy["scope"],
            "policy_digest": policy_digest(policy),
            "evidence_url": "https://github.com/FZKML/fzkml/issues/25",
        }
        claims = load(ROOT / "claims/registry.json")
        environment = {
            "GITHUB_REPOSITORY": "FZKML/fzkml",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_WORKFLOW_REF": f"FZKML/fzkml/{REPORT_WORKFLOW}@refs/heads/main",
            "GITHUB_SHA": self.commit,
            "GITHUB_RUN_ID": "17",
            "S04_PUBLICATION_CONTEXT": "protected-public-reports",
        }
        with patch.dict(os.environ, environment):
            results, receipt = authorize(candidate, claims, policy)
        rendered = render(results, claims)
        receipt["artifact_digests"] = {
            name: digest(data.encode()) for name, data in rendered.items()
        }
        files = {
            "results.json": rendered["results.json"].encode(),
            "proof-check.json": (legacy / "proof-check.json").read_bytes(),
            "s04-publication-receipt.json": json.dumps(receipt).encode(),
        }
        archive = directory / "approved.zip"
        archive.write_bytes(self.evidence_zip(files))
        lock = {
            "version": 1,
            "repository": "FZKML/fzkml",
            "source_commit": self.commit,
            "workflow": REPORT_WORKFLOW,
            "run_id": 17,
            "run_attempt": 1,
            "artifact_id": 23,
            "archive_sha256": digest(archive.read_bytes()),
            "policy_digest": policy_digest(policy),
        }
        return lock, files, policy, archive

    @staticmethod
    def evidence_zip(files: dict[str, bytes]) -> bytes:
        stream = io.BytesIO()
        with ZipFile(stream, "w") as zipped:
            for name, content in files.items():
                zipped.writestr(name, content)
        return stream.getvalue()

    def test_pilot_build_and_retrieved_bundle_verification(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock, _, policy, archive = self.pilot_evidence(root)
            binaries = root / "binaries"
            binaries.mkdir()
            for name in ("fzkml-run", "fzkml-verify"):
                binary = root / name
                binary.write_bytes(f"synthetic executable fixture for {name}".encode())
                binary.chmod(0o755)
                (binaries / name).hardlink_to(binary)
            environment = {
                "rustc": "rustc fixture",
                "cargo": "cargo fixture",
                "uv": "uv fixture",
                "python": "3.11.14",
                "os": "Linux",
                "architecture": "x86_64",
                "runner_image": "fixture-image",
            }
            with (
                patch("fzkml_ci.release_input.load_policy", return_value=policy),
                patch("fzkml_ci.release.check_checkout"),
                patch("fzkml_ci.release.build_environment", return_value=environment),
            ):
                bundle = root / "bundle"
                sibling = root / "second"
                build(bundle, "v0.0.0", self.commit, lock, archive, binaries)
                build(sibling, "v0.0.0", self.commit, lock, archive, binaries)
                self.assertEqual(
                    (bundle / "fzkml-pilot.tar.gz").read_bytes(),
                    (sibling / "fzkml-pilot.tar.gz").read_bytes(),
                )
                manifest = load(bundle / "manifest.json")
                self.assertEqual(manifest["build_environment"], environment)
                self.assertEqual(
                    [(o["check"], o["outcome"]) for o in manifest["test_outcomes"]],
                    [
                        ("./scripts/validate", "success"),
                        ("genuine proof (proof-check.json)", "success"),
                    ],
                )
                self.assertEqual({o["workflow_run"] for o in manifest["test_outcomes"]}, {17})
                with tarfile.open(bundle / "fzkml-pilot.tar.gz") as packed:
                    member = packed.extractfile("THIRD-PARTY-NOTICES.txt")
                    assert member is not None
                    packed_notices = member.read()
                for name in RUST_STD_NOTICES:
                    self.assertIn((ROOT / name).read_bytes(), packed_notices)
                with patch("fzkml_ci.release.subprocess.run") as attestation:
                    verify(bundle, self.commit, "v0.0.0", evidence_lock=lock)
                    self.assertEqual(attestation.call_count, 2)
                    self.assertIn("fzkml-pilot.tar.gz", attestation.call_args.args[0][3])
                with self.assertRaisesRegex(Invalid, "release-pilot-manifest-identity"):
                    verify(bundle, self.commit, "v0.0.0", False, dict(lock, artifact_id=24))
                changed = copy.deepcopy(manifest)
                changed["test_outcomes"][0]["workflow_run"] = 18
                write(bundle / "manifest.json", changed)
                with self.assertRaisesRegex(Invalid, "release-test-outcomes"):
                    verify(bundle, self.commit, "v0.0.0", False, lock)
                write(bundle / "manifest.json", manifest)
                (bundle / "approved-evidence.zip").write_bytes(b"substituted")
                with self.assertRaisesRegex(Invalid, "release-digest-mismatch"):
                    verify(bundle, self.commit, "v0.0.0", False, lock)

    def test_release_input_is_staged_only_with_a_real_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock, files, policy, _ = self.pilot_evidence(root)
            tree = root / "tree"
            for name, path in PRODUCER_PATHS.items():
                (tree / path).parent.mkdir(parents=True, exist_ok=True)
                (tree / path).write_bytes(files[name])
            shutil.copytree(ROOT / "claims", tree / "claims")
            with (
                patch("fzkml_ci.release_input.load_policy", return_value=policy),
                patch("fzkml_ci.release_input.check_policy", return_value=policy["human_approval"]),
            ):
                stage(root / "input", self.commit, 17, tree)
                self.assertEqual({p.name for p in (root / "input").iterdir()}, set(files))
                archive = self.evidence_zip(
                    {p.name: p.read_bytes() for p in (root / "input").iterdir()}
                )
                staged = dict(lock, archive_sha256=digest(archive))
                self.assertEqual(read_evidence(archive, staged, self.commit), files)
                with self.assertRaisesRegex(Invalid, "release-input-exists"):
                    stage(root / "input", self.commit, 17, tree)
                with self.assertRaisesRegex(Invalid, "release-evidence-proof-run"):
                    stage(root / "other", self.commit, 18, tree)
            # The checked-in policy is proposed with no human approval, so staging refuses.
            proposed = load_policy("s04-public-synthetic-v1", ROOT)
            with (
                patch("fzkml_ci.release_input.load_policy", return_value=proposed),
                self.assertRaisesRegex(Invalid, "human-review-pending"),
            ):
                stage(root / "refused", self.commit, 17, tree)
            self.assertFalse((root / "refused").exists())

    def test_approved_evidence_rejects_missing_substituted_and_unapproved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock, files, policy, archive = self.pilot_evidence(Path(temporary))
            with self.assertRaisesRegex(Invalid, "release-evidence-producer"):
                read_evidence(
                    archive.read_bytes(),
                    dict(lock, workflow=".github/workflows/release.yml"),
                    self.commit,
                )
            with self.assertRaisesRegex(Invalid, "release-evidence-source"):
                read_evidence(archive.read_bytes(), lock, "0" * 40)
            incomplete = self.evidence_zip(
                {k: v for k, v in files.items() if k != "proof-check.json"}
            )
            with self.assertRaisesRegex(Invalid, "release-evidence-file-set"):
                read_evidence(
                    incomplete, dict(lock, archive_sha256=digest(incomplete)), self.commit
                )
            with self.assertRaisesRegex(Invalid, "release-evidence-archive-digest"):
                read_evidence(incomplete, lock, self.commit)
            with self.assertRaisesRegex(Invalid, "publication-policy-human-review-pending"):
                verify_approval(files, lock)
            with patch("fzkml_ci.release_input.load_policy", return_value=policy):
                substituted = dict(files)
                substituted["results.json"] += b"\n"
                with self.assertRaisesRegex(Invalid, "release-evidence-receipt-digest"):
                    verify_approval(substituted, lock)
                proof = json.loads(files["proof-check.json"])
                wrong_run = json.dumps(dict(proof, workflow_run=18)).encode()
                with self.assertRaisesRegex(Invalid, "release-evidence-proof-run"):
                    verify_approval(dict(files, **{"proof-check.json": wrong_run}), lock)
                restricted = json.dumps(dict(proof, raw_witness="dummy")).encode()
                with self.assertRaisesRegex(Invalid, "public-field-policy"):
                    verify_approval(dict(files, **{"proof-check.json": restricted}), lock)

    def test_exact_retrieval_refuses_wrong_workflow_or_wrong_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lock, _, policy, archive = self.pilot_evidence(root)
            repository = {"id": 99, "full_name": "FZKML/fzkml"}
            run = {
                "repository": repository,
                "head_repository": repository,
                "head_sha": self.commit,
                "head_branch": "main",
                "path": REPORT_WORKFLOW,
                "event": "push",
                "status": "completed",
                "conclusion": "success",
                "id": 17,
                "run_attempt": 1,
            }
            artifact = {
                "id": 23,
                "name": f"release-input-{self.commit}-a1",
                "expired": False,
                "digest": lock["archive_sha256"],
                "size_in_bytes": archive.stat().st_size,
                "workflow_run": {
                    "id": 17,
                    "head_sha": self.commit,
                    "head_branch": "main",
                    "repository_id": 99,
                    "head_repository_id": 99,
                },
            }
            destination = root / "download.zip"
            with patch("fzkml_ci.release_input.load_policy", return_value=policy):
                for wrong_run, wrong_artifact, error in (
                    (dict(run, path=".github/workflows/release.yml"), artifact, "workflow-run"),
                    (run, dict(artifact, name="another-artifact"), "artifact-identity"),
                ):
                    with patch(
                        "fzkml_ci.release_input.subprocess.check_output",
                        side_effect=[json.dumps(wrong_run), json.dumps(wrong_artifact)],
                    ) as github:
                        with self.assertRaisesRegex(Invalid, "release-evidence-" + error):
                            retrieve(lock, self.commit, destination)
                        self.assertEqual(github.call_count, 2)
                        self.assertFalse(destination.exists())
                with patch(
                    "fzkml_ci.release_input.subprocess.check_output",
                    side_effect=[json.dumps(run), json.dumps(artifact), archive.read_bytes()],
                ) as github:
                    retrieve(lock, self.commit, destination)
                    self.assertEqual(
                        [
                            call.args[0][-1].rsplit("/actions/", 1)[1]
                            for call in github.call_args_list
                        ],
                        ["runs/17/attempts/1", "artifacts/23", "artifacts/23/zip"],
                    )
                self.assertEqual(destination.read_bytes(), archive.read_bytes())

    def test_rehashed_archive_with_nested_canary_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            path = directory / "source.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                content = b'{"record":"FZKML_FORBIDDEN_RESTRICTED_DATASET-dummy"}'
                member = tarfile.TarInfo("nested/unreleased.json")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
            self.rehash(directory, path.name)
            with self.assertRaisesRegex(Invalid, "release-source-archive-mismatch"):
                verify(directory, self.commit, "v0.0.0", attest=False)

    def test_rehashed_dependency_or_relation_substitution_is_refused(self) -> None:
        for filename, key, expected in [
            ("dependencies.json", "lock_digests", "release-dependency-inventory-mismatch"),
            ("proof-check.json", "contract_digest", "release-relation-mismatch"),
            ("proof-check.json", "workflow_run", "release-proof-execution-mismatch"),
        ]:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self.bundle(directory)
                artifact = load(directory / filename)
                if key == "lock_digests":
                    artifact[key]["Cargo.lock"] = "2" * 64
                elif key == "workflow_run":
                    artifact[key] = 18
                else:
                    artifact[key] = "sha256:" + "2" * 64
                (directory / filename).write_text(json.dumps(artifact))
                self.rehash(directory, filename)
                with self.assertRaisesRegex(Invalid, expected):
                    verify(directory, self.commit, "v0.0.0", attest=False)

    def test_missing_artifact_rejects_before_attestation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            (directory / "source.tar.gz").unlink()
            with patch("fzkml_ci.release.subprocess.run") as verifier:
                with self.assertRaisesRegex(Invalid, "release-extra-file"):
                    verify(directory, self.commit, "v0.0.0")
                verifier.assert_not_called()

    def test_results_source_binding_survives_rehashed_artifact_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            results = load(directory / "results.json")
            results["results"][0]["provenance"]["source_commit"] = "2" * 40
            (directory / "results.json").write_text(json.dumps(results))
            manifest = load(directory / "manifest.json")
            manifest["files"]["results.json"] = sha(directory / "results.json")
            (directory / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(Invalid, "results-source-mismatch"):
                verify(directory, self.commit, "v0.0.0", attest=False)

    def test_binary_and_manifest_tampering_detected(self) -> None:
        for filename in ["libfzkml_core.rlib", "manifest.json"]:
            with tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self.bundle(directory)
                verify(directory, self.commit, "v0.0.0", attest=False)
                if filename == "manifest.json":
                    value = load(directory / filename)
                    value["commit"] = "2" * 40
                    (directory / filename).write_text(json.dumps(value))
                else:
                    (directory / filename).write_bytes(b"tampered")
                with self.assertRaises(Invalid):
                    verify(directory, self.commit, "v0.0.0", attest=False)

    def test_identity_constrained_verification_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            with patch("fzkml_ci.release.subprocess.run") as verifier:
                verify(directory, self.commit, "v0.0.0")
                self.assertEqual(verifier.call_count, 2)
                command = verifier.call_args.args[0]
                for option in [
                    "--repo",
                    "--signer-workflow",
                    "--source-digest",
                    "--source-ref",
                    "--deny-self-hosted-runners",
                ]:
                    self.assertIn(option, command)
            with patch(
                "fzkml_ci.release.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "gh"),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    verify(directory, self.commit, "v0.0.0")

    def test_extra_files_and_symlinks_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            (directory / "unexpected").write_text("extra")
            with self.assertRaises(Invalid):
                verify(directory, self.commit, "v0.0.0", attest=False)
            (directory / "unexpected").unlink()
            (directory / "libfzkml_core.rlib").unlink()
            (directory / "libfzkml_core.rlib").symlink_to(directory / "source.tar.gz")
            with self.assertRaises(Invalid):
                verify(directory, self.commit, "v0.0.0", attest=False)


class BenchmarkTests(unittest.TestCase):
    def fixture(self) -> dict[str, Any]:
        row: dict[str, Any] = proof_fixture()["results"][0]
        row["benchmark"] = {
            "workload_digest": "sha256:" + "1" * 64,
            "warmups": 0,
            "setup_amortization": "none",
            "cached_work": "none",
            "quality_threshold": "unit fixture only",
            "phases": {
                p: "unavailable"
                for p in ["setup", "witness", "prove", "aggregate", "verify", "transfer", "total"]
            },
            "resources": {
                p: "unavailable: unit fixture"
                for p in ["peak_memory", "proof_bytes", "communication"]
            },
        }
        row["benchmark"]["phases"]["total"] = "measured"
        row["provenance"]["hardware"].update(cpu="unit-fixture-cpu", memory_bytes=1, os="unit")
        row["repetitions"] *= 2
        row["repetitions"] = [copy.deepcopy(r) for r in row["repetitions"]]
        for i, rep in enumerate(row["repetitions"]):
            rep["id"] = str(i)
            rep["measurements"] = [
                {"phase": "total", "quantity": "time", "unit": "s", "value": i + 1}
            ]
        return row

    def test_comparison_stays_diagnostic_with_raw_variance(self) -> None:
        row = self.fixture()
        value = compare(row, row)
        self.assertEqual(value["status"], "diagnostic")
        self.assertEqual(value["distributions"][0]["variance_seconds2"], 0.5)

    def test_unmatched_work_and_hidden_setup_rejected(self) -> None:
        row = self.fixture()
        mutations: list[Callable[[dict[str, Any]], None]] = [
            lambda r: r["scenario"].update(numerical_semantics="different"),
            lambda r: r["provenance"]["hardware"].update(cpu="different"),
            lambda r: r["benchmark"].update(cached_work="precomputed"),
            lambda r: r["benchmark"]["phases"].update(setup="measured"),
        ]
        for mutation in mutations:
            bad = copy.deepcopy(row)
            mutation(bad)
            with self.assertRaises(Invalid):
                compare(row, bad)

    def test_censored_or_unrecorded_pairs_are_refused_on_both_sides(self) -> None:
        cases: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
            (
                "benchmark-censored-repetitions",
                lambda r: r["repetitions"][-1].update(status="failed", timeout=True),
            ),
            (
                "benchmark-censored-repetitions",
                lambda r: r["repetitions"][-1].update(status="failed"),
            ),
            (
                "unmatched-hardware-unrecorded",
                lambda r: r["provenance"]["hardware"].update(cpu="not-run"),
            ),
            (
                "unmatched-hardware-unrecorded",
                lambda r: r["provenance"]["hardware"].update(memory_bytes=0),
            ),
        ]
        for code, mutation in cases:
            bad = self.fixture()
            mutation(bad)
            with self.subTest(code), self.assertRaisesRegex(Invalid, code):
                compare(bad, copy.deepcopy(bad))


class PolicyTests(unittest.TestCase):
    def test_workflow_mutations_need_review(self) -> None:
        for name in [
            "research.yml",
            "research-reconcile.yml",
            "gpu.yml",
            "release.yml",
            "codeql.yml",
            "cpu.yml",
        ]:
            data = (ROOT / ".github" / "workflows" / name).read_bytes()
            check_research_workflow(name, data)
            with self.assertRaises(Invalid):
                check_research_workflow(name, data.replace(b"ubuntu-24.04", b"self-hosted"))

    def test_action_bump_without_digest_update_fails(self) -> None:
        # OS-20 (#208): an action pin change is a reviewed workflow change; the
        # digest registry must move in the same PR, as #137 and #157 show.
        codeql = (ROOT / ".github/workflows/codeql.yml").read_bytes()
        current = re.search(rb"github/codeql-action/init@([0-9a-f]{40})", codeql)
        assert current is not None
        pins = {
            "codeql.yml": (current.group(1), b"f" * 40),
            "release.yml": (
                b"actions/attest-build-provenance@",
                b"actions/attest-build-provenance@0",
            ),
        }
        for name, (old, new) in pins.items():
            data = (ROOT / ".github" / "workflows" / name).read_bytes()
            self.assertIn(old, data)
            with self.assertRaisesRegex(Invalid, "workflow-review-required"):
                check_research_workflow(name, data.replace(old, new, 1))

    def test_codeql_subactions_share_one_version(self) -> None:
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text()
        refs = re.findall(r"uses:\s*github/codeql-action/([\w-]+)@([0-9a-f]{40})", workflow)
        self.assertEqual({name for name, _ in refs}, {"init", "analyze"})
        self.assertEqual(len({ref for _, ref in refs}), 1)
        config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
        actions = [u for u in config["updates"] if u["package-ecosystem"] == "github-actions"]
        self.assertEqual(len(actions), 1)
        patterns = [p for group in actions[0]["groups"].values() for p in group["patterns"]]
        self.assertIn("github/codeql-action*", patterns)

    def test_deferred_majors_are_ignored_by_dependabot(self) -> None:
        config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
        cargo = [u for u in config["updates"] if u["package-ecosystem"] == "cargo"][0]
        ignored = {rule["dependency-name"]: rule["versions"] for rule in cargo["ignore"]}
        self.assertEqual(
            ignored,
            {
                "ark-*": [">=0.6.0"],
                "pyo3": [">=0.24.0"],
                "sha2": [">=0.11.0"],
                "rusqlite": [">=0.33.0"],
                "rand": [">=0.9.0"],
                "hpke": [">=0.14.0"],
                "ed25519-dalek": [">=3.0.0"],
            },
        )

    def test_rust_toolchain_pins_agree(self) -> None:
        # Every place that names the Rust toolchain must move together (#208): a
        # bump in one file alone passes Python tests and fails only in hosted jobs.
        toolchain = tomllib.loads((ROOT / "rust-toolchain.toml").read_text())
        channel = toolchain["toolchain"]["channel"]
        self.assertRegex(channel, r"^\d+\.\d+\.\d+$")
        workspace = tomllib.loads((ROOT / "Cargo.toml").read_text())
        msrv = workspace["workspace"]["package"]["rust-version"]
        self.assertEqual(channel.rsplit(".", 1)[0], msrv)
        install = f"rustup toolchain install {channel} "
        self.assertIn(install, (ROOT / "scripts/install-rust-toolchain").read_text())
        for path in (".github/workflows/release.yml", ".github/workflows/research.yml"):
            # A workflow either names the channel or sources the pinned install script.
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertTrue(
                    install in text or "source ./scripts/install-rust-toolchain" in text, path
                )
        self.assertIn(f"= '{channel}' ||", (ROOT / "scripts/validate").read_text())
        self.assertIn(
            f'rust.split()[1] == "{channel}"',
            (ROOT / "src/fzkml_ci/review_packet.py").read_text(),
        )

    def test_uv_pins_agree(self) -> None:
        # The uv version moves in all these files together, and a recorded run made with
        # an earlier pinned version must keep verifying (#449).
        lock = (ROOT / "tools-requirements.txt").read_text()
        match = re.search(r"^uv==(\d+\.\d+\.\d+) ", lock, re.MULTILINE)
        assert match is not None
        version = match[1]
        for path in (
            "scripts/check_ci_inventory.py",
            "src/fzkml_assurance/common.py",
            "src/fzkml_models/queue_recovery.py",
            "src/fzkml_models/reproduction.py",
        ):
            with self.subTest(path=path):
                self.assertIn(f'"{version}"', (ROOT / path).read_text())
        for path in ("scripts/validate", "scripts/reproduce-models"):
            with self.subTest(path=path):
                self.assertIn(f"= 'uv {version}' ||", (ROOT / path).read_text())
        self.assertIn(f"and uv {version}.", (ROOT / "RELEASING.md").read_text())
        for path in (
            "specs/models/run-schema-v1.json",
            "ci/assurance/authenticity-run-schema-v1.json",
            "ci/assurance/golden-run-schema-v1.json",
        ):
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                accepted = re.search(r'"uv": \{\s*"enum": (\[[^\]]*\])', text)
                assert accepted is not None
                self.assertEqual({"0.9.11", version}, set(json.loads(accepted[1])))

    def test_inventory_includes_transitive_and_tooling(self) -> None:
        document = generate()
        packages = {p["name"] for p in document["sbom"]["packages"]}
        self.assertTrue({"rpds-py", "attrs", "uv", "fzkml-core"} <= packages)
        self.assertEqual(document, generate())

    def test_committed_inventory_equals_generator_output(self) -> None:
        # Regenerate with: PYTHONPATH=src uv run --locked python -m fzkml_ci.inventory
        with tempfile.TemporaryDirectory() as temporary:
            write(Path(temporary) / "expected.json", generate())
            expected = (Path(temporary) / "expected.json").read_text()
        committed = (ROOT / "compliance/dependency-inventory.json").read_text()
        self.assertTrue(committed == expected, "compliance/dependency-inventory.json is stale")

    def test_inventory_uses_reviewed_crate_licenses(self) -> None:
        document = generate()
        reviewed = load(ROOT / "compliance/rust-dependencies.json")["dependencies"]
        selected = {(d["name"], d["version"]): d["selected_license"] for d in reviewed}
        crates = {
            (p["name"], p["versionInfo"]): p["licenseConcluded"]
            for p in document["sbom"]["packages"]
            if p["SPDXID"].startswith("SPDXRef-cargo-") and not p["name"].startswith("fzkml-")
        }
        self.assertEqual(crates, selected)
        # Every locked package has a recorded license today; a new one would appear here.
        self.assertEqual(document["findings"], [])
        notice = "bindings/python/fzkml_native/licenses/rust/libsqlite3-sys-0.30.1/NOTICE-SQLite"
        text = re.sub(r"^\*\* ?", "", (ROOT / notice).read_text(), flags=re.MULTILINE)
        self.assertIn(EXTRACTED_LICENSES["LicenseRef-SQLite-Public-Domain"], text)

    def test_inventory_needs_matching_crate_name_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "compliance").mkdir()
            for name in ("uv.lock", "Cargo.lock", "tools-requirements.txt"):
                shutil.copyfile(ROOT / name, root / name)
            reviewed = load(ROOT / "compliance/rust-dependencies.json")
            entries = {d["name"]: d for d in reviewed["dependencies"]}
            entries["aead"]["version"] = "0.0.0"
            entries["aes"]["name"] = "another-crate"
            write(root / "compliance/rust-dependencies.json", reviewed)
            findings = {f["package"] for f in generate(root)["findings"]}
        self.assertLessEqual({"SPDXRef-cargo-aead", "SPDXRef-cargo-aes"}, findings)
        self.assertNotIn("SPDXRef-cargo-ark-bn254", findings)


if __name__ == "__main__":
    unittest.main()
