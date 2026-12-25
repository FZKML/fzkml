"""Local Git histories exercise reachability independently of hosted credentials."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from fzkml_ci.gate_reachability import inspect, step_name
from fzkml_ci.validate import ROOT, Invalid, load


class ReachabilityTests(unittest.TestCase):
    def test_session_only_then_main_present_then_observed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args: str) -> str:
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

            def commit(message: str) -> str:
                git("add", ".")
                git(
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-m",
                    message,
                )
                return git("rev-parse", "HEAD")

            git("init", "-b", "main")
            (root / "readme").write_text("Fixture\n")
            original = commit("Initial main")
            git("checkout", "-b", "feature")
            (root / "gate.py").write_text("pass\n")
            feature = commit("Implement gate")
            git("checkout", "-b", "session", original)
            git(
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=test@example.invalid",
                "merge",
                "--no-ff",
                "-m",
                "Integrate on session branch",
                feature,
            )
            session = git("rev-parse", "HEAD")
            git("checkout", "main")
            git("merge", "--ff-only", feature)
            present = git("rev-parse", "HEAD")
            (root / "cpu.yml").write_text(
                "jobs:\n  proof:\n    steps:\n      - name: Gate\n        run: python gate.py\n"
            )
            invoked = commit("Wire gate")
            gate = dict(
                id="fixture",
                implementation="gate.py",
                workflow="cpu.yml",
                job="proof",
                step="Gate",
                command="python gate.py",
            )

            def row(revision: str, observations: list[dict[str, Any]]) -> dict[str, Any]:
                return inspect(root, revision, [gate], observations)["gates"][0]  # type: ignore[no-any-return]

            self.assertFalse(row(original, [])["implementation_present"])
            self.assertTrue(row(session, [])["implementation_present"])
            self.assertFalse(row(session, [])["invocation_present"])
            self.assertTrue(row(present, [])["implementation_present"])
            self.assertFalse(row(present, [])["invocation_present"])
            self.assertEqual(row(invoked, [])["execution"], "unavailable")
            receipt: dict[str, object] = dict(
                workflow="cpu.yml",
                job="proof",
                step="Gate",
                source_commit=invoked,
                checkout_commit=session,
                event="pull_request",
                head_branch="main",
                run_id=1,
                job_id=2,
                run_attempt=1,
                job_conclusion="success",
                step_conclusion="success",
            )
            mismatched = row(invoked, [receipt])
            self.assertEqual(mismatched["execution"], "mismatched")
            self.assertEqual(
                mismatched["observations"][0]["mismatch"],
                ["synthetic-merge-checkout", "event-not-accepted"],
            )
            receipt.update(checkout_commit=invoked, event="push", step_conclusion="skipped")
            self.assertEqual(row(invoked, [receipt])["execution"], "skipped")
            receipt["step_conclusion"] = "success"
            self.assertEqual(row(invoked, [receipt])["execution"], "successful")


def fixture_git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def fixture_commit(root: Path, message: str) -> str:
    fixture_git(root, "add", ".")
    fixture_git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        message,
    )
    return fixture_git(root, "rev-parse", "HEAD")


WORKFLOW = (
    "jobs:\n"
    "  proof:\n    steps:\n      - name: Gate\n        run: {proof}\n"
    "  multiprocess-round:\n    steps:\n"
    "      - name: Round gate\n        run: ./scripts/research verify-demo-report\n"
)
PUSH_GATE: dict[str, Any] = dict(
    id="fixture",
    implementation="gate.py",
    workflow="cpu.yml",
    job="proof",
    step="Gate",
    command="python gate.py",
)
SCHEDULED_GATE: dict[str, Any] = dict(
    id="OS-31",
    implementation="gate.py",
    workflow="cpu.yml",
    job="multiprocess-round",
    step="Round gate",
    command="./scripts/research verify-demo-report",
    events=["schedule", "workflow_dispatch"],
)


def receipt(revision: str, **changes: Any) -> dict[str, Any]:
    item: dict[str, Any] = dict(
        workflow="cpu.yml",
        job="proof",
        step="Gate",
        source_commit=revision,
        checkout_commit=revision,
        event="push",
        head_branch="main",
        run_id=10,
        job_id=20,
        run_attempt=1,
        job_status="completed",
        job_conclusion="success",
        step_conclusion="success",
    )
    item.update(changes)
    return item


class DefaultBranchEvidenceTests(unittest.TestCase):
    """Branch-only code, reachable but unexecuted code and successful execution stay distinct."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        fixture_git(self.root, "init", "-b", "main")
        (self.root / "gate.py").write_text("raise SystemExit('placeholder')\n")
        (self.root / "cpu.yml").write_text(WORKFLOW.format(proof="echo placeholder"))
        self.placeholder = fixture_commit(self.root, "Placeholder on main")
        fixture_git(self.root, "checkout", "-b", "session")
        (self.root / "gate.py").write_text("pass\n")
        (self.root / "cpu.yml").write_text(WORKFLOW.format(proof="python gate.py"))
        self.session = fixture_commit(self.root, "Reference gate on a session branch")
        fixture_git(self.root, "checkout", "main")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def row(
        self, revision: str, gate: dict[str, Any], observations: list[dict[str, Any]]
    ) -> dict[str, Any]:
        report = inspect(self.root, revision, [gate], observations, "main")
        return report["gates"][0]  # type: ignore[no-any-return]

    def test_reference_on_session_branch_placeholder_on_main(self) -> None:
        on_main = self.row(self.placeholder, PUSH_GATE, [])
        self.assertTrue(on_main["implementation_present"])
        self.assertFalse(on_main["invocation_present"])
        self.assertEqual(on_main["execution"], "unverified")
        branch_only = inspect(self.root, self.session, [PUSH_GATE], [receipt(self.session)], "main")
        self.assertFalse(branch_only["revision_on_default_branch"])
        self.assertEqual(branch_only["gates"][0]["execution"], "not-on-default-branch")

    def test_successful_receipt_on_a_merged_revision(self) -> None:
        fixture_git(self.root, "merge", "--ff-only", self.session)
        report = inspect(self.root, self.session, [PUSH_GATE], [receipt(self.session)], "main")
        self.assertTrue(report["revision_on_default_branch"])
        self.assertEqual(report["gates"][0]["execution"], "successful")
        self.assertEqual(report["gates"][0]["observations"][0]["mismatch"], [])

    def test_every_mismatch_is_named_and_never_successful(self) -> None:
        fixture_git(self.root, "merge", "--ff-only", self.session)
        cases: dict[str, dict[str, Any]] = {
            "source-commit-differs": dict(
                source_commit=self.placeholder, checkout_commit=self.placeholder
            ),
            "synthetic-merge-checkout": dict(checkout_commit=self.placeholder),
            "event-not-accepted": dict(event="pull_request"),
            "not-default-branch": dict(head_branch="session"),
        }
        for reason, changes in cases.items():
            with self.subTest(reason):
                row = self.row(self.session, PUSH_GATE, [receipt(self.session, **changes)])
                self.assertEqual(row["execution"], "mismatched")
                self.assertIn(reason, row["observations"][0]["mismatch"])

    def test_waiting_cancelled_skipped_failed_and_unavailable_are_distinct(self) -> None:
        fixture_git(self.root, "merge", "--ff-only", self.session)
        cases: dict[str, dict[str, Any]] = {
            "waiting": dict(job_status="in_progress", job_conclusion=None, step_conclusion=None),
            "cancelled": dict(job_conclusion="cancelled", step_conclusion="cancelled"),
            "skipped": dict(step_conclusion="skipped"),
            "failed": dict(job_conclusion="failure", step_conclusion="failure"),
        }
        for expected, changes in cases.items():
            with self.subTest(expected):
                row = self.row(self.session, PUSH_GATE, [receipt(self.session, **changes)])
                self.assertEqual(row["execution"], expected)
        self.assertEqual(self.row(self.session, PUSH_GATE, [])["execution"], "unavailable")

    def test_latest_attempt_decides_when_none_succeeded(self) -> None:
        fixture_git(self.root, "merge", "--ff-only", self.session)
        first = receipt(self.session, job_conclusion="failure", step_conclusion="failure")
        rerun = receipt(
            self.session, run_attempt=2, job_conclusion="cancelled", step_conclusion="cancelled"
        )
        self.assertEqual(
            self.row(self.session, PUSH_GATE, [rerun, first])["execution"], "cancelled"
        )

    def test_scheduled_gate_without_receipt_stays_pending(self) -> None:
        fixture_git(self.root, "merge", "--ff-only", self.session)
        self.assertEqual(self.row(self.session, SCHEDULED_GATE, [])["execution"], "pending")
        scheduled = receipt(
            self.session, job="multiprocess-round", step="Round gate", event="schedule"
        )
        self.assertEqual(
            self.row(self.session, SCHEDULED_GATE, [scheduled])["execution"], "successful"
        )
        pushed = dict(scheduled, event="push")
        row = self.row(self.session, SCHEDULED_GATE, [pushed])
        self.assertEqual(row["execution"], "mismatched")
        older = dict(scheduled, source_commit=self.placeholder, checkout_commit=self.placeholder)
        self.assertEqual(self.row(self.session, SCHEDULED_GATE, [older])["execution"], "mismatched")

    def test_missing_default_ref_is_rejected(self) -> None:
        with self.assertRaises(Invalid):
            inspect(self.root, self.placeholder, [PUSH_GATE], [], "origin/absent")

    def test_a_renamed_step_is_accepted_only_under_a_recorded_name(self) -> None:
        unnamed = WORKFLOW.replace("- name: Gate\n        run:", "- run:")
        (self.root / "gate.py").write_text("pass\n")
        (self.root / "cpu.yml").write_text(unnamed.format(proof="python gate.py"))
        revision = fixture_commit(self.root, "Unnamed step on main")
        observed = receipt(revision, step="Run python gate.py")
        self.assertEqual(self.row(revision, PUSH_GATE, [observed])["execution"], "unverified")
        renamed = {**PUSH_GATE, "earlier_steps": ["Run python gate.py"]}
        self.assertEqual(self.row(revision, renamed, [observed])["execution"], "successful")
        self.assertEqual(self.row(revision, renamed, [])["execution"], "unavailable")
        other = {**renamed, "command": "python other.py"}
        self.assertEqual(self.row(revision, other, [observed])["execution"], "unverified")
        with self.assertRaises(Invalid):
            self.row(revision, {**PUSH_GATE, "earlier_steps": [""]}, [])


class InventoryTests(unittest.TestCase):
    """Every checked-in row says what it writes, when it passes or fails and what it waits for."""

    def test_rows_are_complete_and_match_this_checkout(self) -> None:
        rows = load(ROOT / "ci/gate-inventory-v1.json")
        names = [row["id"] for row in rows]
        self.assertEqual(len(names), len(set(names)))
        self.assertLessEqual(
            {f"CI-{number}" for number in range(14, 26)} | {"OS-31"},
            {name.removesuffix("-reference").removesuffix("-native") for name in names},
        )
        for row in rows:
            with self.subTest(row["id"]):
                for key in ("artifacts", "passes_when", "fails_when"):
                    self.assertTrue(row[key].strip())
                numbers = [row["issue"], *row["prerequisites"]]
                self.assertTrue(row["prerequisites"])
                self.assertTrue(all(type(number) is int and number > 0 for number in numbers))
                self.assertTrue((ROOT / row["implementation"]).is_file())
                workflow = yaml.load((ROOT / row["workflow"]).read_text(), Loader=yaml.BaseLoader)
                steps = workflow["jobs"][row["job"]]["steps"]
                self.assertIn(
                    (row["step"], row["command"]),
                    [(step_name(step), step.get("run")) for step in steps],
                )
