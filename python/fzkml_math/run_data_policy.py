"""OS-08 data-policy exercise against a real ``fzkml-run`` run directory (#196).

``data_policy.py`` exercises the policy on a synthetic mirror of the durable tables. This
module applies the same policy to the files a multi-process pilot-a1 run actually leaves
(``scripts/demo-multiprocess`` or the runbook layout), on a copy, never on the original:

* inventory every file and every ledger and recipient-store row, mapped to a policy
  artifact; files the policy does not name are reported as ``uninventoried`` and are never
  deleted (only a new policy version can classify them);
* delete the per-client packets of terminal rounds from each recipient store with the SQL
  of ``DurableRecipient::forget`` (``crates/fzkml-core/src/aggregation/recipient_store.rs``),
  logged and resumable, then measure whether the deleted share and blind bytes are still
  on disk; then purge (``secure_delete``, ``VACUUM``, WAL checkpoint) and measure again;
* refuse to delete a retained artifact (a released observation, receipt evidence);
* re-verify the receipt with ``fzkml-verify receipt`` after the deletion, when a verifier
  binary is given.

Retention periods and the data-rights owner stay ``PLACEHOLDER-DEC-9``; nothing here decides
them. Synthetic runs only; deletion does not reach copies held by other parties or released
aggregates and models.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from python.fzkml_math.data_policy import (
    LEDGER_TABLES,
    TERMINAL_PHASES,
    artifact_class,
    policy_digest,
    request_deletion,
)

LEDGER = "authority/ledger.sqlite"
# Packet frame layout (crates/fzkml-core/src/aggregation/wire.rs).
FRAME_SHARE = slice(105, 137)
FRAME_BLIND = slice(137, 169)
# Files a real run leaves that policy 0.2.0 does not name. The class is S02's proposal for
# the next policy version; the decision (and every retention period) stays open.
UNINVENTORIED_PROPOSALS: dict[str, tuple[str, str]] = {
    "published/": ("receipt-evidence", "outbox publication; carries weighted_sum (S02-E1 F1)"),
    "receipt": ("receipt-evidence", "exported receipt; coordinator view held by an auditor"),
    "run/coordinator-result.json": ("operational-deletable", "coordinator copy of Released"),
    "run/logs/": ("operational-deletable", "allowlisted role logs"),
    "run/metrics/": ("operational-deletable", "per-process counters and timings"),
    "run/recipient-store-meta": ("terminal-deletable", "recipient identity row"),
    "run/recipient-store-contexts": ("terminal-deletable", "context rows forget() removes"),
    "setup/keys/": ("key-custody (DEC-5 open)", "role signing keys"),
    "setup/credentials/": ("receipt-evidence", "client credentials named by accepted rows"),
    "setup/enrollments/": ("operational-deletable", "time-bounded enrollments"),
    "setup/": ("receipt-evidence", "manifest, parameters, genesis, anchors"),
    "authority/backup": ("receipt-evidence", "ledger backup or restored copy (OS-15)"),
    "checkpoint.json": ("receipt-evidence", "signed ledger checkpoint (OS-15)"),
    "anchors.json": ("receipt-evidence", "trust anchors the receipt is verified against"),
    "demo-report.json": ("operational-deletable", "demo measurement report"),
    "mutations/": ("operational-deletable", "mutated receipts for verifier negatives"),
    "sockets": ("operational-deletable", "run-time sockets and trigger files"),
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _proposal(out: Path, rel: str) -> tuple[str, str]:
    if rel.startswith("authority/") and rel != LEDGER and not rel.startswith(LEDGER):
        return UNINVENTORIED_PROPOSALS["authority/backup"]
    if rel.startswith("run/recipient-") and ".sqlite" in rel:
        return UNINVENTORIED_PROPOSALS["run/recipient-store-contexts"]
    for prefix, proposal in UNINVENTORIED_PROPOSALS.items():
        if rel.startswith(prefix) or rel == prefix:
            return proposal
    if "/" not in rel and _is_receipt(out / rel):
        return UNINVENTORIED_PROPOSALS["receipt"]
    return UNINVENTORIED_PROPOSALS["sockets"]


def run_inventory(document: dict[str, Any], out: Path) -> list[dict[str, str]]:
    """Every file and row of a run with its policy artifact, or ``uninventoried``."""
    items: list[dict[str, str]] = []
    db = _readonly(out / LEDGER)
    try:
        for artifact, table in LEDGER_TABLES.items():
            for number, row in enumerate(db.execute(f"SELECT * FROM {table} ORDER BY rowid")):
                items.append(
                    {
                        "artifact": artifact,
                        "class": artifact_class(document, artifact),
                        "location": f"{LEDGER}#{table}/{number}",
                        "sha256": sha256(repr(row).encode()),
                    }
                )
    finally:
        db.close()
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        rel = store.relative_to(out).as_posix()
        db = _readonly(store)
        try:
            for context, serial, frame in db.execute(
                "SELECT context, serial, frame FROM packets ORDER BY context, serial"
            ):
                items.append(
                    {
                        "artifact": "recipient-private-packet",
                        "class": artifact_class(document, "recipient-private-packet"),
                        "location": f"{rel}#packets/{bytes(context).hex()}/{bytes(serial).hex()}",
                        "sha256": sha256(bytes(frame)),
                    }
                )
        finally:
            db.close()
    for path in sorted(p for p in out.rglob("*") if p.is_file() or p.is_socket()):
        rel = path.relative_to(out).as_posix()
        if rel.startswith(LEDGER) or (rel.startswith("run/recipient-") and ".sqlite" in rel):
            continue
        if rel == "setup/verifying-key.bin":
            artifact, klass = "verifying-key", artifact_class(document, "verifying-key")
        else:
            artifact, klass = "uninventoried", "none"
        digest = sha256(path.read_bytes()) if path.is_file() else "socket"
        items.append({"artifact": artifact, "class": klass, "location": rel, "sha256": digest})
    return items


def uninventoried(out: Path, items: list[dict[str, str]]) -> list[dict[str, str]]:
    rows = []
    for item in items:
        if item["artifact"] != "uninventoried":
            continue
        proposed, reason = _proposal(out, item["location"])
        rows.append(
            {
                "location": item["location"],
                "proposed_class": proposed,
                "reason": reason,
                "decision": "open",
            }
        )
    return rows


def terminal_contexts(out: Path) -> set[bytes]:
    db = _readonly(out / LEDGER)
    try:
        return {
            bytes(r[0])
            for r in db.execute("SELECT id, phase FROM rounds")
            if r[1] in TERMINAL_PHASES
        }
    finally:
        db.close()


def packet_secrets(out: Path, contexts: set[bytes]) -> list[bytes]:
    secrets: list[bytes] = []
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        db = _readonly(store)
        try:
            for context, frame in db.execute("SELECT context, frame FROM packets"):
                if bytes(context) in contexts:
                    frame = bytes(frame)
                    secrets += [frame[FRAME_SHARE], frame[FRAME_BLIND]]
        finally:
            db.close()
    return secrets


def residue(out: Path, secrets: list[bytes]) -> int:
    """Number of distinct deleted secrets whose bytes remain in any recipient-store file."""
    data = [p.read_bytes() for p in sorted((out / "run").glob("recipient-*.sqlite*"))]
    return sum(1 for s in set(secrets) if any(s in d for d in data))


def _append(log: Path, row: dict[str, Any]) -> None:
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, json.dumps(row, sort_keys=True).encode() + b"\n")
        os.fsync(fd)
    finally:
        os.close(fd)


def read_log(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def forget_terminal(
    out: Path, log: Path, fault: Callable[[str], None] | None = None
) -> list[dict[str, Any]]:
    """Delete terminal-round packets with the SQL of ``DurableRecipient::forget``; resumable."""
    entries = read_log(log)
    if entries:
        plan = entries[0]["plan"]
        _append(log, {"event": "resumed"})
    else:
        contexts = terminal_contexts(out)
        plan = []
        for store in sorted((out / "run").glob("recipient-*.sqlite")):
            db = _readonly(store)
            try:
                held = {bytes(r[0]) for r in db.execute("SELECT DISTINCT context FROM packets")}
            finally:
                db.close()
            plan += [
                {"store": store.relative_to(out).as_posix(), "context": c.hex()}
                for c in sorted(held & contexts)
            ]
        _append(log, {"event": "planned", "plan": plan})
    done = {(e["store"], e["context"]) for e in read_log(log) if e.get("event") == "done"}
    for step in plan:
        key = (step["store"], step["context"])
        if key in done:
            continue
        _append(log, {"event": "start", **step})
        db = sqlite3.connect(out / step["store"])
        try:
            db.execute("PRAGMA secure_delete=OFF")  # rusqlite bundled default, as forget() runs
            context = bytes.fromhex(step["context"])
            with db:
                removed = db.execute("DELETE FROM packets WHERE context=?", (context,)).rowcount
                db.execute("DELETE FROM contexts WHERE id=?", (context,))
        finally:
            db.close()
        if fault is not None:
            fault(step["store"])
        _append(log, {"event": "done", "rows": removed, **step})
    return [e for e in read_log(log) if e.get("event") == "done"]


def purge(out: Path) -> None:
    """Overwrite freed pages and drop the WAL: what forget() would also need to do."""
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        db = sqlite3.connect(store)
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()


def verify_receipt(out: Path, verifier: Path) -> dict[str, Any]:
    receipts = [
        p for p in sorted(out.glob("*.json")) if p.name != "receipt.json" and _is_receipt(p)
    ]
    anchors = out / "setup/anchors.json"
    results = []
    for receipt in receipts:
        done = subprocess.run(
            [str(verifier), "receipt", str(receipt), "--trust", str(anchors)],
            capture_output=True,
            text=True,
            check=False,
        )
        accepted = False
        if done.returncode == 0:
            accepted = bool(json.loads(done.stdout.strip().splitlines()[-1]).get("accepted"))
        results.append({"receipt": receipt.name, "exit": done.returncode, "accepted": accepted})
    return {"verifier": "fzkml-verify receipt", "results": results}


def _is_receipt(path: Path) -> bool:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(value, dict) and value.get("version") == "fzkml-receipt-v1"


def retained_digest(items: list[dict[str, str]]) -> str:
    kept = sorted(
        (i["location"], i["sha256"])
        for i in items
        if i["class"] in ("receipt-evidence", "observation-permanent")
    )
    return sha256(json.dumps(kept).encode())


def exercise_run(
    document: dict[str, Any], source: Path, workdir: Path, verifier: Path | None = None
) -> dict[str, Any]:
    """Copy ``source`` into ``workdir`` and run the deletion exercise on the copy."""
    out = workdir / "run-copy"
    shutil.copytree(source, out, ignore=shutil.ignore_patterns("*.sock"), symlinks=False)
    before = run_inventory(document, out)
    contexts = terminal_contexts(out)
    secrets = packet_secrets(out, contexts)
    present = residue(out, secrets)
    deleted = forget_terminal(out, workdir / "deletion-log.jsonl")
    after_forget = run_inventory(document, out)
    residue_forget = residue(out, secrets)
    purge(out)
    residue_purge = residue(out, secrets)
    after = run_inventory(document, out)
    refused = set()
    for item in after:
        if item["class"] in ("receipt-evidence", "observation-permanent"):
            try:
                request_deletion(document, out, item)
            except ValueError as error:
                if str(error) == "retained-artifact-deletion":
                    refused.add(item["artifact"])
    return {
        "schema_version": "data-policy-run-exercise-1.0.0",
        "policy_id": document["policy_id"],
        "policy_version": document["version"],
        "policy_digest": policy_digest(document),
        "unresolved": {
            "retention_periods": sorted({c["period"] for c in document["retention_classes"]}),
            "data_rights_owner": document["data_rights_owner"],
        },
        "terminal_rounds": sorted(c.hex() for c in contexts),
        "deleted": [
            {"store": d["store"], "context": d["context"], "rows": d["rows"]} for d in deleted
        ],
        "packets_before": sum(1 for i in before if i["artifact"] == "recipient-private-packet"),
        "packets_after": sum(1 for i in after if i["artifact"] == "recipient-private-packet"),
        "deleted_secret_bytes": {
            "secrets": len(secrets),
            "present_before": present,
            "present_after_forget_sql": residue_forget,
            "present_after_purge": residue_purge,
        },
        "retained_unchanged": retained_digest(before)
        == retained_digest(after_forget)
        == retained_digest(after),
        "retained_refused": sorted(refused),
        "uninventoried": uninventoried(out, after),
        "receipt": verify_receipt(out, verifier) if verifier is not None else "not-run",
        "limitations": [
            "Synthetic run; the deletion mirrors the SQL of DurableRecipient::forget, which no "
            "fzkml-run command calls on main.",
            "Retention periods and the data-rights owner are PLACEHOLDER-DEC-9 (not decided).",
            "Deletion does not reach copies held by other parties, backups, or released "
            "aggregates and models.",
        ],
    }
