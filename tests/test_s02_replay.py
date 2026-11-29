"""Snapshot replay invariants, adversarial mutations and honest exit modes."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError

from python.fzkml_math.snapshot_replay import (
    FIXTURE,
    RESULT_SCHEMA,
    ROOT,
    load_fixture,
    replay,
)


class SnapshotReplayTests(unittest.TestCase):
    def test_repeat_and_reordered_delivery_bind_exact_expected_snapshots(self) -> None:
        fixture = load_fixture(ROOT / FIXTURE)
        first, second = replay(fixture), replay(fixture)
        self.assertEqual(first, second)
        canonical, retries, reordered, corrected_first = first
        historical = json.loads((ROOT / "evidence/s02/data-local-v1/run.json").read_text())
        self.assertEqual(
            [
                (s["payload"]["snapshot"], s["payload"]["count"], s["payload"]["sum_mm"])
                for s in canonical["snapshots"]
            ],
            [(s["snapshot"], s["count"], s["sum_mm"]) for s in historical["stream"]["rounds"]],
        )
        for r in first:
            self.assertEqual([s["payload"]["sum_mm"] for s in r["snapshots"]], [30, 60, 90, 70])
            self.assertEqual(r["final"]["accepted_event_versions"], 5)
            self.assertEqual(r["final"]["accounted_release_count"], 4)
            self.assertEqual(r["final"]["observer_ledger"]["events"], 4)
            self.assertTrue(r["final"]["observer_ledger"]["unprotected_transcript"])
            self.assertEqual(r["redeliveries"][0], r["snapshots"][0]["payload"])
            self.assertEqual(r["correction_delay_ticks"], 18)
        for r in (retries, reordered):
            self.assertEqual(r["snapshots"], canonical["snapshots"])
            self.assertEqual(r["final"], canonical["final"])
        self.assertEqual(
            [s["payload"]["count"] for s in corrected_first["snapshots"]], [2, 2, 3, 2]
        )
        self.assertEqual(
            corrected_first["snapshots"][-1]["source_snapshot"],
            canonical["snapshots"][-1]["source_snapshot"],
        )
        self.assertNotEqual(corrected_first["final"]["head"], canonical["final"]["head"])
        self.assertNotEqual(
            corrected_first["final"]["observer_ledger"]["root"],
            canonical["final"]["observer_ledger"]["root"],
        )
        errors = [o["error"] for o in reordered["outcomes"] if "error" in o]
        self.assertIn("missing-event-parent", errors)

    def test_committed_source_unit_split_dag_and_expected_output_mutations_fail(self) -> None:
        original = load_fixture(ROOT / FIXTURE)
        for mutation in ("row", "unit", "split", "dag", "expected", "duplicate-case"):
            f = copy.deepcopy(original)
            if mutation in ("row", "unit", "split"):
                key, value = {
                    "row": ("value", 2),
                    "unit": ("unit", "mm"),
                    "split": ("split", "holdout"),
                }[mutation]
                f["initial"]["parts"][0]["rows"][0][key] = value
            elif mutation == "dag":
                f["initial"]["snapshot"]["manifest"]["dag"].pop(1)
            elif mutation == "expected":
                f["cases"][0]["expected"]["snapshots"][1]["payload"]["sum_mm"] += 1
            else:
                f["cases"][1] = f["cases"][0]
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                replay(f)

    def test_cli_schema_valid_success_failure_and_unsupported_never_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = json.loads((ROOT / FIXTURE).read_text())
            broken["cases"][0]["expected"]["snapshots"][0]["payload"]["sum_mm"] = 999
            wrong = root / "mutated.json"
            wrong.write_text(json.dumps(broken))
            for name, extra, code in (
                ("passed", [], 0),
                ("failed", ["--fixture", str(wrong)], 1),
                ("unsupported", ["--require-real-proof"], 2),
            ):
                path = root / (name + ".json")
                proc = subprocess.run(
                    [
                        sys.executable,
                        "scripts/replay_s02_snapshot.py",
                        "--output",
                        str(path),
                        *extra,
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, code, proc.stderr.decode())
                report = json.loads(path.read_text())
                Draft202012Validator(json.loads((ROOT / RESULT_SCHEMA).read_text())).validate(
                    report
                )
                self.assertEqual(report["status"], name)
                self.assertFalse(report["DP_guarantee"])
                self.assertEqual(report["proof_status"], "not-run")
                if code:
                    self.assertTrue(report["failures"])
                else:
                    self.assertEqual(len(report["outcomes"]), 4)

    def test_schema_rejects_unknown_actions_and_false_assurance(self) -> None:
        f = json.loads((ROOT / FIXTURE).read_text())
        f["cases"][0]["operations"][0]["op"] = "ignore-correction"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            path.write_text(json.dumps(f))
            with self.assertRaises(ValidationError):
                load_fixture(path)
        # False assurance must fail even before checking detailed outcomes.
        schema = json.loads((ROOT / RESULT_SCHEMA).read_text())
        self.assertFalse(
            Draft202012Validator(schema["properties"]["proof_status"]).is_valid("verified")
        )
        self.assertFalse(Draft202012Validator(schema["properties"]["DP_guarantee"]).is_valid(True))


if __name__ == "__main__":
    unittest.main()
