"""Dependency acceptance: lockfile, vectors and independent values.

The Rust part is `crates/fzkml-core/tests/dependency_acceptance.rs`; see
`docs/DEPENDENCY-ACCEPTANCE.md`.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tomllib
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "specs/vectors"


def load(path: str) -> Any:
    return json.loads((ROOT / path).read_text())


def locked_versions(lock: str, crates: set[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for package in tomllib.loads(lock)["package"]:
        if package["name"] in crates:
            found.setdefault(package["name"], []).append(package["version"])
    return {name: sorted(versions) for name, versions in found.items()}


def release(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


class DependencyAcceptance(unittest.TestCase):
    record = load("specs/dependency-acceptance-v1.json")
    lock = (ROOT / "Cargo.lock").read_text()

    def test_lockfile_holds_only_accepted_versions(self) -> None:
        accepted = self.record["accepted_versions"]
        self.assertEqual(locked_versions(self.lock, set(accepted)), accepted)
        # Control: another version of one crate is noticed.
        old = 'name = "ed25519-dalek"\nversion = "2.2.0"'
        self.assertIn(old, self.lock)
        changed = self.lock.replace(old, old.replace("2.2.0", "3.0.0"))
        self.assertNotEqual(locked_versions(changed, set(accepted)), accepted)

    def test_every_direct_cryptographic_dependency_is_recorded(self) -> None:
        """A new direct dependency has to be classified as recorded or not cryptographic."""
        other = {"rusqlite", "serde", "serde_json"}
        manifest = tomllib.loads((ROOT / "crates/fzkml-core/Cargo.toml").read_text())
        direct = {name for name in manifest["dependencies"] if not name.startswith("fzkml-")}
        self.assertEqual(direct - other - set(self.record["accepted_versions"]), set())

    def test_security_floors_hold(self) -> None:
        metadata = json.loads(
            subprocess.run(
                ["cargo", "metadata", "--locked", "--format-version", "1"],
                cwd=ROOT,
                check=True,
                capture_output=True,
            ).stdout
        )
        packages = {p["id"]: p for p in metadata["packages"]}
        for floor in self.record["security_floors"]:
            nodes = [
                (packages[node["id"]]["version"], node["features"])
                for node in metadata["resolve"]["nodes"]
                if packages[node["id"]]["name"] == floor["crate"]
            ]
            self.assertTrue(nodes, floor["advisory"])
            for version, features in nodes:
                self.assertGreaterEqual(release(version), release(floor["minimum"]))
                self.assertIn("r1cs", features)
                self.assertNotIn(floor["feature_kept_off"], features)

    def test_frozen_vectors_are_unchanged(self) -> None:
        for name in ("receipts-v2", "historical-v1"):
            directory = VECTORS / name
            manifest = json.loads((directory / "manifest.json").read_text())
            files = {
                str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in directory.rglob("*")
                if path.is_file() and path.name != "manifest.json"
            }
            self.assertEqual(files, manifest["files"], name)

    def test_ed25519_constants_follow_from_the_curve(self) -> None:
        """The group order and the count of non-points, computed without a library."""
        source = (ROOT / "crates/fzkml-core/tests/acceptance/ed25519.rs").read_text()
        order = 2**252 + 27742317777372353535851937790883648493
        self.assertIn(f'ORDER: &str = "{order.to_bytes(32, "little").hex()}"', source)
        p = 2**255 - 19
        d = -121665 * pow(121666, -1, p) % p

        def on_curve(y: int) -> bool:
            x_squared = (y * y - 1) * pow(d * y * y + 1, -1, p) % p
            return x_squared == 0 or pow(x_squared, (p - 1) // 2, p) == 1

        count = sum(not on_curve(y) for y in range(256))
        pinned = re.search(r"REFUSED_SMALL_Y: usize = (\d+);", source)
        assert pinned is not None
        self.assertEqual(int(pinned[1]), count)
        self.assertFalse(on_curve(2))


if __name__ == "__main__":
    unittest.main()
