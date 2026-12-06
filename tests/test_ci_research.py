"""Synthetic control fixtures only: these tests never establish a real proof."""

from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml
from test_s04_ci import fake_receipt

from fzkml_ci.benchmark import compare
from fzkml_ci.inventory import generate
from fzkml_ci.release import inventory, sha, source_archive, verify
from fzkml_ci.research import (
    UNAVAILABLE_REPORT,
    declared_unavailable,
    execute,
    initialize,
    profile,
    proof_command,
    proof_results,
    reconcile,
    run,
)
from fzkml_ci.s04 import summary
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

    def unavailable_journal(self, directory: Path) -> tuple[Path, int]:
        path = directory / "journal.json"
        initialize("protocol-invariants", path)
        return path, run("protocol-invariants", path)

    def test_declared_unavailable_report_accepts_only_expected_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, code = self.unavailable_journal(Path(temporary))
            self.assertEqual(code, 1)
            declared_unavailable("protocol-invariants", code, load(path))

    def test_declared_unavailable_report_rejects_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, _ = self.unavailable_journal(Path(temporary))
            with self.assertRaisesRegex(Invalid, "unexpected-exit"):
                declared_unavailable("protocol-invariants", 0, load(path))
            # A profile that actually runs and exits 0 is not a declared placeholder.
            contract = Path(temporary) / "contract.json"
            initialize("contract", contract)
            with patch("fzkml_ci.research.execute", return_value=("completed", 1.0)):
                self.assertEqual(run("contract", contract), 0)
            with self.assertRaisesRegex(Invalid, "profile-has-task"):
                declared_unavailable("contract", 0, load(contract))

    def test_declared_unavailable_report_rejects_failed_status(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, code = self.unavailable_journal(Path(temporary))
            for status, repetition in [
                ("failed", "failed"),
                ("completed", "completed"),
                ("unavailable", "completed"),
            ]:
                state = load(path)
                state["status"] = status
                state["repetitions"][0]["status"] = repetition
                with self.assertRaises(Invalid):
                    declared_unavailable("protocol-invariants", code, state)
            state = load(path)
            state["profile"] = "integration"
            with self.assertRaises(Invalid):
                declared_unavailable("protocol-invariants", code, state)

    def test_summary_never_prints_passed_for_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path, _ = self.unavailable_journal(Path(temporary))
            text = summary(path)
            self.assertIn(UNAVAILABLE_REPORT, text)
            self.assertNotIn("passed", text.replace("not passed", ""))
            self.assertNotIn("success", text.lower().replace("do not establish success", ""))

    def test_reconcile_keeps_unavailable_distinct_from_success(self) -> None:
        jobs = {
            "jobs": [
                {"id": 1, "name": "integration (integration)", "status": "completed"}
                | {"conclusion": "success"},
                {
                    "id": 2,
                    "name": "declared-unavailable (protocol-invariants, not run, not passed)",
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "id": 3,
                    "name": "declared-unavailable (protocol-invariants, not run, not passed)",
                    "status": "completed",
                    "conclusion": "failure",
                },
            ]
        }
        value = reconcile(jobs, None)
        states = [job["reported_state"] for job in value["jobs"]]
        self.assertEqual(
            states,
            ["success", "unavailable-not-run-not-passed", "declared-unavailable-check-failure"],
        )
        self.assertEqual(value["status"], "inconclusive")
        self.assertTrue(all(j["repetitions"] == "unknown-without-journal" for j in value["jobs"]))

    def test_protocol_invariants_is_reported_outside_the_integration_matrix(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/language.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(
            workflow["jobs"]["integration"]["strategy"]["matrix"]["profile"], ["integration"]
        )
        job = workflow["jobs"]["declared-unavailable"]
        self.assertEqual(job["if"], workflow["jobs"]["integration"]["if"])
        self.assertNotIn("continue-on-error", job)
        for forbidden in ["CI-16", "CI-17", "pass"]:
            self.assertNotIn(forbidden, job["name"].replace("not passed", ""))
        script = "\n".join(step.get("run", "") for step in job["steps"])
        self.assertIn("./scripts/research run protocol-invariants", script)
        self.assertIn(
            './scripts/research declared-unavailable protocol-invariants --run-exit "$code"',
            script,
        )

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

    def test_action_bump_without_digest_update_fails(self) -> None:
        # OS-20 (#208): an action pin change is a reviewed workflow change; the
        # digest registry must move in the same PR, as #137 and #157 show.
        codeql = (ROOT / ".github/workflows/codeql.yml").read_bytes()
        current = re.search(rb"github/codeql-action/init@([0-9a-f]{40})", codeql)
        assert current is not None
        pins = {
            "codeql.yml": (current.group(1), b"f" * 40),
            "release.yml": (
                b"actions/attest-build-provenance@",
                b"actions/attest-build-provenance@0",
            ),
        }
        for name, (old, new) in pins.items():
            data = (ROOT / ".github" / "workflows" / name).read_bytes()
            self.assertIn(old, data)
            with self.assertRaisesRegex(Invalid, "workflow-review-required"):
                check_research_workflow(name, data.replace(old, new, 1))

    def test_codeql_subactions_share_one_version(self) -> None:
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text()
        refs = re.findall(r"uses:\s*github/codeql-action/([\w-]+)@([0-9a-f]{40})", workflow)
        self.assertEqual({name for name, _ in refs}, {"init", "analyze"})
        self.assertEqual(len({ref for _, ref in refs}), 1)
        config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
        actions = [u for u in config["updates"] if u["package-ecosystem"] == "github-actions"]
        self.assertEqual(len(actions), 1)
        patterns = [p for group in actions[0]["groups"].values() for p in group["patterns"]]
        self.assertIn("github/codeql-action*", patterns)

    def test_deferred_majors_are_ignored_by_dependabot(self) -> None:
        config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
        cargo = [u for u in config["updates"] if u["package-ecosystem"] == "cargo"][0]
        ignored = {rule["dependency-name"]: rule["versions"] for rule in cargo["ignore"]}
        self.assertEqual(
            ignored, {"ark-*": [">=0.6.0"], "pyo3": [">=0.24.0"], "sha2": [">=0.11.0"]}
        )

    def test_inventory_includes_transitive_and_tooling(self) -> None:
        document = generate()
        packages = {p["name"] for p in document["sbom"]["packages"]}
        self.assertTrue({"rpds-py", "attrs", "uv", "fzkml-core"} <= packages)
        self.assertEqual(document, generate())


if __name__ == "__main__":
    unittest.main()
