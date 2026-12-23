"""The CPU lanes keep ./scripts/validate's coverage, and failures are reported plainly.

./scripts/validate runs every lane locally. CI's validate job skips the lanes that
another required job runs; these tests keep each skipped lane running somewhere that
gates a merge, check the required-cpu aggregate for every job result, and check
the timing harness's first-failure report.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
LANES = {"governance", "registry", "release"}
JOBS = {"validate": "FOUNDATION", "proof": "PROOF", "conformance": "CONFORMANCE"}
JOBS["registry"] = "REGISTRY"


def workflow(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.load(
        (ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader
    )
    return loaded


def commands(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines()]
    return [line for line in lines if line and not line.startswith(("#", "set ", "cd ", "source "))]


class LaneCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cpu = workflow("cpu.yml")
        self.validate = (ROOT / "scripts/validate").read_text()

    def test_validate_job_skips_only_lanes_that_other_jobs_run(self) -> None:
        (step,) = [
            s for s in self.cpu["jobs"]["validate"]["steps"] if s.get("run") == "./scripts/validate"
        ]
        skipped = set(step["env"]["FZKML_VALIDATE_SKIP"].split())
        self.assertEqual(skipped, LANES)
        needs = set(self.cpu["jobs"]["required-cpu"]["needs"])
        self.assertEqual(needs, set(JOBS))
        for lane in skipped - {"governance"}:
            runners = [
                (name, step)
                for name, job in self.cpu["jobs"].items()
                for step in job["steps"]
                if step.get("run") == f"./scripts/validate-{lane}"
            ]
            self.assertEqual(len(runners), 1, lane)
            ((name, step),) = runners
            self.assertIn(name, needs - {"validate"})
            self.assertNotIn("if", step)
            self.assertNotIn("continue-on-error", step)
        self.assertEqual(
            [s.get("run") for s in self.cpu["jobs"]["proof"]["steps"]].count(
                "./scripts/validate-aggregation"
            ),
            1,
        )
        for job in self.cpu["jobs"].values():
            self.assertNotIn("continue-on-error", job)

    def test_governance_lane_matches_the_required_governance_job(self) -> None:
        governance = workflow("governance.yml")
        self.assertEqual(set(governance["on"]), {"pull_request", "push"})
        job = governance["jobs"]["governance"]
        self.assertNotIn("if", job)
        run = "\n".join(s["run"] for s in job["steps"] if "run" in s)
        workflow_commands = {line.removeprefix("PYTHONPATH=src ") for line in commands(run)}
        lane = (ROOT / "scripts/validate-governance").read_text()
        for command in commands(lane):
            self.assertIn(command.removeprefix("PYTHONPATH=src "), workflow_commands)

    def test_every_lane_has_one_script_and_one_call(self) -> None:
        calls = re.findall(r"^lane (\w+)$", self.validate, flags=re.M)
        self.assertEqual(sorted(calls), sorted(LANES))
        allowed = re.search(r"case \$skipped in ([^)]*)\)", self.validate)
        assert allowed is not None
        self.assertEqual({word.strip() for word in allowed.group(1).split("|")}, LANES)
        for lane in LANES:
            path = ROOT / f"scripts/validate-{lane}"
            self.assertTrue(os.access(path, os.X_OK), path)
            self.assertIn("source scripts/validate-timing", path.read_text())

    def test_unknown_lane_name_is_refused(self) -> None:
        result = subprocess.run(
            [str(ROOT / "scripts/validate")],
            env={**os.environ, "FZKML_VALIDATE_SKIP": "release relase", "GITHUB_STEP_SUMMARY": ""},
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown-validate-lane: relase", result.stderr)

    def test_debug_tests_keep_debug_assertions_and_overflow_checks(self) -> None:
        # Level 1 optimizes code generation only; the dev profile keeps both checks on.
        (line,) = [line for line in self.validate.splitlines() if " cargo test " in f" {line} "]
        self.assertEqual(
            line,
            "CARGO_PROFILE_DEV_OPT_LEVEL=1 cargo test --workspace --locked --exclude fzkml-run",
        )
        self.assertNotIn("[profile", (ROOT / "Cargo.toml").read_text())
        self.assertFalse((ROOT / ".cargo").exists())


class AggregateTests(unittest.TestCase):
    def setUp(self) -> None:
        job = workflow("cpu.yml")["jobs"]["required-cpu"]
        self.assertEqual(job["if"], "always()")
        (self.step,) = job["steps"]
        self.assertEqual(set(self.step["env"]), set(JOBS.values()))

    def aggregate(self, results: dict[str, str]) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            env = {"PATH": "/usr/bin:/bin", "GITHUB_STEP_SUMMARY": str(summary)}
            env |= {JOBS[job]: value for job, value in results.items()}
            # GitHub runs a run step with bash -e.
            result = subprocess.run(
                ["bash", "-e", "-c", self.step["run"]], env=env, capture_output=True, text=True
            )
            return result.returncode, result.stderr, summary.read_text()

    def test_all_success_passes_and_lists_every_job(self) -> None:
        status, stderr, summary = self.aggregate({job: "success" for job in JOBS})
        self.assertEqual((status, stderr), (0, ""))
        for job in JOBS:
            self.assertIn(f"| {job} | success |", summary)

    def test_each_non_success_result_fails_and_is_named(self) -> None:
        for job in JOBS:
            for value in ["failure", "cancelled", "skipped", ""]:
                with self.subTest(job=job, result=value):
                    results = {other: "success" for other in JOBS} | {job: value}
                    status, stderr, summary = self.aggregate(results)
                    self.assertEqual(status, 1)
                    shown = value or "missing"
                    self.assertEqual(stderr, f"required-cpu: job {job} did not succeed: {shown}\n")
                    self.assertIn(f"| {job} | {shown} |", summary)

    def test_every_failed_job_is_named_not_only_the_first(self) -> None:
        status, stderr, _ = self.aggregate(
            {
                "validate": "failure",
                "proof": "cancelled",
                "conformance": "success",
                "registry": "skipped",
            }
        )
        self.assertEqual(status, 1)
        self.assertEqual(
            stderr.splitlines(),
            [
                "required-cpu: job validate did not succeed: failure",
                "required-cpu: job proof did not succeed: cancelled",
                "required-cpu: job registry did not succeed: skipped",
            ],
        )

    def test_unset_results_fail(self) -> None:
        status, _, _ = self.aggregate({})
        self.assertEqual(status, 1)


class TimingTests(unittest.TestCase):
    def run_script(self, body: str, **env: str) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "lane"
            summary = Path(temporary) / "summary.md"
            summary.write_text("earlier step output\n")
            script.write_text(
                "#!/usr/bin/env bash\nset -euo pipefail\n"
                f"source {ROOT / 'scripts/validate-timing'}\n{body}"
            )
            script.chmod(0o755)
            result = subprocess.run(
                [str(script)],
                env={**os.environ, **env, "GITHUB_STEP_SUMMARY": str(summary)},
                capture_output=True,
                text=True,
                timeout=60,
            )
            return result.returncode, result.stderr, summary.read_text()

    def test_success_reports_duration_and_slowest_commands(self) -> None:
        status, stderr, summary = self.run_script("true\nsleep 0.3\ntrue\n")
        self.assertEqual(status, 0)
        # The report appends, so earlier output in the same step summary is kept.
        self.assertTrue(summary.startswith("earlier step output\n### scripts/lane\n"))
        self.assertRegex(stderr, r"^scripts/lane: passed in \d+\.\ds\n$")
        rows = [line for line in summary.splitlines() if line.startswith("| ") and "`" in line]
        self.assertEqual(rows[0].split("|")[2:4], [" 5 ", " `sleep 0.3` "])

    def test_many_commands_do_not_turn_a_pass_into_a_failure(self) -> None:
        # More rows than a pipe holds: a reader that stops after twelve kills `sort`.
        status, stderr, summary = self.run_script(
            f"for i in {{1..1500}}; do true {'x' * 100}; done\n"
        )
        self.assertEqual(status, 0, stderr[-500:])
        rows = [line for line in summary.splitlines() if line.startswith("| ") and "`" in line]
        self.assertEqual(len(rows), 12)

    def test_first_failing_command_is_named(self) -> None:
        status, stderr, summary = self.run_script(
            'echo start\ntrue\n(exit 7) || test "$TOKEN" = other\necho never\n', TOKEN="hunter2"
        )
        self.assertEqual(status, 1)
        self.assertIn('first failure: line 6 exited 1: test "$TOKEN" = other', stderr)
        self.assertNotIn("never", stderr + summary)
        self.assertIn("FAILED after", summary)
        # Command text is printed before expansion, so values never appear.
        self.assertNotIn("hunter2", stderr + summary)

    def test_exit_without_error_trap_names_the_last_command(self) -> None:
        status, stderr, _ = self.run_script("fail() { exit 3; }\ntrue\nfail\n")
        self.assertEqual(status, 3)
        self.assertIn("first failure: line 6 exited 3: fail", stderr)

    def test_nested_reports_on_a_shared_log_keep_both_tables(self) -> None:
        # Without a step summary both reports go to the inherited stderr; a lane
        # called from ./scripts/validate must not overwrite its parent's report.
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = f"source {ROOT / 'scripts/validate-timing'}\n"
            (directory / "child").write_text(
                f"#!/usr/bin/env bash\nset -euo pipefail\n{source}sleep 0.1\n"
            )
            (directory / "parent").write_text(
                f"#!/usr/bin/env bash\nset -euo pipefail\n{source}{directory / 'child'}\ntrue\n"
            )
            for name in ("child", "parent"):
                (directory / name).chmod(0o755)
            log = directory / "log"
            env = {k: v for k, v in os.environ.items() if k != "GITHUB_STEP_SUMMARY"}
            with log.open("w") as handle:
                status = subprocess.run(
                    [str(directory / "parent")], env=env, stdout=handle, stderr=handle
                ).returncode
            self.assertEqual(status, 0)
            text = log.read_text()
            child, parent = text.split("### scripts/parent\n")
            self.assertIn("### scripts/child\n", child)
            self.assertIn("`sleep 0.1`", child)
            self.assertIn(f"`{directory / 'child'}`", parent)
            self.assertNotIn("sleep", parent)
            self.assertNotIn("__fzkml", text)


if __name__ == "__main__":
    unittest.main()
