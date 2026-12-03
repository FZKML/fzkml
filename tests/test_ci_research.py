"""Synthetic control fixtures only: these tests never establish a real proof."""

from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from test_s04_ci import fake_receipt

from fzkml_ci.benchmark import compare
from fzkml_ci.inventory import generate
from fzkml_ci.release import inventory, sha, source_archive, verify
from fzkml_ci.research import (
    execute,
    initialize,
    profile,
    proof_command,
    proof_results,
    reconcile,
    run,
)
from fzkml_ci.validate import ROOT, Invalid, load
from fzkml_ci.workflow import check_research_workflow


def proof_fixture() -> dict[str, Any]:
    # Made-up successful records exercise validators; no cryptographic execution.
    value: dict[str, Any] = load(ROOT / "examples" / "results.json")
    value["results"] = value["results"][:3]
    for row in value["results"]:
        row["outcome"] = {"status": "successful", "reason": "Synthetic unit fixture only."}
        row["scenario"]["security_mode"] = "research"
        row["scenario"]["backend"] = "test-fixture"
        for field in ["program_digest", "circuit_digest", "parameters_digest", "key_digest"]:
            row["scenario"][field] = "sha256:" + "1" * 64
        row["provenance"].update(
            source_commit="1" * 40, workflow_run=1, dependency_digest="sha256:" + "1" * 64
        )
        row["repetitions"] = [
            {
                "id": "fixture",
                "attempt": 1,
                "status": "successful",
                "timeout": False,
                "excluded": False,
                "reason": "unit fixture",
                "measurements": [],
                "quality": "pass",
            }
        ]
    return value


class ProofGateTests(unittest.TestCase):
    def test_placeholder_and_missing_adapter_fail(self) -> None:
        with patch("fzkml_ci.research.load", return_value={"version": 1, "status": "unavailable"}):
            with self.assertRaises(Invalid):
                proof_command()
        with self.assertRaises(Invalid):
            proof_results(load(ROOT / "examples" / "results.json"))

    def test_mandatory_cases_and_mode(self) -> None:
        value = proof_fixture()
        proof_results(value)
        for mode in ["synthetic-test", "production-declared"]:
            bad = copy.deepcopy(value)
            bad["results"][0]["scenario"]["security_mode"] = mode
            with self.assertRaises(Invalid):
                proof_results(bad)
        value["results"].pop()
        with self.assertRaises(Invalid):
            proof_results(value)

    def test_skips_timeouts_mock_and_zero_identity_fail(self) -> None:
        for field, value in [("excluded", True), ("timeout", True), ("status", "failed")]:
            bad = proof_fixture()
            bad["results"][0]["repetitions"][0][field] = value
            with self.assertRaises(Invalid):
                proof_results(bad)
        for field, value in [("backend", "mock"), ("program_digest", "sha256:" + "0" * 64)]:
            bad = proof_fixture()
            bad["results"][0]["scenario"][field] = value
            with self.assertRaises(Invalid):
                proof_results(bad)


class JournalTests(unittest.TestCase):
    def test_initial_manifest_and_unavailable_repetitions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initial = initialize("protocol-invariants", path)
            self.assertEqual([r["status"] for r in initial["repetitions"]], ["not-started"])
            self.assertEqual(run("protocol-invariants", path), 1)
            self.assertEqual([r["status"] for r in load(path)["repetitions"]], ["not-run"])

    def test_failure_retained_with_bounded_reproducer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("contract", path)
            with patch(
                "fzkml_ci.research.execute",
                side_effect=[("completed", 1.0), ("failed", 2.0), ("timed-out", 3.0)],
            ):
                self.assertEqual(run("contract", path), 1)
            final = load(path)
            self.assertEqual(
                [r["status"] for r in final["repetitions"]], ["completed", "failed", "timed-out"]
            )
            self.assertLess((path.parent / "reproducer.json").stat().st_size, 1000)

    def test_partial_journal_survives_interrupted_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("contract", path)
            with patch(
                "fzkml_ci.research.execute", side_effect=[("completed", 1.0), KeyboardInterrupt]
            ):
                with self.assertRaises(KeyboardInterrupt):
                    run("contract", path)
            self.assertEqual(
                [r["status"] for r in load(path)["repetitions"]],
                ["completed", "running", "not-started"],
            )

    def test_timeout_and_failure_are_real_process_results(self) -> None:
        self.assertEqual(execute([sys.executable, "-c", "raise SystemExit(1)"], 1, 1)[0], "failed")
        self.assertEqual(
            execute([sys.executable, "-c", "import time; time.sleep(5)"], 0.05, 1)[0], "timed-out"
        )

    def test_reconciliation_never_infers_repetitions(self) -> None:
        jobs = {
            "jobs": [
                {"id": i, "status": "completed", "conclusion": c}
                for i, c in enumerate(["success", "cancelled", "timed_out", "failure", "skipped"])
            ]
        }
        value = reconcile(jobs, None)
        self.assertEqual(value["status"], "inconclusive")
        self.assertEqual(len(value["jobs"]), 5)
        self.assertTrue(all(j["repetitions"] == "unknown-without-journal" for j in value["jobs"]))

    def test_allowlist_and_budget(self) -> None:
        with self.assertRaises(Invalid):
            profile("../../arbitrary")
        with patch(
            "fzkml_ci.research.load", return_value=dict(profile("contract"), repetitions=500)
        ):
            with self.assertRaises(Invalid):
                profile("contract")


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()

    def source(self, path: str) -> bytes:
        return subprocess.check_output(["git", "show", f"{self.commit}:{path}"], cwd=ROOT)

    def bundle(self, directory: Path) -> None:
        receipt = fake_receipt()
        receipt.update(source_commit=self.commit, workflow_run=17)
        fixture = (
            "sha256:" + hashlib.sha256(self.source("assets/public/numeric-v1.json")).hexdigest()
        )
        for key, path in [
            ("contract_digest", "specs/numeric-contract-v1.json"),
            ("program_digest", "crates/fzkml-core/src/lib.rs"),
            ("circuit_digest", "crates/fzkml-core/src/proof.rs"),
        ]:
            receipt[key] = "sha256:" + hashlib.sha256(self.source(path)).hexdigest()
        results = proof_fixture()
        results["schema_version"] = "1.1.0"
        for row in results["results"]:
            row["schema_version"] = "1.1.0"
            row["provenance"].update(
                execution_kind="github-actions",
                source_commit=self.commit,
                workflow_run=17,
                workflow_path=".github/workflows/reports.yml",
                dependency_digest="sha256:"
                + hashlib.sha256(self.source("Cargo.lock") + self.source("uv.lock")).hexdigest(),
            )
            row["scenario"].update(
                statement="public-exact-linear-three-client",
                relation_version="fzknum-1.0.0",
                backend=receipt["backend"],
                **{
                    key: receipt[key]
                    for key in (
                        "program_digest",
                        "circuit_digest",
                        "parameters_digest",
                        "key_digest",
                    )
                },
            )
            for kind in ("model", "dataset"):
                row["scenario"][kind] = dict(
                    id=f"synthetic:s04-{kind}",
                    version="numeric-v1",
                    digest=fixture,
                    license="Apache-2.0",
                    publication="permitted",
                )
        (directory / "libfzkml_core.rlib").write_bytes(b"dummy library for metadata tests")
        (directory / "REPRODUCE.md").write_bytes(self.source("docs/REPRODUCE.md"))
        (directory / "source.tar.gz").write_bytes(gzip.compress(source_archive(self.commit)))
        (directory / "dependencies.json").write_text(json.dumps(generate()))
        (directory / "proof-check.json").write_text(json.dumps(receipt))
        (directory / "results.json").write_text(json.dumps(results))
        (directory / "manifest.json").write_text(
            json.dumps(inventory(directory, self.commit, "v0.0.0"))
        )

    def rehash(self, directory: Path, filename: str) -> None:
        manifest = load(directory / "manifest.json")
        manifest["files"][filename] = sha(directory / filename)
        (directory / "manifest.json").write_text(json.dumps(manifest))

    def test_rehashed_archive_with_nested_canary_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            path = directory / "source.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                content = b'{"record":"FZKML_FORBIDDEN_RESTRICTED_DATASET-dummy"}'
                member = tarfile.TarInfo("nested/unreleased.json")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
            self.rehash(directory, path.name)
            with self.assertRaisesRegex(Invalid, "release-source-archive-mismatch"):
                verify(directory, self.commit, "v0.0.0", attest=False)

    def test_rehashed_dependency_or_relation_substitution_is_refused(self) -> None:
        for filename, key, expected in [
            ("dependencies.json", "lock_digests", "release-dependency-inventory-mismatch"),
            ("proof-check.json", "contract_digest", "release-relation-mismatch"),
            ("proof-check.json", "workflow_run", "release-proof-execution-mismatch"),
        ]:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self.bundle(directory)
                artifact = load(directory / filename)
                if key == "lock_digests":
                    artifact[key]["Cargo.lock"] = "2" * 64
                elif key == "workflow_run":
                    artifact[key] = 18
                else:
                    artifact[key] = "sha256:" + "2" * 64
                (directory / filename).write_text(json.dumps(artifact))
                self.rehash(directory, filename)
                with self.assertRaisesRegex(Invalid, expected):
                    verify(directory, self.commit, "v0.0.0", attest=False)

    def test_missing_artifact_rejects_before_attestation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            (directory / "source.tar.gz").unlink()
            with patch("fzkml_ci.release.subprocess.run") as verifier:
                with self.assertRaisesRegex(Invalid, "release-extra-file"):
                    verify(directory, self.commit, "v0.0.0")
                verifier.assert_not_called()

    def test_results_source_binding_survives_rehashed_artifact_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            results = load(directory / "results.json")
            results["results"][0]["provenance"]["source_commit"] = "2" * 40
            (directory / "results.json").write_text(json.dumps(results))
            manifest = load(directory / "manifest.json")
            manifest["files"]["results.json"] = sha(directory / "results.json")
            (directory / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(Invalid, "results-source-mismatch"):
                verify(directory, self.commit, "v0.0.0", attest=False)

    def test_binary_and_manifest_tampering_detected(self) -> None:
        for filename in ["libfzkml_core.rlib", "manifest.json"]:
            with tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                self.bundle(directory)
                verify(directory, self.commit, "v0.0.0", attest=False)
                if filename == "manifest.json":
                    value = load(directory / filename)
                    value["commit"] = "2" * 40
                    (directory / filename).write_text(json.dumps(value))
                else:
                    (directory / filename).write_bytes(b"tampered")
                with self.assertRaises(Invalid):
                    verify(directory, self.commit, "v0.0.0", attest=False)

    def test_identity_constrained_verification_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            with patch("fzkml_ci.release.subprocess.run") as verifier:
                verify(directory, self.commit, "v0.0.0")
                self.assertEqual(verifier.call_count, 2)
                command = verifier.call_args.args[0]
                for option in [
                    "--repo",
                    "--signer-workflow",
                    "--source-digest",
                    "--source-ref",
                    "--deny-self-hosted-runners",
                ]:
                    self.assertIn(option, command)
            with patch(
                "fzkml_ci.release.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "gh"),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    verify(directory, self.commit, "v0.0.0")

    def test_extra_files_and_symlinks_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.bundle(directory)
            (directory / "unexpected").write_text("extra")
            with self.assertRaises(Invalid):
                verify(directory, self.commit, "v0.0.0", attest=False)
            (directory / "unexpected").unlink()
            (directory / "libfzkml_core.rlib").unlink()
            (directory / "libfzkml_core.rlib").symlink_to(directory / "source.tar.gz")
            with self.assertRaises(Invalid):
                verify(directory, self.commit, "v0.0.0", attest=False)


class BenchmarkTests(unittest.TestCase):
    def fixture(self) -> dict[str, Any]:
        row: dict[str, Any] = proof_fixture()["results"][0]
        row["benchmark"] = {
            "workload_digest": "sha256:" + "1" * 64,
            "warmups": 0,
            "setup_amortization": "none",
            "cached_work": "none",
            "quality_threshold": "unit fixture only",
            "phases": {
                p: "unavailable"
                for p in ["setup", "witness", "prove", "aggregate", "verify", "transfer", "total"]
            },
            "resources": {
                p: "unavailable: unit fixture"
                for p in ["peak_memory", "proof_bytes", "communication"]
            },
        }
        row["benchmark"]["phases"]["total"] = "measured"
        row["repetitions"] *= 2
        row["repetitions"] = [copy.deepcopy(r) for r in row["repetitions"]]
        for i, rep in enumerate(row["repetitions"]):
            rep["id"] = str(i)
            rep["measurements"] = [
                {"phase": "total", "quantity": "time", "unit": "s", "value": i + 1}
            ]
        return row

    def test_comparison_stays_diagnostic_with_raw_variance(self) -> None:
        row = self.fixture()
        value = compare(row, row)
        self.assertEqual(value["status"], "diagnostic")
        self.assertEqual(value["distributions"][0]["variance_seconds2"], 0.5)

    def test_unmatched_work_and_hidden_setup_rejected(self) -> None:
        row = self.fixture()
        mutations: list[Callable[[dict[str, Any]], None]] = [
            lambda r: r["scenario"].update(numerical_semantics="different"),
            lambda r: r["provenance"]["hardware"].update(cpu="different"),
            lambda r: r["benchmark"].update(cached_work="precomputed"),
            lambda r: r["benchmark"]["phases"].update(setup="measured"),
        ]
        for mutation in mutations:
            bad = copy.deepcopy(row)
            mutation(bad)
            with self.assertRaises(Invalid):
                compare(row, bad)


class PolicyTests(unittest.TestCase):
    def test_workflow_mutations_need_review(self) -> None:
        for name in [
            "research.yml",
            "research-reconcile.yml",
            "gpu.yml",
            "release.yml",
            "codeql.yml",
            "cpu.yml",
        ]:
            data = (ROOT / ".github" / "workflows" / name).read_bytes()
            check_research_workflow(name, data)
            with self.assertRaises(Invalid):
                check_research_workflow(name, data.replace(b"ubuntu-24.04", b"self-hosted"))

    def test_inventory_includes_transitive_and_tooling(self) -> None:
        document = generate()
        packages = {p["name"] for p in document["sbom"]["packages"]}
        self.assertTrue({"rpds-py", "attrs", "uv", "fzkml-core"} <= packages)
        self.assertEqual(document, generate())


if __name__ == "__main__":
    unittest.main()
