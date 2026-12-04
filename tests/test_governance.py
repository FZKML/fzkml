import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_governance import ROOT, digest, read_json, validate
from check_dco import check_message
from build_source import build


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = copy.deepcopy(read_json(ROOT / "compliance/files.json"))
        self.paths = set(self.manifest["files"])
        for name in self.paths:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def save(self, name, value):
        (self.root / name).write_text(json.dumps(value))

    def test_current_manifests(self):
        self.assertEqual(validate(self.root, self.paths)["assets"], 13)

    def test_controlled_missing_license_fixture(self):
        fixture = self.root / "unlicensed-example.py"
        fixture.write_text("# controlled missing-license fixture\n")
        with self.assertRaisesRegex(ValueError, "license coverage gap"):
            validate(self.root, self.paths | {fixture.name})

    def test_unknown_license(self):
        self.manifest["files"]["README.md"]["license"] = "UNKNOWN"
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "unreviewed license"):
            validate(self.root, self.paths)

    def test_changed_upstream_text(self):
        (self.root / "DCO").write_text("modified upstream text")
        with self.assertRaisesRegex(ValueError, "upstream checksum mismatch"):
            validate(self.root, self.paths)

    def test_asset_tampering(self):
        (self.root / "assets/public/governance-vector.json").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "asset checksum"):
            validate(self.root, self.paths)

    def test_asset_required_field(self):
        assets = read_json(self.root / "assets/manifest.json")
        del assets["assets"][0]["terms"]
        self.save("assets/manifest.json", assets)
        with self.assertRaisesRegex(ValueError, "missing terms"):
            validate(self.root, self.paths)

    def test_restricted_redistribution(self):
        assets = read_json(self.root / "assets/manifest.json")
        assets["assets"][0]["permissions"]["release"] = "forbidden"
        self.save("assets/manifest.json", assets)
        with self.assertRaisesRegex(ValueError, "restricted/unapproved"):
            validate(self.root, self.paths)

    def test_unregistered_payload(self):
        name = "models/unreviewed.bin"
        path = self.root / name
        path.parent.mkdir()
        path.write_bytes(b"test")
        self.manifest["files"][name] = self.manifest["files"]["README.md"]
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "asset registry coverage gap"):
            validate(self.root, self.paths | {name})

    def test_new_dependency_manifest(self):
        name = "package.json"
        (self.root / name).write_text('{"dependencies":{"unknown":"*"}}')
        self.manifest["files"][name] = self.manifest["files"]["README.md"]
        self.save("compliance/files.json", self.manifest)
        with self.assertRaisesRegex(ValueError, "requires inventory integration"):
            validate(self.root, self.paths | {name})

    def test_dependency_lock_drift(self):
        with (self.root / "requirements-dev.txt").open("a") as handle:
            handle.write("unknown-package==1.0\n")
        with self.assertRaisesRegex(ValueError, "hash lock differs"):
            validate(self.root, self.paths)

    def test_ci_toolchain_inventory_drift(self):
        mutations = {
            "uv.lock": lambda text: text.replace('version = "4.25.1"', 'version = "99.0.0"'),
            "Cargo.lock": lambda text: text + '\n[[package]]\nname = "unknown-crate"\nversion = "1.0.0"\n',
            "tools-requirements.txt": lambda text: text.replace('--hash=sha256:', '--hash=sha256:0', 1),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_text()
                path.write_text(mutate(original))
                with self.assertRaises(ValueError):
                    validate(self.root, self.paths)
                path.write_text(original)

    def test_cargo_lock_change_without_inventory_fails(self):
        # OS-20 (#208): a Cargo bump must regenerate compliance/rust-dependencies.json
        # in the same change (S03-owned), as #136 and #138 show.
        path = self.root / "Cargo.lock"
        original = path.read_text()
        bumped = original.replace('name = "ark-bn254"\nversion = "0.5.0"', 'name = "ark-bn254"\nversion = "0.6.0"')
        self.assertNotEqual(bumped, original)
        path.write_text(bumped)
        with self.assertRaisesRegex(ValueError, "Rust dependency inventory differs from Cargo.lock"):
            validate(self.root, self.paths)

    def test_pip_bump_without_lock_and_inventory_fails(self):
        path = self.root / "pyproject.toml"
        original = path.read_text()
        bumped = original.replace("types-PyYAML==6.0.12.20250915", "types-PyYAML==6.0.12.20261122")
        self.assertNotEqual(bumped, original)
        path.write_text(bumped)
        with self.assertRaisesRegex(ValueError, "reviewed exact pin"):
            validate(self.root, self.paths)

    def test_private_or_escaped_paths(self):
        for name in ("../secret", "private/secret", "restricted/data"):
            with self.subTest(name=name):
                manifest = copy.deepcopy(self.manifest)
                manifest["files"][name] = manifest["files"]["README.md"]
                self.save("compliance/files.json", manifest)
                with self.assertRaisesRegex(ValueError, "unsafe path|excluded path"):
                    validate(self.root, self.paths | {name})

    def test_source_bundle_and_reproducible_bytes(self):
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

    def test_valid_trailer(self):
        check_message(self.author, "Change\n\nSigned-off-by: " + self.author + "\n")

    def test_missing_or_mismatched_trailer(self):
        for message in ("Change\n", "Change\n\nSigned-off-by: Someone Else <else@example.org>\n"):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
                    check_message(self.author, message)

    def test_body_text_is_not_trailer(self):
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(self.author, "Change\n\nSigned-off-by: " + self.author + "\n\nFurther prose.\n")

    def test_coauthor_requires_own_signoff(self):
        message = "Change\n\nCo-authored-by: B Contributor <b@example.org>\nSigned-off-by: " + self.author + "\n"
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(self.author, message)
        check_message(self.author, message + "Signed-off-by: B Contributor <b@example.org>\n")


class DCOMergeTests(unittest.TestCase):
    """OS-19 (#207): merge commits in a PR range are checked like any other commit."""

    author = "A Contributor <contributor@example.org>"

    def git(self, *args, env=None):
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

    def commit(self, name, message):
        Path(self.directory, name).write_text(name + "\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def check(self, base, head):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/check_dco.py"), base, head],
            cwd=self.directory, capture_output=True, text=True,
        )

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = self.temporary.name
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("base.txt", "Base\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "-b", "topic")
        self.commit("topic.txt", "Topic\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "main")
        self.main = self.commit("main.txt", "Main moves\n\nSigned-off-by: " + self.author)
        self.git("checkout", "-q", "topic")

    def tearDown(self):
        self.temporary.cleanup()

    def test_unsigned_web_merge_is_rejected(self):
        # GitHub's "Update branch" button writes this message, with the clicking
        # user as author, GitHub as committer and no Signed-off-by trailer.
        self.git(
            "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into topic", "main",
            env={"GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com"},
        )
        head = self.git("rev-parse", "HEAD")
        result = self.check(self.main, head)
        self.assertEqual(result.returncode, 1)
        self.assertIn(head + ": missing Signed-off-by", result.stderr)

    def test_signed_local_merge_is_accepted(self):
        self.git("merge", "-q", "--no-ff", "--signoff", "-m", "Merge branch 'main' into topic", "main")
        head = self.git("rev-parse", "HEAD")
        result = self.check(self.main, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 commit(s)", result.stdout)

    def test_signed_rebase_is_accepted(self):
        self.git("rebase", "-q", "--signoff", "main")
        result = self.check(self.main, self.git("rev-parse", "HEAD"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bot_identity_is_not_exempt(self):
        # No bot exemption is configured (the maintainer has not chosen OS-19 option 3).
        bot = "dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>"
        with self.assertRaisesRegex(ValueError, "missing Signed-off-by"):
            check_message(bot, "Bump x\n\nSigned-off-by: dependabot[bot] <support@github.com>\n")


if __name__ == "__main__":
    unittest.main()
