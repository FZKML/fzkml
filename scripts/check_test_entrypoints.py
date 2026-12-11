"""Check that every Python test module and Rust package is run by a real CI entry point.

A test file that no entry point runs passes review and never executes. This check
reads the entry points named in ci/test-entrypoints-v1.json, confirms that each
one is really invoked by the workflow job it names, and that the job feeds the
aggregate status. It then expands every unittest discovery pattern and module
name those entry points run. Every tests/test_*.py file must be selected by a
pull-request entry point, or be listed under ``main_only`` with a reason. A
listed file that a pull-request entry point already runs is a stale entry.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shlex
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path("ci/test-entrypoints-v1.json")
GATES = {"pull-request", "main-push"}


@dataclass
class Coverage:
    tests: dict[str, set[str]] = field(default_factory=dict)
    rust: dict[str, set[str]] = field(default_factory=dict)


def _script_called(text: str, script: str) -> bool:
    # ./scripts/validate must not match ./scripts/validate-aggregation.
    return re.search(rf"(?<![\w/.-])\./{re.escape(script)}(?![\w.-])", text) is not None


def _job_runs(workflow: dict[str, Any], job: str) -> str:
    # A step that a condition can skip, or whose failure is ignored, gates nothing.
    definition = workflow.get("jobs", {}).get(job, {})
    if "if" in definition or "continue-on-error" in definition:
        return ""
    steps = definition.get("steps", [])
    return "\n".join(
        step["run"]
        for step in steps
        if isinstance(step.get("run"), str) and "if" not in step and "continue-on-error" not in step
    )


def _commands(text: str) -> list[list[str]]:
    joined = re.sub(r"\\\n", " ", text)
    commands = []
    for line in joined.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line, posix=True)
        except ValueError:
            continue
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words = words[1:]
        commands.append(words)
    return commands


def _selected_tests(text: str, names: list[str]) -> set[str]:
    selected: set[str] = set()
    for words in _commands(text):
        if "unittest" not in words:
            continue
        start = words.index("unittest") + 1
        args = words[start:]
        if args[:1] == ["discover"]:
            directory = pattern = None
            for flag, value in zip(args, args[1:], strict=False):
                if flag in {"-s", "--start-directory"}:
                    directory = value
                elif flag in {"-p", "--pattern"}:
                    pattern = value
            if directory == "tests":
                glob = pattern or "test*.py"
                selected.update(name for name in names if fnmatch.fnmatchcase(name, glob))
            continue
        for arg in args:
            module = arg.removeprefix("tests.")
            if arg.startswith("tests.") and f"{module.split('.')[0]}.py" in names:
                selected.add(f"{module.split('.')[0]}.py")
    return selected


def _rust_packages(text: str, members: list[str]) -> set[str]:
    tested: set[str] = set()
    for words in _commands(text):
        if words[:2] != ["cargo", "test"]:
            continue
        if "--workspace" in words:
            excluded = {b for a, b in zip(words, words[1:], strict=False) if a == "--exclude"}
            tested.update(set(members) - excluded)
        tested.update(b for a, b in zip(words, words[1:], strict=False) if a in {"-p", "--package"})
    return tested


def check(root: Path = ROOT) -> tuple[list[str], Coverage]:
    errors: list[str] = []
    config = json.loads((root / CONFIG).read_text())
    if config.get("version") != 1:
        return ["test-entrypoints-version"], Coverage()
    names = sorted(path.name for path in (root / "tests").glob("test_*.py"))
    cargo = tomllib.loads((root / "Cargo.toml").read_text())
    members = [
        tomllib.loads((root / member / "Cargo.toml").read_text())["package"]["name"]
        for member in cargo["workspace"]["members"]
    ]
    coverage = Coverage({name: set() for name in names}, {name: set() for name in members})
    workflows: dict[str, dict[str, Any]] = {}
    for entry in config["entry_points"]:
        path, gate, lane = entry["path"], entry["gate"], entry["lane"]
        if gate not in GATES:
            errors.append(f"entry-point-gate-unknown: {path}")
            continue
        if not (root / path).is_file():
            errors.append(f"entry-point-missing: {path}")
            continue
        if "workflow" in entry:
            name = entry["workflow"]
            if name not in workflows:
                workflows[name] = yaml.load((root / name).read_text(), Loader=yaml.BaseLoader)
            workflow, job = workflows[name], entry["job"]
            runs = _job_runs(workflow, job)
            text = runs if path == name else (root / path).read_text()
            if path != name and not _script_called(runs, path):
                errors.append(f"entry-point-not-invoked: {path} by {name} job {job}")
                continue
            aggregate = entry.get("aggregate")
            if aggregate is not None:
                needs = workflow.get("jobs", {}).get(aggregate, {}).get("needs", [])
                if job not in needs:
                    errors.append(
                        f"entry-point-not-aggregated: {name} job {job} not in {aggregate}"
                    )
        else:
            via = entry["via"]
            if not _script_called((root / via).read_text(), path):
                errors.append(f"entry-point-not-invoked: {path} by {via}")
                continue
            text = (root / path).read_text()
        for test in _selected_tests(text, names):
            coverage.tests[test].add(f"{lane}:{gate}")
        for package in _rust_packages(text, members):
            coverage.rust[package].add(f"{lane}:{gate}")
    main_only: dict[str, str] = config.get("main_only", {})
    for test, lanes in coverage.tests.items():
        gated = any(lane.endswith(":pull-request") for lane in lanes)
        if gated and test in main_only:
            errors.append(f"stale-main-only-entry: tests/{test}")
        elif not gated and test not in main_only:
            where = ", ".join(sorted(lanes)) or "no entry point"
            errors.append(f"orphaned-mandatory-test: tests/{test} ({where})")
        elif test in main_only and not lanes:
            errors.append(f"main-only-test-not-run: tests/{test}")
    for test in sorted(set(main_only) - set(coverage.tests)):
        errors.append(f"main-only-entry-missing: tests/{test}")
    for package, lanes in coverage.rust.items():
        if not any(lane.endswith(":pull-request") for lane in lanes):
            errors.append(f"orphaned-rust-package: {package}")
    return errors, coverage


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--list", action="store_true", help="print each test and its lanes")
    args = parser.parse_args()
    errors, coverage = check(args.root)
    if args.list:
        for test, lanes in sorted(coverage.tests.items()):
            print(f"tests/{test}\t{','.join(sorted(lanes)) or '-'}")
        for package, lanes in sorted(coverage.rust.items()):
            print(f"rust:{package}\t{','.join(sorted(lanes)) or '-'}")
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
