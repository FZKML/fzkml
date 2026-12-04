"""Gate for the multi-process round's `demo-report.json` (OS-31, #218).

The scheduled job fails when the round fails or times out, when the report is
missing, or when any seeded verifier mutation is accepted. A green job shows the
round ran on one runner; it is not a security or privacy finding.

The report shape below is the contract this gate checks; `scripts/demo-multiprocess`
(OS-13, #201, S03) produces it. The internal receipt is never part of the report.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .validate import load, public_tree, require

REPORT = Path("research/demo-a1/demo-report.json")
FIELDS = {
    "version",
    "profile",
    "source_sha",
    "status",
    "rounds",
    "mutations",
    "processes",
    "limitations",
}
# Never in an uploaded report: these belong to the coordinator view or the recipients.
PRIVATE = re.compile(r"receipt|envelope|share|packet|weighted_sum|witness|secret", re.IGNORECASE)


def keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys(v)}
    return set()


def check_demo_report(value: Any) -> str:
    """Return the report status; raise Invalid unless the gate may pass."""
    public_tree(value)
    require(isinstance(value, dict) and set(value) == FIELDS, "demo-report-fields")
    require(
        value["version"] == 1
        and value["profile"] == "pilot-a1"
        and re.fullmatch(r"[a-f0-9]{40}", str(value["source_sha"])) is not None,
        "demo-report-identity",
    )
    leaked = sorted(k for k in keys(value) if PRIVATE.search(k))
    require(not leaked, "demo-report-contains-private-field: " + ", ".join(leaked))
    rounds = value["rounds"]
    require(isinstance(rounds, list) and bool(rounds), "demo-report-rounds-missing")
    statuses = {r["status"] for r in rounds}
    require(statuses <= {"released", "aborted", "timed-out"}, "demo-report-round-status")
    if "timed-out" in statuses:
        require(value["status"] == "timed-out", "timed-out-round-not-recorded-as-timed-out")
    require(value["status"] in {"completed", "failed", "timed-out"}, "demo-report-status")
    require(value["status"] != "timed-out", "multiprocess-round-timed-out")
    require(
        value["status"] == "completed" and statuses == {"released"}, "multiprocess-round-failed"
    )
    require(all(r["oracle_match"] is True for r in rounds), "multiprocess-round-oracle-mismatch")
    mutations = value["mutations"]
    require(isinstance(mutations, list) and bool(mutations), "verifier-mutations-missing")
    for mutation in mutations:
        require(
            mutation["verdict"] == "rejected" and mutation["exit_code"] == 3,
            "verifier-mutation-accepted: " + str(mutation.get("name")),
        )
    for process in value["processes"]:
        require(
            {"role", "wall_seconds", "peak_rss_bytes", "socket_bytes"} <= set(process),
            "demo-report-process-costs",
        )
    return str(value["status"])


def verify_demo_report(root: Path) -> str:
    path = root / REPORT
    # A missing report fails the job; it is never treated as skipped.
    require(path.is_file() and not path.is_symlink(), "demo-report-missing")
    return check_demo_report(load(path))
