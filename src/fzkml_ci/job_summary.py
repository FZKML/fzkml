"""Render the CPU job summary from the exact public result manifest in the checkout."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .report import text
from .validate import (
    MAX_FILE,
    ROOT,
    Invalid,
    load,
    load_bytes,
    require,
    require_publication,
    validate_bundle,
)


def render(bundle: dict[str, Any], claims: dict[str, Any], evidence: str) -> str:
    validate_bundle(bundle, claims)
    require_publication(bundle)
    lines = ["### Experiment results", "", f"[Underlying result manifest]({evidence})", ""]
    for row in bundle["results"]:
        outcome = row["outcome"]
        lines.extend(
            [
                f"#### {text(row['run_id'])} — {outcome['status']}",
                "",
                text(outcome["reason"]),
                "",
            ]
        )
        if not row["repetitions"]:
            lines.append("No measured repetitions.")
        for rep in row["repetitions"]:
            flags = [flag for flag in ("timeout", "excluded") if rep[flag]]
            lines.append(
                f"- {text(rep['id'])}, attempt {rep['attempt']} — {rep['status']} "
                f"({', '.join(['quality ' + rep['quality'], *flags])}). "
                f"{text(rep['reason'])}"
            )
            for m in rep["measurements"]:
                lines.append(f"  - {m['phase']} {m['quantity']}: {m['value']} {m['unit']}")
        lines.append("")
    result = "\n".join(lines)
    require(len(result.encode()) <= MAX_FILE, "job-summary-size-limit")
    return result


def summary(path: Path) -> str:
    # Read the immutable blob that the link names, including on a PR merge checkout.
    # Only a committed public manifest can supply evidence to this job.
    require(not path.is_absolute() and ".." not in path.parts, "repository-manifest-required")

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)

    commit = git("rev-parse", "HEAD").decode().strip()
    ref = f"{commit}:{path.as_posix()}"
    require(git("cat-file", "-t", ref).strip() == b"blob", "manifest-blob-required")
    require(int(git("cat-file", "-s", ref)) <= MAX_FILE, "file-size-limit")
    bundle = load_bytes(git("cat-file", "blob", ref))
    url = f"https://github.com/FZKML/fzkml/blob/{commit}/{quote(path.as_posix())}"
    preview = render(bundle, load(ROOT / "claims/registry.json"), url)
    if path == Path("examples/results.json"):
        return "Reporting fixture. The proof job records the current CPU execution.\n\n" + preview
    return preview


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", nargs="?", type=Path, default=Path("examples/results.json"))
    args = parser.parse_args()
    try:
        print(summary(args.manifest))
    except Invalid as error:
        print(f"Job summary rejected: {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError, ValueError):
        print("Job summary rejected: committed manifest unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
