"""Proposed Context/State v3 data binding (#193): golden vectors and rejection cases.

The agreed values were published on #193 before this module existed. The others are checked
against bytes assembled here by hand, or against digests pinned in the Rust candidate.
`crates/fzkml-core/tests/binding_v3_vectors.rs` reads the same file. Nothing here is active.
"""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from python.fzkml_math import data_binding as db
from python.fzkml_math import state_v2 as v2
from python.fzkml_math import state_v3 as v3
from python.fzkml_math.data_lineage import Policy, canonical, snapshot, synthetic_parts

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "tests/vectors/synthetic/data-binding-v3-candidate.json"
CODES = {
    c["code"]
    for c in json.loads((ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))[
        "codes"
    ]
}
# Published on #193 on 2026-12-05.
AGREED = "1786967869e84d0b370dcaa28d1c5730ee80629701f18fa308766b3fb200c802"
AGREED_SWAPPED = "c9e11ae7e3ca0e1033b01d18ccffae464dfee8d1736aa1f6cf66e8424b533100"
AGREED_WEIGHT_2 = "56bd161ff698b83d190fa7771749e961869182e66f312a00e17fc12c51260bf3"
# Pinned in the Rust candidate `aggregation::binding_v3`.
RUST_ROOT = "c0eeb6628e2a2dc85f09ae49e25273b8c59afdd10f61e1cbb816b47ac31fffb4"
RUST_SCHEMA = "68dd30c07285e134363fd87d071cfe6901af5644e26d2855ef2dd598f0fc32d0"
RUST_PREPROCESSING = "390e814e6253c70becd0fc3c8f807f659acb77ba27dfc4fd246d9fdb87166e33"


def by_hand(prefix: str, entries: list[tuple[int, int, int, str]]) -> str:
    """SHA-256 of a payload written as hex: issuer, session and round, then the entries."""
    text = prefix + "".join(
        f"{slot:02x}" + f"{serial:02x}" * 32 + f"{weight:02x}000000" + value
        for slot, serial, weight, value in entries
    )
    payload = bytes.fromhex(text)
    assert len(payload) == 275
    return hashlib.sha256(b"FZKML/roster-snapshot-root/v1\0" + payload).hexdigest()


class StateV3Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.file = json.loads(VECTORS.read_text(encoding="utf-8"))
        self.cases = {c["name"]: c for c in self.file["roster_cases"]}
        self.states = {s["name"]: json.loads(s["encoded"]) for s in self.file["states"]}
        self.contexts = {c["name"]: json.loads(c["encoded"]) for c in self.file["contexts"]}
        fixed = self.file["fixed"]
        self.fixed = v3.fixed_binding(
            fixed["approved_schema"].encode(),
            fixed["canonical_dag"].encode(),
            bytes.fromhex(fixed["consent_policy_digest"]),
        )

    def assertCode(self, code: str, call: Callable[..., Any], *args: Any) -> None:
        self.assertIn(code, CODES)
        with self.assertRaises(ValueError) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), code)

    def roster(self, name: str) -> tuple[Any, ...]:
        case = self.cases[name]
        return (
            bytes.fromhex(case["issuer"]),
            bytes.fromhex(case["session"]),
            case["round"],
            tuple(v3.Member(bytes.fromhex(m["serial"]), m["weight"]) for m in case["roster"]),
            tuple(
                v3.Declaration(
                    bytes.fromhex(d["issuer"]),
                    bytes.fromhex(d["session"]),
                    d["round"],
                    d["slot"],
                    bytes.fromhex(d["serial"]),
                    d["weight"],
                    bytes.fromhex(d["commitment"]),
                )
                for d in case["declarations"]
            ),
            frozenset(bytes.fromhex(k) for k in case["known_unsalted"]),
        )

    def test_committed_vectors_are_the_generated_ones(self) -> None:
        self.assertEqual(VECTORS.read_text(encoding="utf-8"), v3.dumps())

    def test_roots_match_the_agreement_and_bytes_written_by_hand(self) -> None:
        prefix = "07" * 32 + "08" * 32 + "00000000"
        commitment = [
            hashlib.sha256(
                b"FZK-S02-DATA-BINDING-01\0snapshot-commitment\0"
                + bytes([20 + i]) * 32
                + bytes([40 + i]) * 32
            ).hexdigest()
            for i in (1, 2, 3)
        ]
        entries = [(1, 1, 1, commitment[0]), (2, 2, 2, commitment[1]), (3, 3, 1, commitment[2])]
        self.assertEqual(by_hand(prefix, entries), AGREED)
        self.assertEqual(self.cases["agreed-probe"]["expected_root"], AGREED)
        # The agreed swap moves whole entries, so each keeps its original slot byte.
        swapped = [entries[1], entries[0], entries[2]]
        self.assertEqual(by_hand(prefix, swapped), AGREED_SWAPPED)
        self.assertEqual(by_hand(prefix, [*entries[:2], (3, 3, 2, commitment[2])]), AGREED_WEIGHT_2)
        next_round = "07" * 32 + "08" * 32 + "01000000"
        self.assertEqual(
            self.cases["next-round-same-commitments"]["expected_root"],
            by_hand(next_round, entries),
        )

    def test_recorded_ids_are_the_hashes_of_the_recorded_bytes(self) -> None:
        for domain, rows in (("state", "states"), ("context", "contexts")):
            prefix = self.file["domains"][domain].encode() + b"\0"
            for row in self.file[rows]:
                digest = hashlib.sha256(prefix + row["encoded"].encode()).hexdigest()
                self.assertEqual(row["id"], digest, row["name"])

    def test_the_vector_pinned_in_rust_gives_the_same_root(self) -> None:
        commitments = [
            "696cd5519fecc6bf9b4d445e6fc45f1a4776e8c8c2d215668ba8f71ad540f0b4",
            "b54e3ee4c8653eaa5f141684954c200233c03eccfa309342801c11c0b82198f0",
            "975e01929321346553a361351bdd1a53206b7f254c18fa31e63c19d06c7e7521",
        ]
        issuer, session = bytes([4]) * 32, bytes([5]) * 32
        roster = tuple(v3.Member(bytes([i]) * 32, w) for i, w in ((1, 1), (2, 2), (3, 1)))
        declared = tuple(
            v3.Declaration(issuer, session, 7, i, m.serial, m.weight, bytes.fromhex(c))
            for i, (m, c) in enumerate(zip(roster, commitments, strict=True), start=1)
        )
        encoded = v3.roster_bytes(issuer, session, 7, roster, declared)
        self.assertEqual(v3.snapshot_root(encoded).hex(), RUST_ROOT)

    def test_every_refused_roster_case_has_a_registered_code(self) -> None:
        refused = {n: c["expected_code"] for n, c in self.cases.items() if "expected_code" in c}
        self.assertEqual(len(refused), 11)
        for name, code in refused.items():
            with self.subTest(name):
                self.assertCode(code, v3.roster_bytes, *self.roster(name))

    def test_both_schema_digests_name_the_same_admitted_bytes(self) -> None:
        """The binding's digest and State.schema differ only by the domain prefix."""
        policy = Policy()
        approved = v3.approved_schema(policy)
        names = v3.schema_identities(approved)
        self.assertEqual(names["state_schema"], RUST_SCHEMA)
        manifest = snapshot((synthetic_parts()[0],), policy)["manifest"]
        self.assertEqual(names["binding_schema_digest"], manifest["schema_digest"])
        prefixed = b"FZK-S02-DATA-01\0schema\0" + approved
        self.assertEqual(names["binding_schema_digest"], hashlib.sha256(prefixed).hexdigest())
        # Other bytes with the same meaning would give one digest but not the other.
        for loose in (approved + b" ", json.dumps(json.loads(approved)).encode(), b"{"):
            self.assertCode("data-binding-encoding", v3.schema_identities, loose)

    def test_schema_preprocessing_and_policy_are_fixed_for_a_ledger(self) -> None:
        self.assertEqual(self.fixed["preprocessing"].hex(), RUST_PREPROCESSING)
        genesis = self.states["genesis"]
        v3.check_fixed(genesis, self.fixed)
        base = v3.state_id(genesis)
        changes = self.file["fixed"]["changes_need_new_genesis"]
        self.assertEqual([c["name"] for c in changes], list(v3.FIXED_FIELDS))
        for change in changes:
            other = v3.fixed_binding(
                change["approved_schema"].encode(),
                change["canonical_dag"].encode(),
                bytes.fromhex(change["consent_policy_digest"]),
            )
            self.assertEqual([k for k in other if other[k] != self.fixed[k]], [change["name"]])
            moved = v3.genesis_state(8, other)
            self.assertNotEqual(v3.state_id(moved), base)
            self.assertCode("data-binding-mismatch", v3.check_fixed, moved, self.fixed)
            context = copy.deepcopy(self.contexts["genesis-round"])
            context["parent"] = moved
            encoded = v3.roster_bytes(*self.roster("agreed-probe"))
            self.assertCode("data-binding-mismatch", v3.context_id, context, self.fixed, encoded)

    def test_snapshot_lineage_after_a_release_and_after_a_skip(self) -> None:
        genesis, root = self.states["genesis"], bytes.fromhex(AGREED)
        released, skipped = self.states["after-release"], self.states["after-skipped-genesis-round"]
        v3.check_child(genesis, released, root)
        v3.check_child(genesis, skipped, None)
        self.assertEqual(released["snapshot"], list(root))
        # A skip changes only the sequence, so zero is not reserved for sequence 0.
        self.assertEqual((skipped["sequence"], skipped["snapshot"]), (1, [0] * 32))
        self.assertEqual(v3.skipped_child(released)["snapshot"], list(root))
        self.assertCode("data-binding-mismatch", v3.check_child, genesis, skipped, root)
        self.assertCode("data-binding-mismatch", v3.check_child, genesis, released, None)
        other = released | {"snapshot": [1] * 32}
        self.assertCode("data-binding-mismatch", v3.check_child, genesis, other, root)
        self.assertCode("data-binding-missing", v3.released_child, genesis, 9, v3.ZERO)
        early = genesis | {"snapshot": list(root)}
        self.assertCode("data-binding-mismatch", v3.state_id, early)

    def test_a_new_snapshot_changes_the_context_but_not_its_parent(self) -> None:
        context = self.contexts["genesis-round"]
        arguments = list(self.roster("agreed-probe"))
        first = v3.context_id(context, self.fixed, v3.roster_bytes(*arguments))
        self.assertEqual(first, self.file["contexts"][0]["id"])
        declared = list(arguments[4])
        fresh = bytes.fromhex(db.snapshot_commitment((bytes([99]) * 32).hex(), bytes([21]) * 32))
        declared[0] = v3.Declaration(**{**declared[0].__dict__, "commitment": fresh})
        arguments[4] = tuple(declared)
        encoded = v3.roster_bytes(*arguments)
        # The old context cannot be paired with the new roster ...
        self.assertCode("data-binding-mismatch", v3.context_id, context, self.fixed, encoded)
        # ... and the updated context has another ID with the same parent.
        updated = context | {"client_snapshot_root": list(v3.snapshot_root(encoded))}
        self.assertNotEqual(v3.context_id(updated, self.fixed, encoded), first)
        self.assertEqual(v3.state_id(updated["parent"]), v3.state_id(context["parent"]))

    def test_context_refuses_missing_or_foreign_binding(self) -> None:
        context = self.contexts["genesis-round"]
        encoded = v3.roster_bytes(*self.roster("agreed-probe"))
        empty = context | {"client_snapshot_root": [0] * 32}
        self.assertCode("data-binding-missing", v3.context_id, empty, self.fixed, encoded)
        self.assertCode("data-binding-missing", v3.context_id, context, self.fixed, None)
        for field, value in (
            ("session", [9] * 32),
            ("issuer", [9] * 32),
            ("weights", [1, 2, 2]),
            ("clients", [[1] * 32, [2] * 32, [4] * 32]),
        ):
            changed = context | {field: value}
            self.assertCode("data-binding-mismatch", v3.context_id, changed, self.fixed, encoded)

    def test_only_the_first_round_has_no_parent_release(self) -> None:
        first = self.contexts["genesis-round"]
        encoded = v3.roster_bytes(*self.roster("agreed-probe"))
        code = "parent-release-mismatch"
        self.assertCode(
            code, v3.context_id, first | {"parent_release": [9] * 32}, self.fixed, encoded
        )
        later = next(c for c in self.contexts.values() if c["parent"]["sequence"] > 0)
        self.assertCode(code, v3.context_id, later | {"parent_release": None}, self.fixed, encoded)

    def test_v2_and_v3_never_share_an_identity(self) -> None:
        genesis = self.states["genesis"]
        self.assertCode("unsupported-complete-state", v3.state_id, v2.state(8))
        self.assertCode("unsupported-complete-state", v2.state_id, genesis)
        missing = {k: v for k, v in genesis.items() if k != "schema"}
        self.assertCode("unsupported-complete-state", v3.state_id, missing)
        zero = genesis | {"schema": [0] * 32}
        self.assertCode("data-binding-missing", v3.state_id, zero)
        body = json.dumps(genesis, separators=(",", ":")).encode()
        self.assertTrue(body.startswith(b'{"version":3,"sequence":0,'))
        self.assertLess(body.index(b'"schema"'), body.index(b'"preprocessing"'))
        digest = hashlib.sha256(b"complete-state-v3\0" + body).hexdigest()
        self.assertEqual(v3.state_id(genesis), digest)
        old = json.loads(json.dumps(self.contexts["genesis-round"])) | {"version": 2}
        self.assertCode("unsupported-aggregation-model", v3.context_id, old, self.fixed, b"")

    def test_canonical_dag_in_the_file_is_the_lineage_dag(self) -> None:
        self.assertEqual(self.file["fixed"]["canonical_dag"].encode(), canonical(Policy().dag))


if __name__ == "__main__":
    unittest.main()
