"""Check one real ``fzkml-run`` round against the pilot-a1 observer table (S02-E1, OS-06).

This module reads the artifacts that a multi-process pilot-a1 run leaves on disk (the
authority ledger, recipient stores, logs, metrics, the outbox publication, the receipt
and the coordinator result) and checks them, without editing them, against
``specs/privacy/observer-views-pilot-a1-v1.json`` and the release-identity reference
``fzkml_transcript.release_identity``:

* ``bridge``: recomputes ``release_id`` in Python, checks that the ledger, its event chain,
  the certificate, the outbox payload, the publication file, the receipt, the coordinator
  result and the logs carry that one identity, replays the Rust round into the Python
  ``ReleaseLedger`` (attempts and phase must match) and accounts its rows per observer.
* ``canaries``: per-client packet share and blind scalars (high-entropy bytes held only by
  the addressed recipient) must not appear in any other artifact, in raw, hex, base64 or
  JSON byte-array form; aggregate shares must not appear in public or log artifacts.
* ``fields``: the top-level fields of each artifact are compared with the observer table.

It is a synthetic conformance check of declared views. It asserts no DP cost, no epsilon
value and no deployed privacy guarantee; a canary that is not found is evidence about
these encodings and these files only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .release_identity import (
    CLIENTS,
    COHORT_DEFAULT,
    OBSERVERS,
    RUNTIME_OBSERVERS,
    AccountantSet,
    ReleaseIdentityError,
    ReleaseLedger,
    ensure,
    observation,
    release_id,
)

Id = bytes
ROOT = Path(__file__).resolve().parents[2]
TABLE = ROOT / "specs/privacy/observer-views-pilot-a1-v1.json"
EXPORT_VERSION = "run-privacy-export-v1"
LEDGER = "authority/ledger.sqlite"
# Packet frame layout (crates/fzkml-core/src/aggregation/wire.rs): magic(8), context,
# serial, body (3 x 32), recipient (1), share (32), blind (32).
FRAME_SHARE = slice(105, 137)
FRAME_BLIND = slice(137, 169)
FRAME_BYTES = 169
ZERO = bytes(32)


def load_table(path: Path = TABLE) -> dict[str, Any]:
    table: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return table


def as_id(value: Any) -> Id:
    """Rust serde encodes ``[u8; 32]`` as a JSON array of numbers; hex is also accepted."""
    if isinstance(value, str):
        raw = bytes.fromhex(value)
    else:
        ensure(isinstance(value, list) and all(isinstance(b, int) for b in value), "hex-encoding")
        raw = bytes(value)
    ensure(len(raw) == 32, "hex-encoding")
    return raw


def event_hash(sequence: int, kind: str, context: Id, subject: Id, previous: Id) -> Id:
    """SHA-256('run-event-v1' 0x00 JSON([sequence, kind, context, subject, previous]))."""
    body = json.dumps(
        [sequence, kind, list(context), list(subject), list(previous)], separators=(",", ":")
    )
    return hashlib.sha256(b"run-event-v1\x00" + body.encode()).digest()


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _json_files(directory: Path) -> Iterator[tuple[Path, dict[str, Any]]]:
    for path in sorted(directory.glob("*.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            yield path, value


# --------------------------------------------------------------------------- export


def export_run(out: Path) -> dict[str, Any]:
    """Extract the public identifiers and identity-bearing records of one run directory.

    ``out`` is the directory ``fzkml-run demo --out`` (or the runbook layout) produced.
    The export holds identifiers, certificates and digests; it holds no packet, witness or
    share bytes, so it can be checked in as a fixture.
    """
    db = _readonly(out / LEDGER)
    try:
        rounds = [
            {
                "id": bytes(r[0]).hex(),
                "context": json.loads(r[1]),
                "phase": r[2],
                "root": bytes(r[3]).hex() if r[3] is not None else None,
            }
            for r in db.execute("SELECT id, context, phase, root FROM rounds ORDER BY id")
        ]
        events = [
            {
                "sequence": r[0],
                "kind": r[1],
                "context": bytes(r[2]).hex(),
                "subject": bytes(r[3]).hex(),
                "previous": bytes(r[4]).hex(),
                "hash": bytes(r[5]).hex(),
            }
            for r in db.execute("SELECT * FROM events ORDER BY sequence")
        ]
        attempts = sorted(
            (bytes(r[0]).hex(), bytes(r[1]).hex(), str(r[2]))
            for r in db.execute("SELECT round, attempt, outcome FROM attempts")
        )
        observations = [
            {"round": bytes(r[0]).hex(), **json.loads(r[1])}
            for r in db.execute("SELECT round, value FROM observations ORDER BY round")
        ]
        releases = [
            {
                "parent": bytes(r[0]).hex(),
                "release_id": bytes(r[1]).hex(),
                "round": bytes(r[2]).hex(),
                "certificate": json.loads(r[3]),
            }
            for r in db.execute("SELECT parent, release_id, round, certificate FROM releases")
        ]
        outbox = [
            {
                "release_id": bytes(r[0]).hex(),
                "state": r[1],
                "payload_sha256": hashlib.sha256(bytes(r[2])).hexdigest(),
                "payload_fields": sorted(json.loads(r[2])),
            }
            for r in db.execute("SELECT release_id, state, payload FROM outbox")
        ]
        slots = [
            {"parent": bytes(r[0]).hex(), "round": bytes(r[1]).hex()}
            for r in db.execute("SELECT parent, round FROM disclosure_slots")
        ]
    finally:
        db.close()
    publications = {
        p.name: {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "release_id": as_id(v["certificate"]["release_id"]).hex(),
            "fields": sorted(v),
            "released_fields": sorted(v.get("released", {})),
        }
        for p, v in _json_files(out / "published")
    }
    receipts = {
        p.name: {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "fields": sorted(v),
            "released": v["released"],
            "certificate_release_id": as_id(v["certificate"]["release_id"]).hex(),
            "permit_release_id": as_id(v["permit"]["release_id"]).hex(),
            "share_release_ids": sorted({as_id(s["release_id"]).hex() for s in v["shares"]}),
        }
        for p, v in _json_files(out)
        if v.get("version") == "fzkml-receipt-v1" and p.name != "receipt.json"
    }
    coordinator = None
    result = out / "run/coordinator-result.json"
    if result.exists():
        value = json.loads(result.read_text(encoding="utf-8"))
        coordinator = {"fields": sorted(value), "release_id": as_id(value["release_id"]).hex()}
    log_ids: dict[str, list[str]] = {}
    for log in sorted((out / "run/logs").glob("*.log")):
        for line in log.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if "release_id" in row:
                log_ids.setdefault(log.stem, []).append(row["release_id"])
    return {
        "version": EXPORT_VERSION,
        "rounds": rounds,
        "events": events,
        "attempts": [list(a) for a in attempts],
        "observations": [{**o, "release_id": as_id(o["release_id"]).hex()} for o in observations],
        "releases": releases,
        "outbox": outbox,
        "disclosure_slots": slots,
        "publications": publications,
        "receipts": receipts,
        "coordinator_result": coordinator,
        "log_release_ids": log_ids,
    }


# --------------------------------------------------------------------------- bridge


@dataclass(frozen=True)
class BridgeReport:
    release_ids: list[str]
    checked: list[str]
    attempts: list[list[str]]
    python_rows: list[dict[str, Any]]
    runtime_rows: list[dict[str, str]]
    rust_rows: list[dict[str, str]]
    rows_missing_in_rust: list[list[str]]
    accountant_root: str
    accountants: dict[str, dict[str, Any]]
    redeliveries: int

    def record(self) -> dict[str, Any]:
        return {
            "release_ids": self.release_ids,
            "checked": self.checked,
            "attempts": self.attempts,
            "python_rows": self.python_rows,
            "runtime_rows": self.runtime_rows,
            "rust_rows": self.rust_rows,
            "rows_missing_in_rust": self.rows_missing_in_rust,
            "accountant_root": self.accountant_root,
            "accountants": self.accountants,
            "redeliveries": self.redeliveries,
        }


def verify_events(events: list[dict[str, Any]]) -> Id:
    """Recompute the hash chain independently of Rust; returns the head."""
    previous = ZERO
    for index, e in enumerate(events, start=1):
        ensure(e["sequence"] == index, "event-chain-broken")
        ensure(bytes.fromhex(e["previous"]) == previous, "event-chain-broken")
        expected = event_hash(
            index, e["kind"], bytes.fromhex(e["context"]), bytes.fromhex(e["subject"]), previous
        )
        ensure(bytes.fromhex(e["hash"]) == expected, "event-chain-broken")
        previous = expected
    return previous


def bridge(
    export: dict[str, Any], *, extra_observers: Iterable[str] = RUNTIME_OBSERVERS
) -> BridgeReport:
    """Check one release identity across every artifact and replay the round in Python."""
    ensure(export.get("version") == EXPORT_VERSION, "unknown-run-artifact")
    events = export["events"]
    verify_events(events)
    checked: list[str] = ["event-chain"]
    ensure(len(export["releases"]) == len(export["outbox"]), "release-identity-conflict")
    parents = [r["parent"] for r in export["releases"]]
    ensure(len(set(parents)) == len(parents), "release-identity-conflict")
    release_ids: list[str] = []
    python_rows: list[dict[str, Any]] = []
    rust_rows: list[dict[str, str]] = []
    missing: list[list[str]] = []
    derived_rows: list[dict[str, str]] = []
    redeliveries = 0
    observers = tuple(OBSERVERS) + tuple(o for o in extra_observers if o not in OBSERVERS)
    with tempfile.TemporaryDirectory() as scratch:
        accountants = AccountantSet(Path(scratch), COHORT_DEFAULT, create=True, observers=observers)
        for release in export["releases"]:
            certificate = release["certificate"]
            context = as_id(certificate["context"])
            root = as_id(certificate["accepted_root"])
            rid = release_id(context, root)
            hexid = rid.hex()
            # Rule 1: the Python recomputation equals every Rust copy of the identity.
            ensure(release["release_id"] == hexid, "release-identity-conflict")
            ensure(as_id(certificate["release_id"]) == rid, "release-identity-conflict")
            ensure(release["round"] == context.hex(), "release-identity-conflict")
            slots = [s for s in export["disclosure_slots"] if s["parent"] == release["parent"]]
            ensure(
                len(slots) == 1 and slots[0]["round"] == context.hex(), "release-identity-conflict"
            )
            outbox = [o for o in export["outbox"] if o["release_id"] == hexid]
            ensure(len(outbox) == 1, "release-identity-conflict")
            checked += ["python-release-id", "ledger-release", "certificate", "disclosure-slot"]
            # Cached redelivery: the publication file holds the committed payload bytes.
            name = f"{hexid}.publication.json"
            if outbox[0]["state"] == "published":
                pub = export["publications"].get(name)
                ensure(pub is not None, "committed-payload-unavailable")
                assert pub is not None
                ensure(pub["sha256"] == outbox[0]["payload_sha256"], "release-certificate-mismatch")
                ensure(pub["release_id"] == hexid, "release-identity-conflict")
                checked += ["publication-bytes-equal-outbox"]
            for receipt in export["receipts"].values():
                if receipt["certificate_release_id"] != hexid:
                    continue
                ensure(
                    as_id(receipt["released"]["release_id"]) == rid
                    and receipt["permit_release_id"] == hexid
                    and receipt["share_release_ids"] == [hexid],
                    "release-identity-conflict",
                )
                checked += ["receipt"]
            coordinator = export.get("coordinator_result")
            if coordinator is not None and coordinator["release_id"] == hexid:
                checked += ["coordinator-result"]
            for role, ids in export["log_release_ids"].items():
                ensure(all(i == hexid for i in ids), "release-identity-conflict")
                checked += [f"log:{role}"]
            # One identity event of each kind per release; redelivery adds none.
            for kind in ("disclosure-reserved", "clean-sum-observed", "round-released"):
                hits = [e for e in events if e["kind"] == kind and e["context"] == context.hex()]
                ensure(len(hits) == 1 and hits[0]["subject"] == hexid, "release-identity-conflict")
            published = [
                e for e in events if e["kind"] == "release-published" and e["subject"] == hexid
            ]
            ensure(
                len(published) == (outbox[0]["state"] == "published"), "release-identity-conflict"
            )
            checked += ["events"]
            # Replay into the independent Python reference ledger.
            attempts = [a for a in export["attempts"] if a[0] == context.hex()]
            python = _replay(Path(scratch) / f"{hexid}.sqlite", release, attempts)
            python_attempts = sorted(
                [context.hex(), bytes(a).hex(), o] for a, o in python.attempts(context)
            )
            ensure(python_attempts == sorted(attempts), "synthetic-reference-mismatch")
            ensure(
                python.release_ids(as_id(release["parent"])) == {rid}, "release-identity-conflict"
            )
            rows = python.rows(context)
            python.account(context, accountants)
            # Runtime access paths outside the ledger rows (observer table, S02-E1): the
            # operator and each client can read the status release block once released,
            # and every exported receipt gives the auditor the coordinator view.
            derived: list[tuple[str, str, Any]] = []
            if certificate.get("weighted_sum") is not None:
                derived += [
                    (o, "status-release-view", {"release": hexid}) for o in ("operator", *CLIENTS)
                ]
            derived += [
                ("auditor", "receipt-coordinator-view", {"receipt_sha256": r["sha256"]})
                for r in export["receipts"].values()
                if r["certificate_release_id"] == hexid
            ]
            for observer, kind, payload in derived:
                if observer not in observers:
                    continue
                row = {"observer": observer, "kind": kind, "release": rid, "payload": payload}
                accountants.authorize(observer, observation(row))
                derived_rows.append({"observer": observer, "kind": kind, "release_id": hexid})
            python_rows += [
                {"observer": r["observer"], "kind": r["kind"], "release_id": r["release"].hex()}
                for r in rows
            ]
            redeliveries += sum(1 for a in attempts if a[2] == "redelivered")
            for obs in export["observations"]:
                if obs["round"] != context.hex():
                    continue
                ensure(obs["release_id"] == hexid, "release-identity-conflict")
                rust_rows.append({"observer": obs["observer"], "kind": obs["kind"]})
            have = {(r["observer"], r["kind"]) for r in rust_rows}
            missing += sorted(
                [r["observer"], r["kind"]] for r in rows if (r["observer"], r["kind"]) not in have
            )
            ensure(have <= {(r["observer"], r["kind"]) for r in rows}, "unclassified-observation")
            python.close()
            release_ids.append(hexid)
        return BridgeReport(
            release_ids,
            sorted(set(checked)),
            [list(a) for a in sorted(map(tuple, export["attempts"]))],
            python_rows,
            derived_rows,
            rust_rows,
            missing,
            accountants.root(),
            accountants.summaries(),
            redeliveries,
        )


def _replay(path: Path, release: dict[str, Any], attempts: list[list[str]]) -> ReleaseLedger:
    certificate = release["certificate"]
    context = as_id(certificate["context"])
    root = as_id(certificate["accepted_root"])
    parent = as_id(certificate["parent"])
    child = as_id(certificate["child"])
    ledger = ReleaseLedger(path, genesis=parent)
    ledger.begin(context, as_id(certificate["session"]), int(certificate["round"]), parent)
    ledger.freeze(context, root)
    order = {"reserved": 0, "released": 1, "redelivered": 2}
    for _, attempt, outcome in sorted(attempts, key=lambda a: order.get(a[2], 9)):
        ensure(outcome in order, "synthetic-reference-mismatch")
        a = bytes.fromhex(attempt)
        if outcome == "reserved":
            ledger.reserve(context, root, a)
        else:
            ledger.finish(context, int(certificate["weighted_sum"]), child, a)
    return ledger


# --------------------------------------------------------------------------- canaries


def encodings(secret: bytes) -> list[bytes]:
    """Byte patterns under which a secret could appear in an artifact."""
    numbers = [str(b) for b in secret]
    return [
        secret,
        secret.hex().encode(),
        secret.hex().upper().encode(),
        base64.b64encode(secret).rstrip(b"="),
        ",".join(numbers).encode(),
        ", ".join(numbers).encode(),
    ]


def _collapse(data: bytes) -> bytes:
    """Remove ASCII whitespace so pretty-printed JSON arrays match the compact pattern."""
    return bytes(b for b in data if b not in b" \t\r\n")


@dataclass(frozen=True)
class Canary:
    name: str
    secret: bytes
    holders: frozenset[str]


def packet_canaries(out: Path) -> list[Canary]:
    """Share and blind scalars of every packet frame held by a durable recipient store."""
    canaries: list[Canary] = []
    for store in sorted((out / "run").glob("recipient-*.sqlite")):
        recipient = store.stem
        db = _readonly(store)
        try:
            for serial, frame in db.execute("SELECT serial, frame FROM packets ORDER BY serial"):
                frame = bytes(frame)
                ensure(len(frame) == FRAME_BYTES, "packet-frame-encoding")
                tag = f"{recipient}:{bytes(serial).hex()[:8]}"
                for part, cut in (("share", FRAME_SHARE), ("blind", FRAME_BLIND)):
                    canaries.append(
                        Canary(f"packet-{part}:{tag}", frame[cut], frozenset({recipient}))
                    )
        finally:
            db.close()
    return canaries


def aggregate_canaries(out: Path) -> list[Canary]:
    """Aggregate share scalars from the receipt: coordinator view, never public or logged."""
    canaries: list[Canary] = []
    for _path, value in _json_files(out):
        if value.get("version") != "fzkml-receipt-v1":
            continue
        for share in value["shares"]:
            for part in ("share", "blind"):
                canaries.append(
                    Canary(
                        f"aggregate-{part}:recipient-{share['recipient']}",
                        bytes(share[part]),
                        frozenset({"coordinator-view"}),
                    )
                )
        break
    return canaries


def artifact_holder(out: Path, path: Path) -> str:
    """Map a run file to the observer that holds it (see the table's ``artifacts``)."""
    rel = path.relative_to(out).as_posix()
    if rel.startswith("run/recipient-"):
        return rel.split("/")[1].split(".")[0]
    if rel.startswith(("run/logs/", "run/metrics/")):
        return "log-reader"
    if rel.startswith("published/"):
        return "public"
    return "coordinator-view"


def scan_canaries(out: Path, canaries: list[Canary]) -> list[dict[str, str]]:
    """Return every (canary, file) where a secret appears outside its holders."""
    findings: list[dict[str, str]] = []
    files = [p for p in sorted(out.rglob("*")) if p.is_file()]
    patterns = [(c, encodings(c.secret)) for c in canaries]
    for path in files:
        holder = artifact_holder(out, path)
        data = path.read_bytes()
        flat = _collapse(data)
        for canary, forms in patterns:
            if holder in canary.holders:
                continue
            if canary.holders == {"coordinator-view"} and holder not in ("public", "log-reader"):
                continue
            if any(f in data or f in flat for f in forms):
                findings.append({"canary": canary.name, "file": path.relative_to(out).as_posix()})
    return findings


# --------------------------------------------------------------------------- fields


def key_paths(value: Any, prefix: str = "") -> Iterator[str]:
    """Every object key path in a JSON value, e.g. ``released.weighted_sum``."""
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}{key}"
            yield path
            yield from key_paths(child, path + ".")
    elif isinstance(value, list):
        for child in value:
            yield from key_paths(child, prefix)


def field_findings(out: Path, table: dict[str, Any]) -> list[dict[str, Any]]:
    """List coordinator-view-only fields present in each checked artifact (observed facts)."""
    rows = []
    forbidden = set(table["coordinator_view_only_fields"])
    for artifact in table["artifacts"]:
        pattern = artifact.get("check_glob")
        if pattern is None:
            continue
        for path in sorted(out.glob(pattern)):
            value = json.loads(path.read_text(encoding="utf-8"))
            version = artifact.get("check_version")
            if version is not None and (
                not isinstance(value, dict) or value.get("version") != version
            ):
                continue
            present = sorted({k for k in key_paths(value) if k.rsplit(".", 1)[-1] in forbidden})
            rows.append(
                {
                    "artifact": artifact["id"],
                    "file": path.relative_to(out).as_posix(),
                    "audience": artifact["audience"],
                    "coordinator_view_fields_present": present,
                }
            )
    return rows


def check_run(out: Path, table: dict[str, Any] | None = None) -> dict[str, Any]:
    """Full check of one run directory; raises on an identity conflict."""
    table = table or load_table()
    export = export_run(out)
    report = bridge(export, extra_observers=RUNTIME_OBSERVERS)
    canaries = packet_canaries(out) + aggregate_canaries(out)
    return {
        "version": "run-privacy-check-v1",
        "table_version": table["version"],
        "bridge": report.record(),
        "canaries_checked": len(canaries),
        "canary_findings": scan_canaries(out, canaries),
        "field_findings": field_findings(out, table),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "export"):
        p = sub.add_parser(name)
        p.add_argument("--run", type=Path, required=True)
        p.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        result = check_run(args.run) if args.command == "check" else export_run(args.run)
    except ReleaseIdentityError as error:
        sys.stderr.write(json.dumps({"code": error.code}) + "\n")
        return 3
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if args.command == "check" and result["canary_findings"]:
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
