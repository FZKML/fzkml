"""OS-07 (#195): continuation after an aborted reservation, on the v2 lineage fields.

`pr244` cases mirror `supersedes_unknown_release_rejected` in
`crates/fzkml-core/src/aggregation/v2_tests.rs` of PR #244; `D` cases are the proposed
transition (`specs/privacy/aborted-reservation-v1.md`, "Rule D on Context/State v2").
Reference model only; codes from `specs/rejection-codes-v1.json` where one exists, plus
the requested `supersedes-lineage-mismatch`.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import state_v2 as v2
from python.fzkml_math.continuation_v2 import ContinuationError, Ledger, successor_context

ROOT = Path(__file__).resolve().parents[1]
CODES = {
    c["code"]
    for c in json.loads((ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))[
        "codes"
    ]
}
REGISTERED_BY_244 = {"supersedes-unknown-release", "parent-release-mismatch"}
REQUESTED = {"supersedes-lineage-mismatch"}
ROOT_A = bytes([1]) * 32
ROOT_B = bytes([2]) * 32


def template() -> dict[str, Any]:
    """Any v2 context; only the lineage fields matter to this model."""
    one = [1] * 32
    return {
        "version": 2,
        "profile_digest": one,
        "relation_id": one,
        "key_epoch": 3,
        "session": [8] * 32,
        "round": 0,
        "parent": v2.state(8),
        "clients": [[1] * 32, [2] * 32, [3] * 32],
        "weights": [1, 2, 1],
        "recipients": [[4] * 32, [5] * 32, [6] * 32],
        "recipient_encryption_keys": [[7] * 32, [9] * 32, [10] * 32],
        "issuer": one,
        "authority": one,
        "proof_key": one,
        "dimensions": 1,
        "encoding": "dense-rne-offset80-v1",
        "max_corrupt_recipients": 1,
        "max_unavailable_recipients": 1,
        "max_contributions_per_entity": 1,
        "supersedes": None,
        "expires_at": 4294967295,
        "parent_release": None,
    }


class Base(unittest.TestCase):
    rule = "pr244"

    def setUp(self) -> None:
        self.ledger = Ledger(self.rule, v2.state(8))
        self.first = self.ledger.begin(template())
        for _ in range(3):
            self.ledger.admit(self.first)
        self.aborted = self.ledger.reserve(self.first, ROOT_A)
        self.ledger.abort(self.first, "recipient-timeout")

    def assertCode(self, code: str, call: Any, *args: Any) -> None:
        self.assertIn(code, CODES | REGISTERED_BY_244 | REQUESTED)
        with self.assertRaises(ContinuationError) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), code)


class Pr244Behaviour(Base):
    def test_supersedes_round_collects_packets_but_never_reserves(self) -> None:
        context = successor_context(
            template(),
            v2.state(8),
            session=bytes([9]) * 32,
            parent_release=None,
            supersedes=self.aborted,
        )
        cid = self.ledger.begin(context)
        for _ in range(3):
            self.ledger.admit(cid)  # clients send packets to a round that cannot release
        self.assertEqual(self.ledger.rounds[cid].contributions, 3)
        self.assertCode(
            "parent-already-authorized-other-disclosure", self.ledger.reserve, cid, ROOT_B
        )
        self.assertEqual(self.ledger.exposures(), 1)

    def test_supersedes_is_informational_on_the_same_parent(self) -> None:
        # Without `supersedes` the same round behaves identically: begin, then refusal.
        context = successor_context(
            template(), v2.state(8), session=bytes([9]) * 32, parent_release=None, supersedes=None
        )
        cid = self.ledger.begin(context)
        self.assertCode(
            "parent-already-authorized-other-disclosure", self.ledger.reserve, cid, ROOT_B
        )

    def test_unknown_supersedes_rejected(self) -> None:
        context = successor_context(
            template(),
            v2.state(8),
            session=bytes([9]) * 32,
            parent_release=None,
            supersedes="05" * 32,
        )
        self.assertCode("supersedes-unknown-release", self.ledger.begin, context)

    def test_no_skip_under_pr244(self) -> None:
        self.assertCode("no-release-successor-state", self.ledger.skip, self.first)


class RuleD(Base):
    rule = "D"

    def successor(self) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self.ledger.skip(self.first)
        context = successor_context(
            template(),
            state,
            session=bytes([9]) * 32,
            parent_release=self.aborted,
            supersedes=self.aborted,
        )
        return state, context

    def test_skip_successor_is_parent_with_next_sequence(self) -> None:
        state, context = self.successor()
        self.assertEqual(state, v2.state(8, sequence=1))
        self.assertEqual(self.ledger.certificates[self.aborted]["phase"], "skipped")
        self.assertEqual(self.ledger.certificates[self.aborted]["child"], v2.state_id(state))
        self.assertEqual(context["round"], 1)
        v2.context_id(context)  # validates as a v2 context: round = parent sequence

    def test_round_after_skip_reserves_successor_slot_and_keeps_exposure(self) -> None:
        state, context = self.successor()
        cid = self.ledger.begin(context)
        release = self.ledger.reserve(cid, ROOT_B)
        self.assertNotEqual(release, self.aborted)
        self.assertEqual(self.ledger.slots[v2.state_id(v2.state(8))], self.first)
        self.assertEqual(self.ledger.slots[v2.state_id(state)], cid)
        self.assertEqual(self.ledger.exposures(), 2)
        kinds = [o["kind"] for o in self.ledger.observations if o["release"] == self.aborted]
        self.assertEqual(
            kinds,
            ["possibly-exposed-clean-sum", "aborted:recipient-timeout", "no-release-successor"],
        )
        child = self.ledger.release(cid, 9)
        self.assertEqual(child, v2.state(9, sequence=2))

    def test_supersedes_must_match_skip_lineage(self) -> None:
        state = self.ledger.skip(self.first)
        for parent_release, supersedes in ((self.aborted, None), (self.aborted, "05" * 32)):
            context = successor_context(
                template(),
                state,
                session=bytes([9]) * 32,
                parent_release=parent_release,
                supersedes=supersedes,
            )
            code = (
                "supersedes-lineage-mismatch"
                if supersedes is None
                else "supersedes-unknown-release"
            )
            self.assertCode(code, self.ledger.begin, context)

    def test_round_on_consumed_parent_refused_at_begin(self) -> None:
        context = successor_context(
            template(), v2.state(8), session=bytes([9]) * 32, parent_release=None, supersedes=None
        )
        self.assertCode("parent-already-authorized-other-disclosure", self.ledger.begin, context)

    def test_old_parent_is_stale_after_skip(self) -> None:
        self.ledger.skip(self.first)
        context = successor_context(
            template(),
            v2.state(8),
            session=bytes([9]) * 32,
            parent_release=None,
            supersedes=self.aborted,
        )
        self.assertCode("stale-parent", self.ledger.begin, context)

    def test_skip_requires_an_aborted_reservation_and_is_final(self) -> None:
        self.ledger.skip(self.first)
        self.assertCode("no-release-successor-state", self.ledger.skip, self.first)
        self.assertCode(
            "immutable-abort-decision", self.ledger.abort, self.first, "operator-cancel"
        )
        self.assertCode("reserve-round-state", self.ledger.reserve, self.first, ROOT_A)

    def test_skip_without_reservation_rejected(self) -> None:
        ledger = Ledger("D", v2.state(8))
        cid = ledger.begin(template())
        ledger.abort(cid, "operator-cancel")
        self.assertCode("no-release-successor-state", ledger.skip, cid)
        # Abort before reservation needs no skip: a new session on the same parent opens.
        context = successor_context(
            template(), v2.state(8), session=bytes([9]) * 32, parent_release=None, supersedes=None
        )
        ledger.begin(context)

    def test_released_round_cannot_be_aborted_or_skipped(self) -> None:
        _, context = self.successor()
        cid = self.ledger.begin(context)
        self.ledger.reserve(cid, ROOT_B)
        self.ledger.release(cid, 9)
        self.assertCode("immutable-release-decision", self.ledger.abort, cid, "operator-cancel")
        self.assertCode("no-release-successor-state", self.ledger.skip, cid)


if __name__ == "__main__":
    unittest.main()
