"""Show that relation v1 evidence is usable only with its own build, and v2 only with this one.

Builds `fzkml-verify` at the commit that `specs/compatibility-matrix-v1.json` names and at
the current checkout, then gives both builds the evidence of both relations. Needs the
repository history and takes a few minutes, so it is run by hand, not in a required lane.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "specs/vectors"
BINARY = "target/release/fzkml-verify"
OLD = "historical-v1"
NEW = "current-v2"


def build(checkout: Path) -> Path:
    command = ["cargo", "build", "--release", "--locked", "-p", "fzkml-core"]
    target = ["--bin", "fzkml-verify", "--target-dir", str(checkout / "target")]
    subprocess.run([*command, *target], cwd=checkout, check=True)
    return checkout / BINARY


def verdict(binary: Path, arguments: list[str | Path]) -> str:
    """`accepted` or the rejection code; the exit status has to agree (0 and 3)."""
    done = subprocess.run([binary, *arguments], capture_output=True, check=False, env={})
    value: dict[str, Any] = json.loads(done.stdout)
    if done.returncode != (0 if value["accepted"] else 3):
        raise RuntimeError(f"verifier exit {done.returncode}: {value}")
    return "accepted" if value["accepted"] else str(value["code"])


def cases() -> list[tuple[str, str, str, list[str | Path]]]:
    """Name, build that accepts it (or none), code of any other build, arguments."""
    old, new = VECTORS / "historical-v1", VECTORS / "pilot-a1"
    profiles = {OLD: old / "profile.json", NEW: ROOT / "specs/profiles/pilot-a1.json"}
    evidence = {
        OLD: (old / "keys", old / "round.json", old / "envelope.json"),
        NEW: (new / "keys", new / "round.json", new / "positive-001/envelope.json"),
    }
    out: list[tuple[str, str, str, list[str | Path]]] = []
    for owner, (keys, round_file, envelope) in evidence.items():
        for named, profile in profiles.items():
            arguments: list[str | Path] = ["contribution", "--profile", profile, "--keys", keys]
            arguments += ["--round", round_file, "--envelope", envelope]
            accepted_by = owner if owner == named else "none"
            name = f"{owner} contribution with {named} profile"
            out.append((name, accepted_by, "unsupported-profile", arguments))
    receipts = {
        "historical-v1 epoch 1": (OLD, old / "receipts"),
        "current-v2 epoch 3": (NEW, VECTORS / "receipts-v2/key-epoch-3"),
        "current-v2 epoch 4": (NEW, VECTORS / "receipts-v2/key-epoch-4"),
    }
    for name, (owner, directory) in receipts.items():
        first, second = directory / "receipt-0.json", directory / "receipt-1.json"
        trust: list[str | Path] = ["--trust", directory / "anchors.json"]
        refusal = "receipt-encoding"
        out.append((f"{name} receipt 0", owner, refusal, ["receipt", first, *trust]))
        out.append((f"{name} receipt 1", owner, refusal, ["receipt", second, *trust]))
        chain: list[str | Path] = ["receipt", "--chain", first, second, *trust]
        out.append((f"{name} receipt chain", owner, refusal, chain))
    return out


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    matrix = json.loads((ROOT / "specs/compatibility-matrix-v1.json").read_text())
    commit = matrix["historical"]["relation-v1"]["verifier_commit"]
    with tempfile.TemporaryDirectory() as directory:
        checkout = Path(directory) / "historical"
        git = ["git", "-C", str(ROOT), "worktree"]
        subprocess.run([*git, "add", "--detach", str(checkout), commit], check=True, stdout=2)
        try:
            binaries = {OLD: build(checkout), NEW: build(ROOT)}
            results = []
            for name, accepted_by, refusal, arguments in cases():
                for build_name, binary in binaries.items():
                    expected = "accepted" if build_name == accepted_by else refusal
                    found = verdict(binary, arguments)
                    row = {"evidence": name, "build": build_name, "verdict": found}
                    results.append({**row, "as_expected": found == expected})
        finally:
            subprocess.run([*git, "remove", "--force", str(checkout)], check=True)
    ok = all(row["as_expected"] for row in results)
    report = {"historical_commit": commit, "passed": ok, "results": results}
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
