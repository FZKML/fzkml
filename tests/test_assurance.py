"""CI-14/15 integration over real native execution, not producer verdicts."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from fzkml_assurance import authenticity as au
from fzkml_assurance import golden as gv
from fzkml_assurance.common import check_schema, file_sha
from fzkml_ci.validate import ROOT


class GoldenTests(unittest.TestCase):
    def test_deterministic_generation_and_actual_cross_language_domain(self) -> None:
        value = gv.generate()
        self.assertEqual(gv.encoded(value), (ROOT / gv.FIXTURE).read_bytes())
        self.assertEqual((ROOT / gv.SIDECAR).read_text().strip(), file_sha(gv.FIXTURE))
        self.assertEqual(
            gv.cross_check(value),
            {
                "rounding": 1040,
                "signed": 7,
                "batches": 36,
                "invalid_i64": 5,
                "invalid_batches": 6,
            },
        )
        self.assertEqual(value["batch_vectors"][3]["expected"]["output"], 34)
        self.assertEqual(value["input_domain"]["w_max"], 32)

    def test_actual_native_zero_exit_disagrees_with_each_mutated_oracle(self) -> None:
        for name in ["rounding-tie", "negative-division", "byte-order"]:
            with self.subTest(name=name), self.assertRaises(gv.ConformanceFailure) as caught:
                gv.cross_check(gv.mutate(gv.generate(), name))
            self.assertEqual(caught.exception.detail["native_exit_code"], 0)
            self.assertNotEqual(
                caught.exception.detail["expected_digest"],
                caught.exception.detail["observed_digest"],
            )

    def test_euclidean_floor_remainder_cannot_be_replaced_by_truncation(self) -> None:
        bad = gv.generate()
        row = next(r for r in bad["rounding_vectors"] if r["n"] == -3 and r["d"] == 2)
        row["floor"], row["remainder"] = -1, -1
        with self.assertRaises(ValueError):
            gv.cross_check(bad)

    def test_nan_and_unknown_fields_rejected(self) -> None:
        for value in [dict(gv.generate(), unexpected=True), {"result": float("nan")}]:
            with self.assertRaises(ValueError):
                check_schema(value, "golden")


class GoldenDriftTests(unittest.TestCase):
    """CI-14 fails closed when the sidecar digest or the generator drifts (#109)."""

    def run_gate(self, sidecar: str, generate: Any = None) -> tuple[int, list[Any]]:
        saved: list[Any] = []

        def native(value: Any) -> dict[str, int]:
            # Accept the committed fixture; every mutation disagrees with zero exit.
            if gv.encoded(value) != (ROOT / gv.FIXTURE).read_bytes():
                raise gv.ConformanceFailure("round", "synthetic", 0, "a", "b")
            return {"rounding": 1}

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "golden.sha256"
            path.write_text(sidecar + "\n")
            with (
                patch.object(gv, "SIDECAR", str(path)),
                patch.object(gv, "cross_check", side_effect=native),
                patch.object(gv, "provenance", return_value={}),
                patch.object(gv, "save", side_effect=lambda _, v: saved.append(copy.deepcopy(v))),
                patch.object(gv, "generate", generate or gv.generate),
            ):
                return gv.run(), saved

    def test_sidecar_and_generator_drift_fail_closed(self) -> None:
        good = file_sha(gv.FIXTURE)
        code, saved = self.run_gate(good)
        self.assertEqual((code, saved[-1]["status"]), (0, "completed"))
        code, saved = self.run_gate("0" * 64)
        self.assertEqual((code, saved[-1]["status"]), (1, "failed"))
        self.assertEqual(saved[-1]["failure"], {"code": "execution-or-determinism-failure"})

        original = gv.generate

        def drifted() -> dict[str, Any]:
            value = original()
            value["rounding_vectors"] = value["rounding_vectors"][:-1]
            return value

        code, saved = self.run_gate(good, drifted)
        self.assertEqual((code, saved[-1]["status"]), (1, "failed"))


class AuthenticityTests(unittest.TestCase):
    actual: Any

    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(
            [str(ROOT / "target/release/fzkml-assurance"), "auth", "positive"],
            capture_output=True,
            timeout=120,
            check=True,
        )
        cls.actual = json.loads(result.stdout)

    def test_actual_native_verifier_accepts_only_positive(self) -> None:
        au.validate_native(self.actual)
        self.assertEqual(self.actual["actual_proof_bytes"], 128)
        self.assertEqual([r["case"] for r in self.actual["cases"] if r["accepted"]], ["positive"])
        self.assertTrue(all(r["nominal_exit_code"] == 0 for r in self.actual["cases"]))
        for name in ["forged-key-tag", "fake-proof", "changed-output", "trailing-byte"]:
            row = next(r for r in self.actual["cases"] if r["case"] == name)
            self.assertTrue(row["native_verifier_called"])
            self.assertFalse(row["accepted"])

    def test_invalid_candidates_fail_despite_actual_zero_exit(self) -> None:
        for name in ["development", "mock", "substituted-key"]:
            result = subprocess.run(
                [str(ROOT / "target/release/fzkml-assurance"), "auth", name],
                capture_output=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(result.returncode, 0)
            actual = json.loads(result.stdout)
            au.validate_native(actual, require_candidate=False)
            self.assertFalse(actual["candidate_accepted"])
            with self.assertRaises(ValueError):
                au.validate_native(actual)

    def test_missing_negative_mock_backend_key_and_canceled_verdict_rejected(self) -> None:
        mutations = []
        bad = copy.deepcopy(self.actual)
        bad["cases"].pop()
        mutations.append(bad)
        bad = copy.deepcopy(self.actual)
        bad["cases"][0]["mode"] = "development"
        mutations.append(bad)
        for key, value in [
            ("backend", "mock"),
            ("controller_key_digest", "0" * 64),
            ("program_digest", "f" * 64),
        ]:
            mutations.append(dict(self.actual, **{key: value}))
        bad = copy.deepcopy(self.actual)
        bad["cases"][-1]["accepted"] = True
        mutations.append(bad)
        for status in ["failed", "skipped", "canceled"]:
            # #110: a positive case that did not complete is never authentic evidence.
            bad = copy.deepcopy(self.actual)
            bad["cases"][0]["status"] = status
            mutations.append(bad)
        for bad in mutations:
            with self.assertRaises(ValueError):
                au.validate_native(bad)


class WorkflowIntegrationTests(unittest.TestCase):
    def test_required_cpu_shell_rejects_every_non_success(self) -> None:
        # #37: run the aggregate's own shell line; any non-success result fails it.
        workflow = yaml.load(
            (ROOT / ".github/workflows/cpu.yml").read_text(), Loader=yaml.BaseLoader
        )
        required = workflow["jobs"]["required-cpu"]
        self.assertEqual(required["if"], "always()")
        (step,) = required["steps"]
        names = sorted(step["env"])
        self.assertEqual(names, ["CONFORMANCE", "FOUNDATION", "PROOF", "REGISTRY"])

        def result(values: dict[str, str]) -> int:
            return subprocess.run(
                ["bash", "-c", step["run"]], env={"PATH": "/usr/bin:/bin", **values}
            ).returncode

        self.assertEqual(result({name: "success" for name in names}), 0)
        for name in names:
            for value in ["failure", "skipped", "cancelled", ""]:
                with self.subTest(job=name, result=value):
                    values = {other: "success" for other in names}
                    values[name] = value
                    self.assertNotEqual(result(values), 0)

    def test_both_gates_are_mandatory_and_s01_evidence_check_is_preserved(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/cpu.yml").read_text(), Loader=yaml.BaseLoader
        )
        for job, command in [
            ("conformance", "./scripts/assurance golden"),
            ("conformance", "./scripts/assurance contracts"),
            ("proof", "./scripts/assurance proof"),
        ]:
            step = next(s for s in workflow["jobs"][job]["steps"] if s.get("run") == command)
            self.assertNotIn("if", step)
            self.assertNotIn("continue-on-error", step)
            self.assertEqual(workflow["jobs"][job]["permissions"], {"contents": "read"})
        required = workflow["jobs"]["required-cpu"]
        self.assertEqual(set(required["needs"]), {"validate", "proof", "conformance", "registry"})
        self.assertIn("PROOF", required["steps"][0]["run"])
        self.assertTrue(
            any(
                "./scripts/ci-evidence" in s.get("run", "")
                for s in workflow["jobs"]["validate"]["steps"]
            )
        )
