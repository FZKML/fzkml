"""Append-only correction records for synthetic run artifacts (OS-08, #196; S02-46).

The consent policy says a wrong record is corrected by appending a record that references
it, and the original stays. This is a reference for that rule. It is not used by the runtime.

* A correction names the original by location and SHA-256. The original is never changed.
* Observation records may only gain exposure. A correction that would lower what an
  observer is recorded to have seen is refused.
* Nobody is authorized by default. Who may correct is an open decision (DEC-9), so the
  caller passes the authorized identities explicitly, and an empty set refuses everything.
* Records form a hash chain. The chain shows edits, reordering and gaps. It does not show a
  removed tail, and it is not a signature: a signing key needs a custody decision first.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .data_lineage import digest
from .data_policy import _append, artifact_class, inventory, policy_digest

VERSION = "correction-record-draft-1"
ZERO = "0" * 64
REASONS = frozenset({"transcription-error", "wrong-reference", "missing-exposure"})
FIELDS = frozenset(
    {
        "version",
        "sequence",
        "artifact",
        "location",
        "original_sha256",
        "supersedes",
        "reason",
        "replacement",
        "requested_by",
        "authorized_by",
        "policy_digest",
        "previous",
        "id",
    }
)


def _identity(record: dict[str, Any]) -> str:
    return digest("correction-record", {k: v for k, v in record.items() if k != "id"})


def read(log: Path) -> list[dict[str, Any]]:
    """Every record of an intact chain; a torn, edited, reordered or missing one is refused."""
    if not log.exists():
        return []
    data = log.read_bytes()
    if data and not data.endswith(b"\n"):
        raise ValueError("event-chain-broken")
    records: list[dict[str, Any]] = []
    previous = ZERO
    for sequence, line in enumerate(data.splitlines(), start=1):
        try:
            record = json.loads(line)
        except ValueError:
            raise ValueError("event-chain-broken") from None
        if (
            not isinstance(record, dict)
            or set(record) != FIELDS
            or record["version"] != VERSION
            or record["sequence"] != sequence
            or record["previous"] != previous
            or record["id"] != _identity(record)
        ):
            raise ValueError("event-chain-broken")
        records.append(record)
        previous = record["id"]
    return records


def current(records: list[dict[str, Any]], location: str) -> dict[str, Any] | None:
    """The latest correction of one original, or None. Earlier ones stay in the log."""
    return next((r for r in reversed(records) if r["location"] == location), None)


def append(
    document: dict[str, Any],
    root: Path,
    log: Path,
    *,
    item: dict[str, str],
    reason: str,
    replacement: dict[str, Any],
    requested_by: str,
    authorized_by: str,
    authorized: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Append one correction of ``item``, an entry of ``data_policy.inventory(root)``.

    Repeating the latest correction of an original returns the stored record.
    """
    if authorized_by not in authorized or authorized_by == requested_by:
        raise ValueError("unauthorized-operator")
    if {k: item[k] for k in ("artifact", "location", "sha256")} not in inventory(root):
        raise ValueError("deletion-target-changed")
    if reason not in REASONS:
        raise ValueError("unexpected-argument")
    if artifact_class(document, item["artifact"]) == "observation-permanent" and (
        reason != "missing-exposure" or set(replacement) != {"additional_exposure"}
    ):
        raise ValueError("retained-artifact-deletion")
    records = read(log)
    latest = current(records, item["location"])
    record: dict[str, Any] = {
        "version": VERSION,
        "sequence": len(records) + 1,
        "artifact": item["artifact"],
        "location": item["location"],
        "original_sha256": item["sha256"],
        "supersedes": latest["id"] if latest else None,
        "reason": reason,
        "replacement": replacement,
        "requested_by": requested_by,
        "authorized_by": authorized_by,
        "policy_digest": policy_digest(document),
        "previous": records[-1]["id"] if records else ZERO,
    }
    position = ("sequence", "previous", "supersedes")
    if latest and all(latest[k] == v for k, v in record.items() if k not in position):
        return latest
    record["id"] = _identity(record)
    _append(log, record)
    return record
