"""Check the pilot-a1 lifecycle contract against the draft policy and the source (#193, #196).

The contract is `specs/policy/draft/lifecycle-pilot-a1-v1.json`: for every stored artifact, who
may read it, when and how it may be deleted, which copies exist, and what its loss does to
later verification. Synthetic runs only. This gives no legal advice and deletes nothing.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "specs/policy/draft/lifecycle-pilot-a1-v1.json"
TOPICS = (
    "source-snapshots",
    "salted-commitments",
    "schema-identity",
    "preprocessing-identity",
    "consent-versions",
    "per-round-metadata",
    "recipient-packet-stores",
    "client-retry-caches",
    "ledger-observations",
    "retired-key-material",
    "derived-artifacts",
    "correction-records",
    "deletion-requests",
)
READERS = {
    "training-client",
    "aggregation-recipient",
    "authority",
    "coordinator",
    "operator",
    "issuer",
    "auditor",
    "observer-accountant",
    "setup-party",
    "public",
}
RETAINED = {"receipt-evidence", "observation-permanent"}
# Losing one of these breaks later verification or hides an exposure, so it is never deletable.
FATAL = {"receipt-or-chain-unverifiable", "exposure-understated"}
# Past receipts and exposure records stay checkable without these.
OTHER_EFFECTS = {
    "commitment-cannot-be-opened",
    "cannot-resend",
    "ledger-cannot-continue",
    "diagnosis-lost",
    "none",
}
STATES = {"implemented", "manual", "undecided"}


def load(path: Path = CONTRACT_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def policy(contract: dict[str, Any]) -> dict[str, Any]:
    return load(ROOT / contract["policy"])


def classes(contract: dict[str, Any], document: dict[str, Any]) -> dict[str, str]:
    """Retention class of every artifact, from the policy or the contract's own extra rows."""
    found = {row["id"]: row["retention_class"] for row in document["artifacts"]}
    return found | {name: row["class"] for name, row in contract["not_in_policy"].items()}


def _artifact_problems(
    name: str, row: dict[str, Any], kind: str, names: set[str], runtime: str
) -> list[str]:
    problems = []
    if not row["readers"] or not set(row["readers"]) <= READERS:
        problems.append("unknown-reader")
    for copy in row["copies"]:
        if copy == name or (copy not in names and not copy.startswith("external: ")):
            problems.append("unknown-copy")
    deletion, effect = row["delete"], row["effect_of_loss"]
    if effect not in FATAL | OTHER_EFFECTS:
        problems.append("unknown-effect")
    if deletion is None:
        if kind not in RETAINED:
            problems.append("deletable-class-without-procedure")
        if effect not in FATAL:
            problems.append("retained-without-reason")
        return problems
    if kind in RETAINED:
        problems.append("retained-class-is-deletable")
    if effect in FATAL:
        problems.append("deletion-breaks-verification")
    if not deletion["precondition"] or not deletion["how"]:
        problems.append("deletion-without-precondition")
    state = deletion["state"]
    if state not in STATES and not state.startswith("pending-pr-"):
        problems.append("unknown-deletion-state")
    command = deletion["how"].removeprefix("fzkml-run ")
    if command != deletion["how"] and state == "implemented" and f'"{command}" =>' not in runtime:
        problems.append("command-not-in-runtime")
    return problems


def _deadline_problems(contract: dict[str, Any], document: dict[str, Any]) -> list[str]:
    """The days agree with the policy text, and no deadline claims a program that enforces it."""
    periods = {row["id"]: row["period"] for row in document["retention_classes"]}
    timed = {name for name, text in periods.items() if re.search(r"\d+ days", text)}
    found = [f"{n}: deadline-missing" for n in sorted(timed - set(contract["deadlines"]))]
    for name, row in contract["deadlines"].items():
        if f"{row['days']} days" not in periods.get(name, ""):
            found.append(f"{name}: deadline-differs-from-policy")
        if row["enforced_by"] != "operator":
            found.append(f"{name}: no-program-enforces-deadlines")
    return found


def overdue(contract: dict[str, Any], kind: str, elapsed_days: float) -> bool:
    """Whether an artifact of class `kind` should be gone by now. Reports only."""
    row = contract["deadlines"].get(kind)
    return row is not None and elapsed_days > row["days"]


def problems(
    contract: dict[str, Any], document: dict[str, Any], runtime: str | None = None
) -> list[str]:
    if runtime is None:
        runtime = (ROOT / "crates/fzkml-run/src/main.rs").read_text(encoding="utf-8")
    found = []
    kinds = classes(contract, document)
    rows = contract["artifacts"]
    fields = {f"field:{row['id']}": row for row in contract["fields"]}
    found += [f"{name}: not-in-contract" for name in sorted(set(kinds) - set(rows))]
    found += [f"{name}: not-in-policy" for name in sorted(set(rows) - set(kinds))]
    for name in sorted(set(rows) & set(kinds)):
        codes = _artifact_problems(name, rows[name], kinds[name], set(rows), runtime)
        found += [f"{name}: {code}" for code in codes]
    for name, row in fields.items():
        if row["changes"] not in ("fixed-per-ledger", "per-round"):
            found.append(f"{name}: unknown-scope")
        opening = row["private_opening"]
        if (opening is None) != (row["effect_of_deleting_the_opening"] is None) or (
            opening is not None and opening not in rows
        ):
            found.append(f"{name}: opening-incomplete")
    found += _deadline_problems(contract, document)
    if tuple(contract["topics"]) != TOPICS:
        found.append("topics-differ")
    for topic, names in contract["topics"].items():
        if not names or not set(names) <= set(rows) | set(fields):
            found.append(f"{topic}: unknown-item")
    return found


def remaining_copies(contract: dict[str, Any], deleted: set[str]) -> dict[str, list[str]]:
    """For each deleted artifact, the listed copies that this deletion does not reach."""
    rows = contract["artifacts"]
    left = {name: [c for c in rows[name]["copies"] if c not in deleted] for name in sorted(deleted)}
    return {name: copies for name, copies in left.items() if copies}


def may_approve(contract: dict[str, Any], approver: str, requester: str, operator: str) -> bool:
    """Whether the accepted rule lets `approver` approve a deletion or correction request."""
    owner = contract["request_rules"]["approved_by"]
    second = contract["request_rules"]["second_approver"]
    return approver in {owner, second} - {None} and approver not in (requester, operator)
