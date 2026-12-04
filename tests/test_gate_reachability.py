"""Local Git histories exercise reachability independently of hosted credentials."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from fzkml_ci.gate_reachability import inspect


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

            def row(revision: str, observations: list[dict[str, object]]) -> dict[str, object]:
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
            receipt.update(checkout_commit=invoked, event="push", step_conclusion="skipped")
            self.assertEqual(row(invoked, [receipt])["execution"], "unsuccessful")
            receipt["step_conclusion"] = "success"
            self.assertEqual(row(invoked, [receipt])["execution"], "successful")
