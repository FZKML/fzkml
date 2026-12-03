"""Offline synthetic reporting rehearsal; never evidence of institutional adoption."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from specifications.data_outcomes.design import validate_adoption
from specifications.data_outcomes.reference import require

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "specifications/data_outcomes"
ARMS = ("locality-only", "secure-aggregate", "verified-protected")


def read(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text())  # type: ignore[no-any-return]


def primary(record: dict[str, Any]) -> bool | None:
    """The original preregistered composite, not willingness or authorization alone."""
    values = [record[k] for k in ("authorized", "transferred", "novelty_validated")]
    if any(v is False for v in values):
        return False
    return True if all(v is True for v in values) else None


def analyze(fixture: dict[str, Any]) -> dict[str, Any]:
    """Validate synthetic records against a separately frozen assignment inventory."""
    schema = read("adoption-report-schema-v1.json")
    Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/fixture"}).validate(fixture)
    roster, records = fixture["assignment_roster"], fixture["records"]
    expected = {r["institution"]: (r["stratum"], r["assigned_offer"]) for r in roster}
    require(len(expected) == len(roster), "duplicate-assigned-institution")
    require(
        len(records) == len(expected)
        and len({r["institution"] for r in records}) == len(records)
        and {r["institution"] for r in records} == expected.keys(),
        "missing-or-duplicate-assigned-outcome",
    )
    counts = Counter((s, a) for s, a in expected.values())
    for stratum in {s for s, _ in expected.values()}:
        sizes = [counts[stratum, arm] for arm in ARMS]
        require(len(set(sizes)) == 1 and sizes[0] > 0, "unbalanced-assignment-block")
    for row in records:
        require(
            (row["stratum"], row["assigned_offer"]) == expected[row["institution"]],
            "changed-assignment",
        )
        if not row["outcome_retention_permitted"]:
            require(
                row["withdrawn"]
                and all(
                    row[k] is None
                    for k in (
                        "willing",
                        "authorized",
                        "transferred",
                        "novelty_validated",
                        "authorization_day",
                        "authorization_evidence",
                    )
                ),
                "withdrawal-outcome-retention",
            )
        require(
            (row["authorized"] is True)
            == (row["authorization_day"] is not None and row["authorization_evidence"] is not None),
            "missing-or-spurious-authorization-evidence",
        )
        if row["authorized"] is not True:
            require(
                row["authorization_day"] is None and row["authorization_evidence"] is None,
                "spurious-authorization-evidence",
            )
        require(
            row["transferred"] is not True or row["authorized"] is True, "unauthorized-transfer"
        )
        require(
            row["novelty_validated"] is None or row["transferred"] is True,
            "novelty-without-transfer",
        )
    arms: list[dict[str, Any]] = []
    for arm in ARMS:
        rows = [r for r in records if r["assigned_offer"] == arm]
        outcomes = [primary(r) for r in rows]
        positive = sum(v is True for v in outcomes)
        zero = sum(v is False for v in outcomes)
        missing = sum(v is None for v in outcomes)
        n = len(rows)
        arms.append(
            {
                "offer": arm,
                "assigned": n,
                "primary_positive": positive,
                "primary_zero": zero,
                "primary_missing": missing,
                "authorization_positive": sum(r["authorized"] is True for r in rows),
                "authorization_zero": sum(r["authorized"] is False for r in rows),
                "authorization_missing": sum(r["authorized"] is None for r in rows),
                "primary_rate_bounds": [str(F(positive, n)), str(F(positive + missing, n))],
            }
        )
    baseline, protected = arms[0]["primary_rate_bounds"], arms[2]["primary_rate_bounds"]
    return {
        "arms": arms,
        "primary_ITT_difference_bounds": [
            str(F(protected[0]) - F(baseline[1])),
            str(F(protected[1]) - F(baseline[0])),
        ],
        "inference": "none-synthetic; bounds-are-not-confidence-intervals",
    }


def validate_report(report: dict[str, Any]) -> None:
    Draft202012Validator(read("adoption-report-schema-v1.json")).validate(report)
    require(
        report["synthetic_analysis"] == analyze(report["synthetic_fixture"]),
        "analysis-record-mismatch",
    )


def build_report() -> dict[str, Any]:
    plan, fixture = read("adoption-v1.json"), read("adoption-synthetic-v1.json")
    Draft202012Validator(read("adoption-schema-v1.json")).validate(plan)
    validate_adoption(plan)
    schema = read("adoption-report-schema-v1.json")
    Draft202012Validator.check_schema(schema)
    analysis = analyze(fixture)
    paths = [
        "specifications/data_outcomes/" + p
        for p in (
            "adoption-v1.json",
            "adoption-protocol-v1.md",
            "adoption-synthetic-v1.json",
            "adoption-report-schema-v1.json",
            "adoption_report.py",
            "design.py",
        )
    ]
    paths.append("uv.lock")
    hashes = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths}
    require(hashes[paths[1]] == plan["review_protocol_sha256"], "protocol-snapshot-mismatch")
    report = {
        "schema_version": "adoption-synthetic-report-1.0.0",
        "study_status": "not-run",
        "recruitment_authorized": False,
        "observed_institutions": 0,
        "claimed_effect": None,
        "claim_access_unlocked": False,
        "claim_ids": [],
        "publication_review": {"approved": False},
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        "execution": {
            "kind": "local",
            "python": platform.python_version(),
            "reproduction_command": "PYTHONPATH=.:src uv run --locked python -m "
            "specifications.data_outcomes.adoption_report --output OUTPUT.json",
        },
        "input_hashes": hashes,
        "synthetic_fixture": fixture,
        "synthetic_analysis": analysis,
    }
    validate_report(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_report()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print("Synthetic report validated; recruitment and observed outcomes remain not-run.")


if __name__ == "__main__":
    main()
