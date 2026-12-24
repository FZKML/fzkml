"""CI security/status mutations; fake receipt metadata is never proof execution."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from fzkml_ci import research as research_cli
from fzkml_ci.publication import authorize, policy_digest, preflight
from fzkml_ci.publication import main as publication_main
from fzkml_ci.report import render, write_report
from fzkml_ci.research import initialize, profile, reconcile, run, write
from fzkml_ci.s04 import DIGESTS, artifact_tree, journal, proof_receipt, summary, verify_required
from fzkml_ci.validate import ROOT, Invalid, load, validate_bundle, validate_result
from fzkml_ci.workflow import check_repository


def fake_receipt() -> dict[str, Any]:
    # Validator fixture only; production obtains this from a freshly built native extension.
    return {
        "version": 1,
        "backend": "ark-groth16-0.5.0-bn254",
        "proof_mode": "research-real",
        "assurance": "public-arithmetic-only",
        "source_commit": "1" * 40,
        "source_dirty": False,
        "verified": True,
        "proof_bytes": 128,
        "expected_output": 9,
        "oracle_matches": True,
        "negatives": {
            k: True
            for k in [
                "changed-output",
                "changed-public-count",
                "wrong-verifying-key",
                "malformed-proof",
                "trailing-proof-byte",
            ]
        },
        "seconds": {
            k: 0.1
            for k in [
                "prepare",
                "setup",
                "witness",
                "prove",
                "verify",
                "negative-setup",
                "negative-verify",
                "end-to-end",
            ]
        },
        "workflow_run": None,
        "limitations": ["Synthetic unit metadata, not a proof."],
        **{k: "sha256:" + "1" * 64 for k in DIGESTS},
    }


def script_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GenuineBoundaryTests(unittest.TestCase):
    def test_no_false_green_required_aggregate(self) -> None:
        required = {
            "foundation": "success",
            "proof": "success",
            "conformance": "success",
            "registry": "success",
        }
        self.assertTrue(verify_required(required))
        for name in required:
            for outcome in [
                "failure",
                "skipped",
                "cancelled",
                "timed_out",
                "neutral",
                "",
                "pending",
            ]:
                self.assertFalse(verify_required(dict(required, **{name: outcome})))
        required.pop("proof")
        self.assertFalse(verify_required(required))

    def test_mock_mode_skip_or_missing_negative_rejected(self) -> None:
        value = fake_receipt()
        proof_receipt(value, "1" * 40)
        for field, replacement in [
            ("backend", "mock"),
            ("proof_mode", "development"),
            ("assurance", "private-training"),
            ("verified", False),
            ("oracle_matches", False),
            ("source_commit", "2" * 40),
            ("proof_bytes", 0),
            ("expected_output", 10),
        ]:
            bad = copy.deepcopy(value)
            bad[field] = replacement
            with self.assertRaises(Invalid):
                proof_receipt(bad, "1" * 40)
        for name in value["negatives"]:
            bad = copy.deepcopy(value)
            bad["negatives"].pop(name)
            with self.assertRaises(Invalid):
                proof_receipt(bad)
            bad = copy.deepcopy(value)
            bad["negatives"][name] = "skipped"
            with self.assertRaises(Invalid):
                proof_receipt(bad)

    def test_missing_identity_dirty_hosted_or_nonfinite_time_rejected(self) -> None:
        for name in DIGESTS:
            bad = fake_receipt()
            bad[name] = "sha256:" + "0" * 64
            with self.assertRaises(Invalid):
                proof_receipt(bad)
        bad = fake_receipt()
        bad.update(workflow_run=1, source_dirty=True)
        with self.assertRaises(Invalid):
            proof_receipt(bad)
        bad = fake_receipt()
        bad["seconds"]["prove"] = float("nan")
        with self.assertRaises(Invalid):
            proof_receipt(bad)

    def test_negative_adapter_accepts_only_real_false_or_rejection(self) -> None:
        module = script_module("s04_proof")
        self.assertTrue(module.rejected(lambda: False))
        self.assertFalse(module.rejected(lambda: True))
        self.assertFalse(module.rejected(lambda: "false"))
        self.assertFalse(module.rejected(lambda: None))

        def invalid_encoding() -> bool:
            raise ValueError("synthetic-invalid-proof")

        self.assertTrue(module.rejected(invalid_encoding))


class JournalBoundaryTests(unittest.TestCase):
    def test_incomplete_repetition_never_completed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state = initialize("contract", Path(temporary) / "journal.json")
            for status in [
                "not-started",
                "running",
                "skipped",
                "inconclusive",
                "not-run",
                "timed-out",
            ]:
                state["status"] = "completed"
                state["repetitions"][0]["status"] = status
                with self.assertRaises(Invalid):
                    journal(state)

    def test_unavailable_dependency_has_no_measurements(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            initialize("protocol-invariants", path)
            self.assertEqual(run("protocol-invariants", path), 1)
            state = load(path)
            self.assertEqual(state["status"], "unavailable")
            self.assertTrue(all(r["seconds"] is None for r in state["repetitions"]))
            self.assertIn("unavailable", summary(path))

    def test_missing_lost_cancelled_metadata_stays_inconclusive(self) -> None:
        value = reconcile(
            {
                "jobs": [
                    {"id": i, "status": "completed", "conclusion": status}
                    for i, status in enumerate(["skipped", "cancelled", "timed_out", "failure"])
                ]
            },
            None,
        )
        self.assertEqual(value["status"], "inconclusive")
        self.assertEqual(len(value["jobs"]), 4)
        self.assertTrue(all(j["repetitions"] == "unknown-without-journal" for j in value["jobs"]))
        with tempfile.TemporaryDirectory() as temporary:
            self.assertIn("inconclusive", summary(Path(temporary) / "missing.json"))

    def test_unsafe_artifacts_and_secret_fields_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            initialize("contract", directory / "journal.json")
            artifact_tree(directory)
            (directory / "witness.txt").write_text("synthetic-should-not-publish")
            with self.assertRaises(Invalid):
                artifact_tree(directory)
            (directory / "witness.txt").unlink()
            value = load(directory / "journal.json")
            value["raw_environment"] = "FZKML_FORBIDDEN_SECRET_SYNTHETIC"
            write(directory / "journal.json", value)
            with self.assertRaises(Invalid):
                artifact_tree(directory)

    def test_symlink_artifact_or_output_parent_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            initialize("contract", directory / "journal.json")
            (directory / "proof-check.json").symlink_to(directory / "journal.json")
            with self.assertRaises(Invalid):
                artifact_tree(directory)
        (ROOT / ".tools").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / ".tools") as temporary:
            directory = Path(temporary)
            (directory / "redirect").symlink_to(directory, target_is_directory=True)
            with self.assertRaises(Invalid):
                write(directory / "redirect" / "journal.json", {"version": 1})

    def test_budget_and_source_drift_rejected(self) -> None:
        for name in ["../../unsafe", "custom-paid-gpu"]:
            with self.assertRaises(Invalid):
                profile(name)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            state = initialize("contract", path)
            state["source_sha"] = "0" * 40
            write(path, state)
            with self.assertRaises(Invalid):
                run("contract", path)


class WorkflowTierTests(unittest.TestCase):
    def test_artifact_retention_days_are_bounded(self) -> None:
        # #43: research artifacts keep 7 days and reconciliation 14; a longer or
        # missing retention fails here, not only through the workflow digest.
        for name, days in [("research.yml", "7"), ("research-reconcile.yml", "14")]:
            workflow = yaml.load(
                (ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader
            )
            uploads = [
                step
                for job in workflow["jobs"].values()
                for step in job["steps"]
                if "upload-artifact" in step.get("uses", "")
            ]
            self.assertTrue(uploads)
            for step in uploads:
                with self.subTest(workflow=name, path=step["with"]["path"]):
                    self.assertEqual(step["with"].get("retention-days"), days)

    def test_cpu_concurrency_cancels_obsolete_runs_per_ref(self) -> None:
        # #37: a newer push to the same ref cancels the older CPU run; different
        # refs never share a group.
        workflow = yaml.load(
            (ROOT / ".github/workflows/cpu.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(
            workflow["concurrency"],
            {"group": "cpu-${{ github.ref }}", "cancel-in-progress": "true"},
        )

    def test_exact_workflows_and_unknown_registration(self) -> None:
        check_repository()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            (path / "unexpected.yml").write_text(
                (ROOT / ".github/workflows/governance.yml").read_text()
            )
            with self.assertRaises(Invalid):
                check_repository(path)

    def test_privilege_and_source_boundaries(self) -> None:
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
            self.assertEqual(workflow["permissions"], {})
            self.assertNotIn("pull_request_target", workflow["on"])
            for job in workflow["jobs"].values():
                self.assertEqual(job["runs-on"], "ubuntu-24.04")
                self.assertLessEqual(int(job["timeout-minutes"]), 30)
                if "pull_request" in workflow["on"] and path.name != "codeql.yml":
                    self.assertEqual(job["permissions"], {"contents": "read"})
                    self.assertNotIn("environment", job)
                for step in job["steps"]:
                    if "run" in step:
                        self.assertNotIn("${{", step["run"])
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"@[a-f0-9]{40}$")

    def test_expensive_jobs_only_main_or_disabled(self) -> None:
        main = yaml.load(
            (ROOT / ".github/workflows/language.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertNotIn("pull_request", main["on"])
        self.assertIn("refs/heads/main", main["jobs"]["integration"]["if"])
        gpu = yaml.load((ROOT / ".github/workflows/gpu.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(gpu["on"]), {"workflow_dispatch"})
        # Disabled without requesting an environment (no approval wait, no secrets).
        self.assertNotIn("environment", gpu["jobs"]["disabled"])
        self.assertIn("exit 1", gpu["jobs"]["disabled"]["steps"][0]["run"])

    def test_nightly_weekly_and_safe_upload_separation(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/research.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(len(workflow["on"]["schedule"]), 1)
        weekly = yaml.load(
            (ROOT / ".github/workflows/language.yml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(len(weekly["on"]["schedule"]), 1)
        self.assertEqual(set(workflow["jobs"]), {"nightly", "multiprocess-round"})
        for job in [workflow["jobs"]["nightly"], weekly["jobs"]["weekly"]]:
            self.assertIn("refs/heads/main", job["if"])
            self.assertIn("FZKML/fzkml", job["if"])
        # OS-31 (#218): uploads only the public demo report, after its own gate passes.
        multiprocess = workflow["jobs"]["multiprocess-round"]
        self.assertIn("refs/heads/main", multiprocess["if"])
        self.assertIn("FZKML/fzkml", multiprocess["if"])
        upload = multiprocess["steps"][-1]
        self.assertEqual(upload["name"], "Upload public demo report")
        self.assertEqual(upload["if"], "always() && steps.public.outcome == 'success'")
        self.assertEqual(upload["with"]["path"], "research/demo-a1/demo-report.json")
        self.assertEqual(multiprocess["steps"][-2]["id"], "public")
        self.assertEqual(multiprocess["steps"][-2]["run"], "./scripts/research verify-demo-report")

    def test_round_and_weekly_lanes_retain_journal_and_failure_reproducer(self) -> None:
        # #38: a failed scenario leaves a journal and a bounded reproducer even when the
        # public report gate fails or the evidence tree is withheld.
        jobs = self.research_jobs()
        for key in ["research.yml:multiprocess-round", "language.yml:weekly"]:
            with self.subTest(job=key):
                steps = jobs[key]["steps"]
                names = [step.get("name", "") for step in steps]
                order = [
                    "Initialize bounded manifest",
                    "Upload initial journal",
                    "Execute reviewed profile",
                    "Validate operational journal separately",
                    "Upload operational journal",
                    "Validate failure reproducer separately",
                    "Upload failure reproducer",
                ]
                self.assertEqual([names.index(n) for n in order], sorted(map(names.index, order)))
                self.assertLess(
                    names.index("Upload failure reproducer"),
                    next(i for i, s in enumerate(steps) if s.get("id") == "public"),
                )
                check, upload = (steps[names.index(n)] for n in order[-2:])
                self.assertEqual(
                    check["if"], "always() && hashFiles('research/reproducer.json') != ''"
                )
                self.assertEqual(check["run"], "./scripts/research verify-reproducer")
                self.assertEqual(upload["if"], "always() && steps.reproducer.outcome == 'success'")
                self.assertEqual(upload["with"]["path"], "research/reproducer.json")

    def research_jobs(self) -> dict[str, dict[str, Any]]:
        jobs: dict[str, dict[str, Any]] = {}
        for name in ["research.yml", "language.yml"]:
            workflow = yaml.load(
                (ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader
            )
            jobs.update({f"{name}:{key}": job for key, job in workflow["jobs"].items()})
        return jobs

    def test_research_lanes_classify_and_upload_only_eligible_evidence(self) -> None:
        jobs = self.research_jobs()
        for key, outcome in [
            ("research.yml:nightly", "outcome-nightly-${{ github.run_attempt }}"),
            ("language.yml:weekly", "outcome-weekly-${{ github.run_attempt }}"),
            ("language.yml:integration", "outcome-${{ matrix.profile }}-${{ github.run_attempt }}"),
        ]:
            with self.subTest(job=key):
                steps = jobs[key]["steps"]
                public = next(step for step in steps if step.get("id") == "public")
                self.assertEqual(public["name"], "Validate bounded public artifact tree")
                self.assertEqual(public["if"], "always()")
                self.assertEqual(
                    public["run"],
                    "./scripts/research classify-artifacts --outcome research-outcome.json",
                )
                after = steps[steps.index(public) + 1 :]
                self.assertEqual(
                    [step["name"] for step in after],
                    ["Upload outcome record", "Upload evidence tree"],
                )
                record, evidence = after
                self.assertEqual(
                    record["if"], "always() && hashFiles('research-outcome.json') != ''"
                )
                self.assertEqual(
                    record["with"],
                    {
                        "name": outcome,
                        "path": "research-outcome.json",
                        "retention-days": "7",
                        "if-no-files-found": "error",
                        "include-hidden-files": "false",
                    },
                )
                self.assertEqual(
                    evidence["if"],
                    "always() && steps.public.outcome == 'success' "
                    "&& steps.public.outputs.upload == 'true'",
                )
                self.assertEqual(evidence["with"]["path"], "research/")
                self.assertTrue(evidence["with"]["name"].startswith("evidence-"))
        for key, job in jobs.items():
            for step in job["steps"]:
                if "upload-artifact" in step.get("uses", ""):
                    # Named uploads let reconcile attribute each one from metadata.
                    self.assertTrue(step.get("name", "").startswith("Upload "), key)

    def test_research_check_names_are_unchanged(self) -> None:
        names = {key: job.get("name") for key, job in self.research_jobs().items()}
        self.assertEqual(
            names,
            {
                "research.yml:nightly": None,
                "research.yml:multiprocess-round": None,
                "language.yml:integration": None,
                "language.yml:declared-unavailable": (
                    "declared-unavailable (protocol-invariants, not run, not passed)"
                ),
                "language.yml:weekly": None,
            },
        )
        reconcile = yaml.load(
            (ROOT / ".github/workflows/research-reconcile.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(
            {k: j.get("name") for k, j in reconcile["jobs"].items()}, {"reconcile": None}
        )

    def test_every_rust_install_uses_the_isolated_helper(self) -> None:
        installing = 0
        for key, job in self.research_jobs().items():
            scripts = [step.get("run", "") for step in job["steps"]]
            for script in scripts:
                self.assertNotIn("rustup", script, key)
            install = next(
                step for step in job["steps"] if step.get("name") == "Install reviewed tools"
            )
            self.assertIn("source ./scripts/install-rust-toolchain\n", install["run"], key)
            installing += 1
        self.assertEqual(installing, 5)

    def test_reconcile_binds_to_the_triggering_run_with_read_only_metadata(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/research-reconcile.yml").read_text(), Loader=yaml.BaseLoader
        )
        job = workflow["jobs"]["reconcile"]
        self.assertEqual(job["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(list(workflow["on"]), ["workflow_run"])
        fetch = next(step for step in job["steps"] if "env" in step)
        self.assertEqual(
            {k: v for k, v in fetch["env"].items() if k != "GH_TOKEN"},
            {
                "RUN_ID": "${{ github.event.workflow_run.id }}",
                "ATTEMPT": "${{ github.event.workflow_run.run_attempt }}",
                "HEAD_SHA": "${{ github.event.workflow_run.head_sha }}",
                "WORKFLOW_PATH": "${{ github.event.workflow_run.path }}",
            },
        )
        script = fetch["run"]
        self.assertIn('gh api "repos/FZKML/fzkml/actions/runs/$RUN_ID/attempts/$ATTEMPT" ', script)
        self.assertIn('contents/$WORKFLOW_PATH?ref=$HEAD_SHA"', script)
        for flag in ["--run", "--producer-workflow", "--expected-run-id", "--expected-attempt"]:
            self.assertIn(flag + " ", script)
        self.assertIn('--expected-sha "$HEAD_SHA"', script)
        self.assertNotRegex(script, r"actions/artifacts|/zip|download")


def synthetic_policy(root: Path) -> dict[str, Any]:
    """Approved-looking synthetic policy over files under ``root``; no real approval."""
    (root / "producer.py").write_text("# Synthetic preflight fixture only\n")
    (root / "schema.json").write_text("{}\n")

    def checksum(name: str) -> str:
        return "sha256:" + hashlib.sha256((root / name).read_bytes()).hexdigest()

    policy: dict[str, Any] = {
        "version": 1,
        "id": "s04-public-synthetic-v1",
        "status": "approved",
        "scope": "Synthetic preflight fixture; no real human approval represented.",
        "producer_files": {"producer.py": checksum("producer.py")},
        "schemas": {"schema.json": checksum("schema.json")},
        "allowed_scenarios": ["tiny-proof"],
        "allowed_outcomes": ["successful"],
        "limitations": ["Unit fixture"],
        "human_approval": None,
    }
    policy["human_approval"] = {
        "reviewer": "synthetic-test-approver",
        "date": "2026-12-04",
        "scope": "Unit test fixture only",
        "policy_digest": policy_digest(policy),
        "evidence_url": "https://github.com/FZKML/fzkml/pull/0",
    }
    return policy


class PreflightTests(unittest.TestCase):
    """OS-23 (#211): reports.yml decides before requesting the protected environment."""

    def test_preflight_fails_when_human_approval_null(self) -> None:
        with self.assertRaisesRegex(Invalid, "^publication-policy-human-review-pending$"):
            preflight()
        with patch("sys.stderr") as stderr:
            self.assertEqual(publication_main(["preflight"]), 1)
        written = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("publication-policy-human-review-pending", written)
        with tempfile.TemporaryDirectory() as temporary:
            policy = synthetic_policy(Path(temporary))
            preflight(policy, Path(temporary))
            policy["status"] = "proposed"
            with self.assertRaisesRegex(Invalid, "human-review-pending"):
                preflight(policy, Path(temporary))

    def test_preflight_fails_on_policy_digest_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy = synthetic_policy(root)
            (root / "producer.py").write_text("# changed after approval\n")
            with self.assertRaisesRegex(Invalid, "publication-producer-or-schema-drift"):
                preflight(policy, root)
            policy = synthetic_policy(root)
            policy["scope"] = "Widened after approval"
            with self.assertRaisesRegex(Invalid, "publication-policy-approval-drift"):
                preflight(policy, root)

    def test_checked_in_policy_digests_are_current(self) -> None:
        # The proposal is unapproved, but its producer digests must not silently drift.
        policy = load(ROOT / "ci/publication-policy.json")
        from fzkml_ci.publication import check_allowlists

        check_allowlists(policy, ROOT)

    def test_publish_job_requires_preflight(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/reports.yml").read_text(), Loader=yaml.BaseLoader
        )
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs), {"preflight", "publish"})
        self.assertEqual(jobs["publish"]["needs"], "preflight")
        self.assertEqual(jobs["publish"]["environment"], "public-reports")
        # The environment is requested only for the approved outcome; awaiting
        # human review skips publish entirely.
        self.assertEqual(
            jobs["publish"]["if"],
            jobs["preflight"]["if"] + " && needs.preflight.outputs.outcome == 'approved'",
        )
        self.assertEqual(
            jobs["preflight"]["outputs"], {"outcome": "${{ steps.decision.outputs.outcome }}"}
        )
        decision = jobs["preflight"]["steps"][-1]
        self.assertEqual(decision["id"], "decision")
        self.assertIn("set -o pipefail", decision["run"])
        self.assertIn(
            "PYTHONPATH=src uv run --locked python -m fzkml_ci.publication preflight-outcome "
            '--github-output "$GITHUB_OUTPUT"',
            decision["run"],
        )

    def test_preflight_never_reads_environment_secrets(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github/workflows/reports.yml").read_text(), Loader=yaml.BaseLoader
        )
        job = workflow["jobs"]["preflight"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertNotIn("environment", job)
        self.assertNotIn("env", job)
        self.assertNotIn("secrets.", json.dumps(job))
        self.assertNotIn("${{", json.dumps(job["steps"]))
        # The decision depends on checked-in files only, not on workflow context.
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(Invalid, "human-review-pending"):
                preflight()

    def test_verify_artifacts_names_publication_review_code(self) -> None:
        # The weekly lane's public-tree failure: valid but unapproved proof results.
        from test_ci_research import weekly_tree

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            weekly_tree(directory)
            with (
                patch(
                    "sys.argv",
                    ["research", "verify-artifacts", "--output", str(directory / "journal.json")],
                ),
                patch("sys.stderr") as stderr,
            ):
                self.assertEqual(research_cli.main(), 1)
            written = "".join(call.args[0] for call in stderr.write.call_args_list)
            self.assertIn("research gate failed: publication-review-pending", written)


class PublicationTests(unittest.TestCase):
    def test_report_wrapper_forwards_verify_mode(self) -> None:
        # Capture argv only. This does not exercise or authorize hosted publication.
        with tempfile.TemporaryDirectory() as tmp:
            uv = Path(tmp) / "uv"
            uv.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
            uv.chmod(0o755)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"])
            argv = subprocess.check_output(
                [ROOT / "scripts/s04-report", "--verify"], env=env, text=True
            ).splitlines()
            self.assertEqual(
                argv, ["run", "--locked", "python", "scripts/s04_report.py", "--verify"]
            )

    def test_publication_requires_actual_policy_approval(self) -> None:
        policy = {
            "version": 1,
            "id": "s04-public-synthetic-v1",
            "status": "proposed",
            "scope": "Synthetic unit fixture policy; no real approval.",
            "producer_files": {},
            "schemas": {},
            "allowed_scenarios": ["tiny-proof"],
            "allowed_outcomes": ["successful"],
            "limitations": ["Unit test only"],
            "human_approval": None,
        }
        with self.assertRaisesRegex(Invalid, "human-review-pending"):
            authorize({}, {}, policy)

    def test_policy_bound_receipt_and_changed_scope_rejection(self) -> None:
        adapter = script_module("s04_proof")
        record = fake_receipt()
        record["source_commit"] = "1" * 40
        record["workflow_run"] = 1
        environment = {
            "GITHUB_RUN_ID": "1",
            "GITHUB_REPOSITORY": "FZKML/fzkml",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": "1" * 40,
            "GITHUB_WORKFLOW_REF": "FZKML/fzkml/.github/workflows/reports.yml@refs/heads/main",
            "S04_PUBLICATION_CONTEXT": "protected-public-reports",
        }
        with patch.dict("os.environ", environment):
            candidate = adapter.result_bundle(
                record
            )  # Explicit synthetic metadata fixture, not proof.
            self.assertTrue(
                all(r["publication_review"]["approved"] is False for r in candidate["results"])
            )
            claims = load(ROOT / "claims/registry.json")
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "assets/public").mkdir(parents=True)
                (root / "assets/public/numeric-v1.json").write_bytes(
                    (ROOT / "assets/public/numeric-v1.json").read_bytes()
                )
                (root / "producer.py").write_text("# Synthetic policy validator fixture only\n")
                (root / "schema.json").write_text("{}\n")

                def checksum(name: str) -> str:
                    return "sha256:" + hashlib.sha256((root / name).read_bytes()).hexdigest()

                policy = {
                    "version": 1,
                    "id": "s04-public-synthetic-v1",
                    "status": "approved",
                    "scope": "Synthetic test metadata; no real human approval represented.",
                    "producer_files": {"producer.py": checksum("producer.py")},
                    "schemas": {"schema.json": checksum("schema.json")},
                    "allowed_scenarios": [
                        "tiny-proof",
                        "native-circuit-conformance",
                        "negative-cases",
                    ],
                    "allowed_outcomes": ["successful"],
                    "limitations": ["Unit fixture"],
                    "human_approval": None,
                }
                policy["human_approval"] = {
                    "reviewer": "synthetic-test-approver",
                    "date": "2026-11-24",
                    "scope": "Unit test fixture only",
                    "policy_digest": policy_digest(policy),
                    "evidence_url": "https://github.com/FZKML/fzkml/pull/0",
                }
                approved, receipt = authorize(candidate, claims, policy, root)
                self.assertTrue(
                    all(r["publication_review"]["approved"] is True for r in approved["results"])
                )
                self.assertFalse(candidate["results"][0]["publication_review"]["approved"])
                self.assertEqual(
                    receipt["candidate_digest"],
                    "sha256:"
                    + hashlib.sha256(
                        json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest(),
                )
                changed = copy.deepcopy(policy)
                changed["scope"] = "Expanded to private data"
                with self.assertRaises(Invalid):
                    authorize(candidate, claims, changed, root)
                (root / "producer.py").write_text("# Changed unreviewed producer\n")
                with self.assertRaises(Invalid):
                    authorize(candidate, claims, policy, root)

    def test_local_v11_compatibility_and_pending_publication(self) -> None:
        row = copy.deepcopy(load(ROOT / "examples/results.json")["results"][0])
        row["schema_version"] = "1.1.0"
        row["provenance"].update(execution_kind="local", workflow_path=None, workflow_run=None)
        row["publication_review"]["approved"] = False
        validate_result(row)
        bundle = {"schema_version": "1.1.0", "results": [row]}
        claims = load(ROOT / "claims/registry.json")
        validate_bundle(bundle, claims)
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "public"
            with self.assertRaisesRegex(Invalid, "publication-review-pending"):
                write_report(bundle, claims, destination)
            self.assertFalse(destination.exists())
        for mutation in ["fake-hosted-id", "missing-hosted-id", "unknown-version", "old-version"]:
            bad = copy.deepcopy(row)
            if mutation == "fake-hosted-id":
                bad["provenance"]["workflow_run"] = 1
            elif mutation == "missing-hosted-id":
                bad["provenance"]["execution_kind"] = "github-actions"
            else:
                bad["schema_version"] = "2.0.0" if mutation == "unknown-version" else "1.0.0"
            with self.assertRaises(Invalid):
                validate_result(bad)
        row["publication_review"]["approved"] = True  # Explicit synthetic publication fixture only.
        result = render(bundle, claims)
        self.assertIn("Execution: local; no workflow run.", result["report.md"])
        self.assertEqual(json.loads(result["summary.json"])["schema_version"], "1.1.0")

    def test_v11_schema_bytes_match_session03_review(self) -> None:
        expected = {
            "result": "582bc7a993f3dd5baf612cb90ef0b7ea56480700d9413eb7fa2252ffbbea6f5e",
            "bundle": "4ba965923f13c02781671567f359eaa1207255773ea1aa3c027827cfc1393e54",
        }
        for name, digest in expected.items():
            self.assertEqual(
                hashlib.sha256((ROOT / f"schemas/{name}-1.1.0.json").read_bytes()).hexdigest(),
                digest,
            )

    def test_local_never_invents_workflow_identity(self) -> None:
        report = script_module("s04_report")
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(Invalid):
                report.bundle()

    def test_failed_preparation_and_unavailable_are_not_passes(self) -> None:
        report = script_module("s04_report")
        base = load(ROOT / "examples/results.json")
        with tempfile.TemporaryDirectory() as temporary:
            state = initialize("protocol-invariants", Path(temporary) / "journal.json")
            state["status"] = "unavailable"
            state["repetitions"][0]["status"] = "not-run"
            actual_load = report.load

            def injected(path: Path) -> Any:
                return state if path.name == "journal.json" else actual_load(path)

            with (
                patch.dict("os.environ", {"GITHUB_RUN_ID": "1"}),
                patch.object(report, "load", side_effect=injected),
            ):
                unavailable = report.bundle()
                self.assertEqual(unavailable["results"][0]["outcome"]["status"], "not-run")
                state["status"] = "failed"
                state["repetitions"][0].update(status="timed-out", seconds=12.0)
                failed = report.bundle()
                self.assertEqual(failed["results"][0]["outcome"]["status"], "failed")
                self.assertTrue(failed["results"][0]["repetitions"][0]["timeout"])
                validate_bundle(failed, load(ROOT / "claims/registry.json"))
        self.assertEqual(base["schema_version"], "1.0.0")

    def test_cancelled_attempt_is_never_successful(self) -> None:
        # #17: a cancelled attempt renders as inconclusive with its timing, or not-run
        # without it; it is never a successful repetition.
        report = script_module("s04_report")
        with tempfile.TemporaryDirectory() as temporary:
            state = initialize("protocol-invariants", Path(temporary) / "journal.json")
            state["status"] = "failed"
            actual_load = report.load

            def injected(path: Path) -> Any:
                return state if path.name == "journal.json" else actual_load(path)

            with (
                patch.dict("os.environ", {"GITHUB_RUN_ID": "1"}),
                patch.object(report, "load", side_effect=injected),
            ):
                state["repetitions"][0].update(status="cancelled", seconds=5.0)
                timed = report.bundle()["results"][0]
                self.assertEqual(timed["outcome"]["status"], "inconclusive")
                self.assertEqual([r["status"] for r in timed["repetitions"]], ["inconclusive"])
                self.assertIn("cancelled", timed["repetitions"][0]["reason"])
                state["repetitions"][0].update(status="cancelled", seconds=None)
                untimed = report.bundle()["results"][0]
                self.assertEqual(untimed["outcome"]["status"], "not-run")
            for row in (timed, untimed):
                self.assertNotIn("successful", [r["status"] for r in row["repetitions"]])
                self.assertNotEqual(row["outcome"]["status"], "successful")


if __name__ == "__main__":
    unittest.main()
