"""OS-05 pilot-a1 data binding: digests, wrapper beside the proved context, change rule.

Stage-2 tests run against the wrapper. The Rust half (State.preprocessing/policy replaced by
these digests so that context_id itself changes) is deferred into OS-27 (#215); see
docs/DATA-BINDING.md. Codes are asserted by value from specs/rejection-codes-v1.json.
"""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import data_binding as db
from python.fzkml_math.data_lineage import Policy, snapshot, synthetic_parts
from python.fzkml_math.data_policy import load_policy, policy_digest

ROOT = Path(__file__).resolve().parents[1]
CODES = {
    c["code"]
    for c in json.loads((ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))[
        "codes"
    ]
}
# Requested from the registry editor (S01); remove from this set once listed.
PENDING_CODES = {"data-binding-encoding"} - CODES
CONTEXT_ID = hashlib.sha256(b"synthetic pilot-a1 context v1").hexdigest()
AUTHORITY = "aa" * 32
ISSUER = "bb" * 32
# Pinned from Rust `State::new(m).id()` (aggregation/mod.rs) at the base of this change.
RUST_STATE_IDS = {
    (8, 0): "cb1cc9b560aa84db0cf435c11357d001ac6027c4b09ea973d63ff58b78c6b230",
    (9, 0): "8da494c7083c7ab8d5cceeff444a56a96a84df27adb266e6b84fb659890f9636",
    (-3, 0): "34dccbf5868dc9d15bf5b2bdb40d3584c964349ba7af1fa948d89cda77f35205",
    (8, 1): "d5580e5443e4173070aef9aa494ce872f7f1b07a25a70c70193ce653ebb18b9c",
}


def snapshots(policy: Policy) -> list[dict[str, Any]]:
    return [snapshot((part,), policy) for part in synthetic_parts()]


class DataBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = Policy()
        self.consent = load_policy()
        self.state = db.rust_state(8)
        self.snaps = snapshots(self.policy)
        self.salts = [db.new_salt() for _ in range(3)]
        self.binding = db.make_binding(
            self.snaps, self.salts, self.policy, self.consent, self.state
        )

    def assertCode(self, code: str, call: Any, *args: Any) -> None:
        self.assertIn(code, CODES | PENDING_CODES)
        with self.assertRaises(ValueError) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), code)

    def test_binding_roundtrip_matches_rust_state_id(self) -> None:
        for (model, sequence), expected in RUST_STATE_IDS.items():
            self.assertEqual(db.rust_state_id(db.rust_state(model, sequence)), expected)
        decoded = json.loads(json.dumps(self.binding))
        db.validate_binding(decoded)
        self.assertEqual(decoded["model_state_id"], RUST_STATE_IDS[(8, 0)])
        self.assertEqual(decoded["consent_policy_digest"], policy_digest(self.consent))
        wrapper = json.loads(json.dumps(db.wrap(decoded, CONTEXT_ID, self.state)))
        bound = db.check_wrapper(wrapper, self.binding, CONTEXT_ID, self.state)
        self.assertEqual(bound, db.bound_context_id(CONTEXT_ID, self.binding))
        for snap, salt, client in zip(self.snaps, self.salts, decoded["clients"], strict=True):
            db.open_commitment(client["snapshot_commitment"], snap["identity"], salt)

    def test_changed_schema_changes_context_id(self) -> None:
        other = Policy(schema_version="raw-row-2")
        changed = db.make_binding(snapshots(other), self.salts, other, self.consent, self.state)
        self.assertNotEqual(changed["schema_digest"], self.binding["schema_digest"])
        self.assertNotEqual(
            db.bound_context_id(CONTEXT_ID, changed),
            db.bound_context_id(CONTEXT_ID, self.binding),
        )
        # Recorded deviation: the Rust proved state ID does not change until OS-27.
        self.assertEqual(changed["model_state_id"], self.binding["model_state_id"])
        self.assertCode(
            "data-binding-mismatch",
            db.check_wrapper,
            db.wrap(changed, CONTEXT_ID, self.state),
            self.binding,
            CONTEXT_ID,
            self.state,
        )

    def test_changed_consent_policy_rejects_old_proof(self) -> None:
        old = db.wrap(self.binding, CONTEXT_ID, self.state)
        newer = copy.deepcopy(self.consent)
        newer["version"] = "0.2.0"
        newer["purposes"].append("A changed purpose.")
        expected = db.make_binding(self.snaps, self.salts, self.policy, newer, self.state)
        self.assertNotEqual(
            expected["consent_policy_digest"], self.binding["consent_policy_digest"]
        )
        self.assertCode(
            "data-binding-mismatch", db.check_wrapper, old, expected, CONTEXT_ID, self.state
        )

    def test_unsalted_partition_digest_rejected_in_public_binding(self) -> None:
        parts = synthetic_parts()
        unsalted = frozenset([p["digest"] for p in parts] + [s["identity"] for s in self.snaps])
        db.validate_binding(self.binding, unsalted)
        for value in (parts[0]["digest"], self.snaps[1]["identity"]):
            leaked = copy.deepcopy(self.binding)
            leaked["clients"][0]["snapshot_commitment"] = value
            self.assertCode("unsalted-partition-digest", db.validate_binding, leaked, unsalted)
        extra = copy.deepcopy(self.binding)
        extra["partition_inventory"] = {p["organization"]: p["digest"] for p in parts}
        self.assertCode("unsalted-partition-digest", db.validate_binding, extra)

    def test_missing_binding_rejected_at_begin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = db.BindingLedger(
                Path(tmp) / "binding.json", AUTHORITY, ISSUER, self.state, self.binding
            )
            self.assertCode("data-binding-missing", ledger.begin, None, CONTEXT_ID, self.state)
        self.assertCode(
            "data-binding-missing", db.check_wrapper, None, self.binding, CONTEXT_ID, self.state
        )

    def test_reopen_with_different_binding_fails_wrong_ledger_authority_or_genesis(self) -> None:
        other = Policy(schema_version="raw-row-2")
        changed = db.make_binding(snapshots(other), self.salts, other, self.consent, self.state)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "binding.json"
            db.BindingLedger(path, AUTHORITY, ISSUER, self.state, self.binding)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            # Restart: a new object over the same file.
            ledger = db.BindingLedger(path, AUTHORITY, ISSUER, self.state, self.binding)
            self.assertCode(
                "wrong-ledger-authority-or-genesis",
                db.BindingLedger,
                path,
                AUTHORITY,
                ISSUER,
                self.state,
                changed,
            )
            self.assertCode(
                "wrong-ledger-authority-or-genesis",
                db.BindingLedger,
                path,
                AUTHORITY,
                ISSUER,
                db.rust_state(9),
                self.binding,
            )
            # Change rule: new snapshot commitments and a new parent are per round ...
            child = db.rust_state(9, 1)
            fresh = [db.new_salt() for _ in range(3)]
            next_round = db.make_binding(self.snaps, fresh, self.policy, self.consent, child)
            ledger.begin(db.wrap(next_round, CONTEXT_ID, child), CONTEXT_ID, child)
            # ... but a fixed field cannot change inside one ledger.
            self.assertCode(
                "data-binding-mismatch",
                ledger.begin,
                db.wrap(changed, CONTEXT_ID, self.state),
                CONTEXT_ID,
                self.state,
            )

    def test_wrapper_checks_proved_state_constants(self) -> None:
        wrapper = db.wrap(self.binding, CONTEXT_ID, self.state)
        tampered = copy.deepcopy(wrapper)
        tampered["proved_state_constants"]["policy"] = "00" * 32
        self.assertCode(
            "data-binding-mismatch",
            db.check_wrapper,
            tampered,
            self.binding,
            CONTEXT_ID,
            self.state,
        )
        self.assertCode(
            "data-binding-mismatch",
            db.check_wrapper,
            wrapper,
            self.binding,
            "11" * 32,
            self.state,
        )
        bad_state = db.rust_state(8)
        bad_state["momentum"] = [0]
        self.assertCode("unsupported-complete-state", db.rust_state_id, bad_state)

    def test_commitment_hides_snapshot_identity(self) -> None:
        identity = self.snaps[0]["identity"]
        a = db.snapshot_commitment(identity, b"\0" * 32)
        b = db.snapshot_commitment(identity, b"\1" * 32)
        self.assertNotEqual(a, b)
        self.assertNotEqual(a, identity)
        self.assertCode("data-binding-mismatch", db.open_commitment, a, identity, b"\1" * 32)
        self.assertCode("data-binding-encoding", db.snapshot_commitment, identity, b"short")


if __name__ == "__main__":
    unittest.main()
