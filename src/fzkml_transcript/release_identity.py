"""Reference model of one release identity per protected round (OS-06, OS-07).

This module models, in Python and SQLite, the durable-ledger behaviour that
``specs/privacy/release-identity-v1.md`` and ``specs/privacy/aborted-reservation-v1.md``
request from ``crates/fzkml-core/src/aggregation/durable.rs``. It is a synthetic
conformance reference: it holds public identifiers and digests only, it is not the
Rust ledger, and it asserts no DP cost, no deployed privacy guarantee and no
production durability.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .ledger import Classification, LedgerPolicy, Observation, ReferenceAccountant, digest

Id = bytes

# Declared observers of a pilot-a1 round (specs/profiles/pilot-a1.json trust model:
# honest-but-curious coordinator, trusted authority, three recipients, public).
OBSERVERS: tuple[str, ...] = (
    "authority",
    "coordinator",
    "public",
    "recipient-1",
    "recipient-2",
    "recipient-3",
)
COHORT_DEFAULT = ("synthetic:client-1", "synthetic:client-2", "synthetic:client-3")
RECIPIENTS = ("recipient-1", "recipient-2", "recipient-3")
CLEAN_SUM_OBSERVERS = ("authority", "coordinator")
# Abort reasons that depend only on public events. Any other reason is treated as
# possibly depending on the clean sum and is explicitly unprotected.
PUBLIC_ABORT_REASONS = frozenset(
    {"operator-cancel", "recipient-timeout", "credential-revoked", "authority-shutdown"}
)


@dataclass(frozen=True)
class RowClass:
    """Accountant mapping of one (observer, kind) row; see the specification table."""

    accountant_kind: str
    classification: Classification
    justification: str
    parent_kinds: tuple[str, ...] = ()
    crypto_kappa: str = "0"


# The four #57 classes. A kappa of 1 is the trivial bound: no hiding claim is made.
ROW_CLASSES: dict[tuple[str, str], RowClass] = {
    ("authority", "possibly-exposed-clean-sum"): RowClass(
        "aggregate", "explicitly-unprotected", "clean-sum-may-be-revealed-no-dp-mechanism"
    ),
    ("coordinator", "possibly-exposed-clean-sum"): RowClass(
        "aggregate", "explicitly-unprotected", "clean-sum-may-be-revealed-no-dp-mechanism"
    ),
    ("authority", "exposed-clean-sum"): RowClass(
        "aggregate",
        "explicitly-unprotected",
        "clean-sum-reconstructed-no-dp-mechanism",
        ("possibly-exposed-clean-sum",),
    ),
    ("coordinator", "exposed-clean-sum"): RowClass(
        "aggregate",
        "explicitly-unprotected",
        "clean-sum-reconstructed-no-dp-mechanism",
        ("possibly-exposed-clean-sum",),
    ),
    ("authority", "released-child-state"): RowClass(
        "aggregate",
        "post-processing",
        "deterministic-rounding-of-clean-sum",
        ("exposed-clean-sum",),
    ),
    ("coordinator", "released-child-state"): RowClass(
        "aggregate",
        "post-processing",
        "deterministic-rounding-of-clean-sum",
        ("exposed-clean-sum",),
    ),
    ("public", "reservation-metadata"): RowClass(
        "diagnostic", "post-processing", "public-context-only"
    ),
    ("public", "released-child-state"): RowClass(
        "aggregate", "explicitly-unprotected", "released-model-no-dp-mechanism"
    ),
    ("public", "abort-public-reason"): RowClass(
        "failure", "post-processing", "public-context-only"
    ),
    ("public", "abort-private-reason"): RowClass(
        "failure", "explicitly-unprotected", "abort-reason-may-depend-on-clean-sum"
    ),
    ("public", "no-release-successor"): RowClass(
        "recovery", "post-processing", "public-context-only"
    ),
}
for _recipient in RECIPIENTS:
    ROW_CLASSES[(_recipient, "permit-and-context")] = RowClass(
        "proof-public-input", "post-processing", "public-context-only"
    )
    ROW_CLASSES[(_recipient, "held-shares-and-aggregate-share")] = RowClass(
        "participation",
        "computationally-hidden",
        "trivial-declared-bound-pending-review-107",
        ("permit-and-context",),
        "1",
    )

# Observers that the pilot-a1 runtime reaches outside the ledger rows above
# (specs/privacy/observer-views-pilot-a1-v1.json, S02-E1). Their rows are derived by
# fzkml_transcript.run_privacy from runtime access paths, not written by the ledger:
# the receipt gives an auditor the coordinator view, and the operator and client `status`
# views carry the release block with the weighted sum (crates/fzkml-run/src/api.rs).
CLIENTS = ("client-1", "client-2", "client-3")
RUNTIME_OBSERVERS: tuple[str, ...] = ("auditor", "operator", *CLIENTS)
ROW_CLASSES[("auditor", "receipt-coordinator-view")] = RowClass(
    "aggregate", "explicitly-unprotected", "receipt-carries-weighted-sum-and-shares"
)
for _reader in ("operator", *CLIENTS):
    ROW_CLASSES[(_reader, "status-release-view")] = RowClass(
        "aggregate", "explicitly-unprotected", "status-release-block-carries-weighted-sum"
    )

RESERVATION_ROWS: tuple[tuple[str, str], ...] = (
    ("authority", "possibly-exposed-clean-sum"),
    ("coordinator", "possibly-exposed-clean-sum"),
    ("public", "reservation-metadata"),
    *(
        (r, k)
        for r in RECIPIENTS
        for k in ("permit-and-context", "held-shares-and-aggregate-share")
    ),
)


class ReleaseIdentityError(ValueError):
    """Rejection carrying a code from specs/rejection-codes-v1.json."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def ensure(ok: bool, code: str) -> None:
    if not ok:
        raise ReleaseIdentityError(code)


def rust_hash(domain: str, value: Any) -> Id:
    """Recompute ``aggregation::hash``: SHA-256(domain || 0x00 || serde_json bytes)."""
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(domain.encode() + b"\0" + encoded).digest()


def release_id(context: Id, accepted_root: Id) -> Id:
    """Rule 1: ``one-release-v1`` over (context ID, accepted root) only."""
    ensure(len(context) == 32 and len(accepted_root) == 32, "canonical-json")
    return rust_hash("one-release-v1", [list(context), list(accepted_root)])


def payload_digest(release: Id, observer: str, kind: str, payload: Any) -> str:
    return digest(
        {"release": release.hex(), "observer": observer, "kind": kind, "payload": payload}
    )


def output_id(release: Id, observer: str, kind: str) -> str:
    return "synthetic:obs:" + digest([release.hex(), observer, kind])


class ReleaseLedger:
    """SQLite model of rounds, disclosure slots and per-observer observation rows."""

    def __init__(self, path: Path, *, genesis: Id):
        self.path = path
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript(
            """PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS rounds (id BLOB PRIMARY KEY, session BLOB NOT NULL,
                sequence INTEGER NOT NULL, parent BLOB NOT NULL, phase TEXT NOT NULL,
                root BLOB, release BLOB, child BLOB, accountant_root TEXT);
            CREATE TABLE IF NOT EXISTS session_slots (session BLOB NOT NULL,
                sequence INTEGER NOT NULL, round BLOB NOT NULL, PRIMARY KEY(session,sequence));
            CREATE TABLE IF NOT EXISTS disclosure_slots (parent BLOB PRIMARY KEY,
                round BLOB NOT NULL UNIQUE);
            CREATE TABLE IF NOT EXISTS observations (round BLOB NOT NULL, observer TEXT NOT NULL,
                kind TEXT NOT NULL, release BLOB NOT NULL, ordinal INTEGER NOT NULL,
                payload TEXT NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY(round,observer,kind));
            CREATE TABLE IF NOT EXISTS attempts (round BLOB NOT NULL, attempt BLOB NOT NULL,
                outcome TEXT NOT NULL, PRIMARY KEY(round,attempt,outcome));"""
        )
        with self._tx():
            row = self.db.execute("SELECT value FROM meta WHERE name='genesis'").fetchone()
            if row is None:
                self.db.execute("INSERT INTO meta VALUES ('genesis',?)", (genesis,))
                self.db.execute("INSERT INTO meta VALUES ('head',?)", (genesis,))
            else:
                ensure(row[0] == genesis, "wrong-ledger-authority-or-genesis")

    def close(self) -> None:
        self.db.close()

    class _Tx:
        def __init__(self, db: sqlite3.Connection):
            self.db = db

        def __enter__(self) -> None:
            self.db.execute("BEGIN IMMEDIATE")

        def __exit__(self, kind: object, value: object, trace: object) -> None:
            self.db.execute("COMMIT" if kind is None else "ROLLBACK")

    def _tx(self) -> ReleaseLedger._Tx:
        return ReleaseLedger._Tx(self.db)

    def head(self) -> Id:
        return bytes(self.db.execute("SELECT value FROM meta WHERE name='head'").fetchone()[0])

    def _round(self, context: Id) -> sqlite3.Row:
        self.db.row_factory = sqlite3.Row
        try:
            row: sqlite3.Row | None = self.db.execute(
                "SELECT * FROM rounds WHERE id=?", (context,)
            ).fetchone()
        finally:
            self.db.row_factory = None
        ensure(row is not None, "reserve-round-state")
        assert row is not None
        return row

    def _row(self, context: Id, release: Id, observer: str, kind: str, payload: Any) -> None:
        ensure((observer, kind) in ROW_CLASSES, "unclassified-observation")
        ordinal = self.db.execute("SELECT count(*) FROM observations").fetchone()[0]
        self.db.execute(
            "INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,'recorded')",
            (context, observer, kind, release, ordinal, json.dumps(payload, sort_keys=True)),
        )

    def begin(self, context: Id, session: Id, sequence: int, parent: Id) -> None:
        with self._tx():
            ensure(self.head() == parent, "stale-parent")
            slot = self.db.execute(
                "SELECT round FROM session_slots WHERE session=? AND sequence=?",
                (session, sequence),
            ).fetchone()
            if slot is not None:
                ensure(bytes(slot[0]) == context, "session-round-equivocation")
                return
            self.db.execute(
                "INSERT INTO session_slots VALUES (?,?,?)", (session, sequence, context)
            )
            self.db.execute(
                "INSERT INTO rounds(id,session,sequence,parent,phase) VALUES (?,?,?,?,'open')",
                (context, session, sequence, parent),
            )

    def freeze(self, context: Id, root: Id) -> None:
        with self._tx():
            row = self._round(context)
            ensure(row["phase"] == "open", "round-already-frozen")
            ensure(self.head() == bytes(row["parent"]), "stale-frozen-parent")
            self.db.execute("UPDATE rounds SET phase='frozen',root=? WHERE id=?", (root, context))

    def reserve(
        self, context: Id, root: Id, attempt: Id, *, fault: Callable[[], None] | None = None
    ) -> Id:
        """Rules 2 and 3: one disclosure slot per parent; all rows in this transaction."""
        with self._tx():
            row = self._round(context)
            ensure(
                row["root"] is not None
                and bytes(row["root"]) == root
                and row["phase"] in ("frozen", "observing", "released"),
                "reserve-round-state",
            )
            parent = bytes(row["parent"])
            if row["phase"] == "frozen":
                ensure(self.head() == parent, "stale-disclosure-parent")
            selected = self.db.execute(
                "SELECT round FROM disclosure_slots WHERE parent=?", (parent,)
            ).fetchone()
            if selected is not None:
                ensure(bytes(selected[0]) == context, "parent-already-authorized-other-disclosure")
            else:
                self.db.execute("INSERT INTO disclosure_slots VALUES (?,?)", (parent, context))
            release = release_id(context, root)
            for observer, kind in RESERVATION_ROWS:
                self._row(context, release, observer, kind, {"accepted_root": root.hex()})
            self.db.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?,?,'reserved')", (context, attempt)
            )
            if row["phase"] == "frozen":
                self.db.execute(
                    "UPDATE rounds SET phase='observing',release=? WHERE id=?", (release, context)
                )
            if fault is not None:
                fault()
        return release

    def observe_sum(self, context: Id, weighted_sum: int) -> None:
        with self._tx():
            row = self._round(context)
            ensure(row["phase"] in ("observing", "released"), "unreserved-or-aborted-observation")
            release = bytes(row["release"])
            for observer in CLEAN_SUM_OBSERVERS:
                self._row(context, release, observer, "exposed-clean-sum", {"sum": weighted_sum})

    def finish(self, context: Id, weighted_sum: int, child: Id, attempt: Id) -> Id:
        """Rule 6: an identical redelivery records an attempt and no observation row."""
        self.observe_sum(context, weighted_sum)
        with self._tx():
            row = self._round(context)
            release = bytes(row["release"])
            if row["phase"] == "released":
                ensure(bytes(row["child"]) == child, "release-decision-substitution")
                self.db.execute(
                    "INSERT OR IGNORE INTO attempts VALUES (?,?,'redelivered')", (context, attempt)
                )
                return release
            ensure(row["phase"] == "observing", "immutable-abort-decision")
            ensure(self.head() == bytes(row["parent"]), "stale-release-parent")
            for observer in (*CLEAN_SUM_OBSERVERS, "public"):
                self._row(
                    context, release, observer, "released-child-state", {"child": child.hex()}
                )
            self.db.execute(
                "UPDATE rounds SET phase='released',child=? WHERE id=?", (child, context)
            )
            self.db.execute("UPDATE meta SET value=? WHERE name='head'", (child,))
            self.db.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?,?,'released')", (context, attempt)
            )
        return release

    def abort(self, context: Id, attempt: Id, reason: str) -> None:
        with self._tx():
            row = self._round(context)
            ensure(row["phase"] != "released", "immutable-release-decision")
            ensure(row["phase"] != "skipped", "immutable-abort-decision")
            if row["release"] is not None:
                kind = (
                    "abort-public-reason"
                    if reason in PUBLIC_ABORT_REASONS
                    else "abort-private-reason"
                )
                self._row(context, bytes(row["release"]), "public", kind, {"reason": reason})
            self.db.execute("UPDATE rounds SET phase='aborted' WHERE id=?", (context,))
            self.db.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?,?,'aborted')", (context, attempt)
            )

    def skip(self, context: Id, successor: Id, attempt: Id) -> None:
        """OS-07 recommended rule: a signed no-release successor after an aborted reservation.

        The successor keeps the parent's model and advances only the sequence; the caller
        supplies its state ID. The aborted round keeps its disclosure slot and every row.
        """
        with self._tx():
            row = self._round(context)
            ensure(
                row["phase"] == "aborted" and row["release"] is not None,
                "no-release-successor-state",
            )
            parent = bytes(row["parent"])
            ensure(self.head() == parent, "stale-parent")
            ensure(successor != parent, "no-release-successor-state")
            self._row(
                context,
                bytes(row["release"]),
                "public",
                "no-release-successor",
                {"successor": successor.hex()},
            )
            self.db.execute(
                "UPDATE rounds SET phase='skipped',child=? WHERE id=?", (successor, context)
            )
            self.db.execute("UPDATE meta SET value=? WHERE name='head'", (successor,))
            self.db.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?,?,'skipped')", (context, attempt)
            )

    def rows(self, context: Id | None = None) -> list[dict[str, Any]]:
        query = "SELECT round,observer,kind,release,payload,status FROM observations"
        args: tuple[Any, ...] = ()
        if context is not None:
            query += " WHERE round=?"
            args = (context,)
        return [
            {
                "round": bytes(r[0]),
                "observer": r[1],
                "kind": r[2],
                "release": bytes(r[3]),
                "payload": json.loads(r[4]),
                "status": r[5],
            }
            for r in self.db.execute(query + " ORDER BY ordinal", args)
        ]

    def attempts(self, context: Id) -> list[tuple[bytes, str]]:
        return [
            (bytes(a), o)
            for a, o in self.db.execute(
                "SELECT attempt,outcome FROM attempts WHERE round=? ORDER BY attempt,outcome",
                (context,),
            )
        ]

    def release_ids(self, parent: Id) -> set[Id]:
        return {
            bytes(r[0])
            for r in self.db.execute(
                "SELECT DISTINCT o.release FROM observations o JOIN rounds r ON o.round=r.id "
                "WHERE r.parent=?",
                (parent,),
            )
        }

    def account(
        self,
        context: Id,
        accountants: AccountantSet,
        *,
        fault_after_journal: Callable[[], None] | None = None,
    ) -> str:
        """Replay this round's rows into the per-observer accountants, then mark them."""
        row = self._round(context)
        ensure(row["release"] is not None, "reserve-round-state")
        ensure(
            self.release_ids(bytes(row["parent"])) == {bytes(row["release"])},
            "release-identity-conflict",
        )
        root = accountants.replay(self.rows(context))
        if fault_after_journal is not None:
            fault_after_journal()
        with self._tx():
            self.db.execute("UPDATE observations SET status='accounted' WHERE round=?", (context,))
            self.db.execute("UPDATE rounds SET accountant_root=? WHERE id=?", (root, context))
        return root

    def receipt_fields(self, context: Id) -> dict[str, Any]:
        """Rule 7 fields this model can supply to the OS-12 release certificate."""
        row = self._round(context)
        ensure(row["accountant_root"] is not None, "missing-observation")
        return {
            "release_id": bytes(row["release"]).hex(),
            "context_id": context.hex(),
            "parent_state_id": bytes(row["parent"]).hex(),
            "accepted_root": bytes(row["root"]).hex(),
            "child_state_id": bytes(row["child"]).hex() if row["child"] is not None else None,
            "phase": row["phase"],
            "observers": sorted({r["observer"] for r in self.rows(context)}),
            "accountant_root": row["accountant_root"],
        }


def observation(row: dict[str, Any]) -> Observation:
    """Map one ledger row to the #57 accountant observation."""
    observer, kind, release = row["observer"], row["kind"], row["release"]
    spec = ROW_CLASSES.get((observer, kind))
    ensure(spec is not None, "unclassified-observation")
    assert spec is not None
    oid = output_id(release, observer, kind)
    return Observation(
        event_id=oid,
        output_id=oid,
        kind=spec.accountant_kind,
        classification=spec.classification,
        payload_digest=payload_digest(release, observer, kind, row["payload"]),
        justification=spec.justification,
        parents=tuple(output_id(release, observer, k) for k in spec.parent_kinds),
        no_new_protected_access=spec.classification
        in ("post-processing", "computationally-hidden"),
        crypto_kappa=spec.crypto_kappa,
    )


def observer_policy(observer: str, cohort: Iterable[str]) -> LedgerPolicy:
    """No mechanism is available in pilot-a1 (DP unsupported), so all limits are zero."""
    return LedgerPolicy(
        "synthetic:" + observer,
        "synthetic-record",
        digest({"profile": "pilot-a1", "observer": observer}),
        tuple(cohort),
        Fraction(0),
        Fraction(0),
        (),
    )


class AccountantSet:
    """One ReferenceAccountant journal per declared observer under one directory."""

    def __init__(
        self,
        directory: Path,
        cohort: tuple[str, ...],
        *,
        create: bool = False,
        observers: tuple[str, ...] = OBSERVERS,
    ):
        self.directory = directory
        self.accountants = {
            o: ReferenceAccountant(
                directory / f"{o}.jsonl", observer_policy(o, cohort), create=create
            )
            for o in observers
        }

    def replay(self, rows: list[dict[str, Any]]) -> str:
        for row in rows:
            self.authorize(row["observer"], observation(row))
        return self.root()

    def authorize(self, observer: str, item: Observation) -> str:
        try:
            return self.accountants[observer].authorize(item)
        except ReleaseIdentityError:
            raise
        except ValueError as error:
            if "unprotected transcript" in str(error):
                raise ReleaseIdentityError("unprotected-observation") from error
            raise

    def summaries(self) -> dict[str, dict[str, Any]]:
        return {o: a.summary() for o, a in self.accountants.items()}

    def root(self) -> str:
        return digest({o: s["root"] for o, s in sorted(self.summaries().items())})


def synthetic_export(directory: Path) -> dict[str, Any]:
    """Run one fixed synthetic round and export rows, accountant summaries and receipt fields."""
    genesis, context = bytes([1]) * 32, bytes(range(32))
    root, child = bytes([200]) * 32, bytes([9]) * 32
    ledger = ReleaseLedger(directory / "ledger.sqlite", genesis=genesis)
    try:
        ledger.begin(context, bytes([8]) * 32, 0, genesis)
        ledger.freeze(context, root)
        ledger.reserve(context, root, bytes([1]) * 32)
        ledger.finish(context, 36, child, bytes([1]) * 32)
        accountants = AccountantSet(directory / "journals", COHORT_DEFAULT, create=True)
        ledger.account(context, accountants)
        rows = [
            {
                "round": r["round"].hex(),
                "observer": r["observer"],
                "kind": r["kind"],
                "release_id": r["release"].hex(),
                "classification": ROW_CLASSES[(r["observer"], r["kind"])].classification,
                "status": r["status"],
            }
            for r in ledger.rows(context)
        ]
        return {
            "version": "release-identity-export-v1",
            "observations": rows,
            "accountants": accountants.summaries(),
            "receipt": ledger.receipt_fields(context),
        }
    finally:
        ledger.close()


if __name__ == "__main__":
    import sys
    import tempfile

    with tempfile.TemporaryDirectory() as scratch:
        export = synthetic_export(Path(scratch))
        sys.stdout.write(json.dumps(export, indent=2, sort_keys=True) + "\n")
