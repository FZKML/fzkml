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
from fzkml_ci.publication import canonical_digest, policy_digest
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


class BundleTestCase(unittest.TestCase):
    """Helpers shared by the stand-in and the protocol-run tests; holds no tests."""

    tmp: Path
    round: Path
    out: Path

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


class ExportTests(BundleTestCase):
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
        self.assertEqual(manifest["allowlist"]["status"], "equals-observer-table-public-column")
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

    def test_observer_table_public_column_must_equal_allowlist(self) -> None:
        # A synthetic table in a temporary directory stands in for S02's table on main.
        table = self.tmp / "observer-views.json"

        def write_table(public: set[str], unresolved: frozenset[str] = frozenset()) -> None:
            rows = [{"field": name, "public": "yes"} for name in sorted(public)]
            rows += [{"field": name, "public": "no"} for name in ["weighted_sum", "shares"]]
            rows += [{"field": name, "public": "?"} for name in sorted(unresolved)]
            table.write_text(json.dumps({"fields": rows}, indent=2) + "\n")

        with patch.object(export, "OBSERVER_TABLE_PATH", table):
            # Without the table the allowlist has no source: no bundle and no verdict.
            with self.assertRaisesRegex(export.UsageError, "observer-table-missing"):
                export.build(self.round, self.out)
            self.assertFalse(self.out.exists())
            write_table(set(export.PROJECTION_FIELDS))
            export.build(self.round, self.out)
            rows = {
                r["id"]: r for r in json.loads((self.out / export.EVIDENCE).read_text())["rows"]
            }
            self.assertEqual(rows["observer-table"]["status"], "passed")
            self.assertEqual(rows["observer-table"]["subject_sha256"], digest(table.read_bytes()))
            self.assertEqual(export.verify(self.out)["verdict"], "accepted")
            table.unlink()
            with self.assertRaisesRegex(export.UsageError, "observer-table-missing"):
                export.verify(self.out)
            mismatches = [
                set(export.PROJECTION_FIELDS) - {"model_id"},
                set(export.PROJECTION_FIELDS) | {"accepted_root"},
            ]
            for public in mismatches:
                write_table(public)
                with self.assertRaises(export.Rejected) as caught:
                    export.build(self.round, self.tmp / "mismatch")
                self.assertEqual(
                    caught.exception.code, "export-allowlist-differs-from-observer-public-column"
                )
                self.assertFalse((self.tmp / "mismatch").exists())
                # A bundle built earlier no longer verifies against the differing table.
                self.assertRejected(
                    "export-allowlist-differs-from-observer-public-column",
                    f"repository:{export.OBSERVER_TABLE}",
                )
            write_table(set(export.PROJECTION_FIELDS), frozenset({"run_id"}))
            other = self.tmp / "unresolved"
            export.build(self.round, other)
            rows = {r["id"]: r for r in json.loads((other / export.EVIDENCE).read_text())["rows"]}
            self.assertEqual(rows["observer-table"]["status"], "unsupported")
            table.write_text(json.dumps({"fields": [{"field": "format", "public": "maybe"}]}))
            with self.assertRaises(export.Rejected) as caught:
                export.build(self.round, self.tmp / "bad-cell")
            self.assertEqual(caught.exception.code, "export-observer-table-cell")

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


class RetainedBundleTests(BundleTestCase):
    """A bundle built before export-2.0.0 stays verifiable under the version it declares.

    `RETAINED` is the unedited output of `export-evidence build` at fa7a343, the parent of
    the allowlist change (#382), from the synthetic round fixture.
    """

    RETAINED = ROOT / "ci/fixtures/export-bundle-1.0.0-pilot-a1-synthetic"
    RETAINED_MANIFEST = "sha256:a528a8925965b59bab2cf8b85085c62dde92e77d636630e6f4fee799dd1e4822"
    # Allowlist, limitation text and notices of each version. A change here means that
    # retained bundles of that version stop verifying: add a new version instead.
    FROZEN = {
        "export-1.0.0": "sha256:b146a6d0dd4313204bfb19455b2bc5180e7e1891cca6937ddae505c522e4fafb",
        "export-2.0.0": "sha256:80d8fd2eac0324e3d53522027de72e1cafb3d21eb67ff819131519d29f0ede77",
    }
    SCHEMAS = {
        "export-1.0.0": "sha256:b6e0875639a12559e6f1f45823a9c3372009e0ac2fe7434737bf758dce161b87",
        "export-2.0.0": "sha256:caf03536bd7755d712957c2d1d4c672988b25946fb8071c69f33a867b2fbbfe9",
    }

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.out = self.tmp / "out"
        shutil.copytree(self.RETAINED, self.out)

    def test_released_versions_are_frozen(self) -> None:
        self.assertEqual(set(export.CONTRACTS), set(self.FROZEN))
        for version, contract in export.CONTRACTS.items():
            with self.subTest(version=version):
                value = {
                    "allowlist": contract.allowlist,
                    "limitations": list(contract.limitations),
                    "protocol_notices": list(contract.protocol_notices),
                }
                self.assertEqual(canonical_digest(value), self.FROZEN[version])
                schema = (ROOT / "schemas" / f"{version}.json").read_bytes()
                self.assertEqual(digest(schema), self.SCHEMAS[version])

    def test_retained_bundle_verifies_under_its_declared_version(self) -> None:
        report = export.verify(self.out, self.RETAINED_MANIFEST)
        self.assertEqual(report["verdict"], "accepted")
        self.assertEqual(report["schema_version"], "export-1.0.0")
        self.assertFalse(report["approved"])
        code, stdout, _ = self.cli("verify", str(self.out))
        self.assertEqual(code, 0)
        self.assertIn("schema_version=export-1.0.0", stdout)
        # Its allowlist is frozen: a missing or later observer table does not affect it.
        with patch.object(export, "OBSERVER_TABLE_PATH", self.tmp / "absent.json"):
            self.assertEqual(export.verify(self.out)["verdict"], "accepted")

    def test_retained_bundle_is_still_checked(self) -> None:
        projection = json.loads((self.out / export.PROJECTION).read_text())
        (self.out / export.PROJECTION).write_bytes(
            export.canonical(dict(projection, release_id="0" * 64))
        )
        self.assertRejected("export-digest-mismatch", export.PROJECTION)
        self.replace(export.PROJECTION, dict(projection, weighted_sum=1))
        self.assertRejected("export-forbidden-field", export.PROJECTION)

    def test_versions_do_not_mix(self) -> None:
        def relabel(**changes: Any) -> None:
            manifest_bytes = export.canonical(dict(self.manifest(), **changes))
            (self.out / export.MANIFEST).write_bytes(manifest_bytes)
            (self.out / export.ANCHOR).write_bytes(export.anchor(manifest_bytes))

        relabel(schema_version="export-2.0.0")
        self.assertRejected("export-manifest-schema", export.MANIFEST)
        relabel(allowlist=export.ALLOWLIST)
        self.assertRejected("export-limitations-text", export.LIMITATIONS_FILE)
        for version in ["export-3.0.0", "../export-1.0.0", None, 1]:
            with self.subTest(version=version):
                relabel(schema_version=version)
                self.assertRejected("export-schema-version-unsupported", export.MANIFEST)

    def test_null_model_id_only_in_a_1_0_0_protocol_projection(self) -> None:
        projection = json.loads((self.out / export.PROJECTION).read_text())
        old, new = (export.CONTRACTS[v] for v in ("export-1.0.0", "export-2.0.0"))
        protocol = dict(
            projection, format=export.PROTOCOL_PROJECTION_FORMAT, synthetic=True, model_id=None
        )
        export.check_projection(protocol, contract=old)
        for value, contract in [(protocol, new), (dict(projection, model_id=None), old)]:
            with self.assertRaisesRegex(export.Rejected, "export-projection-scope"):
                export.check_projection(value, contract=contract)

    def test_retained_bundle_can_be_withdrawn_but_not_published(self) -> None:
        with patch.object(export, "_check_approval_state", return_value=True):
            with self.assertRaisesRegex(export.Rejected, "superseded-version"):
                export.verify(self.out, for_publication=True)
        export.withdraw(self.out, export.PROJECTION, "retention exercise", "2026-12-23")
        report = export.verify(self.out)
        self.assertEqual(
            (report["verdict"], report["schema_version"]), ("withdrawn", "export-1.0.0")
        )


class ProtocolRoundExportTests(BundleTestCase):
    """#241: a receipt-v1 round of a protocol run with synthetic inputs.

    The receipt holds the aggregate shares and the weighted sum (coordinator view), so it
    is not checked in: one `scripts/demo-multiprocess` run per class builds the round at
    test time, together with the `fzkml-verify` release binary. A failed build fails.
    """

    demo: Path
    scratch: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.scratch = tempfile.TemporaryDirectory()
        cls.demo = Path(cls.scratch.name) / "demo"
        process = subprocess.run(
            [str(ROOT / "scripts/demo-multiprocess"), str(cls.demo)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=3600,
            check=False,
        )
        if process.returncode != 0 or not export.DEFAULT_VERIFIER.is_file():
            cls.scratch.cleanup()
            raise AssertionError(f"demo-multiprocess failed:\n{process.stderr[-4000:]}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.scratch.cleanup()

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.round = self.tmp / "round"
        self.round.mkdir()
        for name in ["receipt.json", "anchors.json"]:
            shutil.copyfile(self.demo / name, self.round / name)
        self.out = self.tmp / "out"

    # Helpers -------------------------------------------------------------------------

    def receipt(self) -> Any:
        return json.loads((self.round / "receipt.json").read_text())

    def rows(self, bundle: Path | None = None) -> dict[str, Any]:
        evidence = json.loads(((bundle or self.out) / export.EVIDENCE).read_text())
        return {r["id"]: r for r in evidence["rows"]}

    # Tests ---------------------------------------------------------------------------

    def test_real_round_build_and_verify_exit_0(self) -> None:
        code, stdout, stderr = self.cli("build", str(self.round), "--output", "out")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertIn("approval_state=none approved=false", stdout)
        code, stdout, _ = self.cli("verify", "out")
        self.assertEqual(code, 0, stdout)
        self.assertIn("verdict=accepted approved=false", stdout)
        receipt = self.receipt()
        self.assertGreater(len(receipt["verifying_key"]), 1000)
        release_id = bytes(receipt["certificate"]["release_id"]).hex()
        projection = json.loads((self.out / export.PROJECTION).read_text())
        self.assertEqual(projection["format"], export.PROTOCOL_PROJECTION_FORMAT)
        self.assertIs(projection["synthetic"], True)
        # State v2 of the released child names the registered model (#241, DEC-9).
        registry = json.loads((ROOT / "specs/models/model-registry-v1.json").read_text())
        self.assertEqual(projection["model_id"], receipt["released"]["child"]["model_id"])
        self.assertIn(projection["model_id"], [m["model_id"] for m in registry["models"]])
        self.assertEqual(projection["release_id"], release_id)
        self.assertEqual(projection["threshold"], 2)
        self.assertEqual(
            projection["roots"]["child_state"], bytes(receipt["certificate"]["child"]).hex()
        )
        rows = self.rows()
        check = rows["receipt-verification"]
        self.assertEqual((check["status"], check["tool"]), ("passed", export.RECEIPT_VERIFIER))
        self.assertEqual(check["verifier"]["exit_code"], 0)
        self.assertIsNone(check["verifier"]["code"])
        self.assertEqual(check["verifier"]["sha256"], digest(export.DEFAULT_VERIFIER.read_bytes()))
        self.assertRegex(check["verifier"]["source_commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(
            check["subject_sha256"], digest((self.round / "receipt.json").read_bytes())
        )
        certificate = rows["release-certificate"]
        self.assertEqual(certificate["status"], "passed")
        self.assertEqual(certificate["subject_sha256"], canonical_digest(receipt["certificate"]))
        self.assertEqual(rows["receipt-schema"]["status"], "passed")
        self.assertEqual(rows["observer-table"]["status"], "unsupported")
        # The unresolved cells are named, and none of them is exported.
        for cell in ["accountant_root", "denominator", "model", "timing"]:
            self.assertIn(cell, rows["observer-table"]["reason"])
            self.assertNotIn(cell, projection)
        for client in projection["training_clients"]:
            self.assertEqual(rows[f"proof-verification:{client}"]["status"], "passed")
        # Only the projection leaves: no weighted sum, share, envelope, packet or key.
        files = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(
            files,
            sorted(
                [
                    export.EVIDENCE,
                    export.LIMITATIONS_FILE,
                    export.MANIFEST,
                    export.ANCHOR,
                    export.POLICY,
                    export.PROJECTION,
                ]
            ),
        )
        # The manifest and policy name the forbidden fields as values, never as keys.
        for name in [export.PROJECTION, export.EVIDENCE]:
            text = (self.out / name).read_text()
            for word in ["weighted_sum", "shares", "envelope", "blind", "verifying_key"]:
                self.assertNotIn(word, text, name)
        secrets = [bytes(s[k]).hex() for s in receipt["shares"] for k in ["share", "blind"]]
        secrets += [bytes(c["proof"]).hex() for c in receipt["accepted"]]
        secrets += [bytes(receipt["permit"]["signature"]).hex(), receipt["verifying_key"]]
        for name in files:
            data = (self.out / name).read_bytes()
            if name.endswith(".json"):
                export.forbidden_keys(json.loads(data), name)
            for value in secrets:
                self.assertNotIn(value.encode(), data, name)
        limitations = (self.out / export.LIMITATIONS_FILE).read_text().splitlines()
        for notice in export.PROTOCOL_NOTICES:
            self.assertIn(notice, limitations)
        self.assertNotIn(export.SYNTHETIC_NOTICE, limitations)
        # The round policy is proposed with null approval: publication stays refused.
        policy = json.loads((ROOT / export.ROUND_POLICY).read_text())
        self.assertEqual((policy["status"], policy["human_approval"]), ("proposed", None))
        self.assertEqual(self.manifest()["approval_state"], "none")
        code, stdout, _ = self.cli("verify", "out", "--for-publication")
        self.assertEqual(code, 3)
        self.assertIn("code=export-publication-human-review-pending", stdout)

    def test_receipt_rejects_malformed_or_oversized_verifying_key(self) -> None:
        receipt = self.receipt()
        key = receipt["verifying_key"]
        wrong_kind = key[:20] + "01" + key[22:]
        for invalid in (123, "g" + key[1:], key[:-1], wrong_kind, key + "00", "ab" * 32769):
            with self.subTest(invalid_type=type(invalid).__name__):
                receipt["verifying_key"] = invalid
                (self.round / "receipt.json").write_text(json.dumps(receipt))
                code, stdout, stderr = self.cli("build", str(self.round), "--output", "out")
                self.assertEqual(code, 3, stdout + stderr)
                self.assertIn("export-input-receipt-verifying-key-encoding", stdout)
                self.assertFalse(self.out.exists())

    def test_receipt_rejects_long_hex_outside_verifying_key(self) -> None:
        receipt = self.receipt()
        key = receipt["verifying_key"]
        for field in ("profile", "verifying_key"):
            with self.subTest(nested_field=field):
                receipt["certificate"][field] = key
                (self.round / "receipt.json").write_text(json.dumps(receipt))
                code, stdout, stderr = self.cli("build", str(self.round), "--output", "out")
                self.assertEqual(code, 3, stdout + stderr)
                self.assertIn("export-input-public-string-policy", stdout)
                self.assertFalse(self.out.exists())
                del receipt["certificate"][field]

    def test_model_id_comes_only_from_an_accepted_receipt(self) -> None:
        # Another model name in the child is refused by the verifier, so it is never
        # exported; a projection without the identifier is outside the closed scope.
        receipt = self.receipt()
        receipt["released"]["child"]["model_id"] = "another-model"
        (self.round / "receipt.json").write_text(json.dumps(receipt))
        with self.assertRaises(export.ReceiptRejected) as caught:
            export.build(self.round, self.out)
        self.assertEqual(caught.exception.row["verifier"]["exit_code"], 3)
        self.assertFalse(self.out.exists())
        shutil.copyfile(self.demo / "receipt.json", self.round / "receipt.json")
        export.build(self.round, self.out)
        projection = json.loads((self.out / export.PROJECTION).read_text())
        for missing in (None, ""):
            with self.subTest(model_id=missing):
                self.replace(export.PROJECTION, dict(projection, model_id=missing))
                self.assertRejected("export-projection-scope", export.PROJECTION)

    def test_receipt_with_released_model_changed_is_not_exported(self) -> None:
        receipt = self.receipt()
        receipt["released"]["model"] += 1
        (self.round / "receipt.json").write_text(json.dumps(receipt))
        row, printed = export.receipt_verification(
            self.round / "receipt.json", self.round / "anchors.json", export.DEFAULT_VERIFIER
        )
        self.assertEqual(row["status"], "failed")
        self.assertIsNone(printed)
        self.assertEqual(row["verifier"]["exit_code"], 3)
        self.assertEqual(row["verifier"]["code"], "release-certificate-mismatch")
        with self.assertRaises(export.ReceiptRejected) as caught:
            export.build(self.round, self.out)
        self.assertEqual(caught.exception.code, "export-receipt-rejected")
        self.assertEqual(caught.exception.row["status"], "failed")
        self.assertFalse(self.out.exists())
        code, stdout, _ = self.cli("build", str(self.round), "--output", "out")
        self.assertEqual(code, 3)
        self.assertIn(
            "verdict=rejected code=export-receipt-rejected path=round:receipt.json "
            "verifier_code=release-certificate-mismatch",
            stdout,
        )
        self.assertNotIn("status=exported", stdout)
        self.assertFalse(self.out.exists())

    def test_substituted_file_in_real_bundle_rejected(self) -> None:
        self.assertEqual(self.cli("build", str(self.round), "--output", "out")[0], 0)
        substituted = self.tmp / "substituted"
        shutil.copytree(self.out, substituted)
        (substituted / export.PROJECTION).write_text("{}\n")
        code, stdout, _ = self.cli("verify", "substituted")
        self.assertEqual(code, 3)
        self.assertIn(
            f"verdict=rejected code=export-digest-mismatch path={export.PROJECTION}", stdout
        )
        # A rehashed evidence file cannot downgrade or fake the delegated receipt check.
        evidence = json.loads((self.out / export.EVIDENCE).read_text())
        record = next(r for r in evidence["rows"] if r["id"] == "receipt-verification")
        exit_2 = dict(record["verifier"], exit_code=2)
        for changed, code_name in [
            (dict(record, status="failed"), "export-receipt-check-claimed"),
            ({k: v for k, v in record.items() if k != "verifier"}, "export-receipt-check-claimed"),
            (dict(record, verifier=exit_2), "export-receipt-check-claimed"),
            (
                dict(record, status="unsupported", verifier=exit_2),
                "export-receipt-verification-required",
            ),
        ]:
            bad = copy.deepcopy(evidence)
            bad["rows"] = [changed if r is record else r for r in evidence["rows"]]
            self.replace(export.EVIDENCE, bad)
            self.assertRejected(code_name, export.EVIDENCE)
        self.replace(export.EVIDENCE, evidence)
        self.assertEqual(export.verify(self.out)["verdict"], "accepted")

    def test_missing_anchors_or_verifier_exit_2_never_passed(self) -> None:
        (self.round / "anchors.json").unlink()
        code, stdout, stderr = self.cli("build", str(self.round), "--output", "out")
        self.assertEqual(code, 2)
        self.assertNotIn("verdict", stdout)
        self.assertIn("error=usage reason=round-input-missing:anchors.json", stderr)
        self.assertFalse(self.out.exists())
        shutil.copyfile(self.demo / "anchors.json", self.round / "anchors.json")
        missing = self.tmp / "no-such-fzkml-verify"
        code, stdout, stderr = self.cli(
            "build", str(self.round), "--output", "out", "--verifier", str(missing)
        )
        self.assertEqual(code, 2)
        self.assertIn("receipt-verification-unsupported", stderr)
        self.assertFalse(self.out.exists())
        row, _ = export.receipt_verification(
            self.round / "receipt.json", self.round / "anchors.json", missing
        )
        self.assertEqual((row["status"], row["verifier"]["sha256"]), ("unsupported", None))
        # A verifier exiting 2 (usage or I/O error) gives no verdict, never `passed`.
        usage = self.tmp / "fzkml-verify-usage"
        usage.write_text('#!/bin/sh\necho \'{"accepted":true,"release_id":"00"}\'\nexit 2\n')
        usage.chmod(0o755)
        row, printed = export.receipt_verification(
            self.round / "receipt.json", self.round / "anchors.json", usage
        )
        self.assertEqual(
            (row["status"], row["verifier"]["exit_code"], printed), ("unsupported", 2, None)
        )
        with self.assertRaises(export.UsageError):
            export.build(self.round, self.out, verifier=usage)
        # A receipt that is not a valid receipt-v1 document is refused before delegation.
        receipt = self.receipt()
        del receipt["shares"]
        (self.round / "receipt.json").write_text(json.dumps(receipt))
        with self.assertRaises(export.Rejected) as caught:
            export.build(self.round, self.out)
        self.assertEqual(
            (caught.exception.code, caught.exception.path),
            ("export-receipt-schema", "round:receipt.json"),
        )

    def test_forbidden_field_in_real_projection_rejected(self) -> None:
        export.build(self.round, self.out)
        projection = json.loads((self.out / export.PROJECTION).read_text())
        receipt = self.receipt()
        for field, value in [
            ("weighted_sum", receipt["released"]["weighted_sum"]),
            ("aggregate_shares", receipt["shares"]),
            ("accepted_envelopes", ["x"]),
            ("model", receipt["released"]["model"]),
        ]:
            with self.assertRaises(export.Rejected) as caught:
                export.check_projection(dict(projection, **{field: value}))
            self.assertIn(
                caught.exception.code,
                {"export-forbidden-field", "export-projection-field-not-allowlisted"},
            )
        self.replace(export.PROJECTION, dict(projection, weighted_sum=36))
        self.assertRejected("export-forbidden-field", export.PROJECTION)
        # A protocol-run projection never claims real participant data.
        with self.assertRaises(export.Rejected) as caught:
            export.check_projection(dict(projection, synthetic=False))
        self.assertEqual(caught.exception.code, "export-projection-scope")


if __name__ == "__main__":
    unittest.main()
