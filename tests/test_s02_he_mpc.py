"""Cost/assurance contract checks without simulating a successful MPC or attestation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from python.fzkml_math.collaborative import inspect_multiplier

ROOT = Path(__file__).resolve().parents[1]


class MatchedWorkloadTests(unittest.TestCase):
    def test_real_attestation_requirement_is_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            p = subprocess.run(
                [sys.executable, "scripts/run_s02_he_mpc.py", str(out), "--require-attestation"],
                cwd=ROOT,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(p.returncode, 2, p.stderr.decode())
            r = json.loads((out / "run.json").read_text())
            self.assertEqual(r["status"], "unsupported")
            self.assertEqual(r["attestation"]["status"], "not-run")
            self.assertFalse(r["compatibility"]["same_security_or_privacy_guarantee"])
            self.assertEqual(r["he"], [])
            self.assertTrue(r["failures"])

    def test_schema_rejects_claimed_attestation_and_false_equivalence(self) -> None:
        s = json.loads((ROOT / "schemas/s02-he-mpc-comparison-1.0.0.json").read_text())
        self.assertFalse(
            Draft202012Validator(s["properties"]["attestation"]["properties"]["status"]).is_valid(
                "verified"
            )
        )
        self.assertFalse(
            Draft202012Validator(
                s["properties"]["compatibility"]["properties"]["same_security_or_privacy_guarantee"]
            ).is_valid(True)
        )

    def test_actual_fixture_has_no_public_coefficient_binding(self) -> None:
        source = ROOT / ".tools/co-snarks"
        if not source.is_dir():
            self.skipTest("External fixture unavailable; no successful MPC run inferred")
        r = inspect_multiplier(source)
        self.assertEqual(r["witness"], [1, 33, 3, 11])
        self.assertEqual(r["private_inputs"], 2)
        self.assertEqual(r["public_input_variables"], 0)
        self.assertEqual(r["public_inputs"], [33])


if __name__ == "__main__":
    unittest.main()
