"""Controlled fixtures for scripts/check_test_entrypoints.py, plus the real repository."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_test_entrypoints import ROOT, check  # noqa: E402

WORKFLOW = """name: CPU validation
on:
  pull_request:
jobs:
  validate:
    steps:
      - run: ./scripts/validate
  lane:
    steps:
      - run: ./scripts/validate-extra
  required-cpu:
    if: always()
    needs: [validate, lane]
    steps:
      - run: 'true'
"""

VALIDATE = """#!/usr/bin/env bash
cargo test --workspace --locked --exclude beta
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_alpha.py -v
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p 'test_group_*.py' -v
"""

EXTRA = """#!/usr/bin/env bash
CARGO_PROFILE_RELEASE_DEBUG=0 cargo test --release --locked -p beta
PYTHONPATH=src uv run --locked python -m unittest tests.test_module -v
"""


class FixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.write(".github/workflows/cpu.yml", WORKFLOW)
        self.write("scripts/validate", VALIDATE)
        self.write("scripts/validate-extra", EXTRA)
        self.write("scripts/caller.py", 'PROFILES = {"main": ["./scripts/validate-main"]}\n')
        self.write(
            "scripts/validate-main", "python -m unittest discover -s tests -p test_slow.py\n"
        )
        self.write("Cargo.toml", '[workspace]\nmembers = ["crates/alpha", "crates/beta"]\n')
        for crate in ("alpha", "beta"):
            self.write(f"crates/{crate}/Cargo.toml", f'[package]\nname = "{crate}"\n')
        for test in ("alpha", "group_one", "group_two", "module", "slow"):
            self.write(f"tests/test_{test}.py", "import unittest\n")
        self.config: dict[str, Any] = {
            "version": 1,
            "entry_points": [
                {
                    "path": "scripts/validate",
                    "lane": "validate",
                    "gate": "pull-request",
                    "workflow": ".github/workflows/cpu.yml",
                    "job": "validate",
                    "aggregate": "required-cpu",
                },
                {
                    "path": "scripts/validate-extra",
                    "lane": "lane",
                    "gate": "pull-request",
                    "workflow": ".github/workflows/cpu.yml",
                    "job": "lane",
                    "aggregate": "required-cpu",
                },
                {
                    "path": "scripts/validate-main",
                    "lane": "main",
                    "gate": "main-push",
                    "via": "scripts/caller.py",
                },
            ],
            "main_only": {"test_slow.py": "Needs a main-only dependency."},
        }
        self.save()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def save(self) -> None:
        self.write("ci/test-entrypoints-v1.json", json.dumps(self.config))

    def errors(self) -> list[str]:
        return check(self.root)[0]

    def test_fixture_is_complete(self) -> None:
        errors, coverage = check(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(coverage.tests["test_module.py"], {"lane:pull-request"})
        self.assertEqual(coverage.tests["test_group_two.py"], {"validate:pull-request"})
        self.assertEqual(coverage.rust["beta"], {"lane:pull-request"})

    def test_orphaned_mandatory_test_fails(self) -> None:
        self.write("tests/test_orphan.py", "import unittest\n")
        self.assertEqual(
            self.errors(), ["orphaned-mandatory-test: tests/test_orphan.py (no entry point)"]
        )

    def test_main_only_lane_does_not_cover_a_mandatory_test(self) -> None:
        del self.config["main_only"]["test_slow.py"]
        self.save()
        self.assertEqual(
            self.errors(),
            ["orphaned-mandatory-test: tests/test_slow.py (main:main-push)"],
        )

    def test_stale_and_missing_main_only_entries_fail(self) -> None:
        self.config["main_only"]["test_alpha.py"] = "Not true any more."
        self.config["main_only"]["test_gone.py"] = "Deleted file."
        self.save()
        self.assertEqual(
            self.errors(),
            [
                "stale-main-only-entry: tests/test_alpha.py",
                "main-only-entry-missing: tests/test_gone.py",
            ],
        )

    def test_entry_point_must_really_be_invoked_and_aggregated(self) -> None:
        # A lane that the workflow no longer runs covers nothing.
        self.write(".github/workflows/cpu.yml", WORKFLOW.replace("validate-extra", "other"))
        errors = self.errors()
        self.assertIn(
            "entry-point-not-invoked: scripts/validate-extra by .github/workflows/cpu.yml job lane",
            errors,
        )
        self.assertIn("orphaned-mandatory-test: tests/test_module.py (no entry point)", errors)
        self.assertIn("orphaned-rust-package: beta", errors)
        # A job outside the aggregate does not gate a merge.
        self.write(".github/workflows/cpu.yml", WORKFLOW.replace("[validate, lane]", "[validate]"))
        self.assertEqual(
            self.errors(),
            ["entry-point-not-aggregated: .github/workflows/cpu.yml job lane not in required-cpu"],
        )

    def test_conditional_or_ignored_step_is_not_coverage(self) -> None:
        for condition in ["if: github.event_name == 'push'", "continue-on-error: true"]:
            with self.subTest(condition=condition):
                self.write(
                    ".github/workflows/cpu.yml",
                    WORKFLOW.replace(
                        "      - run: ./scripts/validate-extra\n",
                        f"      - run: ./scripts/validate-extra\n        {condition}\n",
                    ),
                )
                self.assertIn(
                    "entry-point-not-invoked: scripts/validate-extra by"
                    " .github/workflows/cpu.yml job lane",
                    self.errors(),
                )

    def test_script_prefix_is_not_an_invocation(self) -> None:
        # ./scripts/validate-extra must not count as running ./scripts/validate.
        self.write(".github/workflows/cpu.yml", WORKFLOW.replace("./scripts/validate\n", "true\n"))
        self.assertIn(
            "entry-point-not-invoked: scripts/validate by .github/workflows/cpu.yml job validate",
            self.errors(),
        )

    def test_commented_out_test_line_is_not_coverage(self) -> None:
        self.write(
            "scripts/validate",
            VALIDATE.replace("PYTHONPATH=src uv run", "# PYTHONPATH=src uv run", 1),
        )
        self.assertEqual(
            self.errors(), ["orphaned-mandatory-test: tests/test_alpha.py (no entry point)"]
        )


class RepositoryTests(unittest.TestCase):
    def test_every_test_runs_in_a_ci_entry_point(self) -> None:
        errors, coverage = check(ROOT)
        self.assertEqual(errors, [])
        self.assertIn("test_test_entrypoints.py", coverage.tests)


if __name__ == "__main__":
    unittest.main()
