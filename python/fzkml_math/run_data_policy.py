"""OS-08 data-policy exercise against a real ``fzkml-run`` run directory (#196).

``data_policy.py`` exercises the policy on a synthetic mirror of the durable tables. This
module applies the same policy to the files a multi-process pilot-a1 run actually leaves
(``scripts/demo-multiprocess`` or the runbook layout), on a copy, never on the original:

* inventory every file and every ledger and recipient-store row, mapped to a policy
  artifact; files the policy does not name are reported as ``uninventoried`` and are never
  deleted (only a new policy version can classify them);
* call the runtime's terminal ``recipient-forget`` command on the copied store, inventory
  the tombstone, and repeat in a fresh process; scan the copied SQLite files for the
  sealed byte segments present before deletion;
* call ``client-forget`` for each client, if the runtime has it, and list every other file that
  still holds a sealed segment;
* refuse to delete a retained artifact (a released observation, receipt evidence);
* re-verify the receipt with ``fzkml-verify receipt`` after the deletion, when a verifier
  binary is given.

Policy 0.3.0 keeps ``PLACEHOLDER-DEC-9`` for periods and owner. The accepted periods wait for
version 0.4.0. Synthetic runs only; deletion does not reach copies held by other parties or released
aggregates and models.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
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
SEALED_FRAME_BYTES = 115
SEALED_MARKERS = (slice(35, 67), slice(67, 99))
# Files a real run leaves that policy 0.2.0 does not name. The class is S02's proposal for
# the next policy version (accepted 2026-12-23, draft 0.4.0). Key custody is still open.
UNINVENTORIED_PROPOSALS: dict[str, tuple[str, str]] = {
    "published/": ("receipt-evidence", "outbox publication; public model, identifier and roots"),
    "receipt": ("receipt-evidence", "exported receipt; coordinator view held by an auditor"),
    "run/coordinator-result.json": ("operational-deletable", "coordinator copy of Released"),
    "run/logs/": ("operational-deletable", "allowlisted role logs"),
    "run/output/": ("operational-deletable", "role stdout and stderr of a demo run"),
    "run/metrics/": ("operational-deletable", "per-process counters and timings"),
    "run/recipient-store-meta": ("terminal-deletable", "recipient identity row"),
    "run/recipient-store-contexts": ("terminal-deletable", "context rows forget removes"),
    "run/recipient-store-forgotten": ("observation-permanent", "local terminal deletion tombstone"),
    "setup/keys/": ("key-custody (DEC-5 open)", "role signing keys"),
    "setup/credentials/": ("receipt-evidence", "client credentials named by accepted rows"),
    "setup/enrollments/": ("operational-deletable", "time-bounded enrollments"),
    "setup/": ("receipt-evidence", "manifest, parameters, genesis, anchors"),
    "authority/ledger-sidecar": (
        "receipt-evidence",
        "SQLite -wal and -shm of the ledger; the -wal can hold committed rows the ledger lacks",
    ),
    "authority/replaced-ledger": (
        "receipt-evidence",
        "ledger a restore moved aside, with its -wal and -shm",
    ),
    "authority/interrupted-copy": ("not decided", "partial backup or staged restore"),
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
    if rel.startswith("authority/"):
        name = rel.removeprefix("authority/")
        if name.endswith((".partial", ".restoring")):
            return UNINVENTORIED_PROPOSALS["authority/interrupted-copy"]
        kind = "replaced-ledger" if ".replaced-" in name else "backup"
        if rel.startswith(LEDGER):
            kind = "ledger-sidecar"
        return UNINVENTORIED_PROPOSALS[f"authority/{kind}"]
    if rel.startswith("run/recipient-") and ".sqlite" in rel:
        kind = "forgotten" if "#forgotten/" in rel else "contexts"
        return UNINVENTORIED_PROPOSALS[f"run/recipient-store-{kind}"]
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
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='forgotten'").fetchone():
                for (context,) in db.execute("SELECT context FROM forgotten ORDER BY context"):
                    items.append(
                        {
                            "artifact": "uninventoried",
                            "class": "none",
                            "location": f"{rel}#forgotten/{bytes(context).hex()}",
                            "sha256": sha256(bytes(context)),
                        }
                    )
        finally:
            db.close()
    for path in sorted(p for p in out.rglob("*") if p.is_file() or p.is_socket()):
        rel = path.relative_to(out).as_posix()
        # The rows of the ledger and of the stores are listed above, one by one.
        if rel == LEDGER or (rel.startswith("run/recipient-") and ".sqlite" in rel):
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


def packet_markers(out: Path, contexts: set[bytes]) -> list[bytes]:
    markers: list[bytes] = []
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        db = _readonly(store)
        try:
            for context, frame in db.execute("SELECT context, frame FROM packets"):
                if bytes(context) in contexts:
                    if len(frame) != SEALED_FRAME_BYTES or frame[0] != 1:
                        raise ValueError("unsupported-recipient-packet-format")
                    markers.extend(bytes(frame[span]) for span in SEALED_MARKERS)
        finally:
            db.close()
    return markers


def residue(out: Path, markers: list[bytes]) -> int:
    """Count distinct matches in copied recipient SQLite databases and sidecars."""
    files = sorted((out / "run").glob("recipient-*.sqlite*"))
    data = [p.read_bytes() for p in files if p.is_file()]
    return sum(any(marker in contents for contents in data) for marker in set(markers))


def frames_elsewhere(out: Path, markers: list[bytes]) -> dict[str, int]:
    """Distinct matches in every other file of the run, as raw bytes or as a JSON byte array.

    ``recipient-forget`` reaches the recipient stores only. A client keeps the same sealed
    frames in ``run/client-retry/``, and the recipient keys that open them stay in ``setup/``.
    """
    stores = {p for p in (out / "run").glob("recipient-*.sqlite*")}
    forms = [(m, ",".join(map(str, m)).encode()) for m in sorted(set(markers))]
    found = {}
    for path in sorted(p for p in out.rglob("*") if p.is_file() and p not in stores):
        data = path.read_bytes()
        flat = data.translate(None, b" \t\r\n")
        count = sum(raw in data or text in flat for raw, text in forms)
        if count:
            found[path.relative_to(out).as_posix()] = count
    return found


def _forget(runtime: Path, out: Path, store: Path, context: bytes) -> dict[str, Any]:
    completed = subprocess.run(
        [
            str(runtime),
            "recipient-forget",
            "--ledger",
            str(out / LEDGER),
            "--store",
            str(store),
            "--round",
            context.hex(),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        # The exercise never includes the subprocess output or database bytes in evidence.
        raise ValueError(f"recipient-forget-exit-{completed.returncode}")
    report: dict[str, Any] = json.loads(completed.stdout)
    if (
        report["round"] != context.hex()
        or report["phase"] not in TERMINAL_PHASES
        or type(report["removed"]) is not int
        or report["removed"] < 0
    ):
        raise ValueError("invalid-recipient-forget-report")
    return report


def forget_terminal(out: Path, runtime: Path, contexts: set[bytes]) -> list[dict[str, Any]]:
    results = []
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        db = _readonly(store)
        try:
            held = {bytes(r[0]) for r in db.execute("SELECT DISTINCT context FROM packets")}
        finally:
            db.close()
        for context in sorted(held & contexts):
            first = _forget(runtime, out, store, context)
            second = _forget(runtime, out, store, context)
            db = _readonly(store)
            try:
                tombstone = db.execute(
                    "SELECT 1 FROM forgotten WHERE context=?", (context,)
                ).fetchone()
                packets = db.execute(
                    "SELECT count(*) FROM packets WHERE context=?", (context,)
                ).fetchone()
            finally:
                db.close()
            if not tombstone or packets != (0,) or second["removed"] != 0:
                raise ValueError("recipient-forget-postcondition")
            results.append(
                {
                    "store": store.relative_to(out).as_posix(),
                    "context": context.hex(),
                    "phase": first["phase"],
                    "rows": first["removed"],
                    "tombstone": True,
                    "reopened_command_rows": second["removed"],
                }
            )
    return results


def forget_clients(out: Path, runtime: Path) -> list[dict[str, Any]] | str:
    """Delete the clients' retry copies with ``client-forget``, twice per client.

    An older runtime has no such command; its copies then stay and are reported.
    """
    usage = subprocess.run([str(runtime)], capture_output=True, text=True, check=False, timeout=30)
    if "client-forget" not in usage.stdout + usage.stderr:
        return "not-supported-by-this-runtime"
    results = []
    for index in (1, 2, 3):
        counts = []
        for _ in range(2):
            command = [str(runtime), "client-forget", "--setup", str(out / "setup")]
            command += ["--ledger", str(out / LEDGER), "--sockets", str(out / "run")]
            done = subprocess.run(
                [*command, "--index", str(index)],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if done.returncode != 0:
                raise ValueError(f"client-forget-exit-{done.returncode}")
            report = json.loads(done.stdout)
            if report["phase"] not in TERMINAL_PHASES or report["client"] != index:
                raise ValueError("invalid-client-forget-report")
            counts.append((report["removed"], report["left"]))
        directory = out / f"run/client-retry/client-{index}"
        if not directory.is_dir() or any(directory.iterdir()) or counts[1] != (0, 0):
            raise ValueError("client-forget-postcondition")
        results.append(
            {"client": index, "files": counts[0][0], "reopened_command_files": counts[1][0]}
        )
    return results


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
        if (
            i["class"] in ("receipt-evidence", "observation-permanent")
            or i["location"].startswith("published/")
            or i["location"]
            in ("receipt.json", "anchors.json", "setup/anchors.json", "checkpoint.json")
        )
    )
    return sha256(json.dumps(kept).encode())


def exercise_run(
    document: dict[str, Any],
    source: Path,
    workdir: Path,
    *,
    runtime: Path,
    verifier: Path | None = None,
) -> dict[str, Any]:
    """Copy ``source`` into ``workdir`` and run the deletion exercise on the copy."""
    out = workdir / "run-copy"
    shutil.copytree(source, out, ignore=shutil.ignore_patterns("*.sock"), symlinks=False)
    before = run_inventory(document, out)
    contexts = terminal_contexts(out)
    markers = packet_markers(out, contexts)
    present = residue(out, markers)
    if not markers or present != len(set(markers)):
        raise ValueError("sealed-marker-baseline-missing")
    deleted = forget_terminal(out, runtime, contexts)
    client_copies = forget_clients(out, runtime)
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
        "schema_version": "data-policy-run-exercise-2.2.0",
        "policy_id": document["policy_id"],
        "policy_version": document["version"],
        "policy_digest": policy_digest(document),
        "unresolved": {
            "retention_periods": sorted({c["period"] for c in document["retention_classes"]}),
            "data_rights_owner": document["data_rights_owner"],
        },
        "terminal_rounds": sorted(c.hex() for c in contexts),
        "deleted": deleted,
        "client_copies": client_copies,
        "packets_before": sum(1 for i in before if i["artifact"] == "recipient-private-packet"),
        "packets_after": sum(1 for i in after if i["artifact"] == "recipient-private-packet"),
        "sealed_packet_byte_scan": {
            "distinct_markers": len(set(markers)),
            "present_before": present,
            "present_after": residue(out, markers),
            "scope": "copied-recipient-sqlite-files-and-sidecars",
            "still_in_other_files": frames_elsewhere(out, markers),
        },
        "retained_unchanged": retained_digest(before) == retained_digest(after),
        "retained_refused": sorted(refused),
        "uninventoried": uninventoried(out, after),
        "receipt": verify_receipt(out, verifier) if verifier is not None else "not-run",
        "limitations": [
            "Synthetic run, using the fzkml-run forget commands on a disposable copy.",
            "Byte search covers two 32-byte ciphertext slices per packet, only in copied "
            "recipient databases and sidecars. It does not establish physical erasure.",
            "Sealed frames stay in the files listed under still_in_other_files, if any. "
            "Whoever holds one and the recipient's encryption key can still open it.",
            "Retention periods and the data-rights owner are PLACEHOLDER-DEC-9 in this "
            "policy version.",
            "Deletion does not reach copies held by other parties, backups, or released "
            "aggregates and models.",
        ],
    }
