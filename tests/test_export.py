"""OS-24 round export against the SYNTHETIC pilot-a1 round-directory fixture."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fzkml_ci import export
from fzkml_ci.publication import policy_digest
from fzkml_ci.validate import ROOT

FIXTURE = ROOT / "ci/fixtures/export-round-pilot-a1-synthetic-v1"


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def approved_policy(**changes: Any) -> dict[str, Any]:
    policy: dict[str, Any] = {
        "version": 1,
        "id": "synthetic-round-test-policy",
        "status": "approved",
        "scope": "Test-only policy for the synthetic pilot-a1 export fixture.",
        "human_approval": None,
    }
    policy["human_approval"] = {
        "reviewer": "synthetic test reviewer",
        "date": "2026-12-04",
        "scope": policy["scope"],
        "policy_digest": policy_digest(policy),
        "evidence_url": "https://github.com/FZKML/fzkml/issues/219",
    }
    policy.update(changes)
    return policy


class ExportTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.round = self.tmp / "round"
        shutil.copytree(FIXTURE, self.round)
        self.out = self.tmp / "out"

    # Helpers -------------------------------------------------------------------------

    def round_json(self, name: str) -> Any:
        return json.loads((self.round / name).read_text())

    def set_round_json(self, name: str, value: Any) -> None:
        (self.round / name).write_text(json.dumps(value, indent=2) + "\n")

    def write_policy(self, policy: dict[str, Any]) -> Path:
        path = self.tmp / "policy-input.json"
        path.write_text(json.dumps(policy, indent=2) + "\n")
        return path

    def manifest(self, bundle: Path | None = None) -> Any:
        return json.loads(((bundle or self.out) / export.MANIFEST).read_bytes())

    def replace(self, name: str, value: Any, bundle: Path | None = None) -> None:
        """Substitute a bundle file and rehash its manifest entry and the anchor."""
        bundle = bundle or self.out
        data = value if isinstance(value, bytes) else export.canonical(value)
        (bundle / name).write_bytes(data)
        manifest = self.manifest(bundle)
        for entry in manifest["files"]:
            if entry["path"] == name:
                entry["sha256"], entry["bytes"] = digest(data), len(data)
        manifest_bytes = export.canonical(manifest)
        (bundle / export.MANIFEST).write_bytes(manifest_bytes)
        (bundle / export.ANCHOR).write_bytes(export.anchor(manifest_bytes))

    def cli(self, *args: str) -> tuple[int, str, str]:
        environment = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        process = subprocess.run(
            [sys.executable, "-m", "fzkml_ci.export", *args],
            cwd=self.tmp,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return process.returncode, process.stdout, process.stderr

    def assertRejected(self, code: str, path: str, bundle: Path | None = None) -> None:
        with self.assertRaises(export.Rejected) as caught:
            export.verify(bundle or self.out)
        self.assertEqual((caught.exception.code, caught.exception.path), (code, path))

    # Tests ---------------------------------------------------------------------------

    def test_export_roundtrip_verifies_from_retrieved_bytes(self) -> None:
        result = export.build(self.round, self.out)
        self.assertEqual(result["approval_state"], "none")
        # A consumer only has the retrieved bytes: copy them into a fresh directory.
        retrieved = self.tmp / "retrieved"
        retrieved.mkdir()
        for path in self.out.iterdir():
            (retrieved / path.name).write_bytes(path.read_bytes())
        manifest = self.manifest(retrieved)
        for entry in manifest["files"]:
            data = (retrieved / entry["path"]).read_bytes()
            self.assertEqual(entry["sha256"], digest(data))
            self.assertEqual(entry["bytes"], len(data))
        report = export.verify(retrieved, expected_manifest_sha256=result["manifest_sha256"])
        self.assertEqual(report["verdict"], "accepted")
        self.assertFalse(report["approved"])
        self.assertTrue(manifest["synthetic"])
        self.assertEqual(manifest["allowlist"]["status"], "provisional-until-observer-table")
        self.assertEqual(manifest["allowlist"]["observer_table"], export.OBSERVER_TABLE)
        limitations = (retrieved / export.LIMITATIONS_FILE).read_text()
        self.assertIn(export.OPERATOR_WORDING, limitations.splitlines())
        self.assertIn("Provenance is not security evidence", limitations)
        self.assertIn("SYNTHETIC", limitations)
        with self.assertRaises(export.Rejected) as caught:
            export.verify(retrieved, expected_manifest_sha256="sha256:" + "0" * 64)
        self.assertEqual(caught.exception.code, "export-manifest-anchor-mismatch")

    def test_verify_exit_codes_are_0_3_2(self) -> None:
        code, stdout, _ = self.cli("build", str(self.round), "--output", "out")
        self.assertEqual(code, 0, stdout)
        code, stdout, _ = self.cli("verify", "out")
        self.assertEqual(code, 0)
        self.assertIn("verdict=accepted", stdout)
        self.assertIn("approved=false", stdout)
        projection = self.out / export.PROJECTION
        projection.write_bytes(
            projection.read_bytes().replace(b"pilot-a1-linear", b"pilot-a1-other")
        )
        code, stdout, _ = self.cli("verify", "out")
        self.assertEqual(code, 3)
        self.assertIn("verdict=rejected code=export-digest-mismatch", stdout)
        self.assertIn(f"path={export.PROJECTION}", stdout)
        code, stdout, stderr = self.cli("verify", "missing-bundle")
        self.assertEqual(code, 2)
        self.assertNotIn("verdict", stdout)
        self.assertIn("error=usage", stderr)
        self.assertEqual(self.cli("verify")[0], 2)
        (self.out / export.MANIFEST).unlink()
        code, stdout, _ = self.cli("verify", "out")
        self.assertEqual(code, 2)
        self.assertNotIn("verdict", stdout)

    def test_manifest_approval_state_is_none_without_approval(self) -> None:
        # No round policy at all (the state before OS-32 #219 landed).
        with patch.object(export, "ROUND_POLICY", "ci/absent-round-policy.json"):
            export.build(self.round, self.out)
        manifest = self.manifest()
        self.assertEqual(manifest["approval_state"], "none")
        self.assertIsNone(manifest["approval"])
        self.assertIsNone(manifest["policy"])
        rows = {r["id"]: r for r in json.loads((self.out / export.EVIDENCE).read_text())["rows"]}
        self.assertEqual(rows["publication-policy"]["status"], "missing")
        # A manifest that claims approval without an approval record is rejected.
        manifest["approval_state"] = "approved"
        manifest_bytes = export.canonical(manifest)
        (self.out / export.MANIFEST).write_bytes(manifest_bytes)
        (self.out / export.ANCHOR).write_bytes(export.anchor(manifest_bytes))
        self.assertRejected("export-manifest-schema", export.MANIFEST)

    def test_checked_in_proposed_round_policy_is_bound_but_not_approval(self) -> None:
        # OS-32 (#219): the proposed policy is bound by digest; with human_approval null
        # the export stays local and unapproved.
        export.build(self.round, self.out)
        manifest = self.manifest()
        self.assertEqual(manifest["approval_state"], "none")
        self.assertIsNone(manifest["approval"])
        self.assertEqual(manifest["policy"]["id"], "accepted-round-v1")
        rows = {r["id"]: r for r in json.loads((self.out / export.EVIDENCE).read_text())["rows"]}
        self.assertEqual(rows["publication-policy"]["status"], "missing")

    def test_substituted_receipt_rehashed_in_manifest_rejected(self) -> None:
        original = export.build(self.round, self.out)["manifest_sha256"]
        projection = json.loads((self.out / export.PROJECTION).read_text())
        projection["model_id"] = "synthetic:substituted-model"
        projection["roots"]["child_state"] = "f" * 64
        self.replace(export.PROJECTION, projection)
        self.assertRejected("export-receipt-binding-mismatch", export.PROJECTION)
        # A forger who also rewrites the evidence row is caught only by the external anchor.
        evidence = json.loads((self.out / export.EVIDENCE).read_text())
        for row in evidence["rows"]:
            if row["subject"] == export.PROJECTION:
                row["subject_sha256"] = digest(export.canonical(projection))
        self.replace(export.EVIDENCE, evidence)
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")
        with self.assertRaises(export.Rejected) as caught:
            export.verify(self.out, expected_manifest_sha256=original)
        self.assertEqual(
            (caught.exception.code, caught.exception.path),
            ("export-manifest-anchor-mismatch", export.MANIFEST),
        )

    def test_weighted_sum_or_envelope_in_projection_rejected(self) -> None:
        export.build(self.round, self.out)
        text = (self.out / export.PROJECTION).read_text()
        for word in ["weighted_sum", "aggregate_shares", "accepted_envelopes", "envelope"]:
            self.assertNotIn(word, text)  # Internal receipt has them; projection does not.
        base = json.loads(text)
        for field, value in [
            ("weighted_sum", 36),
            ("aggregate_shares", ["x"]),
            ("accepted_envelopes", ["x"]),
            ("model", 9),
        ]:
            bad = dict(base, **{field: value})
            with self.assertRaises(export.Rejected) as caught:
                export.check_projection(bad)
            self.assertIn(
                caught.exception.code,
                {"export-forbidden-field", "export-projection-field-not-allowlisted"},
            )
        bad = dict(base, accepted_envelopes=[{"client": "client-a"}])
        self.replace(export.PROJECTION, bad)
        self.assertRejected("export-forbidden-field", export.PROJECTION)

    def test_approval_for_other_digest_rejected(self) -> None:
        policy = approved_policy()
        policy["human_approval"]["policy_digest"] = "sha256:" + "1" * 64
        with self.assertRaises(export.Rejected) as caught:
            export.build(self.round, self.out, self.write_policy(policy))
        self.assertEqual(caught.exception.code, "export-approval-policy-drift")
        self.assertFalse(self.out.exists())
        # The approval stops matching when the approved policy text changes.
        changed = approved_policy(scope="A different scope after approval.")
        code, stdout, _ = self.cli(
            "build", str(self.round), "--output", "out", "--policy", str(self.write_policy(changed))
        )
        self.assertEqual(code, 3)
        self.assertIn("code=export-approval-policy-drift", stdout)
        # The fixture policy covers only the public arithmetic fixture, not this producer.
        with self.assertRaises(export.Rejected) as caught:
            export.build(self.round, self.out, ROOT / "ci/publication-policy.json")
        self.assertEqual(caught.exception.code, "export-policy-scope")
        # In an approved bundle, a substituted policy rehashed in the manifest is rejected.
        export.build(self.round, self.out, self.write_policy(approved_policy()))
        self.replace(export.POLICY, changed)
        self.assertRejected("export-binding", export.POLICY)
        evidence = json.loads((self.out / export.EVIDENCE).read_text())
        for row in evidence["rows"]:
            if row["subject"] == export.POLICY:
                row["subject_sha256"] = digest(export.canonical(changed))
        self.replace(export.EVIDENCE, evidence)
        self.assertRejected("export-approval-policy-drift", export.POLICY)

    def test_null_approval_blocks_publish_but_not_local_export(self) -> None:
        pending = approved_policy(status="proposed", human_approval=None)
        result = export.build(self.round, self.out, self.write_policy(pending))
        self.assertEqual(result["approval_state"], "none")
        manifest = self.manifest()
        self.assertEqual(manifest["policy"]["policy_digest"], policy_digest(pending))
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")
        with self.assertRaises(export.Rejected) as caught:
            export.verify(self.out, for_publication=True)
        self.assertEqual(caught.exception.code, "export-publication-human-review-pending")
        code, stdout, _ = self.cli("verify", "out", "--for-publication")
        self.assertEqual(code, 3)
        self.assertIn("code=export-publication-human-review-pending", stdout)
        # No policy at all: local export still works, publication is still blocked.
        bare = self.tmp / "bare"
        export.build(self.round, bare)
        self.assertEqual(export.verify(bare)["verdict"], "accepted")
        with self.assertRaises(export.Rejected):
            export.verify(bare, for_publication=True)
        # An approval bound to the policy digest unblocks publication.
        approved = self.tmp / "approved"
        result = export.build(self.round, approved, self.write_policy(approved_policy()))
        self.assertEqual(result["approval_state"], "approved")
        report = export.verify(approved, for_publication=True)
        self.assertTrue(report["approved"])
        self.assertEqual(
            self.manifest(approved)["approval"]["policy_digest"],
            self.manifest(approved)["policy"]["policy_digest"],
        )

    def test_witness_or_share_field_rejected(self) -> None:
        export.build(self.round, self.out)
        evidence = json.loads((self.out / export.EVIDENCE).read_text())
        bad = copy.deepcopy(evidence)
        bad["rows"][0]["witness"] = "00"
        self.replace(export.EVIDENCE, bad)
        self.assertRejected("export-forbidden-field", export.EVIDENCE)
        self.replace(export.EVIDENCE, evidence)
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")
        projection = json.loads((self.out / export.PROJECTION).read_text())
        for key in ["secret_share", "share", "witnesses"]:
            bad = copy.deepcopy(projection)
            bad["roots"][key] = "0" * 64
            with self.assertRaises(export.Rejected) as caught:
                export.check_projection(bad)
            self.assertEqual(caught.exception.code, "export-forbidden-field")

    def test_recipient_field_reusing_client_identifier_rejected(self) -> None:
        receipt = self.round_json("receipt.json")
        for recipients in [
            ["client-a", "recipient-2", "recipient-3"],
            ["client-a-recipient", "recipient-2", "recipient-3"],
        ]:
            self.set_round_json("receipt.json", dict(receipt, aggregation_recipients=recipients))
            with self.assertRaises(export.Rejected) as caught:
                export.build(self.round, self.out)
            self.assertEqual(caught.exception.code, "export-recipient-reuses-client-identifier")
        self.assertFalse(self.out.exists())
        self.set_round_json("receipt.json", receipt)
        export.build(self.round, self.out)
        projection = json.loads((self.out / export.PROJECTION).read_text())
        self.assertTrue(
            set(projection["training_clients"]).isdisjoint(projection["aggregation_recipients"])
        )
        projection["aggregation_recipients"][2] = "client-c"
        self.replace(export.PROJECTION, projection)
        self.assertRejected("export-recipient-reuses-client-identifier", export.PROJECTION)

    def test_failed_and_unsupported_rows_are_retained(self) -> None:
        proofs = self.round_json("proof-verification.json")
        proofs["rows"] = [
            {"client": "client-a", "status": "failed", "reason": "synthetic failed row"},
            {"client": "client-b", "status": "unsupported", "reason": "synthetic unsupported"},
        ]
        self.set_round_json("proof-verification.json", proofs)
        export.build(self.round, self.out)
        evidence = json.loads((self.out / export.EVIDENCE).read_text())
        rows = {r["id"]: r for r in evidence["rows"]}
        self.assertEqual(rows["proof-verification:client-a"]["status"], "failed")
        self.assertEqual(rows["proof-verification:client-b"]["status"], "unsupported")
        self.assertEqual(rows["proof-verification:client-c"]["status"], "missing")
        self.assertEqual(rows["receipt-verification"]["status"], "unsupported")
        self.assertEqual(rows["receipt-verification"]["tool"], "fzkml-verify receipt")
        # The receipt schema exists (OS-13 #201) but is not consumed yet: unsupported.
        self.assertEqual(rows["receipt-schema"]["status"], "unsupported")
        # The S02 observer table exists (S02-E1) but is not consumed yet: unsupported.
        self.assertEqual(rows["observer-table"]["status"], "unsupported")
        self.assertEqual(rows["release-certificate"]["status"], "missing")
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")
        # Dropping a failed row, or upgrading the receipt check to passed, is rejected.
        dropped = dict(evidence, rows=[r for r in evidence["rows"] if r["status"] != "failed"])
        self.replace(export.EVIDENCE, dropped)
        self.assertRejected("export-evidence-row-missing", export.EVIDENCE)
        upgraded = copy.deepcopy(evidence)
        for row in upgraded["rows"]:
            if row["id"] == "receipt-verification":
                row["status"] = "passed"
        self.replace(export.EVIDENCE, upgraded)
        self.assertRejected("export-receipt-check-claimed", export.EVIDENCE)
        # Without a proof-verification file every client row is retained as missing.
        (self.round / "proof-verification.json").unlink()
        other = self.tmp / "other"
        export.build(self.round, other)
        rows = {r["id"]: r for r in json.loads((other / export.EVIDENCE).read_text())["rows"]}
        for client in ["client-a", "client-b", "client-c"]:
            self.assertEqual(rows[f"proof-verification:{client}"]["status"], "missing")

    def test_export_interrupted_after_manifest_resumes_same_digests(self) -> None:
        with patch.object(export, "_finish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                export.build(self.round, self.out)
        interrupted = (self.out / export.MANIFEST).read_bytes()
        self.assertFalse((self.out / export.ANCHOR).exists())
        self.assertRejected("export-bundle-incomplete", export.ANCHOR)
        (self.out / (export.TEMPORARY + "stale")).write_bytes(b"partial")
        result = export.build(self.round, self.out)
        self.assertEqual((self.out / export.MANIFEST).read_bytes(), interrupted)
        self.assertEqual(result["manifest_sha256"], digest(interrupted))
        fresh = self.tmp / "fresh"
        export.build(self.round, fresh)
        for name in sorted(p.name for p in fresh.iterdir()):
            self.assertEqual((fresh / name).read_bytes(), (self.out / name).read_bytes(), name)
        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()), sorted(p.name for p in fresh.iterdir())
        )
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")
        # Resuming into a bundle with different content is refused, not overwritten.
        (self.out / export.LIMITATIONS_FILE).write_bytes(b"edited\n")
        with self.assertRaises(export.Rejected) as caught:
            export.build(self.round, self.out)
        self.assertEqual(caught.exception.code, "export-output-conflict")

    def test_deleted_payload_leaves_tombstone_and_verify_reports_withdrawn(self) -> None:
        export.build(self.round, self.out)
        old = {e["path"]: e for e in self.manifest()["files"]}[export.PROJECTION]
        # Plain deletion without a tombstone is a rejection, not a withdrawal.
        plain = self.tmp / "plain"
        shutil.copytree(self.out, plain)
        (plain / export.PROJECTION).unlink()
        self.assertRejected("export-file-missing", export.PROJECTION, plain)
        code, stdout, _ = self.cli(
            "withdraw",
            "out",
            export.PROJECTION,
            "--reason",
            "synthetic retention exercise",
            "--date",
            "2026-12-04",
        )
        self.assertEqual(code, 0, stdout)
        self.assertFalse((self.out / export.PROJECTION).exists())
        tombstone = json.loads(
            (self.out / "tombstones" / f"{export.PROJECTION}.tombstone.json").read_text()
        )
        self.assertEqual(tombstone["sha256"], old["sha256"])
        corrections = json.loads((self.out / export.CORRECTIONS).read_text())["records"]
        self.assertEqual(len(corrections), 1)
        self.assertEqual(corrections[0]["artifact_path"], export.PROJECTION)
        self.assertEqual(corrections[0]["old_digest"], old["sha256"])
        self.assertIsNone(corrections[0]["corrected_record"])
        entry = {e["path"]: e for e in self.manifest()["files"]}[export.PROJECTION]
        self.assertEqual((entry["state"], entry["sha256"]), ("withdrawn", old["sha256"]))
        report = export.verify(self.out)
        self.assertEqual(
            (report["verdict"], report["withdrawn"]), ("withdrawn", [export.PROJECTION])
        )
        code, stdout, _ = self.cli("verify", "out")
        self.assertEqual(code, 3)
        self.assertIn(
            f"verdict=withdrawn code=export-payload-withdrawn path={export.PROJECTION}", stdout
        )
        # Withdrawn payloads must stay absent and keep their tombstone.
        (self.out / export.PROJECTION).write_bytes(b"{}\n")
        self.assertRejected("export-unlisted-file", export.PROJECTION)
        (self.out / export.PROJECTION).unlink()
        corrections_doc = json.loads((self.out / export.CORRECTIONS).read_text())
        self.replace(export.CORRECTIONS, {"records": []})
        self.assertRejected("export-correction-missing", export.PROJECTION)
        self.replace(export.CORRECTIONS, corrections_doc)
        self.assertEqual(export.verify(self.out)["verdict"], "withdrawn")


if __name__ == "__main__":
    unittest.main()
