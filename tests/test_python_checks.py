"""Ruff and strict mypy cover every tracked Python file (#10).

The commands are read from scripts/validate and scripts/validate-language, and the tools
themselves resolve which files each command checks. A tracked .py file that no command
checks must be in ci/python-check-exclusions-v1.json, with the retained artifact whose
digest of the file is the reason it cannot change.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from mypy.main import process_options

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ("scripts/validate", "scripts/validate-language")
EXCLUSIONS = "ci/python-check-exclusions-v1.json"
TOOLS = {
    "ruff check": ["ruff", "check"],
    "ruff format": ["ruff", "format", "--check"],
    "mypy": ["mypy"],
}


def commands(root: Path, prefix: list[str]) -> list[tuple[dict[str, str], list[str]]]:
    """(environment, arguments) of each `uv run` line that starts the given tool."""
    found = []
    for script in SCRIPTS:
        for line in (root / script).read_text().replace("\\\n", " ").splitlines():
            if " uv run " not in f" {line}" or line.lstrip().startswith("#"):
                continue
            words = shlex.split(line)
            start = words.index("uv")
            environment = dict(word.split("=", 1) for word in words[:start])
            tool = words[start + 3 :]  # uv run --locked|--no-sync
            if tool[: len(prefix)] == prefix:
                found.append((environment, tool[len(prefix) :]))
    return found


def ruff_files(root: Path, arguments: list[str]) -> set[str]:
    output = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--show-files", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {str(Path(line).relative_to(root)) for line in output.splitlines()}


def mypy_files(root: Path, environment: dict[str, str], arguments: list[str]) -> set[str]:
    # mypy's own argument and file discovery, without the type check.
    with mock.patch.dict(os.environ, environment), contextlib.chdir(root):
        sources, _ = process_options(arguments)
    return {os.path.normpath(source.path) for source in sources if source.path is not None}


def checked(root: Path, tool: str) -> set[str]:
    files: set[str] = set()
    for environment, arguments in commands(root, TOOLS[tool]):
        if tool == "mypy":
            files |= mypy_files(root, environment, arguments)
        else:
            files |= ruff_files(root, arguments)
    return files


def tracked(root: Path) -> set[str]:
    output = subprocess.check_output(["git", "ls-files", "-z", "*.py"], cwd=root, text=True)
    return set(output.split("\0")) - {""}


class PythonCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config: dict[str, Any] = json.loads((ROOT / EXCLUSIONS).read_text())
        self.tracked = tracked(ROOT)

    def test_every_tracked_file_is_checked_or_excluded(self) -> None:
        # Equality also rejects a stale exclusion of a file that a command checks.
        self.assertGreater(len(self.tracked), 200)
        for tool in TOOLS:
            with self.subTest(tool=tool):
                excluded = set(self.config[tool.split()[0]])
                self.assertEqual(self.tracked - checked(ROOT, tool), excluded)

    def test_exclusions_are_still_digest_pinned(self) -> None:
        self.assertEqual(set(self.config), {"version", "ruff", "mypy"})
        for tool in ("ruff", "mypy"):
            for name, entry in self.config[tool].items():
                with self.subTest(tool=tool, name=name):
                    self.assertTrue(entry["reason"].strip())
                    digest = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                    self.assertIn(digest, (ROOT / entry["pinned_by"]).read_text())

    def test_settings_hide_no_file(self) -> None:
        # `ruff check --show-files` does not apply these two, and overrides can relax mypy.
        settings = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]
        self.assertNotIn("exclude", settings["ruff"].get("lint", {}))
        self.assertNotIn("exclude", settings["ruff"].get("format", {}))
        self.assertIs(settings["mypy"]["strict"], True)
        self.assertNotIn("overrides", settings["mypy"])

    def test_new_unlisted_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for name in self.tracked | {"tools/new.py"}:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            for name in SCRIPTS:
                (root / name).write_text((ROOT / name).read_text())
            settings = (ROOT / "pyproject.toml").read_text()
            (root / "pyproject.toml").write_text(settings)
            self.assertNotIn("tools/new.py", checked(root, "mypy"))
            self.assertIn("tools/new.py", checked(root, "ruff check"))
            (root / "pyproject.toml").write_text(
                settings.replace("[tool.ruff]\n", '[tool.ruff]\nextend-exclude = ["tools"]\n')
            )
            self.assertNotIn("tools/new.py", checked(root, "ruff check"))
            self.assertNotIn("tools/new.py", checked(root, "ruff format"))


if __name__ == "__main__":
    unittest.main()
