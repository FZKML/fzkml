"""#30 (S01-058): the binding is built from Cargo.lock, and a manifest that drifts from
the lock is refused.

`scripts/validate-language` and `scripts/s04-proof` build the extension with
`--locked`; this checks that flag does its job for the fzkml-python crate. A copy of
the workspace manifests and sources (no build output) is resolved with
`cargo tree --locked --offline -p fzkml-python`: unchanged it resolves, and with the
pyo3 pin moved off the locked version Cargo refuses to update the lock. Offline and
bounded: nothing is fetched or compiled. When the local Cargo cache cannot resolve the
unchanged copy (no cache in this environment), the test is skipped, not passed.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r'^pyo3 = \{ version = "=([0-9.]+)"', re.MULTILINE)


def tree(workspace: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["cargo", "tree", "--locked", "--offline", "-p", "fzkml-python"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=120,
    )


@unittest.skipIf(shutil.which("cargo") is None, "cargo is not installed")
class LockedBindingBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        for name in ("Cargo.toml", "Cargo.lock"):
            shutil.copyfile(ROOT / name, self.workspace / name)
        shutil.copytree(
            ROOT / "crates", self.workspace / "crates", ignore=shutil.ignore_patterns("target")
        )
        self.manifest = self.workspace / "crates/fzkml-python/Cargo.toml"

    def test_binding_manifest_drift_refused_by_locked(self) -> None:
        control = tree(self.workspace)
        if control.returncode != 0:
            self.skipTest("the local Cargo cache cannot resolve the workspace offline")
        self.assertIn("pyo3 v", control.stdout)
        text = self.manifest.read_text()
        locked = PIN.search(text)
        self.assertIsNotNone(locked, "fzkml-python pins pyo3 exactly")
        assert locked is not None
        major, minor, patch = (int(part) for part in locked.group(1).split("."))
        drifted = f"{major}.{minor}.{patch - 1 if patch else patch + 1}"
        self.manifest.write_text(
            text.replace(f'version = "={locked.group(1)}"', f'version = "={drifted}"', 1)
        )
        result = tree(self.workspace)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("--locked was passed", result.stderr)


if __name__ == "__main__":
    unittest.main()
