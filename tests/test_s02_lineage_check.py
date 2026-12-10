"""#117/#98: bounded lineage check with join fixtures and a deliberately wrong snapshot."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from python.fzkml_math.data_lineage import ORGS
from python.fzkml_math.join_exhaustive import ALIASES, POLICY, join, rows_for
from python.fzkml_math.lineage_check import (
    CHECK_FIXTURE,
    RESULT_SCHEMA,
    RETAINED_FAILURE,
    run,
    seed_fixture,
)
from python.fzkml_math.snapshot_replay import ROOT, sha

COMMAND = [sys.executable, str(ROOT / "scripts/s02_lineage_check.py")]


def fixture() -> dict[str, Any]:
    value: dict[str, Any] = json.loads((ROOT / CHECK_FIXTURE).read_text())
    return value


def schema_valid(report: dict[str, Any]) -> bool:
    schema = json.loads((ROOT / RESULT_SCHEMA).read_text())
    return bool(Draft202012Validator(schema).is_valid(report))


def invoke(*args: str, fixture_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "result.json"
        extra = ["--fixture", str(fixture_path)] if fixture_path else []
        code = subprocess.run(
            [*COMMAND, *extra, *args, "--output", str(out)],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'src'}"},
            capture_output=True,
            timeout=60,
            check=False,
        ).returncode
        report: dict[str, Any] = json.loads(out.read_text())
    return code, report


class LineageCheck(unittest.TestCase):
    def test_committed_fixture_is_regenerated_from_the_pinned_inputs(self) -> None:
        self.assertEqual(fixture(), seed_fixture())

    def test_honest_claim_passes_with_join_multiplicity_and_entity_bounds(self) -> None:
        code, report = invoke()
        self.assertEqual((code, report["status"], report["failures"]), (0, "passed", []))
        self.assertTrue(schema_valid(report))
        checks = report["checks"]
        join = checks["join"]
        self.assertEqual(join["states_per_context"], 343)
        self.assertEqual(join["missing_organization_states_per_context"], 127)
        # Duplicate keys: 2*3*1 raw join tuples for one entity, capped at 2 with 4 dropped.
        self.assertEqual(
            join["multiplicity"]["2x3x1"], {"raw": 6, "cap": 2, "dropped": 4, "output": "3/4"}
        )
        self.assertEqual(join["multiplicity"]["2x3x0"]["output"], "0")
        for bound in join["entity_bounds"]:
            self.assertEqual((bound["max_add_remove"], bound["add_remove_bound"]), ("3/4", "3/4"))
            self.assertEqual((bound["max_replacement"], bound["replacement_bound"]), ("3/2", "3/2"))
        self.assertEqual(join["rejections"]["same-source-row-id"], "duplicate-source-row-identity")
        self.assertEqual(checks["replay_heads"], fixture()["claims"]["honest"]["heads"])

    def test_deliberately_wrong_snapshots_fail_and_never_report_passed(self) -> None:
        for claim, reason in fixture()["expected_failures"].items():
            with self.subTest(claim=claim):
                code, report = invoke("--claim", claim)
                self.assertEqual(code, 1)
                self.assertEqual(report["status"], "failed")
                self.assertIsNone(report["checks"])
                self.assertEqual(report["failures"], [{"kind": "ValueError", "message": reason}])
                self.assertEqual(report["expected_failure"], reason)
                self.assertTrue(schema_valid(report))

    def test_input_and_claim_mutations_are_refused(self) -> None:
        base = fixture()
        cases: dict[str, Callable[[dict[str, Any]], None]] = {
            "pinned-input-drift:join": lambda f: f["inputs"]["join"].update(sha256="0" * 64),
            "pinned-input-drift:replay": lambda f: f["inputs"]["replay"].update(sha256="0" * 64),
            "claimed-stream-head-mismatch:correction-before-late-arrival": lambda f: f["claims"][
                "honest"
            ]["heads"].update({"correction-before-late-arrival": "0" * 64}),
            "claimed-stream-case-inventory": lambda f: f["claims"]["honest"]["heads"].update(
                {"extra": "0" * 64}
            ),
            "lineage-check-fixture-or-claim": lambda f: f.update(schema_version="v0"),
        }
        for reason, mutate in cases.items():
            with self.subTest(reason=reason):
                mutated = copy.deepcopy(base)
                mutate(mutated)
                with self.assertRaisesRegex(ValueError, f"^{reason}$"):
                    run(mutated, "honest")

    def test_runner_refuses_to_reuse_an_output(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "exists.json"
            out.write_text("{}")
            process = subprocess.run(
                [*COMMAND, "--output", str(out)],
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'src'}"},
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(process.returncode, 2)
            self.assertEqual(out.read_text(), "{}")

    def test_retained_wrong_snapshot_result_matches_the_current_fixture(self) -> None:
        retained: dict[str, Any] = json.loads((ROOT / RETAINED_FAILURE).read_text())
        self.assertTrue(schema_valid(retained))
        self.assertEqual(retained["status"], "failed")
        self.assertEqual(retained["claim"], "wrong-schema-snapshot")
        self.assertEqual(retained["fixture"]["sha256"], sha(ROOT / CHECK_FIXTURE))
        self.assertEqual(
            retained["failures"][0]["message"],
            fixture()["expected_failures"]["wrong-schema-snapshot"],
        )
        self.assertFalse(retained["source"]["dirty"])


class CrossPartitionDuplication(unittest.TestCase):
    """#98: the join deduplicates on (organization, row id), not on row id alone."""

    def test_copy_in_another_partition_is_a_new_row_bounded_by_the_entity_cap(self) -> None:
        rows = rows_for(((1,), (1,), (1,)))
        base = F(join(rows)["public_output"]["value"])
        # The same row id copied into organization B's partition (B's alias of the person).
        copy = replace(rows[0], org=ORGS[1], entity=ALIASES[1])
        one = join((*rows, copy), operator=True)
        copies = tuple(replace(copy, id=f"{copy.id}-{k}") for k in range(3))
        many = join((*rows, *copies), operator=True)
        self.assertEqual(base, F(3, 8))
        diagnostics = one["privileged_synthetic_diagnostics"]
        self.assertEqual(
            (diagnostics["matched_pairs"]["synthetic:p0"], diagnostics["dropped_by_cap"]), (2, 0)
        )
        self.assertEqual(F(one["public_output"]["value"]), F(3, 4))
        diagnostics = many["privileged_synthetic_diagnostics"]
        self.assertEqual(
            (diagnostics["matched_pairs"]["synthetic:p0"], diagnostics["dropped_by_cap"]), (4, 2)
        )
        self.assertEqual(F(many["public_output"]["value"]), F(3, 4))
        bound = POLICY.sensitivity("add-remove-entity")
        for result in (one, many):
            self.assertLessEqual(abs(F(result["public_output"]["value"]) - base), bound)
        # Within one partition the same id is still refused.
        with self.assertRaisesRegex(ValueError, "duplicate-source-row-identity"):
            join((*rows, rows[0]))


if __name__ == "__main__":
    unittest.main()
