"""Proposed Context/State v3 data binding: independent reference and golden vectors (#193).

Written from the S01/S02 agreement on #193 and `docs/OS-27-CONTEXT-STATE-V2.md`, not from
the Rust candidate `aggregation::binding_v3`. Nothing here is active: the domains, relation,
key epoch and receipt rules need approval, and the runtime still proves v2. A digest binds a
representation. It does not show that data is true, complete, consented or randomly salted.
"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from typing import Any

from .data_binding import snapshot_commitment
from .data_lineage import SCHEMA, Policy, canonical, digest
from .state_v2 import CONTEXT_FIELDS as V2_CONTEXT_FIELDS
from .state_v2 import DIGEST_FIELDS as V2_DIGEST_FIELDS
from .state_v2 import FIELDS as V2_FIELDS
from .state_v2 import compact, rust_hash
from .state_v2 import state as state_v2
from .state_v2 import validate as validate_v2

VERSION = "data-binding-v3-candidate-1"
STATE_DOMAIN = "complete-state-v3"
CONTEXT_DOMAIN = "aggregation-context-v3"
ROSTER_DOMAIN = b"FZKML/roster-snapshot-root/v1\0"
DAG_DOMAIN = b"FZK-S02-DATA-01\0dag\0"
ZERO = bytes(32)


def _insert(fields: tuple[str, ...], new: str, *, before: str) -> tuple[str, ...]:
    at = fields.index(before)
    return (*fields[:at], new, *fields[at:])


FIELDS = _insert(V2_FIELDS, "schema", before="preprocessing")
DIGEST_FIELDS = ("schema", *V2_DIGEST_FIELDS)
CONTEXT_FIELDS = _insert(V2_CONTEXT_FIELDS, "client_snapshot_root", before="recipients")
# Fixed for one ledger. A change needs a new, separately authorized genesis.
FIXED_FIELDS = ("schema", "preprocessing", "policy")


# ---------------------------------------------------------------------------
# Identities fixed at genesis


def approved_schema(policy: Policy) -> bytes:
    """The exact schema bytes a ledger admits: the lineage schema in canonical JSON."""
    policy.validate()
    return canonical(SCHEMA | {"version": policy.schema_version})


def schema_identities(approved: bytes) -> dict[str, str]:
    """Both names of one schema: `State.schema` and the binding's `schema_digest`.

    They differ because only the second has a domain prefix. Both are derived here from the
    same bytes, and bytes that are not canonical JSON are refused, so each one determines
    the other for an admitted schema.
    """
    try:
        value = json.loads(approved)
    except ValueError as error:
        raise ValueError("data-binding-encoding") from error
    if canonical(value) != approved:
        raise ValueError("data-binding-encoding")
    return {
        "state_schema": hashlib.sha256(approved).hexdigest(),
        "binding_schema_digest": digest("schema", value),
    }


def fixed_binding(approved: bytes, dag: bytes, consent_policy: bytes) -> dict[str, bytes]:
    if len(consent_policy) != 32:
        raise ValueError("data-binding-encoding")
    return {
        "schema": bytes.fromhex(schema_identities(approved)["state_schema"]),
        "preprocessing": hashlib.sha256(DAG_DOMAIN + dag).digest(),
        "policy": consent_policy,
    }


def check_fixed(state: dict[str, Any], genesis: dict[str, bytes]) -> None:
    if any(bytes(state[k]) != genesis[k] for k in FIXED_FIELDS):
        raise ValueError("data-binding-mismatch")


# ---------------------------------------------------------------------------
# Identities that change per round


@dataclass(frozen=True)
class Member:
    """One slot of the trusted frozen roster."""

    serial: bytes
    weight: int


@dataclass(frozen=True)
class Declaration:
    """What one authenticated client declares for one round."""

    issuer: bytes
    session: bytes
    round: int
    slot: int
    serial: bytes
    weight: int
    commitment: bytes


def roster_bytes(
    issuer: bytes,
    session: bytes,
    round_id: int,
    roster: tuple[Member, ...],
    declarations: tuple[Declaration, ...],
    known_unsalted: frozenset[bytes] = frozenset(),
) -> bytes:
    """The 275 bytes under the snapshot root; refuses anything the frozen roster does not say."""
    if (
        len(roster) != 3
        or len(declarations) != 3
        or len({m.serial for m in roster}) != 3
        or any(not 1 <= m.weight <= 4 for m in roster)
    ):
        raise ValueError("data-binding-roster-encoding")
    out = struct.pack("<32s32sI", issuer, session, round_id)
    for slot, (member, item) in enumerate(zip(roster, declarations, strict=True), start=1):
        if (item.issuer, item.session, item.round) != (issuer, session, round_id):
            raise ValueError("data-binding-mismatch")
        if (item.slot, item.serial, item.weight) != (slot, member.serial, member.weight):
            raise ValueError("data-binding-roster-encoding")
        if item.commitment in known_unsalted:
            raise ValueError("unsalted-partition-digest")
        out += struct.pack("<B32sI32s", slot, member.serial, member.weight, item.commitment)
    return out


def snapshot_root(encoded: bytes) -> bytes:
    if len(encoded) != 275:
        raise ValueError("data-binding-roster-encoding")
    return hashlib.sha256(ROSTER_DOMAIN + encoded).digest()


# ---------------------------------------------------------------------------
# State and Context


def _v2_view(value: dict[str, Any]) -> dict[str, Any]:
    return {k: (2 if k == "version" else value[k]) for k in V2_FIELDS}


def genesis_state(model: int, fixed: dict[str, bytes]) -> dict[str, Any]:
    """Sequence 0. No round has produced a snapshot root yet, so `snapshot` is all zero."""
    base = state_v2(model)
    values = base | {"version": 3, "snapshot": list(ZERO)}
    values |= {k: list(fixed[k]) for k in FIXED_FIELDS}
    return {k: values[k] for k in FIELDS}


def released_child(parent: dict[str, Any], model: int, root: bytes) -> dict[str, Any]:
    """The state a release accepts: it carries the snapshot root of the round that made it."""
    if root == ZERO:
        raise ValueError("data-binding-missing")
    value = parent | {"sequence": parent["sequence"] + 1, "model": model, "snapshot": list(root)}
    validate_state(value)
    return value


def skipped_child(parent: dict[str, Any]) -> dict[str, Any]:
    """Rust `skip_successor`: the same state at the next sequence, so also the same snapshot.

    After skips from genesis the snapshot is therefore still zero at a later sequence.
    """
    value = parent | {"sequence": parent["sequence"] + 1}
    validate_state(value)
    return value


def check_child(parent: dict[str, Any], child: dict[str, Any], released_root: bytes | None) -> None:
    """What a ledger must check between states; a state alone cannot show it."""
    validate_state(parent)
    validate_state(child)
    expected = (
        skipped_child(parent)
        if released_root is None
        else released_child(parent, child["model"], released_root)
    )
    if child != expected:
        raise ValueError("data-binding-mismatch")


def validate_state(value: dict[str, Any]) -> None:
    if list(value) != list(FIELDS) or value["version"] != 3:
        raise ValueError("unsupported-complete-state")
    schema = value["schema"]
    if (
        not isinstance(schema, list)
        or len(schema) != 32
        or any(type(b) is not int or not 0 <= b <= 255 for b in schema)
    ):
        raise ValueError("unsupported-complete-state")
    validate_v2(_v2_view(value))
    if value["sequence"] == 0 and bytes(value["snapshot"]) != ZERO:
        raise ValueError("data-binding-mismatch")
    if any(bytes(value[k]) == ZERO for k in FIXED_FIELDS):
        raise ValueError("data-binding-missing")


def state_id(value: dict[str, Any]) -> str:
    validate_state(value)
    return rust_hash(STATE_DOMAIN, value).hex()


def context_id(
    context: dict[str, Any], genesis: dict[str, bytes], encoded_roster: bytes | None
) -> str:
    """Check a proposed v3 context against its ledger and roster, then hash it.

    Repeats only the checks this binding needs. Profile, relation, key and recipient checks
    of the Rust context are not modeled.
    """
    if set(context) != set(CONTEXT_FIELDS) or context["version"] != 3:
        raise ValueError("unsupported-aggregation-model")
    if encoded_roster is None or bytes(context["client_snapshot_root"]) == ZERO:
        raise ValueError("data-binding-missing")
    parent = context["parent"]
    validate_state(parent)
    if context["round"] != parent["sequence"]:
        raise ValueError("unsupported-aggregation-model")
    if (context["parent_release"] is None) != (parent["sequence"] == 0):
        raise ValueError("parent-release-mismatch")
    check_fixed(parent, genesis)
    head = struct.pack(
        "<32s32sI", bytes(context["issuer"]), bytes(context["session"]), context["round"]
    )
    slots = b"".join(encoded_roster[68 + 69 * i : 105 + 69 * i] for i in range(3))
    expected = b"".join(
        struct.pack("<B32sI", i + 1, bytes(context["clients"][i]), context["weights"][i])
        for i in range(3)
    )
    if (
        encoded_roster[:68] != head
        or slots != expected
        or snapshot_root(encoded_roster) != bytes(context["client_snapshot_root"])
    ):
        raise ValueError("data-binding-mismatch")
    return rust_hash(CONTEXT_DOMAIN, {k: context[k] for k in CONTEXT_FIELDS}).hex()


# ---------------------------------------------------------------------------
# Golden vectors. Every input is synthetic and public, the salts included.


def _id(byte: int) -> bytes:
    return bytes([byte]) * 32


def _declarations(
    roster: tuple[Member, ...], commitments: list[bytes], session: bytes, round_id: int
) -> tuple[Declaration, ...]:
    return tuple(
        Declaration(_id(7), session, round_id, i + 1, m.serial, m.weight, commitments[i])
        for i, m in enumerate(roster)
    )


def _roster_case(
    name: str,
    round_id: int,
    roster: tuple[Member, ...],
    declarations: tuple[Declaration, ...],
    known_unsalted: list[bytes],
) -> dict[str, Any]:
    case: dict[str, Any] = {
        "name": name,
        "issuer": _id(7).hex(),
        "session": _id(8).hex(),
        "round": round_id,
        "roster": [{"serial": m.serial.hex(), "weight": m.weight} for m in roster],
        "declarations": [
            {
                "issuer": d.issuer.hex(),
                "session": d.session.hex(),
                "round": d.round,
                "slot": d.slot,
                "serial": d.serial.hex(),
                "weight": d.weight,
                "commitment": d.commitment.hex(),
            }
            for d in declarations
        ],
        "known_unsalted": [k.hex() for k in known_unsalted],
    }
    try:
        encoded = roster_bytes(
            _id(7), _id(8), round_id, roster, declarations, frozenset(known_unsalted)
        )
        return case | {"expected_root": snapshot_root(encoded).hex()}
    except ValueError as error:
        return case | {"expected_code": str(error)}


def _roster_cases() -> list[dict[str, Any]]:
    roster = tuple(Member(_id(i), (1, 2, 1)[i - 1]) for i in (1, 2, 3))
    identities = [_id(40 + i) for i in (1, 2, 3)]
    commitments = [
        bytes.fromhex(snapshot_commitment(identity.hex(), _id(20 + i)))
        for i, identity in enumerate(identities, start=1)
    ]
    good = _declarations(roster, commitments, _id(8), 0)
    unsalted = _declarations(roster, [identities[0], *commitments[1:]], _id(8), 0)
    swap = (good[1], good[0], good[2])

    def changed(index: int, **values: Any) -> tuple[Declaration, ...]:
        items = list(good)
        items[index] = Declaration(**{**items[index].__dict__, **values})
        return tuple(items)

    def case(
        name: str, declarations: tuple[Declaration, ...], members: tuple[Member, ...] = roster
    ) -> dict[str, Any]:
        return _roster_case(name, 0, members, declarations, identities)

    return [
        case("agreed-probe", good),
        _roster_case(
            "next-round-same-commitments",
            1,
            roster,
            _declarations(roster, commitments, _id(8), 1),
            identities,
        ),
        case("other-session", changed(1, session=_id(9))),
        case("other-round", changed(2, round=1)),
        case("other-issuer", changed(0, issuer=_id(9))),
        case("missing-declaration", good[:2]),
        case("reordered-declarations", swap),
        case("declared-slot-differs", changed(1, slot=3)),
        case("declared-weight-differs", changed(2, weight=2)),
        case("declared-serial-differs", changed(0, serial=_id(9))),
        case("roster-weight-out-of-range", good, (*roster[:2], Member(_id(3), 5))),
        case("duplicate-roster-serial", good, (roster[0], roster[0], roster[2])),
        case("unsalted-snapshot-identity", unsalted),
    ]


def _context(parent: dict[str, Any], root: bytes, release: bytes | None) -> dict[str, Any]:
    """Placeholder relation, key and recipient values; only the data binding is meant."""
    return {
        "version": 3,
        "profile_digest": list(_id(50)),
        "relation_id": list(_id(51)),
        "key_epoch": 0,
        "session": list(_id(8)),
        "round": parent["sequence"],
        "parent": parent,
        "clients": [list(_id(i)) for i in (1, 2, 3)],
        "weights": [1, 2, 1],
        "client_snapshot_root": list(root),
        "recipients": [list(_id(60 + i)) for i in range(3)],
        "recipient_encryption_keys": [list(_id(70 + i)) for i in range(3)],
        "issuer": list(_id(7)),
        "authority": list(_id(52)),
        "proof_key": list(_id(53)),
        "dimensions": 1,
        "encoding": "dense-rne-offset80-v1",
        "max_corrupt_recipients": 1,
        "max_unavailable_recipients": 1,
        "max_contributions_per_entity": 1,
        "supersedes": None,
        "expires_at": 1,
        "parent_release": None if release is None else list(release),
    }


def vectors() -> dict[str, Any]:
    """The whole golden file. `tests/test_state_v3.py` compares it with the committed copy."""
    policy = Policy()
    schema, dag = approved_schema(policy), canonical(policy.dag)
    consent = bytes.fromhex("89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7")
    fixed = fixed_binding(schema, dag, consent)
    other = Policy(schema_version="raw-row-2")
    cases = _roster_cases()
    root0, root1 = (bytes.fromhex(cases[i]["expected_root"]) for i in (0, 1))
    genesis = genesis_state(8, fixed)
    first = released_child(genesis, 9, root0)
    skipped = skipped_child(genesis)

    def encoded(round_id: int) -> bytes:
        rows = cases[round_id]
        roster = tuple(Member(bytes.fromhex(m["serial"]), m["weight"]) for m in rows["roster"])
        commitments = [bytes.fromhex(d["commitment"]) for d in rows["declarations"]]
        return roster_bytes(
            _id(7), _id(8), round_id, roster, _declarations(roster, commitments, _id(8), round_id)
        )

    contexts = []
    for name, parent, root, release, round_id in (
        ("genesis-round", genesis, root0, None, 0),
        ("round-after-release", first, root1, _id(54), 1),
    ):
        context = _context(parent, root, release)
        contexts.append(
            {
                "name": name,
                "encoded": encode_context(context),
                "id": context_id(context, fixed, encoded(round_id)),
            }
        )
    return {
        "version": VERSION,
        "status": "proposed; no relation, key epoch, receipt or runtime uses it",
        "domains": {
            "state": STATE_DOMAIN,
            "context": CONTEXT_DOMAIN,
            "roster": ROSTER_DOMAIN.decode(),
            "preprocessing": DAG_DOMAIN.decode(),
        },
        "fixed": {
            "approved_schema": schema.decode(),
            "canonical_dag": dag.decode(),
            "consent_policy_digest": consent.hex(),
            "schema": fixed["schema"].hex(),
            "binding_schema_digest": schema_identities(schema)["binding_schema_digest"],
            "preprocessing": fixed["preprocessing"].hex(),
            "changes_need_new_genesis": [
                {
                    "name": "schema",
                    "approved_schema": approved_schema(other).decode(),
                    "canonical_dag": dag.decode(),
                    "consent_policy_digest": consent.hex(),
                },
                {
                    "name": "preprocessing",
                    "approved_schema": schema.decode(),
                    "canonical_dag": canonical(Policy(cutoff=11).dag).decode(),
                    "consent_policy_digest": consent.hex(),
                },
                {
                    "name": "policy",
                    "approved_schema": schema.decode(),
                    "canonical_dag": dag.decode(),
                    "consent_policy_digest": _id(1).hex(),
                },
            ],
        },
        "roster_cases": cases,
        "states": [
            {"name": "genesis", "encoded": compact(genesis).decode(), "id": state_id(genesis)},
            {"name": "after-release", "encoded": compact(first).decode(), "id": state_id(first)},
            {
                "name": "after-skipped-genesis-round",
                "encoded": compact(skipped).decode(),
                "id": state_id(skipped),
            },
        ],
        "contexts": contexts,
    }


def encode_context(context: dict[str, Any]) -> str:
    """The exact bytes under the context hash, as text."""
    return compact({k: context[k] for k in CONTEXT_FIELDS}).decode()


def dumps() -> str:
    return json.dumps(vectors(), indent=1) + "\n"
