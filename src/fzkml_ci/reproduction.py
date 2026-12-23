"""Checks and diagnostics for ``scripts/reproduce --full``.

``inputs`` fails closed when the authorized fixture is missing or changed.
``timing`` prints the repeated timing distribution of the genuine reference proof,
next to a recorded one if the repository has it. Timings never decide acceptance.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

from .benchmark import UNRECORDED
from .research import proof_results
from .validate import ROOT, Invalid, bounded_file, load, require

FIXTURE = "assets/public/numeric-v1.json"
# A recorded distribution is a directory of rep-N-proof-results.json files, the same
# records that the weekly-proof profile retains. None is recorded today.
DECLARED = "evidence/reference-proof-timing-v1"
RECORD = re.compile(r"rep-[0-4]-proof-results\.json")
PHASES = ("setup", "witness", "prove", "verify", "end-to-end")
# Fresh setups give every repetition its own parameters and key, so those differ by design.
WORKLOAD = ("statement", "relation_version", "numerical_semantics", "backend", "security_mode")


def authorized_inputs(root: Path = ROOT) -> str:
    manifest = json.loads((root / "assets/manifest.json").read_text(encoding="utf-8"))
    entry = next((a for a in manifest["assets"] if a["path"] == FIXTURE), None)
    require(entry is not None, "authorized-input-unregistered")
    assert entry is not None
    require((root / FIXTURE).is_file(), "authorized-input-missing")
    actual = hashlib.sha256(bounded_file(root / FIXTURE)).hexdigest()
    require(actual == entry["sha256"], "authorized-input-changed")
    return actual


def tiny_rows(directory: Path) -> list[dict[str, Any]]:
    """The tiny-proof row of every retained repetition; each record is validated again."""
    paths = sorted(p for p in directory.iterdir() if RECORD.fullmatch(p.name))
    require(bool(paths), "timing-records-missing")
    rows = []
    for path in paths:
        bundle = load(path)
        proof_results(bundle)
        rows.append(next(r for r in bundle["results"] if r["scenario"]["id"] == "tiny-proof"))
    require(
        all(
            row["scenario"][k] == rows[0]["scenario"][k]
            for row in rows
            for k in (*WORKLOAD, "program_digest", "circuit_digest")
        )
        and all(
            row["provenance"][k] == rows[0]["provenance"][k]
            for row in rows
            for k in ("source_commit", "hardware")
        ),
        "timing-records-mixed",
    )
    return rows


def table(title: str, rows: list[dict[str, Any]]) -> list[str]:
    provenance = rows[0]["provenance"]
    hardware = provenance["hardware"]
    lines = [
        f"{title}: source {provenance['source_commit']}; {hardware['cpu']} {hardware['os']}, "
        f"{hardware['memory_bytes']} bytes of memory; "
        f"runner image {hardware['runner_image_revision']}",
    ]
    for phase in PHASES:
        raw = [
            m["value"]
            for row in rows
            for rep in row["repetitions"]
            for m in rep["measurements"]
            if m["phase"] == phase and m["quantity"] == "time"
        ]
        if not raw:
            lines.append(f"  {phase}: unavailable: not recorded")
            continue
        spread = (
            f"min {min(raw):.6f} median {statistics.median(raw):.6f} max {max(raw):.6f}"
            if len(raw) > 1
            else "distribution not estimated (single repetition)"
        )
        lines.append(
            f"  {phase} [s]: n={len(raw)}; {spread}; raw " + ", ".join(f"{v:.6f}" for v in raw)
        )
    return lines


def timing(retained: Path, declared: Path) -> list[str]:
    rows = tiny_rows(retained)
    lines = [
        "Timing diagnostic; not an acceptance criterion.",
        *table("Reproduced distribution", rows),
    ]
    if not declared.exists():
        return lines + [
            f"Declared distribution: none recorded ({declared.name} does not exist); "
            "no comparison is made."
        ]
    recorded = tiny_rows(declared)
    require(
        all(rows[0]["scenario"][k] == recorded[0]["scenario"][k] for k in WORKLOAD),
        "declared-timing-workload-mismatch",
    )
    here, there = rows[0]["provenance"]["hardware"], recorded[0]["provenance"]["hardware"]
    known = all(str(h["cpu"]).lower() not in UNRECORDED for h in (here, there))
    note = (
        "The recorded hardware fields are equal; that does not establish equal machines."
        if known and here == there
        else "The hardware differs or is not recorded, so the two are not comparable."
    )
    return [*lines, *table("Declared distribution", recorded), note]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["inputs", "timing"])
    parser.add_argument("--retained", type=Path, default=ROOT / "research")
    parser.add_argument("--declared", type=Path, default=ROOT / DECLARED)
    args = parser.parse_args()
    try:
        if args.operation == "inputs":
            print(f"Authorized input {FIXTURE}: sha256:{authorized_inputs()}")
        else:
            print("\n".join(timing(args.retained, args.declared)))
    except Invalid as error:
        print(f"reproduction {args.operation} failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print(f"reproduction {args.operation} failed: invalid record or input", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
