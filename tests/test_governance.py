import copy
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_source import build
from check_dco import check_message
from check_governance import ROOT, digest, read_json, validate
from pilot_readiness import OPERATOR_RULE, ReadinessError, validate_pilot_readiness


class GovernanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = copy.deepcopy(read_json(ROOT / "compliance/files.json"))
        self.paths = set(self.manifest["files"])
        for name in self.paths:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def save(self, name: str, value: Any) -> None:
        (self.root / name).write_text(json.dumps(value))

    def test_current_manifests(self) -> None:
        self.assertEqual(validate(self.root, self.paths)["assets"], 29)

    def test_controlled_missing_license_fixture(self) -> None:
        fixture = self.root / "unlicensed-example.py"
        fixture.write_text("# controlled missing-license fixture\n")
        with self.assertRaisesRegex(ValueError, "license coverage gap"):
            validate(self.root, self.paths | {fixture.name})

    def test_unknown_license(self) -> None:
        self.manifest["files"]["README.md"]["license"] = "UNKNOWN"
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "unreviewed license"):
            validate(self.root, self.paths)

    def test_changed_upstream_text(self) -> None:
        (self.root / "DCO").write_text("modified upstream text")
        with self.assertRaisesRegex(ValueError, "upstream checksum mismatch"):
            validate(self.root, self.paths)

    def test_asset_tampering(self) -> None:
        (self.root / "assets/public/governance-vector.json").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "asset checksum"):
            validate(self.root, self.paths)

    def test_asset_required_field(self) -> None:
        assets = read_json(self.root / "assets/manifest.json")
        del assets["assets"][0]["terms"]
        self.save("assets/manifest.json", assets)
        with self.assertRaisesRegex(ValueError, "missing terms"):
            validate(self.root, self.paths)

    def test_restricted_redistribution(self) -> None:
        assets = read_json(self.root / "assets/manifest.json")
        assets["assets"][0]["permissions"]["release"] = "forbidden"
        self.save("assets/manifest.json", assets)
        with self.assertRaisesRegex(ValueError, "restricted/unapproved"):
            validate(self.root, self.paths)

    def test_unregistered_payload(self) -> None:
        name = "models/unreviewed.bin"
        path = self.root / name
        path.parent.mkdir()
        path.write_bytes(b"test")
        self.manifest["files"][name] = self.manifest["files"]["README.md"]
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "asset registry coverage gap"):
            validate(self.root, self.paths | {name})

    def test_new_dependency_manifest(self) -> None:
        name = "package.json"
        (self.root / name).write_text('{"dependencies":{"unknown":"*"}}')
        self.manifest["files"][name] = self.manifest["files"]["README.md"]
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "requires inventory integration"):
            validate(self.root, self.paths | {name})

    def test_dependency_lock_drift(self) -> None:
        with (self.root / "requirements-dev.txt").open("a") as handle:
            handle.write("unknown-package==1.0\n")
        with self.assertRaisesRegex(ValueError, "hash lock differs"):
            validate(self.root, self.paths)

    def test_ci_toolchain_inventory_drift(self) -> None:
        mutations: dict[str, Callable[[str], str]] = {
            "uv.lock": lambda text: text.replace('version = "4.25.1"', 'version = "99.0.0"'),
            "Cargo.lock": lambda text: text
            + '\n[[package]]\nname = "unknown-crate"\nversion = "1.0.0"\n',
            "tools-requirements.txt": lambda text: text.replace(
                "--hash=sha256:", "--hash=sha256:0", 1
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_text()
                path.write_text(mutate(original))
                with self.assertRaises(ValueError):
                    validate(self.root, self.paths)
                path.write_text(original)

    def test_cargo_lock_change_without_inventory_fails(self) -> None:
        # OS-20 (#208): a Cargo bump must regenerate compliance/rust-dependencies.json
        # in the same change (S03-owned), as #136 and #138 show.
        path = self.root / "Cargo.lock"
        original = path.read_text()
        bumped = original.replace(
            'name = "ark-bn254"\nversion = "0.5.0"', 'name = "ark-bn254"\nversion = "0.6.0"'
        )
        self.assertNotEqual(bumped, original)
        path.write_text(bumped)
        with self.assertRaisesRegex(
            ValueError, "Rust dependency inventory differs from Cargo.lock"
        ):
            validate(self.root, self.paths)

    def test_pip_bump_without_lock_and_inventory_fails(self) -> None:
        path = self.root / "pyproject.toml"
        original = path.read_text()
        # Pin-independent: any version the lock and inventory do not record.
        bumped = re.sub(r"types-PyYAML==[^\"]+", "types-PyYAML==99.0.0", original, count=1)
        self.assertNotEqual(bumped, original)
        path.write_text(bumped)
        with self.assertRaisesRegex(ValueError, "reviewed exact pin"):
            validate(self.root, self.paths)

    def test_private_or_escaped_paths(self) -> None:
        for name in ("../secret", "private/secret", "restricted/data"):
            with self.subTest(name=name):
                manifest = copy.deepcopy(self.manifest)
                manifest["files"][name] = manifest["files"]["README.md"]
                self.save("compliance/files.json", manifest)
                with self.assertRaisesRegex(ValueError, "unsafe path|excluded path"):
                    validate(self.root, self.paths | {name})

    def test_source_bundle_and_reproducible_bytes(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        # Temporary test repo has exactly the manifest files (no ignored build artifacts).
        # Inventoried source may match broad build-output ignore patterns (research/).
        subprocess.run(["git", "-C", str(self.root), "add", "--force", "."], check=True)
        archive = build(self.root)
        first_hash = digest(archive)
        with tarfile.open(archive) as bundle:
            names = set(bundle.getnames())
            self.assertEqual(names, {"fzkml/" + p for p in self.paths})
            for required in ("LICENSE", "DCO", "compliance/third-party/cff-LICENSE"):
                self.assertIn("fzkml/" + required, names)
        self.assertEqual(first_hash, digest(build(self.root)))


class DCOTests(unittest.TestCase):
    author = "A Contributor <contributor@example.org>"

    def test_valid_trailer(self) -> None:
        check_message(self.author, "Change\n\nSigned-off-by: " + self.author + "\n")

    def test_missing_or_mismatched_trailer(self) -> None:
        for message in ("Change\n", "Change\n\nSigned-off-by: Someone Else <else@example.org>\n"):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
                    check_message(self.author, message)

    def test_body_text_is_not_trailer(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(
                self.author, "Change\n\nSigned-off-by: " + self.author + "\n\nFurther prose.\n"
            )

    def test_coauthor_requires_own_signoff(self) -> None:
        message = (
            "Change\n\nCo-authored-by: B Contributor <b@example.org>\nSigned-off-by: "
            + self.author
            + "\n"
        )
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(self.author, message)
        check_message(self.author, message + "Signed-off-by: B Contributor <b@example.org>\n")


PILOT_THREAT_MODEL = (
    "At most one colluding recipient of three; honest-but-curious coordinator; "
    "trusted issuer; single non-rollbackable authority."
)


def complete_checklist(kind: str = "multi-institution") -> dict[str, Any]:
    cost = {
        "wall_seconds": 1.5,
        "peak_rss_bytes": 1000,
        "repetitions": 3,
        "record": "evidence/synthetic-cost.json",
    }
    return {
        "version": 1,
        "id": "pilot-readiness-v1",
        "kind": kind,
        "operator_rule": OPERATOR_RULE,
        "institutions": [
            {
                "name": "Synthetic Institution A",
                "authorization": {
                    "signed_by": "Synthetic Signer",
                    "date": "2026-12-04",
                    "record": "synthetic-1",
                },
            }
        ],
        "data": {
            "rights": "synthetic Apache-2.0 data",
            "release_audience": "maintainers",
            "policy": "specs/data/pilot-data-policy-v0.1.json",
        },
        "review": {
            "reviewer": "Synthetic Reviewer",
            "reviewed_commit": "0" * 40,
            "record": "https://github.com/FZKML/fzkml/issues/107",
        },
        "profile": {"id": "protected-aggregation-v1-candidate", "label": "pilot-a1"},
        "threat_model": {"source": "specs/profiles/pilot-a1.json", "statement": PILOT_THREAT_MODEL},
        "incident": {
            "owner": "Synthetic Owner",
            "contact": "incident route A",
            "route": "OS-36 runbook",
        },
        "resource_baseline": {
            k: dict(cost) for k in ("client", "recipient", "verifier", "proof_generation")
        },
        "rollback_plan": "Stop admission, keep the ledger read-only, restore from backup.",
        "operators": [{"id": f"op-{i}", "name": f"Operator {i}"} for i in range(5)],
        "coordinator": {"id": "coordinator", "operator": "op-0"},
        "training_clients": [
            {"id": f"client-{i}", "operator": "op-1", "key": f"ck-{i}"} for i in range(3)
        ],
        "recipients": [
            {"id": f"recipient-{i}", "operator": f"op-{i + 2}", "key": f"rk-{i}"} for i in range(3)
        ],
        "signature": {
            "maintainer": "Synthetic Maintainer",
            "date": "2026-12-04",
            "commit": "0" * 40,
        },
    }


class PilotReadinessTests(unittest.TestCase):
    """OS-25 (#213). Synthetic records only; no participant is named here."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "specifications").mkdir()
        shutil.copyfile(
            ROOT / "specifications/protocol-v1.json", self.root / "specifications/protocol-v1.json"
        )
        (self.root / "specs/profiles").mkdir(parents=True)
        (self.root / "specs/profiles/pilot-a1.json").write_text(
            json.dumps(
                {
                    "registry_profile": "protected-aggregation-v1-candidate",
                    "threat_model": PILOT_THREAT_MODEL,
                }
            )
        )

    def check(self, record: dict[str, Any]) -> dict[str, Any]:
        return validate_pilot_readiness(record, self.root)

    def test_complete_synthetic_checklist_passes(self) -> None:
        for kind in ("local-synthetic", "multi-institution"):
            with self.subTest(kind=kind):
                self.assertEqual(
                    self.check(complete_checklist(kind))["pilot_readiness"], "complete"
                )

    def test_checked_in_template_fails(self) -> None:
        with self.assertRaisesRegex(ReadinessError, "empty-or-tbd"):
            validate_pilot_readiness(read_json(ROOT / "governance/pilot-readiness-v1.json"), ROOT)

    def test_readiness_with_tbd_reviewer_fails(self) -> None:
        for value in ("TBD", " tbd ", "", "?", None):
            with self.subTest(value=value):
                record = complete_checklist()
                record["review"]["reviewer"] = value
                with self.assertRaisesRegex(ReadinessError, "empty-or-tbd: \\$.review.reviewer"):
                    self.check(record)

    def test_scale_claim_without_separate_cost_rows_fails(self) -> None:
        record = complete_checklist()
        record["resource_baseline"] = {"total": record["resource_baseline"]["client"]}
        with self.assertRaisesRegex(ReadinessError, "without-separate-cost-rows"):
            self.check(record)
        record = complete_checklist()
        record["resource_baseline"]["verifier"]["repetitions"] = 1
        with self.assertRaisesRegex(ReadinessError, "three-repetitions"):
            self.check(record)

    def test_recipient_listed_as_training_client_fails(self) -> None:
        for field in ("id", "key"):
            with self.subTest(field=field):
                record = complete_checklist("local-synthetic")
                record["recipients"][1][field] = record["training_clients"][0][field]
                with self.assertRaisesRegex(ReadinessError, "recipient-listed-as-training-client"):
                    self.check(record)

    def test_multi_institution_recipient_operated_by_client_or_coordinator_operator_fails(
        self,
    ) -> None:
        for operator in ("op-0", "op-1", "op-3"):
            with self.subTest(operator=operator):
                record = complete_checklist()
                record["recipients"][0]["operator"] = operator
                with self.assertRaisesRegex(ReadinessError, "multi-institution-recipient"):
                    self.check(record)
        record = complete_checklist("local-synthetic")
        for recipient in record["recipients"]:
            recipient["operator"] = "op-0"
        self.check(record)  # co-location is allowed; no independence is claimed

    def test_unregistered_profile_id_fails(self) -> None:
        record = complete_checklist()
        record["profile"]["id"] = "pilot-a1"
        with self.assertRaisesRegex(ReadinessError, "unregistered-profile-id"):
            self.check(record)

    def test_threat_model_must_be_copied_not_strengthened(self) -> None:
        record = complete_checklist()
        record["threat_model"]["statement"] = "Up to two colluding recipients."
        with self.assertRaisesRegex(ReadinessError, "threat-model-not-copied"):
            self.check(record)
        (self.root / "specs/profiles/pilot-a1.json").unlink()
        with self.assertRaisesRegex(ReadinessError, "threat-model-source-missing"):
            self.check(complete_checklist())

    def test_threat_model_copied_from_pinned_profile_pointer(self) -> None:
        # The pinned OS-01 profile states the aggregate-privacy condition; the checklist
        # names it by JSON pointer and must copy it verbatim.
        shutil.copyfile(
            ROOT / "specs/profiles/pilot-a1.json", self.root / "specs/profiles/pilot-a1.json"
        )
        pinned = json.loads((ROOT / "specs/profiles/pilot-a1.json").read_text())
        record = complete_checklist()
        record["threat_model"] = {
            "source": "specs/profiles/pilot-a1.json#/privacy/aggregate_privacy",
            "statement": pinned["privacy"]["aggregate_privacy"],
        }
        self.check(record)
        record["threat_model"]["statement"] += " and an honest coordinator"
        with self.assertRaisesRegex(ReadinessError, "threat-model-not-copied"):
            self.check(record)
        record["threat_model"]["source"] = "specs/profiles/pilot-a1.json#/privacy/absent"
        with self.assertRaisesRegex(ReadinessError, "threat-model-source-missing"):
            self.check(record)
        template = json.loads((ROOT / "governance/pilot-readiness-v1.json").read_text())
        self.assertEqual(
            template["threat_model"]["source"],
            "specs/profiles/pilot-a1.json#/privacy/aggregate_privacy",
        )

    def test_operator_rule_is_quoted_verbatim(self) -> None:
        record = complete_checklist()
        record["operator_rule"] = OPERATOR_RULE.replace("three distinct", "two distinct")
        with self.assertRaisesRegex(ReadinessError, "operator-rule"):
            self.check(record)

    def test_operator_rule_matches_pinned_profile_file(self) -> None:
        # The rule OS-25 (#213) and OS-34 (#221) quote is the one pinned by OS-01 (#190).
        profile = read_json(ROOT / "specs/profiles/pilot-a1.json")
        self.assertEqual(OPERATOR_RULE, profile["recipient_operator_rule"])

    def test_cli_exit_codes(self) -> None:
        script = ROOT / "scripts/check_governance.py"
        template = subprocess.run(
            [
                sys.executable,
                str(script),
                "--pilot-readiness",
                str(ROOT / "governance/pilot-readiness-v1.json"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(template.returncode, 1, template.stderr)
        path = self.root / "complete.json"
        path.write_text(json.dumps(complete_checklist()))
        complete = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--pilot-readiness", str(path)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(complete.returncode, 0, complete.stderr)
        missing = subprocess.run(
            [sys.executable, str(script), "--pilot-readiness", str(self.root / "absent.json")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(missing.returncode, 2)


class DCOMergeTests(unittest.TestCase):
    """OS-19 (#207): merge commits in a PR range are checked like any other commit."""

    author = "A Contributor <contributor@example.org>"

    def git(self, *args: str, env: dict[str, str] | None = None) -> str:
        environment = {
            "GIT_AUTHOR_NAME": "A Contributor",
            "GIT_AUTHOR_EMAIL": "contributor@example.org",
            "GIT_COMMITTER_NAME": "A Contributor",
            "GIT_COMMITTER_EMAIL": "contributor@example.org",
            "GIT_CONFIG_NOSYSTEM": "1",
            "HOME": self.directory,
            "PATH": __import__("os").environ["PATH"],
        }
        environment.update(env or {})
        return subprocess.check_output(
            ["git", *args], cwd=self.directory, env=environment, text=True
        ).strip()

    def commit(self, name: str, message: str) -> str:
        Path(self.directory, name).write_text(name + "\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def check(self, base: str, head: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/check_dco.py"), base, head],
            cwd=self.directory,
            capture_output=True,
            text=True,
        )

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = self.temporary.name
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("base.txt", "Base\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "-b", "topic")
        self.commit("topic.txt", "Topic\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "main")
        self.main = self.commit("main.txt", "Main moves\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "topic")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    web = {"GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com"}

    def test_clean_unsigned_web_merge_is_accepted(self) -> None:
        # GitHub's "Update branch" button writes this message, with the clicking
        # user as author, GitHub as committer and no Signed-off-by trailer. A clean
        # automatic merge adds no content of its own, so it needs no sign-off.
        self.git(
            "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into topic", "main", env=self.web
        )
        result = self.check(self.main, self.git("rev-parse", "HEAD"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DCO trailers verified for 1 commit(s)", result.stdout)
        self.assertIn("1 automatic merge commit(s)", result.stdout)

    def test_unsigned_merge_with_own_content_is_rejected(self) -> None:
        # Same message and identities, but the merge also changes a file.
        self.git("merge", "-q", "--no-ff", "--no-commit", "main", env=self.web)
        Path(self.directory, "extra.txt").write_text("not from either parent\n")
        self.git("add", "extra.txt")
        self.git("commit", "-q", "-m", "Merge branch 'main' into topic", env=self.web)
        head = self.git("rev-parse", "HEAD")
        result = self.check(self.main, head)
        self.assertEqual(result.returncode, 1)
        self.assertIn(head + ": missing Signed-off-by", result.stderr)

    def test_unsigned_conflict_resolution_is_rejected(self) -> None:
        # Both sides change one file; resolving the conflict is authored content.
        Path(self.directory, "base.txt").write_text("topic side\n")
        self.git("commit", "-q", "-am", "Topic edit\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "main")
        Path(self.directory, "base.txt").write_text("main side\n")
        self.git("commit", "-q", "-am", "Main edit\n\nSigned-off-by: " + self.author)
        main = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "topic")
        subprocess.run(
            ["git", "merge", "-q", "main"],
            cwd=self.directory,
            capture_output=True,
            env={**__import__("os").environ, "HOME": self.directory, **self.web},
        )
        Path(self.directory, "base.txt").write_text("resolved\n")
        self.git("add", "base.txt")
        self.git("commit", "-q", "-m", "Merge branch 'main' into topic", env=self.web)
        head = self.git("rev-parse", "HEAD")
        result = self.check(main, head)
        self.assertEqual(result.returncode, 1)
        self.assertIn(head + ": missing Signed-off-by", result.stderr)

    def test_unsigned_commit_brought_in_by_clean_merge_is_rejected(self) -> None:
        # The exemption covers the merge commit only, never the commits it brings in.
        self.git("checkout", "-q", "-b", "side", self.base)
        unsigned = self.commit("side.txt", "Unsigned side change")
        self.git("checkout", "-q", "topic")
        self.git(
            "merge", "-q", "--no-ff", "-m", "Merge branch 'side' into topic", "side", env=self.web
        )
        result = self.check(self.main, self.git("rev-parse", "HEAD"))
        self.assertEqual(result.returncode, 1)
        self.assertIn(unsigned + ": missing Signed-off-by", result.stderr)

    def test_signed_local_merge_is_accepted(self) -> None:
        self.git(
            "merge", "-q", "--no-ff", "--signoff", "-m", "Merge branch 'main' into topic", "main"
        )
        head = self.git("rev-parse", "HEAD")
        result = self.check(self.main, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 commit(s)", result.stdout)

    def test_signed_rebase_is_accepted(self) -> None:
        self.git("rebase", "-q", "--signoff", "main")
        result = self.check(self.main, self.git("rev-parse", "HEAD"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bot_identity_is_not_exempt(self) -> None:
        # No bot exemption is configured (the maintainer has not chosen OS-19 option 3).
        bot = "dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>"
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(bot, "Bump x\n\nSigned-off-by: dependabot[bot] <support@github.com>\n")


if __name__ == "__main__":
    unittest.main()
