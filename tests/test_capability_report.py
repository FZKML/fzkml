"""Exercise the boundary between scoped execution and security assertions."""

import copy
import unittest

from fzkml_ci.capability_report import CATALOG, report
from fzkml_ci.validate import ROOT, Invalid, load


class CapabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.matrix = load(ROOT / "experiments/m0/capabilities.json")
        self.catalog = load(CATALOG)

    def test_scope_does_not_promote_family_or_security_status(self) -> None:
        result = report(self.matrix, self.catalog)
        self.assertEqual(len(result["family_modes"]), 72)
        self.assertTrue(all(not row["genuine_proof_implemented"] for row in result["family_modes"]))
        profiles = {row["id"]: row for row in result["profiles"]}
        self.assertTrue(profiles["history-ideal-reference-v1"]["reference_only"])
        self.assertFalse(profiles["private-fixed16-v2"]["included_in_main"])
        self.assertTrue(profiles["public-fixed16-relation"]["genuine_proof_implemented"])
        self.assertTrue(profiles["cpu-queue-and-restart"]["experimentally_tested"])
        self.assertEqual(profiles["cpu-queue-and-restart"]["execution"][1]["result"], "failed")
        self.assertTrue(all(row["security_assurance"] == "unverified" for row in profiles.values()))
        self.assertTrue(all(row["independent_review"] == "pending" for row in profiles.values()))

    def test_unit_test_cannot_be_relabelled_proof_or_security_review(self) -> None:
        catalog = copy.deepcopy(self.catalog)
        row = next(row for row in catalog["profiles"] if row["id"] == "ridge-exact-reference")
        row["execution"][1]["kind"] = "genuine-proof"
        with self.assertRaisesRegex(Invalid, "genuine-proof-execution-required"):
            report(self.matrix, catalog)
        row["execution"][1]["kind"] = "unit-test"
        row["security_assurance"] = "verified"
        with self.assertRaisesRegex(Invalid, "capability-profile-fields"):
            report(self.matrix, catalog)

    def test_ci_checkout_must_match_pinned_main(self) -> None:
        self.catalog["profiles"][0]["required_ci"]["checkout"] = "0" * 40
        with self.assertRaisesRegex(Invalid, "capability-ci-identity"):
            report(self.matrix, self.catalog)
