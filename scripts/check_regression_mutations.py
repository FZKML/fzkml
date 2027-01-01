"""Break one assumption at a time and require the named test to notice (#60, #114).

Each mutation in `specs/privacy/regression-mutations-s02-v1.json` changes one line of reference
code in a temporary copy. The repository is never modified. Every named test also runs on an
unchanged copy, so a test that fails for another reason does not count as a kill. The copy is
made of links, so a test that finds its module through its own resolved path never sees the change.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "specs/privacy/regression-mutations-s02-v1.json"
TOPICS = (
    "correlated-releases",
    "singular-covariance",
    "reused-entropy",
    "changing-cohorts",
    "completion-aware-selection-bias",
    "private-join-contribution-bounds",
    "compression-residuals",
    "fairness-coverage",
    "false-discovery-control",
    "stale-models-after-removal",
    "coalition-utility-tables",
    "fixture-splits",
    "snapshot-lineage",
    "summary-cache",
    "released-function-sensitivity",
    "data-binding-v3",
)


def load(path: Path = MANIFEST) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if tuple(value["topics"]) != TOPICS or not all(value["topics"].values()):
        raise ValueError("regression-topics")
    return value


def mutated(row: dict[str, str]) -> str:
    text = (ROOT / row["file"]).read_text(encoding="utf-8")
    if text.count(row["old"]) != 1:
        raise ValueError(f"mutation-anchor: {row['file']}: {row['assumption']}")
    return text.replace(row["old"], row["new"])


def overlay(root: Path, file: str, text: str) -> None:
    """Fill `root` with links to the repository, except for one replaced file."""
    parts = Path(file).parts
    source = ROOT
    for depth, name in enumerate(parts):
        for entry in source.iterdir():
            if entry.name != name and entry.name not in {".git", "__pycache__"}:
                (root / entry.name).symlink_to(entry)
        if depth == len(parts) - 1:
            (root / name).write_text(text, encoding="utf-8")
        else:
            root, source = root / name, source / name
            root.mkdir()


def outcome(test: str, file: str, text: str) -> str:
    """`pass`, `fail` (an assertion or error inside a test) or `broken` (nothing ran)."""
    with tempfile.TemporaryDirectory(prefix="fzkml-mutation-") as name:
        root = Path(name)
        overlay(root, file, text)
        done = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", f"tests.{test}"],
            cwd=root,
            env=os.environ | {"PYTHONPATH": f"{root}:{root / 'src'}"},
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    if done.returncode == 0:
        return "pass"
    broken = "_FailedTest" in done.stderr or "\nRan " not in done.stderr
    return "broken" if broken else "fail"


def problems(manifest: dict[str, Any], jobs: int = 4) -> Iterator[str]:
    rows = [row for group in manifest["topics"].values() for row in group]
    controls = sorted({(row["test"], row["file"]) for row in rows})
    tasks = [(t, f, (ROOT / f).read_text(encoding="utf-8")) for t, f in controls]
    tasks += [(row["test"], row["file"], mutated(row)) for row in rows]
    with ThreadPoolExecutor(jobs) as pool:
        found = list(pool.map(lambda task: outcome(*task), tasks))
    for (test, _), result in zip(controls, found, strict=False):
        if result != "pass":
            yield f"{test}: {result} without a mutation"
    for row, result in zip(rows, found[len(controls) :], strict=True):
        if result != "fail":
            yield f"{row['test']}: {result} although this is broken: {row['assumption']}"


def main() -> int:
    manifest = load()
    found = list(problems(manifest))
    for line in found:
        print(line, file=sys.stderr)
    count = sum(map(len, manifest["topics"].values()))
    print(json.dumps({"ok": not found, "topics": len(TOPICS), "mutations": count}))
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
