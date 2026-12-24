"""S04 reports/release/GPU workflow audit: synthetic fixtures and local git only.

Nothing here requests an environment, contacts GitHub, creates a tag or release,
attests or publishes. The approved publication path uses a synthetic approval
that represents no real human review.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml
from test_s04_ci import fake_receipt, script_module, synthetic_policy

from fzkml_ci import publication
from fzkml_ci.publication import (
    APPROVED,
    AWAITING_HUMAN_REVIEW,
    authorize,
    check_receipt,
    policy_digest,
    preflight_outcome,
)
from fzkml_ci.release_publish import local_assets, plan, publish
from fzkml_ci.release_publish import main as publish_main
from fzkml_ci.release_source import check_tag_source
from fzkml_ci.release_source import main as source_main
from fzkml_ci.report import render, write_report
from fzkml_ci.validate import ROOT, Invalid, load

WORKFLOWS = ROOT / ".github/workflows"


def workflow(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)
    return data


def proposed(root: Path) -> dict[str, Any]:
    policy = synthetic_policy(root)
    policy.update(status="proposed", human_approval=None)
    return policy


class PreflightOutcomeTests(unittest.TestCase):
    def test_checked_in_policy_is_awaiting_human_review(self) -> None:
        # The intended pending state on main: valid, proposed, null approval, current digests.
        self.assertEqual(preflight_outcome(), AWAITING_HUMAN_REVIEW)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            with patch("sys.stdout") as stdout:
                self.assertEqual(
                    publication.main(["preflight-outcome", "--github-output", str(output)]), 0
                )
            self.assertEqual(output.read_text(), "outcome=awaiting-human-review\n")
            printed = "".join(call.args[0] for call in stdout.write.call_args_list)
            self.assertIn("no environment request or upload", printed)
        # The strict operation keeps refusing the same state.
        with patch("sys.stderr"):
            self.assertEqual(publication.main(["preflight"]), 1)

    def test_synthetic_approved_policy_is_approved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(preflight_outcome(synthetic_policy(root), root), APPROVED)
            self.assertEqual(preflight_outcome(proposed(root), root), AWAITING_HUMAN_REVIEW)

    def test_only_the_intended_pending_state_is_accepted(self) -> None:
        def stale_producer(policy: dict[str, Any], root: Path) -> None:
            (root / "producer.py").write_text("# changed after the digest was recorded\n")

        cases: list[tuple[str, Any, str]] = [
            ("missing-field", lambda p, r: p.pop("scope"), "publication-policy-fields"),
            ("extra-field", lambda p, r: p.update(note="x"), "publication-policy-fields"),
            ("wrong-id", lambda p, r: p.update(id="other"), "publication-policy-version"),
            (
                "unknown-status",
                lambda p, r: p.update(status="pending"),
                "publication-policy-status",
            ),
            (
                "proposed-with-approval",
                lambda p, r: p.update(human_approval={"reviewer": "x"}),
                "publication-policy-status-approval-mismatch",
            ),
            (
                "proposed-with-empty-approval",
                lambda p, r: p.update(human_approval={}),
                "publication-policy-status-approval-mismatch",
            ),
            (
                "proposed-without-limitations",
                lambda p, r: p.update(limitations=[]),
                "publication-policy-limitations",
            ),
            ("proposed-stale-producer", stale_producer, "publication-producer-or-schema-drift"),
            (
                "proposed-escaping-path",
                lambda p, r: p["producer_files"].update({"../x": "sha256:" + "0" * 64}),
                "publication-allowlist-path",
            ),
        ]
        for name, change, code in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                policy = proposed(root)
                change(policy, root)
                with self.assertRaisesRegex(Invalid, f"^{code}$"):
                    preflight_outcome(policy, root)

    def test_approved_policy_failures_stay_failures(self) -> None:
        def approved_null(policy: dict[str, Any], root: Path) -> None:
            policy["human_approval"] = None

        def stale_producer(policy: dict[str, Any], root: Path) -> None:
            (root / "producer.py").write_text("# changed after approval\n")

        def stale_approval(policy: dict[str, Any], root: Path) -> None:
            policy["allowed_outcomes"] = ["successful", "failed"]

        cases = [
            ("approved-null-approval", approved_null, "publication-policy-human-review-pending"),
            ("stale-approved-producer", stale_producer, "publication-producer-or-schema-drift"),
            ("approval-digest-drift", stale_approval, "publication-policy-approval-drift"),
        ]
        for name, change, code in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                policy = synthetic_policy(root)
                change(policy, root)
                with self.assertRaisesRegex(Invalid, f"^{code}$"):
                    preflight_outcome(policy, root)

    def test_cli_failure_writes_no_outcome(self) -> None:
        broken = load(ROOT / "ci/publication-policy.json")
        broken["producer_files"]["src/fzkml_ci/publication.py"] = "sha256:" + "0" * 64
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "github-output"
            output.write_text("")
            with (
                patch.object(publication, "load_policy", return_value=broken),
                patch("sys.stderr") as stderr,
            ):
                self.assertEqual(
                    publication.main(["preflight-outcome", "--github-output", str(output)]), 1
                )
            self.assertEqual(output.read_text(), "")
            written = "".join(call.args[0] for call in stderr.write.call_args_list)
            self.assertIn("publication-producer-or-schema-drift", written)


ENVIRONMENT = {
    "GITHUB_RUN_ID": "1",
    "GITHUB_REPOSITORY": "FZKML/fzkml",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_SHA": "1" * 40,
    "GITHUB_WORKFLOW_REF": "FZKML/fzkml/.github/workflows/reports.yml@refs/heads/main",
    "S04_PUBLICATION_CONTEXT": "protected-public-reports",
}


class ApprovedPathReceiptTests(unittest.TestCase):
    """Approved path end to end on synthetic metadata; no proof, no real approval."""

    def published(self, root: Path) -> tuple[dict[str, Any], dict[str, Any], Path]:
        (root / "assets/public").mkdir(parents=True)
        (root / "assets/public/numeric-v1.json").write_bytes(
            (ROOT / "assets/public/numeric-v1.json").read_bytes()
        )
        policy = synthetic_policy(root)
        policy["allowed_scenarios"] = ["tiny-proof", "native-circuit-conformance", "negative-cases"]
        policy["human_approval"]["policy_digest"] = policy_digest(policy)
        record = fake_receipt()
        record["workflow_run"] = 1
        candidate = script_module("s04_proof").result_bundle(record)
        claims = load(ROOT / "claims/registry.json")
        approved, receipt = authorize(candidate, claims, policy, root)
        receipt["artifact_digests"] = {
            name: "sha256:" + hashlib.sha256(data.encode()).hexdigest()
            for name, data in render(approved, claims).items()
        }
        dist = root / "dist"
        write_report(approved, claims, dist)
        return policy, receipt, dist

    def test_receipt_gate_accepts_bound_outcome_and_rejects_drift(self) -> None:
        with patch.dict("os.environ", ENVIRONMENT), tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy, receipt, dist = self.published(root)
            self.assertEqual(preflight_outcome(policy, root), APPROVED)
            results = load(dist / "results.json")
            check_receipt(receipt, results, dist, policy, root)

            def expect(code: str, r: Any, res: Any, p: dict[str, Any] = policy) -> None:
                with self.assertRaisesRegex(Invalid, f"^{code}$"):
                    check_receipt(r, res, dist, p, root)

            expect("publication-receipt-policy", dict(receipt, status="draft"), results)
            expect("publication-receipt-policy", dict(receipt, scope="widened"), results)
            expect("publication-receipt-run", dict(receipt, workflow_run=2), results)
            expect("publication-receipt-run", dict(receipt, source_commit="2" * 40), results)
            expect("publication-receipt-files", dict(receipt, artifact_digests={}), results)
            changed = copy.deepcopy(results)
            changed["results"][0]["outcome"]["reason"] = "edited after authorization"
            expect("publication-receipt-results-digest", receipt, changed)
            pending = copy.deepcopy(policy)
            pending.update(status="proposed", human_approval=None)
            expect("publication-policy-human-review-pending", receipt, results, pending)
            with patch.dict("os.environ", {"GITHUB_RUN_ID": "0"}):
                expect("publication-real-workflow-required", receipt, results)
            (dist / "report.md").write_text("tampered\n")
            expect("publication-receipt-artifact-digest", receipt, results)
            (root / "producer.py").write_text("# stale producer\n")
            expect("publication-producer-or-schema-drift", receipt, results)

    def test_receipt_gate_rejects_unapproved_rows(self) -> None:
        with patch.dict("os.environ", ENVIRONMENT), tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy, receipt, dist = self.published(root)
            results = load(dist / "results.json")
            results["results"][0]["publication_review"]["approved"] = False
            receipt = dict(receipt, authorized_results_digest=publication.canonical_digest(results))
            with self.assertRaisesRegex(Invalid, "^publication-receipt-outcome$"):
                check_receipt(receipt, results, dist, policy, root)


class ReportsWorkflowTests(unittest.TestCase):
    def test_environment_and_upload_only_for_approved_bound_outcome(self) -> None:
        jobs = workflow("reports.yml")["jobs"]
        self.assertNotIn("environment", jobs["preflight"])
        self.assertIn("needs.preflight.outputs.outcome == 'approved'", jobs["publish"]["if"])
        steps = jobs["publish"]["steps"]
        names = [step.get("id") for step in steps]
        self.assertLess(names.index("public"), names.index("receipt"))
        receipt = steps[names.index("receipt")]
        self.assertEqual(receipt["if"], "always() && steps.public.outcome == 'success'")
        self.assertEqual(
            receipt["run"],
            "PYTHONPATH=src uv run --locked python -m fzkml_ci.publication check-receipt",
        )
        uploads = [step for step in steps if "upload-artifact" in step.get("uses", "")]
        self.assertEqual(len(uploads), 2)
        self.assertEqual(uploads[0]["if"], "always() && steps.receipt.outcome == 'success'")
        # #41: the release input is staged only when every earlier step succeeded.
        stage = next(s for s in steps if s.get("name", "").startswith("Stage the three"))
        self.assertEqual(
            stage["run"],
            "PYTHONPATH=src uv run --locked python -m fzkml_ci.release_input stage "
            '"$RUNNER_TEMP/release-input"',
        )
        for step in [stage, uploads[1], steps[-1]]:
            self.assertNotIn("if", step)
        self.assertLess(names.index("receipt"), steps.index(stage))
        self.assertLess(steps.index(stage), steps.index(uploads[1]))
        self.assertEqual(
            uploads[1]["with"]["name"],
            "release-input-${{ github.sha }}-a${{ github.run_attempt }}",
        )
        self.assertEqual(uploads[1]["with"]["path"], "${{ runner.temp }}/release-input/")
        self.assertLessEqual(int(jobs["publish"]["timeout-minutes"]), 30)


def git(cwd: Path, *args: str) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
    )
    return subprocess.run(
        [
            "git",
            "-c",
            "init.defaultBranch=main",
            "-c",
            "tag.gpgSign=false",
            "-c",
            "commit.gpgSign=false",
            *args,
        ],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class ReleaseSourceTests(unittest.TestCase):
    """Local git and bundle fixtures for the tag-source check in release.yml."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        base = Path(self.temporary.name)
        self.origin = base / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "-q")
        commits = []
        for index in range(3):
            (self.origin / "file").write_text(f"{index}\n")
            git(self.origin, "add", "file")
            git(self.origin, "commit", "-q", "-m", f"c{index}")
            commits.append(git(self.origin, "rev-parse", "HEAD"))
        self.old, self.tip = commits[0], commits[-1]
        git(self.origin, "tag", "-a", "v0.9.0", "-m", "older", self.old)
        git(self.origin, "tag", "-a", "v1.0.0", "-m", "tip", self.tip)
        git(self.origin, "checkout", "-q", "--orphan", "unrelated")
        (self.origin / "file").write_text("unrelated\n")
        git(self.origin, "add", "file")
        git(self.origin, "commit", "-q", "-m", "unrelated root")
        self.unrelated = git(self.origin, "rev-parse", "HEAD")
        git(self.origin, "tag", "-a", "v2.0.0", "-m", "unrelated", self.unrelated)
        git(self.origin, "checkout", "-q", "main")
        self.bundle = base / "origin.bundle"
        git(self.origin, "bundle", "create", "-q", str(self.bundle), "--all")
        self.base = base

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def clone(self, tag: str, *options: str, source: str | None = None) -> Path:
        work = self.base / f"work-{tag}-{len(list(self.base.iterdir()))}"
        git(self.base, "clone", "-q", *options, source or str(self.bundle), str(work))
        git(work, "fetch", "-q", "--tags", "origin") if not options else None
        git(work, "checkout", "-q", "--detach", f"refs/tags/{tag}")
        return work

    def test_tag_at_tip_and_older_reachable_tag(self) -> None:
        record = check_tag_source(self.clone("v1.0.0"), "v1.0.0", self.tip)
        self.assertEqual((record["tag_at_tip"], record["commits_behind_tip"]), (True, 0))
        record = check_tag_source(self.clone("v0.9.0"), "v0.9.0", self.old)
        self.assertEqual((record["tag_at_tip"], record["commits_behind_tip"]), (False, 2))
        self.assertEqual(record["default_branch_tip"], self.tip)

    def test_unrelated_history_is_refused(self) -> None:
        work = self.clone("v2.0.0")
        with self.assertRaisesRegex(Invalid, "^release-tag-not-on-default-branch$"):
            check_tag_source(work, "v2.0.0", self.unrelated)

    def test_shallow_checkout_is_refused_by_name(self) -> None:
        # actions/checkout defaults to depth 1; release.yml sets fetch-depth: 0.
        work = self.clone(
            "v1.0.0", "--depth", "1", "--no-single-branch", source=self.origin.as_uri()
        )
        with self.assertRaisesRegex(Invalid, "^release-shallow-history$"):
            check_tag_source(work, "v1.0.0", self.tip)

    def test_mismatched_tag_checkout_and_branch(self) -> None:
        work = self.clone("v1.0.0")
        cases = [
            ("v1.0.0", self.old, "refs/remotes/origin/main", "release-tag-commit-mismatch"),
            ("v3.0.0", self.tip, "refs/remotes/origin/main", "release-tag-missing"),
            ("v0.9.0", self.old, "refs/remotes/origin/main", "release-expected-source-checkout"),
            ("v1.0.0", self.tip, "refs/remotes/origin/absent", "release-default-branch-missing"),
            ("1.0.0", self.tip, "refs/remotes/origin/main", "release-tag"),
            ("v1.0.0", "abc", "refs/remotes/origin/main", "release-source-sha"),
        ]
        for tag, commit, ref, code in cases:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, f"^{code}$"):
                check_tag_source(work, tag, commit, ref)

    def test_cli_record_and_refusal(self) -> None:
        work = self.clone("v0.9.0")
        record = self.base / "source.json"
        with patch("sys.stdout"):
            args = ["--tag", "v0.9.0", "--commit", self.old, "--repository", str(work)]
            self.assertEqual(source_main([*args, "--record", str(record)]), 0)
        self.assertEqual(load(record)["commits_behind_tip"], 2)
        with patch("sys.stderr") as stderr:
            self.assertEqual(
                source_main(
                    [
                        "--tag",
                        "v2.0.0",
                        "--commit",
                        self.unrelated,
                        "--repository",
                        str(self.clone("v2.0.0")),
                    ]
                ),
                1,
            )
        written = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("release-tag-not-on-default-branch", written)


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def bundle(directory: Path) -> str:
    """Synthetic verified-bundle stand-in: files plus a manifest of their digests."""
    directory.mkdir()
    files = {"fzkml-pilot.tar.gz": b"synthetic pilot\n", "results.json": b"{}\n"}
    for name, data in files.items():
        (directory / name).write_bytes(data)
    manifest = json.dumps({"files": {n: sha(d) for n, d in files.items()}}).encode()
    (directory / "manifest.json").write_bytes(manifest)
    return sha(manifest)


class FakeGitHub:
    """In-memory release API; records every call so writes can be asserted."""

    def __init__(self, fail_upload_after: int | None = None) -> None:
        self.release: dict[str, Any] | None = None
        self.calls: list[list[str]] = []
        self.fail_upload_after = fail_upload_after

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[0] == "api":
            return json.dumps([] if self.release is None else [copy.deepcopy(self.release)])
        command, tag = args[1], args[2]
        if command == "create":
            assert self.release is None
            self.release = {"tag_name": tag, "draft": "--draft" in args, "assets": []}
        elif command == "upload":
            assert self.release is not None and "--clobber" not in args
            for path in map(Path, args[3:]):
                if self.fail_upload_after is not None and len(self.release["assets"]) >= (
                    self.fail_upload_after
                ):
                    raise subprocess.CalledProcessError(1, ["gh", *args])
                assert path.name not in {a["name"] for a in self.release["assets"]}
                self.release["assets"].append({"name": path.name, "digest": sha(path.read_bytes())})
        elif command == "edit":
            assert self.release is not None and args[3] == "--draft=false"
            self.release["draft"] = False
        else:
            raise AssertionError(args)
        return ""

    def writes(self) -> list[list[str]]:
        return [call for call in self.calls if call[0] != "api"]


class ReleasePublishTests(unittest.TestCase):
    def test_missing_artifact_and_mismatched_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "bundle"
            manifest = bundle(directory)
            self.assertEqual(
                set(local_assets(directory, manifest)),
                {"fzkml-pilot.tar.gz", "manifest.json", "results.json"},
            )
            with self.assertRaisesRegex(Invalid, "^release-handoff-manifest$"):
                local_assets(directory, sha(b"another manifest"))
            with self.assertRaisesRegex(Invalid, "^release-handoff$"):
                local_assets(directory, "not-a-digest")
            (directory / "results.json").write_bytes(b'{"changed": true}\n')
            with self.assertRaisesRegex(Invalid, "^release-digest-mismatch$"):
                local_assets(directory, manifest)
            (directory / "results.json").unlink()
            with self.assertRaisesRegex(Invalid, "^release-bundle-file-set$"):
                local_assets(directory, manifest)
            (directory / "extra.bin").write_bytes(b"x")
            with self.assertRaisesRegex(Invalid, "^release-bundle-file-set$"):
                local_assets(directory, manifest)

    def test_plan_against_existing_release_states(self) -> None:
        assets = {"a": sha(b"a"), "b": sha(b"b")}

        def existing(draft: bool, **hosted: Any) -> dict[str, Any]:
            return {
                "tag_name": "v1.0.0",
                "draft": draft,
                "assets": [{"name": n, "digest": d} for n, d in hosted.items()],
            }

        self.assertEqual(plan("v1.0.0", assets, None)["upload"], ["a", "b"])
        resumed = plan("v1.0.0", assets, existing(True, a=assets["a"]))
        self.assertEqual(resumed, {"action": "upload-missing-publish", "upload": ["b"]})
        done = plan("v1.0.0", assets, existing(False, **assets))
        self.assertEqual(done["action"], "already-published-identical")
        refusals = [
            (existing(False, a=assets["a"]), "release-published-incomplete"),
            (existing(False, a=assets["a"], b=sha(b"other")), "release-asset-digest-mismatch"),
            (existing(True, a=sha(b"other")), "release-asset-digest-mismatch"),
            (existing(True, c=sha(b"c")), "release-unexpected-asset"),
            (existing(False, a=None, b=assets["b"]), "release-asset-digest-unavailable"),
            (dict(existing(False, **assets), tag_name="v1.0.1"), "release-existing-tag"),
            (dict(existing(False, **assets), draft=None), "release-existing-state"),
        ]
        for state, code in refusals:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, f"^{code}$"):
                plan("v1.0.0", assets, state)

    def test_publish_is_retry_safe_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "bundle"
            manifest = bundle(directory)
            notes = ROOT / "docs/RELEASE-LIMITATIONS.md"
            github = FakeGitHub(fail_upload_after=1)
            with self.assertRaises(subprocess.CalledProcessError):
                publish(directory, "v1.0.0", manifest, "v1.0.0 (experimental)", notes, github)
            assert github.release is not None
            self.assertTrue(github.release["draft"])
            self.assertEqual(len(github.release["assets"]), 1)
            # Re-run after the interruption: uploads only what is missing, then publishes.
            github.fail_upload_after = None
            first = len(github.calls)
            record = publish(directory, "v1.0.0", manifest, "t", notes, github)
            self.assertEqual(record["action"], "upload-missing-publish")
            self.assertEqual(len(record["upload"]), 2)
            self.assertFalse(github.release["draft"])
            # A further re-run of the publish job writes nothing.
            writes = len(github.writes())
            again = publish(directory, "v1.0.0", manifest, "t", notes, github)
            self.assertEqual(again["action"], "already-published-identical")
            self.assertEqual(len(github.writes()), writes)
            self.assertNotIn("create", [c[1] for c in github.calls[first:] if c[0] == "release"])
            for call in github.writes():
                self.assertNotIn("--clobber", call)
                self.assertNotIn("delete", call)
            # Different bytes for an already published tag are refused without writing.
            (directory / "results.json").write_bytes(b"[]\n")
            files = {
                n: sha((directory / n).read_bytes()) for n in ["fzkml-pilot.tar.gz", "results.json"]
            }
            changed = json.dumps({"files": files}).encode()
            (directory / "manifest.json").write_bytes(changed)
            with self.assertRaisesRegex(Invalid, "^release-asset-digest-mismatch$"):
                publish(directory, "v1.0.0", sha(changed), "t", notes, github)
            self.assertEqual(len(github.writes()), writes)

    def test_dry_run_record_makes_no_api_call(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "bundle"
            manifest = bundle(directory)
            record = Path(temporary) / "dry-run.json"
            with patch("subprocess.run") as run, patch("sys.stdout"):
                code = publish_main(
                    [
                        str(directory),
                        "--tag",
                        "v0.1.0",
                        "--manifest-sha256",
                        manifest,
                        "--dry-run",
                        "none",
                        "--record",
                        str(record),
                    ]
                )
            self.assertEqual(code, 0)
            run.assert_not_called()
            written = load(record)
            self.assertEqual(written["action"], "create-draft-upload-publish")
            self.assertTrue(written["dry_run"])


class ReleaseWorkflowTests(unittest.TestCase):
    def test_permissions_are_split_between_build_and_publish(self) -> None:
        jobs = workflow("release.yml")["jobs"]
        self.assertEqual(set(jobs), {"build", "publish"})
        build, publish_job = jobs["build"], jobs["publish"]
        self.assertEqual(
            build["permissions"],
            {"contents": "read", "actions": "read", "id-token": "write", "attestations": "write"},
        )
        self.assertEqual(publish_job["permissions"], {"contents": "write", "actions": "read"})
        self.assertEqual(build["environment"], "release-evidence")
        self.assertNotIn("environment", publish_job)
        self.assertEqual(publish_job["needs"], "build")
        self.assertEqual(build["if"], publish_job["if"])
        self.assertIn("github.ref_protected", build["if"])
        text = (WORKFLOWS / "release.yml").read_text()
        self.assertNotIn("gh release create", text)
        self.assertNotIn("--clobber", text)

    def test_build_checks_source_from_full_history_and_attests_pilot_subjects(self) -> None:
        steps = workflow("release.yml")["jobs"]["build"]["steps"]
        self.assertEqual(steps[0]["with"]["fetch-depth"], "0")
        runs = [step.get("run", "") for step in steps]
        self.assertTrue(any("source ./scripts/install-rust-toolchain" in r for r in runs))
        source = [i for i, r in enumerate(runs) if "fzkml_ci.release_source" in r]
        retrieve = [i for i, r in enumerate(runs) if "release-evidence retrieve" in r]
        self.assertEqual(len(source), 1)
        self.assertLess(source[0], retrieve[0])
        attest = [s for s in steps if "attest-build-provenance" in s.get("uses", "")]
        self.assertEqual(
            attest[0]["with"]["subject-path"].split(),
            ["release-bundle/manifest.json", "release-bundle/fzkml-pilot.tar.gz"],
        )
        for run in runs:
            if "./scripts/release-evidence " in run:
                self.assertIn("--evidence-lock", run)


class GpuDisabledTests(unittest.TestCase):
    def test_disabled_shape_requests_no_provider_environment_or_secret(self) -> None:
        gpu = workflow("gpu.yml")
        self.assertEqual(set(gpu["on"]), {"workflow_dispatch"})
        self.assertEqual(gpu["permissions"], {})
        self.assertEqual(set(gpu["jobs"]), {"disabled"})
        job = gpu["jobs"]["disabled"]
        self.assertEqual(job["runs-on"], "ubuntu-24.04")
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertNotIn("environment", job)
        self.assertNotIn("services", job)
        self.assertNotIn("container", job)
        self.assertEqual(len(job["steps"]), 1)
        self.assertEqual(set(job["steps"][0]), {"name", "run"})
        text = (WORKFLOWS / "gpu.yml").read_text()
        for forbidden in ["secrets.", "vars.", "self-hosted", "gpu-research\n    environment"]:
            self.assertNotIn(forbidden, text)

    def test_refusal_step_exits_nonzero_without_starting_anything(self) -> None:
        script = workflow("gpu.yml")["jobs"]["disabled"]["steps"][0]["run"]
        with tempfile.TemporaryDirectory() as temporary:
            # Empty environment and PATH limited to the shell: no provider CLI is reachable.
            result = subprocess.run(
                ["/bin/bash", "-e", "-c", script],
                cwd=temporary,
                env={"PATH": "/nonexistent"},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(
                result.stdout, "GPU lane disabled. No runner/provider/budget has been authorized.\n"
            )
            self.assertEqual(os.listdir(temporary), [])


if __name__ == "__main__":
    unittest.main()
