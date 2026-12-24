"""CI-16/CI-17 native execution check and the CI-20 matrix consumer (#111, #112, #115)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fzkml_ci import matrix, native_cases
from fzkml_ci.validate import ROOT, Invalid, load
from specifications.ci_assurance.planner import matrix_digest

HEAD = "1" * 40
PASS = [sys.executable, "-c", "pass"]
FAIL = [sys.executable, "-c", "raise SystemExit(3)"]


class NativeCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load(ROOT / native_cases.CASES)
        self.names = [n for case in self.config["cases"] for n in case["tests"]]
        self.log = "".join(f"test {name} ... ok\n" for name in self.names)

    def test_every_named_test_must_run_and_pass_once(self) -> None:
        result = native_cases.check(self.config, self.log)
        self.assertEqual((result["outcome"], result["tests"]), ("successful", len(self.names)))
        name = self.names[0]
        line = f"test {name} ... ok\n"
        for text, code in [
            (self.log.replace(line, ""), "native-test-not-run"),
            (self.log.replace(line, f"test {name} ... ignored\n"), "native-test-not-ok"),
            (self.log.replace(line, f"test {name} ... FAILED\n"), "native-test-not-ok"),
            (self.log + line, "native-test-not-ok"),
            ("", "native-test-not-run"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                native_cases.check(self.config, text)

    def test_fault_coverage_cannot_shrink(self) -> None:
        for index in range(len(self.config["cases"])):
            config = copy.deepcopy(self.config)
            del config["cases"][index]
            with self.assertRaisesRegex(Invalid, "native-fault-coverage"):
                native_cases.check(config, self.log)
        config = copy.deepcopy(self.config)
        config["cases"][0]["tests"] = []
        with self.assertRaisesRegex(Invalid, "native-case-without-tests"):
            native_cases.check(config, self.log)

    def test_named_functions_exist_in_the_crates(self) -> None:
        source = "\n".join(
            path.read_text(encoding="utf-8")
            for crate in ("fzkml-core", "fzkml-run")
            for path in (ROOT / "crates" / crate).rglob("*.rs")
        )
        for name in self.names:
            with self.subTest(name=name):
                self.assertRegex(source, rf"fn {re.escape(name.split('::')[-1])}\(")

    def test_contract_interfaces_match_the_files_they_pin(self) -> None:
        contracts = load(ROOT / "specifications/ci_assurance/contracts-v1.json")
        for pin in contracts["dependency_interfaces"]:
            with self.subTest(path=pin["path"]):
                data = (ROOT / pin["path"]).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), pin["sha256"])

    def test_runner_saves_and_checks_its_own_output(self) -> None:
        script = (ROOT / self.config["runner"]).read_text()
        self.assertIn("set -euo pipefail", script)
        self.assertLess(script.index("cargo test"), script.index("fzkml_ci.native_cases"))


class MatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.journal = Path(temporary.name) / "journal.json"
        self.config = load(matrix.MATRIX)
        head = patch.object(matrix, "clean_head", return_value=HEAD)
        head.start()
        self.addCleanup(head.stop)

    def execute(self, command: Any, config: Any = None) -> dict[str, Any]:
        config = config or self.config
        return matrix.execute(config, matrix.build_plan(config), self.journal, command)

    def statuses(self) -> list[list[str]]:
        return [[a["status"] for a in job["attempts"]] for job in load(self.journal)["jobs"]]

    def test_real_worker_runs_every_reviewed_cell(self) -> None:
        bound = matrix.build_plan(self.config)
        self.assertEqual((bound["mode"], bound["approval"]), ("synthetic-test-only", None))
        state = matrix.execute(self.config, bound, self.journal)
        self.assertEqual(state["outcome"], "successful")
        counts = matrix.check_run(self.config, bound, load(self.journal))
        self.assertEqual((counts["jobs"], counts["completed"], counts["not-needed"]), (4, 4, 4))
        with self.assertRaisesRegex(Invalid, "matrix-journal-exists"):
            matrix.execute(self.config, bound, self.journal)

    def test_plan_is_bound_to_source_matrix_and_authorization(self) -> None:
        bound = matrix.build_plan(self.config)
        matrix.revalidate(self.config, bound)

        def rehash(value: dict[str, Any]) -> dict[str, Any]:
            body = {k: v for k, v in value.items() if k != "plan_digest"}
            return {**body, "plan_digest": matrix.digest(body)}

        bad = copy.deepcopy(bound)
        bad["plan"]["rows"].append(bad["plan"]["rows"][0])
        with self.assertRaisesRegex(Invalid, "matrix-plan-digest"):
            matrix.revalidate(self.config, bad)
        with self.assertRaisesRegex(ValueError, "not-bound-to-reviewed-matrix"):
            matrix.revalidate(self.config, rehash(bad))
        with self.assertRaisesRegex(Invalid, "matrix-plan-authorization"):
            matrix.revalidate(self.config, rehash(dict(bound, mode="approved")))
        with self.assertRaisesRegex(Invalid, "matrix-plan-source-drift"):
            matrix.revalidate(self.config, rehash(dict(bound, source_commit="2" * 40)))
        with self.assertRaisesRegex(Invalid, "matrix-plan-fields"):
            matrix.revalidate(self.config, dict(bound, extra=1))
        # Execution refuses before it starts anything.
        with self.assertRaises(Invalid):
            matrix.execute(self.config, bad, self.journal, lambda row: PASS)
        self.assertFalse(self.journal.exists())

    def test_failures_and_timeouts_are_kept_and_retried_within_the_plan(self) -> None:
        calls: list[dict[str, str]] = []

        def flaky(row: dict[str, str]) -> list[str]:
            calls.append(row)
            return FAIL if len(calls) == 1 else PASS

        self.assertEqual(self.execute(flaky)["outcome"], "successful")
        self.assertEqual(self.statuses()[0], ["failed", "completed"])
        self.journal.unlink()
        state = self.execute(lambda row: FAIL)
        self.assertEqual(state["outcome"], "failed")
        self.assertEqual(self.statuses(), [["failed", "failed"]] * 4)
        bound = matrix.build_plan(self.config)
        with self.assertRaisesRegex(Invalid, "matrix-run-not-successful"):
            matrix.check_run(self.config, bound, state)
        resources = {"timeout_seconds": 60, "cpus": 1, "ram_mib": 2048, "disk_mib": 1024}
        sleep = [sys.executable, "-c", "import time; time.sleep(30)"]
        self.assertEqual(matrix.attempt(sleep, 0.5, resources), "timed-out")

    def test_attempt_enforces_memory_and_file_size(self) -> None:
        resources = {"timeout_seconds": 60, "cpus": 1, "ram_mib": 512, "disk_mib": 1}
        memory = [sys.executable, "-c", "bytearray(600 * 1024 * 1024)"]
        self.assertEqual(matrix.attempt(memory, 30, resources), "failed")
        target = str(self.journal.with_name("large"))
        disk = [sys.executable, "-c", f"open({target!r}, 'wb').write(bytes(2 * 1024 * 1024))"]
        self.assertEqual(matrix.attempt(disk, 30, resources), "failed")
        self.assertEqual(matrix.attempt(PASS, 30, resources), "completed")

    def test_total_budget_stops_the_run_and_accounts_for_every_job(self) -> None:
        with patch("fzkml_ci.matrix.time.monotonic", side_effect=[0.0, 1.0, 1.0, 2.0] + [9e9] * 50):
            with patch.object(matrix, "attempt", return_value="completed"):
                state = self.execute(lambda row: PASS)
        self.assertEqual(state["outcome"], "budget-exhausted")
        self.assertEqual(
            self.statuses(),
            [["completed", "not-needed"]] + [["budget-exhausted", "budget-exhausted"]] * 3,
        )

    def test_cancellation_is_recorded_and_never_successful(self) -> None:
        sleep = [sys.executable, "-c", "import time; time.sleep(30)"]
        timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
        timer.start()
        self.addCleanup(timer.cancel)
        state = self.execute(lambda row: sleep)
        self.assertEqual(state["outcome"], "cancelled")
        self.assertEqual(self.statuses(), [["cancelled", "cancelled"]] * 4)

    def test_edited_or_partial_journals_are_refused(self) -> None:
        bound = matrix.build_plan(self.config)
        good = self.execute(lambda row: PASS)
        matrix.check_run(self.config, bound, good)

        def job(state: dict[str, Any]) -> list[dict[str, Any]]:
            attempts: list[dict[str, Any]] = state["jobs"][0]["attempts"]
            return attempts

        def drop(state: dict[str, Any]) -> None:
            state["jobs"].pop()

        def interrupted(state: dict[str, Any]) -> None:
            job(state)[0]["status"] = "running"

        def unknown(state: dict[str, Any]) -> None:
            job(state)[0]["status"] = "skipped"

        def hidden(state: dict[str, Any]) -> None:
            job(state).pop()

        def relabelled(state: dict[str, Any]) -> None:
            job(state)[0]["status"] = "failed"

        def other_plan(state: dict[str, Any]) -> None:
            state["plan_digest"] = "0" * 64

        for change, code in [
            (drop, "matrix-run-jobs"),
            (interrupted, "matrix-run-incomplete"),
            (unknown, "matrix-run-incomplete"),
            (hidden, "matrix-run-attempts"),
            (relabelled, "matrix-run-attempt-order"),
            (other_plan, "matrix-run-plan-binding"),
        ]:
            bad = copy.deepcopy(good)
            change(bad)
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                matrix.check_run(self.config, bound, bad)

    def test_any_other_matrix_needs_an_approval(self) -> None:
        other = copy.deepcopy(self.config)
        other["axes"]["seed"] = ["s7", "s8"]
        with patch.object(matrix, "approval", side_effect=Invalid("matrix-human-approval-missing")):
            with self.assertRaisesRegex(Invalid, "human-approval-missing"):
                matrix.build_plan(other)


class ApprovalTests(unittest.TestCase):
    """Approvals are read from a commit in the default branch's history, never from disk."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.digest = matrix_digest(load(matrix.MATRIX))
        root = patch.object(matrix, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "fixture")
        self.main = self.commit([])

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def row(self, **changes: str) -> dict[str, str]:
        return {
            "matrix_digest": self.digest,
            "reviewer": "synthetic test reviewer",
            "date": "2026-12-23",
            "scope": "synthetic test",
            "evidence_url": "https://github.com/FZKML/fzkml/issues/115",
            **changes,
        }

    def save(self, rows: list[dict[str, str]]) -> None:
        path = self.root / matrix.APPROVALS
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"version": 1, "approvals": rows}))

    def commit(self, rows: list[dict[str, str]]) -> str:
        self.save(rows)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_only_a_merged_approval_counts(self) -> None:
        with self.assertRaisesRegex(Invalid, "human-approval-missing"):
            matrix.approval(self.digest, self.main, "main")
        # A working-tree edit is ignored.
        self.save([self.row()])
        with self.assertRaisesRegex(Invalid, "human-approval-missing"):
            matrix.approval(self.digest, self.main, "main")
        # So is an approval that exists only on an unmerged branch.
        self.git("checkout", "-q", "-b", "proposal")
        proposed = self.commit([self.row()])
        with self.assertRaisesRegex(Invalid, "not-on-default-branch"):
            matrix.approval(self.digest, proposed, "main")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--ff-only", "proposal")
        self.assertEqual(matrix.approval(self.digest, proposed, "main"), self.row())
        with self.assertRaisesRegex(Invalid, "human-approval-missing"):
            matrix.approval("0" * 64, proposed, "main")

    def test_malformed_or_duplicate_approvals_are_refused(self) -> None:
        for rows, code in [
            ([self.row(reviewer=" ")], "matrix-approval-fields"),
            ([self.row(evidence_url="https://example.invalid/")], "matrix-approval-fields"),
            ([self.row(date="soon")], "matrix-approval-fields"),
            ([self.row(), self.row()], "human-approval-missing"),
        ]:
            revision = self.commit(rows)
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                matrix.approval(self.digest, revision, "main")

    def test_repository_has_no_approval(self) -> None:
        self.assertEqual(load(ROOT / matrix.APPROVALS), {"version": 1, "approvals": []})


if __name__ == "__main__":
    unittest.main()
