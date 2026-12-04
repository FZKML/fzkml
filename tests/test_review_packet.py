"""A valid packet/test run must not become an independent review disposition."""

from __future__ import annotations

import copy
import json
import unittest

from fzkml_ci import review_packet as rp
from fzkml_ci.validate import ROOT, load, public_tree


class ReviewPacketTests(unittest.TestCase):
    def test_fixed_candidate_and_all_artifact_bytes(self) -> None:
        rp.verify()
        packet = load(rp.DIRECTORY / "packet.json")
        self.assertEqual(packet["candidate_sha"], rp.CANDIDATE)
        self.assertEqual(len(packet["artifacts"]), 37)
        self.assertIsNone(packet["reviewer"])
        self.assertEqual(packet["status"], "pending-independent-review")

    def test_pending_review_is_not_satisfied_by_valid_packet(self) -> None:
        with self.assertRaisesRegex(ValueError, "independent-review-pending"):
            rp.verify(require_reviewed=True)

    def test_scope_hash_artifact_or_status_drift_rejected(self) -> None:
        original = load(rp.DIRECTORY / "packet.json")
        for key, value in [
            ("candidate_sha", "0" * 40),
            ("status", "reviewed"),
            ("external_distribution", "authorized"),
            ("reviewer", "invented auditor"),
        ]:
            bad = dict(original, **{key: value})
            with self.assertRaises(ValueError):
                rp.verify(bad)
        bad = copy.deepcopy(original)
        bad["relations"][0]["statement"] = "All security is proved."
        with self.assertRaises(ValueError):
            rp.verify(bad)
        bad = copy.deepcopy(original)
        bad["artifacts"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            rp.verify(bad)
        bad = copy.deepcopy(original)
        bad["artifacts"].pop()
        with self.assertRaises(ValueError):
            rp.verify(bad)

    def test_checklist_and_templates_are_pending_for_same_sha(self) -> None:
        checklist = load(rp.DIRECTORY / "checklist.json")
        self.assertEqual(len(checklist["items"]), 12)
        for row in checklist["items"]:
            self.assertEqual(row["candidate_sha"], rp.CANDIDATE)
            self.assertIsNone(row["reviewer_disposition"])
        for name in ["finding.template.json", "disposition.template.json"]:
            form = load(rp.DIRECTORY / name)
            self.assertTrue(form["template_only"])
            self.assertIsNone(form["reviewer"])

    def test_empty_or_mock_proof_output_cannot_satisfy_reproduction(self) -> None:
        for data in [b"{}", b'{"verified":true,"backend":"mock"}']:
            with self.assertRaises((KeyError, ValueError)):
                rp.expected_smoke(data)
        sample = {"verified": False, "fresh_allowed_proof_verified": False}
        with self.assertRaises((KeyError, ValueError)):
            rp.expected_smoke(json.dumps(sample).encode())

    def test_private_and_symlink_paths_cannot_replace_review_artifact(self) -> None:
        for path in ["../Cargo.lock", "/tmp/secret", "private/data.json", ".git/config"]:
            with self.assertRaises(ValueError):
                rp.blob(rp.CANDIDATE, path)

    def test_published_functional_receipt_matches_driver_and_scope(self) -> None:
        receipt = load(rp.DIRECTORY / "functional-reproduction.json")
        public_tree(receipt)
        self.assertEqual(receipt["candidate_sha"], rp.CANDIDATE)
        self.assertEqual(
            receipt["scope_digest"], rp.scope_digest(load(rp.DIRECTORY / "packet.json"))
        )
        self.assertEqual(
            receipt["packet_sha256"], rp.sha((rp.DIRECTORY / "packet.json").read_bytes())
        )
        self.assertEqual(
            receipt["driver_sha256"],
            rp.sha((ROOT / "src/fzkml_ci/review_packet.py").read_bytes()),
        )
        self.assertEqual(receipt["review_status"], "pending")
        self.assertTrue(receipt["completed"])
        self.assertTrue(receipt["source_clean_before"])
        self.assertTrue(receipt["source_clean_after"])
        self.assertEqual(len(receipt["commands"]), 7)
        for command in receipt["commands"]:
            self.assertEqual(command["exit_code"], 0)
            self.assertEqual(command["status"], "passed")
        self.assertTrue(receipt["private_proof_checks"]["fresh_allowed_proof_verified"])
        self.assertTrue(receipt["protected_fixture_checks"]["reference_match"])
