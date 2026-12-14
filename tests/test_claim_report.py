"""Per-revision references and missing/negative evidence stay visible."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fzkml_ci import claim_report as cr
from fzkml_ci.validate import ROOT, load


class ClaimReportTests(unittest.TestCase):
    def test_existing_portal_rows_and_complete_metadata_coverage(self) -> None:
        value = cr.build()
        cr.validate(value)
        projected = cr.portal_rows(value)
        self.assertEqual(len(projected), 23)
        self.assertNotIn("scope", projected[0])
        self.assertEqual(value["status_counts"], {"planned": 8, "specified": 10, "tested": 5})
        self.assertEqual(len(value["claims"]), 23)
        self.assertEqual(len(value["coverage"]), 128)
        self.assertEqual(len(value["awaiting_execution_evidence"]), 18)
        self.assertEqual(len(value["awaiting_independent_review"]), 23)
        self.assertNotIn("docs.google.com", json.dumps(value))
        self.assertTrue(
            all(r["statement"].startswith("Claim text omitted") for r in value["claims"])
        )
        for row in value["claims"]:
            if row["status"] == "tested":
                self.assertEqual(
                    row["tested_commits"], ["be22d33427c8e4ff4abaec41467447482668e633"]
                )
            else:
                self.assertEqual(row["tested_commits"], [])

    def test_portal_states_snapshot_distance(self) -> None:
        # OS-22 (#210): the pinned snapshot is deliberate; its age is stated in report.md.
        value = cr.build()
        behind = value["snapshot_commits_behind_generator"]
        text = cr.markdown(value)
        if behind is None:
            self.assertIn("distance unknown", text)
        else:
            self.assertGreater(behind, 0)
            self.assertIn(f"is {behind} commits behind generator commit", text)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        self.assertEqual(cr.snapshot_distance(cr.SNAPSHOT), 0)
        self.assertIsNone(cr.snapshot_distance("uncommitted"))
        distance = cr.snapshot_distance(head)
        if distance is not None:
            self.assertGreaterEqual(distance, behind or 0)
        self.assertIn("not an ancestor", cr.distance_text(None, "the checkout"))
        self.assertIn("is 3 commits behind the checkout", cr.distance_text(3, "the checkout"))

    def test_historical_head_checkout_and_named_test_artifacts(self) -> None:
        trace = cr.read("claims/traceability-v1.json")
        for e in trace["evidence"]:
            if e["execution"]:
                check = cr.receipt_check(e)
                self.assertEqual(check["status"], "verified-historical-test")
                self.assertEqual(check["configuration"]["runner_image_revision"], "20261116.133.1")
                # #120: the portal keeps the exact command that reproduces the attested test.
                self.assertIn(
                    "-p test_transcript_privacy.py",
                    check["configuration"]["reproduction_command"],
                )
                self.assertEqual(
                    check["data_provenance"]["checkout"], check["actual_checkout_commit"]
                )
                self.assertEqual(check["data_provenance"]["sha256"], e["sha256"])
                ref = cr.resolve(e["path"], e["sha256"], e["source_commit"])
                self.assertEqual(ref["availability"], "available")
                self.assertIn(e["source_commit"], ref["url"])
                self.assertRegex(ref["url"], r"#L\d+$")

    def test_main_receipt_matches_named_reference_without_promoting_review(self) -> None:
        report = cr.build()
        main = [row for row in report["claims"] if row["assurance"]["main_actions"]]
        self.assertEqual(len(main), 5)
        for row in main:
            assurance = row["assurance"]
            self.assertEqual(assurance["main_integration"], "verified-reference")
            self.assertEqual(assurance["scientific_publication"], "pending-authorization")
            self.assertEqual(assurance["independent_review"], "pending")
            self.assertFalse(assurance["main_actions"][0]["required_by_branch_protection"])
        self.assertTrue(
            all(
                row["assurance"]["main_integration"] == "unverified"
                for row in report["claims"]
                if row not in main
            )
        )
        receipt = load(ROOT / cr.MAIN_RECEIPT)
        entry = next(
            e for e in cr.read("claims/traceability-v1.json")["evidence"] if e["execution"]
        )
        self.assertIsNotNone(cr.main_reference(entry, receipt))
        for field, value in (("step_conclusion", "skipped"), ("checkout_commit", "0" * 40)):
            bad = dict(receipt, **{field: value})
            with self.subTest(field=field):
                self.assertIsNone(cr.main_reference(entry, bad))
        bad = copy.deepcopy(receipt)
        symbol = entry["path"].partition("::")[2]
        bad["named_tests"][symbol]["sha256"] = "0" * 64
        self.assertIsNone(cr.main_reference(entry, bad))

    def test_missing_attestation_or_symbol_remains_visible(self) -> None:
        trace = cr.read("claims/traceability-v1.json")
        trace["evidence"] = [
            e for e in trace["evidence"] if e["evidence_id"] != "transcript-retry-test"
        ]
        rows = cr.rows(trace)
        retry = next(r for r in rows if r["id"].endswith("C47-RETRY-001"))
        missing = next(e for e in retry["evidence"] if e["id"] == "transcript-retry-test")
        self.assertEqual(
            (missing["availability"], missing["execution_status"]), ("unavailable", "unavailable")
        )
        trace = cr.read("claims/traceability-v1.json")
        entry = next(e for e in trace["evidence"] if e["kind"] == "unit-test")
        entry["path"] = entry["path"].split("::")[0] + "::test_missing_symbol"
        ref = cr.resolve(entry["path"], entry["sha256"], entry["source_commit"])
        self.assertEqual(ref["availability"], "unavailable-symbol")
        self.assertIsNone(ref["url"])

    def test_failed_skipped_unavailable_and_unrun_not_promoted(self) -> None:
        for outcome in ["failed", "not-run", "skipped", "unsupported", "canceled", "inconclusive"]:
            trace = cr.read("claims/traceability-v1.json")
            entry = next(
                e for e in trace["evidence"] if e["evidence_id"] == "transcript-retry-test"
            )
            entry["execution"]["outcome"] = outcome
            row = next(r for r in cr.rows(trace) if r["id"].endswith("C47-RETRY-001"))
            actual = next(e for e in row["evidence"] if e["id"] == "transcript-retry-test")
            self.assertEqual(actual["execution_status"], outcome)
            self.assertEqual(actual["receipt_check"]["status"], "unverified-receipt")
            page = cr.preview(dict(cr.build(), claims=[row]))
            self.assertIn(outcome, page)
            self.assertEqual(row["status"], "tested")  # Authored status remains separately labeled.

    def test_theorem_and_independent_review_cannot_be_invented(self) -> None:
        report = cr.build()
        for field in [
            "claims",
            "coverage",
            "awaiting_execution_evidence",
            "awaiting_independent_review",
            "replication_cards",
            "fictional_reporting_cases",
        ]:
            bad = copy.deepcopy(report)
            bad[field].pop()
            with self.assertRaises(ValueError):
                cr.validate(bad)
        bad = copy.deepcopy(report)
        bad["claims"][0]["independent_review"]["status"] = "approved"
        with self.assertRaises(ValueError):
            cr.validate(bad)
        registry = cr.read("claims/registry.json")
        trace = cr.read("claims/traceability-v1.json")
        theorem = next(c for c in registry["claims"] if c["kind"] == "cryptographic-security")
        theorem["status"] = "tested"
        with patch.object(
            cr,
            "read",
            side_effect=lambda p: registry
            if p == "claims/registry.json"
            else json.loads(cr.blob(cr.SNAPSHOT, p)),
        ):
            with self.assertRaises(ValueError):
                cr.rows(trace)

    def test_immutable_commit_wins_over_matching_working_tree_and_rejects_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)

            def git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=repo, text=True, stderr=subprocess.DEVNULL
                ).strip()

            git("init", "-q")
            p = repo / "fixture.txt"
            p.write_text("v1")
            git("add", "fixture.txt")
            git(
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "fixture one",
            )
            first = git("rev-parse", "HEAD")
            p.write_text("v2")
            (repo / "link").symlink_to("fixture.txt")
            git("add", "fixture.txt", "link")
            git(
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "fixture two",
            )
            second = git("rev-parse", "HEAD")
            p.write_text("v1")
            cr.blob.cache_clear()
            try:
                with patch.object(cr, "ROOT", repo):
                    self.assertEqual(
                        cr.resolve("fixture.txt", cr.sha(b"v1"), first)["availability"], "available"
                    )
                    self.assertEqual(
                        cr.resolve("fixture.txt", cr.sha(b"v1"), second)["availability"],
                        "digest-mismatch",
                    )
                    self.assertEqual(
                        cr.resolve("link", cr.sha(b"v2"), second)["availability"], "unavailable"
                    )
                    self.assertEqual(
                        cr.resolve("../fixture.txt", cr.sha(b"v1"), first)["availability"],
                        "unavailable",
                    )
            finally:
                cr.blob.cache_clear()

    def test_interface_renderer_escapes_metadata_and_does_not_export_private_text(self) -> None:
        report = cr.build()
        report["claims"][0]["scope"] = "<script>alert(1)</script>"
        page = cr.preview(report)
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Independent review", page)
        self.assertNotIn("docs.google.com", page)
        self.assertEqual(
            cr.blob(cr.SNAPSHOT, "claims/registry.json"),
            (ROOT / "claims/registry.json").read_bytes(),
        )
