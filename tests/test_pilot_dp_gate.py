"""CI-19 (#114), S02-E2: the pilot-a1 DP parameter gate.

Reference checks only: the gate stays disabled for the pilot and no privacy is claimed.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from python.fzkml_math import pilot_dp_gate as g
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps


class References(unittest.TestCase):
    def test_semantic_table_reproduces_54(self) -> None:
        recorded = ps.load_record()["released_function"]["local_update_table_sha256"]
        self.assertEqual(g.update_table_digest(**g.SEMANTICS), recorded)
        self.assertNotEqual(
            g.update_table_digest("nearest-ties-up", 16, 4), recorded
        )  # half-up differs on ties
        self.assertNotEqual(g.update_table_digest("nearest-ties-to-even", 16, 8), recorded)

    def test_reference_config_matches_55_and_57(self) -> None:
        config = g.dp_config()
        self.assertEqual(config["mechanism"]["sensitivity"], 200)
        self.assertEqual(config["mechanism"]["epsilon_per_release"], "6520/6521")
        self.assertEqual(
            config["released_function_sha256"],
            json.loads(Path(pm.RECORD_PATH).read_text())["released_function_sha256"],
        )

    def test_attestation_template_is_the_107_template(self) -> None:
        template = json.loads(g.ATTESTATION_TEMPLATE.read_text(encoding="utf-8"))
        self.assertIs(template["template_only"], True)
        self.assertIsNone(template["reviewer"])


class Gate(unittest.TestCase):
    def test_pilot_runs_unprotected_and_dp_is_refused(self) -> None:
        self.assertEqual(g.evaluate(g.unprotected_config())["outcome"], "accepted-unprotected")
        real = g.dp_config()
        verdict = g.evaluate(g.attach(real, g.synthetic_attestation(real)), allow_synthetic=True)
        self.assertEqual(verdict["outcome"], "rejected")
        self.assertEqual(verdict["codes"], ["profile-dp-unsupported"])

    def test_no_accepting_dp_outcome_without_synthetic_stand_ins(self) -> None:
        for name, (config, profile) in g.bases().items():
            verdict = g.evaluate(config, profile, allow_synthetic=False)
            self.assertIn(verdict["outcome"], ("accepted-unprotected", "rejected"), name)
            self.assertFalse(verdict["dp_claim"])

    def test_each_digest_missing_in_turn_is_refused(self) -> None:
        config, profile = g.bases()["dp-synthetic-complete"]
        self.assertEqual(g.evaluate(config, profile, True)["outcome"], "accepted-synthetic")
        for key in g.DIGESTS:
            broken = dict(config, **{key: None})
            verdict = g.evaluate(broken, profile, True)
            self.assertEqual(verdict["outcome"], "rejected", key)
            self.assertIn(f"missing-digest:{key}", verdict["codes"])

    def test_unprotected_mode_ignores_dp_checks_but_not_the_profile(self) -> None:
        verdict = g.evaluate(dict(g.unprotected_config(), profile_sha256="0" * 64))
        self.assertEqual(verdict["outcome"], "rejected")
        self.assertEqual(
            {k for k, c in verdict["checks"].items() if c["status"] == "not-applicable"},
            set(g.CHECKS) - {"profile", "privacy-mode"},
        )


class Fixtures(unittest.TestCase):
    result: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.result = g.run_all()

    def test_every_fixture_matches_and_result_is_schema_valid(self) -> None:
        self.assertEqual(self.result["failures"], [])
        self.assertEqual(self.result["outcome"], "passed")
        g.validate(self.result)
        self.assertEqual(self.result["pilot_gate"], "accepted-unprotected")

    def test_required_negative_cases_are_present(self) -> None:
        codes = {c for row in self.result["fixtures"] for c in row["codes"]}
        for required in (
            "mismatched-integer-noise-mechanism",
            "amplification-claim-not-supported",
            "unaccounted-repeated-release",
            "released-function-table-mismatch",
            "unsupported-adjacency",
            "sensitivity-mismatch",
            "unsupported-finite-mechanism",
            "modulus-wrap-bound",
            "cohort-mismatch",
            "profile-dp-unsupported",
            "attestation-template-only",
            *(f"missing-digest:{k}" for k in g.DIGESTS),
        ):
            self.assertIn(required, codes)

    def test_every_dp_check_fails_in_some_fixture(self) -> None:
        failed = {
            name
            for row in self.result["fixtures"]
            for name, check in row["checks"].items()
            if check["status"] == "failed"
        }
        self.assertEqual(failed, set(g.CHECKS))

    def test_fixture_bases_are_the_built_ones(self) -> None:
        used = {f["base"] for f in g.load_fixtures()["fixtures"]}
        self.assertEqual(used, set(g.bases()))

    def test_disabling_any_check_fails_the_run(self) -> None:
        # Mutation: each check replaced by one that always passes must break some fixture.
        for name in (
            "_check_released_function",
            "_check_mechanism",
            "_check_attestation",
            "_check_profile",
        ):
            with mock.patch.object(g, name, return_value=[]):
                result = g.run_all()
            self.assertEqual(result["outcome"], "failed", name)
        with mock.patch.object(g, "_check_accountant", return_value=[]):
            self.assertEqual(g.run_all()["outcome"], "failed")
        with mock.patch.object(g, "_check_profile_admits_dp", return_value=[]):
            result = g.run_all()
        self.assertIn("pilot-dp-gate-disabled", result["failures"])

    def test_inconsistent_outcome_is_refused(self) -> None:
        forged = dict(self.result, failures=["synthetic-complete"])
        with self.assertRaisesRegex(ValueError, "outcome-inconsistent-with-fixtures"):
            g.validate(forged)


class Cli(unittest.TestCase):
    def run_main(self, *args: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return g.main(list(args))

    def test_config_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "u.json").write_text(json.dumps(g.unprotected_config()))
            self.assertEqual(
                self.run_main("--config", str(d / "u.json"), "--output", str(d / "o")), 0
            )
            real = g.dp_config()
            synthetic = g.attach(real, g.synthetic_attestation(real))
            (d / "dp.json").write_text(json.dumps(synthetic))
            self.assertEqual(
                self.run_main("--config", str(d / "dp.json"), "--output", str(d / "o")), 3
            )
            verdict = json.loads((d / "o").read_text())
            self.assertIn("synthetic-attestation", verdict["codes"])
            self.assertIn("profile-dp-unsupported", verdict["codes"])

    def test_wrong_expectation_fails_the_command(self) -> None:
        fixtures = g.load_fixtures()
        fixtures["fixtures"][0]["expected_outcome"] = "rejected"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixtures.json"
            path.write_text(json.dumps(fixtures))
            with mock.patch.object(g, "FIXTURES_PATH", path):
                result = g.run_all(path)
                self.assertEqual(result["failures"], ["pilot-unprotected"])
            with mock.patch.object(g, "run_all", return_value=result):
                code = self.run_main("--fixtures", "--output", str(Path(tmp) / "r.json"))
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
