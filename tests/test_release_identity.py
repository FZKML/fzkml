"""OS-06 (#194) release identity and OS-07 (#195) continuation after an aborted reservation."""

from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path

from fzkml_transcript.ledger import Observation
from fzkml_transcript.release_identity import (
    COHORT_DEFAULT,
    OBSERVERS,
    REQUESTED_CODES,
    RESERVATION_ROWS,
    ROW_CLASSES,
    AccountantSet,
    ReleaseIdentityError,
    ReleaseLedger,
    release_id,
    rust_hash,
    synthetic_export,
)

ROOT = Path(__file__).resolve().parents[1]
GENESIS = bytes([1]) * 32
CONTEXT = bytes(range(32))
ACCEPTED = bytes([200]) * 32
CHILD = bytes([9]) * 32
SESSION = bytes([8]) * 32
COHORT = COHORT_DEFAULT
# Computed by crates/fzkml-core `aggregation::hash("one-release-v1", &(CONTEXT, ACCEPTED))`.
RUST_RELEASE_ID = "ac73f53513b39785e5f28a8ec1d3266ad253220539d2dae01da531ac7c7aac26"


def registry_codes() -> set[str]:
    data = json.loads((ROOT / "specs/rejection-codes-v1.json").read_text())
    return {entry["code"] for entry in data["codes"]}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = ReleaseLedger(self.dir / "ledger.sqlite", genesis=GENESIS)

    def tearDown(self) -> None:
        self.ledger.close()
        self.tmp.cleanup()

    def reopen(self) -> ReleaseLedger:
        self.ledger.close()
        self.ledger = ReleaseLedger(self.dir / "ledger.sqlite", genesis=GENESIS)
        return self.ledger

    def reserved(self, context: bytes = CONTEXT, attempt: bytes = b"\x01" * 32) -> bytes:
        self.ledger.begin(context, SESSION if context == CONTEXT else context, 0, GENESIS)
        self.ledger.freeze(context, ACCEPTED)
        return self.ledger.reserve(context, ACCEPTED, attempt)

    def released(self) -> bytes:
        release = self.reserved()
        self.ledger.finish(CONTEXT, 36, CHILD, b"\x01" * 32)
        return release

    def rejects(self, code: str) -> unittest.case._AssertRaisesContext[ReleaseIdentityError]:
        self.assertIn(code, registry_codes() | REQUESTED_CODES)
        return self.assertRaisesRegex(ReleaseIdentityError, f"^{code}$")


class ReleaseIdentityTests(Case):
    def test_every_code_is_registered_or_requested(self) -> None:
        tree = ast.parse((ROOT / "src/fzkml_transcript/release_identity.py").read_text())
        used = {
            node.args[-1].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("ensure", "ReleaseIdentityError")
            and isinstance(node.args[-1], ast.Constant)
            and isinstance(node.args[-1].value, str)
        }
        self.assertGreater(len(used), 10)
        self.assertLessEqual(used, registry_codes() | REQUESTED_CODES)

    def test_synthetic_export_lists_rows_and_unprotected_summary(self) -> None:
        (self.dir / "export").mkdir()
        export = synthetic_export(self.dir / "export")
        json.dumps(export)
        self.assertEqual({row["release_id"] for row in export["observations"]}, {RUST_RELEASE_ID})
        self.assertTrue(export["accountants"]["coordinator"]["unprotected_transcript"])
        self.assertEqual(export["receipt"]["release_id"], RUST_RELEASE_ID)

    def test_release_id_matches_rust_known_answer(self) -> None:
        self.assertEqual(release_id(CONTEXT, ACCEPTED).hex(), RUST_RELEASE_ID)
        self.assertEqual(
            rust_hash("one-release-v1", [list(CONTEXT), list(ACCEPTED)]).hex(), RUST_RELEASE_ID
        )

    def test_success_round_records_all_declared_observers(self) -> None:
        release = self.released()
        rows = self.ledger.rows(CONTEXT)
        self.assertEqual({r["observer"] for r in rows}, set(OBSERVERS))
        self.assertEqual({r["release"] for r in rows}, {release})
        keys = [(r["observer"], r["kind"]) for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(key in ROW_CLASSES for key in keys))
        accountants = AccountantSet(self.dir / "journals", COHORT, create=True)
        root = self.ledger.account(CONTEXT, accountants)
        receipt = self.ledger.receipt_fields(CONTEXT)
        self.assertEqual(receipt["release_id"], release.hex())
        self.assertEqual(receipt["accountant_root"], root)
        self.assertEqual(receipt["observers"], sorted(OBSERVERS))
        summaries = accountants.summaries()
        for observer in OBSERVERS:
            self.assertEqual(summaries[observer]["epsilon"], "0")
            self.assertEqual(summaries[observer]["delta"], "0")
        self.assertTrue(summaries["coordinator"]["unprotected_transcript"])
        self.assertTrue(summaries["public"]["unprotected_transcript"])
        self.assertFalse(summaries["recipient-1"]["unprotected_transcript"])
        self.assertTrue(all(r["status"] == "accounted" for r in self.ledger.rows(CONTEXT)))

    def test_redelivery_adds_no_new_accounted_event(self) -> None:
        release = self.released()
        accountants = AccountantSet(self.dir / "journals", COHORT, create=True)
        first = self.ledger.account(CONTEXT, accountants)
        before = (self.ledger.rows(CONTEXT), accountants.summaries())
        self.assertEqual(self.ledger.finish(CONTEXT, 36, CHILD, b"\x02" * 32), release)
        self.assertEqual(self.ledger.reserve(CONTEXT, ACCEPTED, b"\x03" * 32), release)
        self.assertEqual(self.ledger.rows(CONTEXT), before[0])
        self.assertEqual(self.ledger.account(CONTEXT, accountants), first)
        self.assertEqual(accountants.summaries(), before[1])
        self.assertIn((b"\x02" * 32, "redelivered"), self.ledger.attempts(CONTEXT))
        with self.rejects("release-decision-substitution"):
            self.ledger.finish(CONTEXT, 36, bytes([7]) * 32, b"\x04" * 32)

    def test_second_release_id_for_same_parent_rejected(self) -> None:
        self.reserved()
        other = bytes([5]) * 32
        self.ledger.begin(other, other, 0, GENESIS)
        self.ledger.freeze(other, ACCEPTED)
        with self.rejects("parent-already-authorized-other-disclosure"):
            self.ledger.reserve(other, ACCEPTED, b"\x01" * 32)
        self.assertEqual(self.ledger.release_ids(GENESIS), {release_id(CONTEXT, ACCEPTED)})
        # A forged row naming a second release ID for the same parent cannot be accounted.
        forged = release_id(other, ACCEPTED)
        self.ledger.db.execute(
            "INSERT INTO observations VALUES (?,?,?,?,?,?,'recorded')",
            (other, "coordinator", "possibly-exposed-clean-sum", forged, 99, "{}"),
        )
        accountants = AccountantSet(self.dir / "journals", COHORT, create=True)
        with self.rejects("release-identity-conflict"):
            self.ledger.account(CONTEXT, accountants)

    def test_explicitly_unprotected_row_blocks_accounted_release(self) -> None:
        self.released()
        accountants = AccountantSet(self.dir / "journals", COHORT, create=True)
        self.ledger.account(CONTEXT, accountants)
        claim = Observation(
            "synthetic:dp-claim",
            "synthetic:dp-claim",
            "aggregate",
            "accounted-release",
            "0" * 64,
            "synthetic:declared-finite-contract",
            "synthetic:declared-mechanism",
            "synthetic:application-1",
        )
        with self.rejects("unprotected-observation"):
            accountants.authorize("coordinator", claim)
        self.assertTrue(accountants.summaries()["coordinator"]["unprotected_transcript"])

    def test_release_id_independent_of_attempt_and_output(self) -> None:
        first = self.reserved(attempt=b"\x0a" * 32)
        self.assertEqual(self.ledger.reserve(CONTEXT, ACCEPTED, b"\x0b" * 32), first)
        self.ledger.observe_sum(CONTEXT, 36)
        self.assertEqual(self.ledger.finish(CONTEXT, 36, CHILD, b"\x0c" * 32), first)
        self.assertEqual({r["release"] for r in self.ledger.rows(CONTEXT)}, {first})
        self.assertEqual(first, release_id(CONTEXT, ACCEPTED))
        self.assertNotEqual(first, release_id(CONTEXT, bytes([201]) * 32))
        self.assertNotEqual(first, release_id(bytes([2]) * 32, ACCEPTED))

    def test_crash_after_reserve_keeps_possibly_exposed_for_every_observer(self) -> None:
        def crash() -> None:
            raise RuntimeError("fault inside the reservation transaction")

        self.ledger.begin(CONTEXT, SESSION, 0, GENESIS)
        self.ledger.freeze(CONTEXT, ACCEPTED)
        with self.assertRaises(RuntimeError):
            self.ledger.reserve(CONTEXT, ACCEPTED, b"\x01" * 32, fault=crash)
        # Atomic: no slot, no partial rows.
        self.assertEqual(self.reopen().rows(CONTEXT), [])
        release = self.ledger.reserve(CONTEXT, ACCEPTED, b"\x01" * 32)
        rows = self.reopen().rows(CONTEXT)
        self.assertEqual({(r["observer"], r["kind"]) for r in rows}, set(RESERVATION_ROWS))
        self.assertEqual({r["observer"] for r in rows}, set(OBSERVERS))
        self.ledger.abort(CONTEXT, b"\x02" * 32, "recipient-timeout")
        rows = self.reopen().rows(CONTEXT)
        self.assertTrue(set(RESERVATION_ROWS) <= {(r["observer"], r["kind"]) for r in rows})
        self.assertEqual({r["release"] for r in rows}, {release})
        # As in durable.rs, the aborted round refuses further observation and release.
        with self.rejects("unreserved-or-aborted-observation"):
            self.ledger.finish(CONTEXT, 36, CHILD, b"\x03" * 32)

    def test_crash_between_ledger_commit_and_accountant_append_recovers_same_root(self) -> None:
        reference_dir = self.dir / "reference"
        reference_dir.mkdir()
        reference = ReleaseLedger(reference_dir / "ledger.sqlite", genesis=GENESIS)
        reference.begin(CONTEXT, SESSION, 0, GENESIS)
        reference.freeze(CONTEXT, ACCEPTED)
        reference.reserve(CONTEXT, ACCEPTED, b"\x01" * 32)
        reference.finish(CONTEXT, 36, CHILD, b"\x01" * 32)
        expected = reference.account(
            CONTEXT, AccountantSet(reference_dir / "journals", COHORT, create=True)
        )
        reference.close()

        self.released()
        AccountantSet(self.dir / "journals", COHORT, create=True)
        # Crash 1: ledger committed, accountants not yet appended.
        ledger = self.reopen()
        self.assertTrue(all(r["status"] == "recorded" for r in ledger.rows(CONTEXT)))

        def crash() -> None:
            raise RuntimeError("fault after journal append, before ledger mark")

        # Crash 2: accountants appended, ledger not yet marked.
        with self.assertRaises(RuntimeError):
            ledger.account(
                CONTEXT, AccountantSet(self.dir / "journals", COHORT), fault_after_journal=crash
            )
        ledger = self.reopen()
        self.assertTrue(all(r["status"] == "recorded" for r in ledger.rows(CONTEXT)))
        root = ledger.account(CONTEXT, AccountantSet(self.dir / "journals", COHORT))
        self.assertEqual(root, expected)
        self.assertEqual(ledger.receipt_fields(CONTEXT)["accountant_root"], expected)


# OS-07 (#195): continuing the ledger after an aborted disclosure reservation.
SUCCESSOR = bytes([4]) * 32
NEXT = bytes([6]) * 32
NEXT_CHILD = bytes([10]) * 32


class AbortedReservationTests(Case):
    def test_today_abort_after_reservation_blocks_every_other_disclosure_for_parent(self) -> None:
        self.reserved()
        self.ledger.abort(CONTEXT, b"\x02" * 32, "operator-cancel")
        other = bytes([5]) * 32
        self.ledger.begin(other, other, 0, GENESIS)
        self.ledger.freeze(other, ACCEPTED)
        with self.rejects("parent-already-authorized-other-disclosure"):
            self.ledger.reserve(other, ACCEPTED, b"\x01" * 32)
        with self.rejects("reserve-round-state"):
            self.ledger.reserve(CONTEXT, bytes([201]) * 32, b"\x01" * 32)
        self.assertEqual(self.ledger.head(), GENESIS)

    def test_abort_before_reservation_allows_new_session_on_same_parent(self) -> None:
        self.ledger.begin(CONTEXT, SESSION, 0, GENESIS)
        self.ledger.freeze(CONTEXT, ACCEPTED)
        self.ledger.abort(CONTEXT, b"\x02" * 32, "recipient-timeout")
        self.assertEqual(self.ledger.rows(CONTEXT), [])
        with self.rejects("no-release-successor-state"):
            self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)
        other = bytes([5]) * 32
        self.ledger.begin(other, other, 0, GENESIS)
        self.ledger.freeze(other, ACCEPTED)
        self.assertEqual(
            self.ledger.reserve(other, ACCEPTED, b"\x01" * 32), release_id(other, ACCEPTED)
        )

    def test_no_release_successor_advances_head_and_keeps_rows(self) -> None:
        release = self.reserved()
        self.ledger.observe_sum(CONTEXT, 36)
        self.ledger.abort(CONTEXT, b"\x02" * 32, "aggregate-out-of-range")
        before = self.ledger.rows(CONTEXT)
        self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)
        self.assertEqual(self.reopen().head(), SUCCESSOR)
        rows = self.ledger.rows(CONTEXT)
        self.assertEqual(rows[: len(before)], before)
        kinds = {(r["observer"], r["kind"]) for r in rows}
        self.assertIn(("coordinator", "exposed-clean-sum"), kinds)
        self.assertIn(("public", "abort-private-reason"), kinds)
        self.assertIn(("public", "no-release-successor"), kinds)
        self.assertEqual({r["release"] for r in rows}, {release})
        # The aborted parent keeps its single disclosure slot.
        self.assertEqual(self.ledger.release_ids(GENESIS), {release})
        # The successor is a new parent with its own slot.
        self.ledger.begin(NEXT, SESSION, 1, SUCCESSOR)
        self.ledger.freeze(NEXT, ACCEPTED)
        self.ledger.reserve(NEXT, ACCEPTED, b"\x04" * 32)
        self.ledger.finish(NEXT, 30, NEXT_CHILD, b"\x04" * 32)
        self.assertEqual(self.ledger.head(), NEXT_CHILD)

    def test_skip_requires_an_aborted_reservation_and_is_final(self) -> None:
        self.reserved()
        with self.rejects("no-release-successor-state"):
            self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)
        self.ledger.abort(CONTEXT, b"\x02" * 32, "operator-cancel")
        with self.rejects("no-release-successor-state"):
            self.ledger.skip(CONTEXT, GENESIS, b"\x03" * 32)
        self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)
        with self.rejects("no-release-successor-state"):
            self.ledger.skip(CONTEXT, SUCCESSOR, b"\x05" * 32)
        with self.rejects("immutable-abort-decision"):
            self.ledger.abort(CONTEXT, b"\x06" * 32, "operator-cancel")
        with self.rejects("reserve-round-state"):
            self.ledger.reserve(CONTEXT, ACCEPTED, b"\x07" * 32)

    def test_released_round_cannot_be_skipped(self) -> None:
        self.released()
        with self.rejects("immutable-release-decision"):
            self.ledger.abort(CONTEXT, b"\x02" * 32, "operator-cancel")
        with self.rejects("no-release-successor-state"):
            self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)

    def test_abort_reason_classification_and_accounting(self) -> None:
        self.reserved()
        self.ledger.abort(CONTEXT, b"\x02" * 32, "recipient-timeout")
        self.ledger.skip(CONTEXT, SUCCESSOR, b"\x03" * 32)
        accountants = AccountantSet(self.dir / "journals", COHORT_DEFAULT, create=True)
        self.ledger.account(CONTEXT, accountants)
        summaries = accountants.summaries()
        # A public abort reason does not taint the public view by itself ...
        self.assertFalse(summaries["public"]["unprotected_transcript"])
        # ... but a reserved clean sum always taints the coordinator and authority views.
        self.assertTrue(summaries["coordinator"]["unprotected_transcript"])
        self.assertTrue(summaries["authority"]["unprotected_transcript"])
        self.assertEqual({s["epsilon"] for s in summaries.values()}, {"0"})

        other = bytes([5]) * 32
        self.ledger.begin(other, other, 1, SUCCESSOR)
        self.ledger.freeze(other, ACCEPTED)
        self.ledger.reserve(other, ACCEPTED, b"\x01" * 32)
        self.ledger.abort(other, b"\x02" * 32, "aggregate-out-of-range")
        self.ledger.account(other, accountants)
        self.assertTrue(accountants.summaries()["public"]["unprotected_transcript"])


if __name__ == "__main__":
    unittest.main()
