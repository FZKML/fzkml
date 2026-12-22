"""Pilot data policy v0.1: consent-policy digest, run-artifact inventory and synthetic deletion.

Synthetic research exercise only. Deletion here removes local files and rows of an original
synthetic run; it does not reach copies held by other parties or released aggregates.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .data_lineage import canonical, digest, synthetic_parts

ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "specs/policy/consent-policy-pilot-a1-0.3.0.json"
HISTORY_PATH = ROOT / "specs/policy/consent-policy-history.json"
POLICY_SCHEMA_PATH = ROOT / "schemas/consent-policy-1.0.0.json"
REPORT_SCHEMA_PATH = ROOT / "schemas/data-policy-exercise-report-1.0.0.json"
DURABLE_RS = ROOT / "crates/fzkml-core/src/aggregation/durable.rs"

DELETABLE = frozenset({"source-deletable", "terminal-deletable", "operational-deletable"})
RETAINED = frozenset({"receipt-evidence", "observation-permanent"})
# `skipped` is an aborted round that rule D ended (#195): `Ledger::skip` accepts no other
# phase. The policy's rule for aborted rounds therefore still applies to it.
TERMINAL_PHASES = frozenset({"released", "aborted", "skipped"})

# Exact copies of the CREATE statements in durable.rs; a test fails if they drift.
LEDGER_DDL = (
    "CREATE TABLE IF NOT EXISTS runs (run_id BLOB PRIMARY KEY, session BLOB NOT NULL UNIQUE, "
    "context BLOB NOT NULL UNIQUE, manifest BLOB NOT NULL, binding BLOB NOT NULL);",
    "CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, "
    "context BLOB NOT NULL, subject BLOB NOT NULL, previous BLOB NOT NULL, "
    "hash BLOB NOT NULL UNIQUE);",
    "CREATE TABLE IF NOT EXISTS rejections (round BLOB NOT NULL, serial BLOB NOT NULL, "
    "code TEXT NOT NULL, PRIMARY KEY(round,serial));",
    "CREATE TABLE IF NOT EXISTS releases (parent BLOB PRIMARY KEY, "
    "release_id BLOB NOT NULL UNIQUE, round BLOB NOT NULL UNIQUE, certificate BLOB NOT NULL, "
    "shares BLOB NOT NULL);",
    "CREATE TABLE IF NOT EXISTS outbox (release_id BLOB PRIMARY KEY REFERENCES "
    "releases(release_id), state TEXT NOT NULL CHECK(state IN ('pending','published')), "
    "payload BLOB NOT NULL);",
    "CREATE TABLE IF NOT EXISTS rotations (sequence INTEGER PRIMARY KEY, record BLOB NOT NULL, "
    "certificate BLOB);",
    "CREATE TABLE IF NOT EXISTS skips (release_id BLOB PRIMARY KEY, round BLOB NOT NULL UNIQUE, "
    "parent BLOB NOT NULL UNIQUE, child BLOB NOT NULL UNIQUE, certificate BLOB NOT NULL);",
    "CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);",
    "CREATE TABLE IF NOT EXISTS rounds (id BLOB PRIMARY KEY, context BLOB NOT NULL, "
    "phase TEXT NOT NULL, root BLOB, permit BLOB, result BLOB);",
    "CREATE TABLE IF NOT EXISTS accepted (round BLOB NOT NULL, serial BLOB NOT NULL, "
    "entity BLOB NOT NULL, nullifier BLOB NOT NULL, contribution BLOB NOT NULL, "
    "availability BLOB NOT NULL, PRIMARY KEY(round,serial), UNIQUE(round,entity), "
    "UNIQUE(round,nullifier));",
    "CREATE TABLE IF NOT EXISTS revoked (serial BLOB PRIMARY KEY);",
    "CREATE TABLE IF NOT EXISTS observations (round BLOB NOT NULL, observer TEXT NOT NULL, "
    "kind TEXT NOT NULL, release BLOB NOT NULL, ordinal INTEGER NOT NULL, value BLOB NOT NULL, "
    "status TEXT NOT NULL DEFAULT 'recorded' CHECK(status IN ('recorded','accounted')), "
    "PRIMARY KEY(round,observer,kind));",
    "CREATE TABLE IF NOT EXISTS attempts (round BLOB NOT NULL, attempt BLOB NOT NULL, "
    "outcome TEXT NOT NULL, PRIMARY KEY(round,attempt,outcome));",
    "CREATE TABLE IF NOT EXISTS session_slots (session BLOB NOT NULL, sequence INTEGER NOT NULL, "
    "round BLOB NOT NULL, PRIMARY KEY(session,sequence));",
    "CREATE TABLE IF NOT EXISTS disclosure_slots (parent BLOB PRIMARY KEY, "
    "round BLOB NOT NULL UNIQUE);",
)
LEDGER_TABLES = {
    "ledger-meta": "meta",
    "ledger-rounds": "rounds",
    "ledger-accepted": "accepted",
    "ledger-revoked": "revoked",
    "ledger-observations": "observations",
    "ledger-attempts": "attempts",
    "ledger-session-slots": "session_slots",
    "ledger-disclosure-slots": "disclosure_slots",
    "ledger-runs": "runs",
    "ledger-events": "events",
    "ledger-rejections": "rejections",
    "ledger-releases": "releases",
    "ledger-outbox": "outbox",
    "ledger-rotations": "rotations",
    "ledger-skips": "skips",
}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_policy(document: dict[str, Any]) -> None:
    schema = read_json(POLICY_SCHEMA_PATH)
    if not Draft202012Validator(schema).is_valid(document):
        raise ValueError("consent-policy-schema")
    classes = [c["id"] for c in document["retention_classes"]]
    artifacts = [a["id"] for a in document["artifacts"]]
    if len(set(classes)) != len(classes) or len(set(artifacts)) != len(artifacts):
        raise ValueError("consent-policy-duplicate-id")
    if any(a["retention_class"] not in classes for a in document["artifacts"]):
        raise ValueError("consent-policy-unknown-retention-class")


def policy_digest(document: dict[str, Any]) -> str:
    """The consent_policy_digest bound by OS-05."""
    validate_policy(document)
    return digest("consent-policy", document)


def load_policy(path: Path = POLICY_PATH) -> dict[str, Any]:
    document: dict[str, Any] = read_json(path)
    validate_policy(document)
    return document


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def check_history(document: dict[str, Any], history: dict[str, Any]) -> str:
    """Reject a changed document that keeps an already-pinned version, or a version regression."""
    value = policy_digest(document)
    if history.get("policy_id") != document["policy_id"]:
        raise ValueError("consent-policy-version")
    pinned: dict[str, str] = history["versions"]
    version = document["version"]
    if version in pinned:
        if pinned[version] != value:
            raise ValueError("consent-policy-version")
        return "pinned"
    if pinned and _version(version) <= max(_version(v) for v in pinned):
        raise ValueError("consent-policy-version")
    return "new-version"


def artifact_class(document: dict[str, Any], artifact: str) -> str:
    for record in document["artifacts"]:
        if record["id"] == artifact:
            return str(record["retention_class"])
    raise ValueError("unknown-run-artifact")


# ---------------------------------------------------------------------------
# Synthetic run layout


def _hex(byte: int) -> bytes:
    return bytes([byte]) * 32


def make_synthetic_run(root: Path) -> None:
    """Create one released and one aborted synthetic round with every inventoried store."""
    root.mkdir(parents=True, exist_ok=False)
    connection = sqlite3.connect(root / "ledger.sqlite")
    try:
        for statement in LEDGER_DDL:
            connection.execute(statement)
        connection.execute("INSERT INTO meta VALUES ('binding', ?)", (_hex(0xB1),))
        connection.execute("INSERT INTO meta VALUES ('head', ?)", (b'{"synthetic":"head"}',))
        rounds = {"released": _hex(0xA1), "aborted": _hex(0xA2)}
        for ordinal, (phase, rid) in enumerate(rounds.items()):
            connection.execute(
                "INSERT INTO rounds VALUES (?,?,?,?,?,?)",
                (rid, canonical({"round": phase}), phase, _hex(0xC0), b"{}", None),
            )
            for serial in (1, 2, 3):
                connection.execute(
                    "INSERT INTO accepted VALUES (?,?,?,?,?,?)",
                    (
                        rid,
                        _hex(serial),
                        _hex(serial + 10),
                        _hex(serial + 20),
                        canonical({"contribution": serial, "round": phase}),
                        canonical({"acks": 3}),
                    ),
                )
            kind = "exposed-clean-sum" if phase == "released" else "possibly-exposed-clean-sum"
            connection.execute(
                "INSERT INTO observations(round,observer,kind,release,ordinal,value) "
                "VALUES (?,?,?,?,?,?)",
                (rid, "coordinator", kind, _hex(0xA0), ordinal, canonical({"kind": kind})),
            )
            connection.execute("INSERT INTO attempts VALUES (?,?,?)", (rid, _hex(1), "reserved"))
            connection.execute(
                "INSERT INTO session_slots VALUES (?,?,?)",
                (_hex(8), 0 if phase == "released" else 1, rid),
            )
        connection.execute(
            "INSERT INTO disclosure_slots VALUES (?,?)", (_hex(0xD0), rounds["released"])
        )
        connection.execute("INSERT INTO revoked VALUES (?)", (_hex(9),))
        connection.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?)",
            (_hex(0xE0), _hex(8), _hex(0xE1), canonical({"manifest": "synthetic"}), _hex(0xB1)),
        )
        previous = _hex(0)
        for sequence, kind in enumerate(("run-started", "round-opened", "released")):
            event = _hex(0xF0 + sequence)
            connection.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?)",
                (sequence, kind, _hex(0xE1), rounds["released"], previous, event),
            )
            previous = event
        connection.execute(
            "INSERT INTO rejections VALUES (?,?,?)",
            (rounds["aborted"], _hex(4), "enrollment-expired"),
        )
        connection.execute(
            "INSERT INTO releases VALUES (?,?,?,?,?)",
            (
                _hex(0xD0),
                _hex(0xD1),
                rounds["released"],
                canonical({"certificate": "synthetic"}),
                canonical({"shares": [1, 2]}),
            ),
        )
        connection.execute(
            "INSERT INTO outbox VALUES (?,'published',?)",
            (_hex(0xD1), canonical({"publication": "synthetic"})),
        )
        connection.execute(
            "INSERT INTO rotations VALUES (?,?,?)",
            (0, canonical({"rotation": "synthetic"}), canonical({"handover": "synthetic"})),
        )
        connection.execute(
            "INSERT INTO skips VALUES (?,?,?,?,?)",
            (_hex(0xE1), _hex(0xE2), _hex(0xE3), _hex(0xE4), canonical({"skip": "synthetic"})),
        )
        connection.commit()
    finally:
        connection.close()
    for index, part in enumerate(synthetic_parts(), start=1):
        client = root / "clients" / f"client-{index}"
        client.mkdir(parents=True)
        (client / "partition.json").write_bytes(canonical(part))
        (client / "snapshot-opening.json").write_bytes(
            canonical({"partition": part["digest"], "salt": sha256(b"salt" + bytes([index]))})
        )
    for index in (1, 2, 3):
        recipient = root / "recipients" / f"recipient-{index}"
        recipient.mkdir(parents=True)
        for phase in ("released", "aborted"):
            (recipient / f"packets-{phase}.json").write_bytes(
                canonical({"round": phase, "recipient": index, "shares": [1, 2, 3]})
            )
    (root / "observer").mkdir()
    (root / "observer" / "journal.jsonl").write_bytes(
        canonical({"header": "synthetic observer journal"}) + b"\n"
    )
    (root / "keys").mkdir()
    (root / "keys" / "verifying-key.bin").write_bytes(b"synthetic verifying key")
    (root / "reports").mkdir()
    (root / "reports" / "run-report.json").write_bytes(canonical({"seconds": {"prove": 1.0}}))


def _round_phase(root: Path, name: str) -> str:
    connection = sqlite3.connect(root / "ledger.sqlite")
    try:
        row = connection.execute(
            "SELECT phase FROM rounds WHERE id=?", (_hex(0xA1 if name == "released" else 0xA2),)
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise ValueError("unknown-round")
    return str(row[0])


def _file_locations(root: Path) -> dict[str, list[Path]]:
    return {
        "client-source-partition": sorted(root.glob("clients/*/partition.json")),
        "client-snapshot-opening": sorted(root.glob("clients/*/snapshot-opening.json")),
        "recipient-private-packet": sorted(root.glob("recipients/*/packets-*.json")),
        "observer-journal": [root / "observer" / "journal.jsonl"],
        "verifying-key": [root / "keys" / "verifying-key.bin"],
        "run-report": [root / "reports" / "run-report.json"],
    }


def inventory(root: Path) -> list[dict[str, str]]:
    """Every stored artifact instance of a run, with location and SHA-256 of its bytes."""
    items: list[dict[str, str]] = []
    for artifact, paths in _file_locations(root).items():
        for path in paths:
            if path.exists():
                items.append(
                    {
                        "artifact": artifact,
                        "location": path.relative_to(root).as_posix(),
                        "sha256": sha256(path.read_bytes()),
                    }
                )
    connection = sqlite3.connect(root / "ledger.sqlite")
    try:
        for artifact, table in LEDGER_TABLES.items():
            rows = connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for number, row in enumerate(rows):
                items.append(
                    {
                        "artifact": artifact,
                        "location": f"ledger.sqlite#{table}/{number}",
                        "sha256": sha256(repr(row).encode()),
                    }
                )
    finally:
        connection.close()
    return items


def request_deletion(document: dict[str, Any], root: Path, item: dict[str, str]) -> None:
    """Refuse deletion of retained artifacts and of payloads whose round is not terminal."""
    retention = artifact_class(document, item["artifact"])
    if retention in RETAINED or retention not in DELETABLE:
        raise ValueError("retained-artifact-deletion")
    if item["artifact"] == "recipient-private-packet":
        phase = item["location"].rsplit("packets-", 1)[1].removesuffix(".json")
        if _round_phase(root, phase) not in TERMINAL_PHASES:
            raise ValueError("retained-artifact-deletion")


def plan(document: dict[str, Any], root: Path) -> list[dict[str, str]]:
    steps = []
    for item in inventory(root):
        try:
            request_deletion(document, root, item)
        except ValueError:
            continue
        steps.append(item | {"step": digest("deletion-step", item)})
    return steps


def _append(log: Path, row: dict[str, Any]) -> None:
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, canonical(row) + b"\n")
        os.fsync(fd)
    finally:
        os.close(fd)


def read_log(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def execute(
    document: dict[str, Any],
    root: Path,
    log: Path,
    fault: Callable[[dict[str, str]], None] | None = None,
) -> dict[str, Any]:
    """Run the deletion plan; resumable from the append-only log after an interruption."""
    entries = read_log(log)
    if entries:
        steps: list[dict[str, str]] = entries[0]["plan"]
        _append(log, {"event": "resumed", "completed": _done(entries)})
    else:
        steps = plan(document, root)
        _append(log, {"event": "planned", "policy_digest": policy_digest(document), "plan": steps})
    retained_before = [i for i in inventory(root) if i not in _strip(steps)]
    done = _done(read_log(log))
    for step in steps:
        if step["step"] in done:
            continue
        _append(log, {"event": "start", "step": step["step"]})
        path = root / step["location"]
        if path.exists():
            if sha256(path.read_bytes()) != step["sha256"]:
                raise ValueError("deletion-target-changed")
            path.unlink()
        if fault is not None:
            fault(step)
        _append(log, {"event": "done", "step": step["step"]})
    retained_after = inventory(root)
    if any(i in retained_after for i in _strip(steps)):
        raise ValueError("deletion-incomplete")
    return {
        "schema_version": "data-policy-exercise-1.0.0",
        "policy_id": document["policy_id"],
        "policy_version": document["version"],
        "policy_digest": policy_digest(document),
        "deleted": _strip(steps),
        "retained": retained_after,
        "retained_unchanged": retained_before == retained_after,
        "log_entries": len(read_log(log)),
        "limitations": [
            "Original synthetic run; the ledger mirrors the durable.rs tables with synthetic rows.",
            "Receipt re-verification after deletion is open until fzkml-verify receipt (OS-13).",
            "Deletion does not reach copies held by other parties or released aggregates.",
        ],
    }


def _done(entries: list[dict[str, Any]]) -> list[str]:
    return [str(e["step"]) for e in entries if e.get("event") == "done"]


def _strip(steps: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{k: v for k, v in s.items() if k != "step"} for s in steps]


def validate_report(report: dict[str, Any]) -> None:
    if not Draft202012Validator(read_json(REPORT_SCHEMA_PATH)).is_valid(report):
        raise ValueError("data-policy-report-schema")
