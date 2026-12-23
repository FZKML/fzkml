"""Candidate Context v3 (#193, #45). NOT ACTIVATED.

Adds what S02's `state_v3` leaves to S01: the relation, profile and key-epoch rules, the
`corrects` field and the complete list of context checks. Every data-binding value, the
State and the roster root come from `state_v3`. `python -m python.fzkml_math.context_v3`
prints the synthetic vector that the Rust tests read
(`tests/vectors/synthetic/context-state-v3-candidate.json`). Reference calculation only.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from . import state_v2 as v2
from . import state_v3 as s02
from .data_binding import snapshot_commitment
from .data_lineage import Policy, canonical

VERSION = 3
FIRST_KEY_EPOCH = 5
RELATION_PATH = v2.ROOT / "specs/aggregation-v3-candidate.json"
PROFILE_PATH = v2.ROOT / "specs/profiles/pilot-a1.json"
VECTOR_PATH = v2.ROOT / "tests/vectors/synthetic/context-state-v3-candidate.json"
ZERO = [0] * 32
STATE_FIELDS = s02.FIELDS
_AT = s02.CONTEXT_FIELDS.index("supersedes") + 1
CONTEXT_FIELDS = (*s02.CONTEXT_FIELDS[:_AT], "corrects", *s02.CONTEXT_FIELDS[_AT:])


def relation_id() -> bytes:
    return v2.rust_hash("protected-relation-v3", RELATION_PATH.read_text(encoding="utf-8"))


def roster_root(context: dict[str, Any], commitments: list[str]) -> bytes:
    """S02's root for the frozen roster of `context` and one commitment per client slot."""
    scope = (bytes(context["issuer"]), bytes(context["session"]), context["round"])
    rows = list(zip(context["clients"], context["weights"], commitments, strict=True))
    roster = tuple(s02.Member(bytes(serial), weight) for serial, weight, _ in rows)
    declared = tuple(
        s02.Declaration(*scope, slot, bytes(serial), weight, bytes.fromhex(commitment))
        for slot, (serial, weight, commitment) in enumerate(rows, 1)
    )
    return s02.snapshot_root(s02.roster_bytes(*scope, roster, declared))


def validate_context(context: dict[str, Any], profile: bytes) -> None:
    c = context
    if tuple(c) != CONTEXT_FIELDS or c["version"] != VERSION:
        raise ValueError("unsupported-aggregation-model")
    s02.validate_state(c["parent"])
    pinned = hashlib.sha256(PROFILE_PATH.read_bytes()).digest()
    if bytes(c["profile_digest"]) != profile or profile == pinned:
        raise ValueError("unsupported-profile")
    if bytes(c["relation_id"]) != relation_id():
        raise ValueError("relation-mismatch")
    if c["key_epoch"] < FIRST_KEY_EPOCH:
        raise ValueError("key-epoch-mismatch")
    if not (
        0 <= c["round"] < 1000
        and c["round"] == c["parent"]["sequence"]
        and c["dimensions"] == 1
        and c["encoding"] == "dense-rne-offset80-v1"
        and 0 <= c["max_corrupt_recipients"] <= 1
        and 0 <= c["max_unavailable_recipients"] <= 1
        and c["max_contributions_per_entity"] == 1
        and c["expires_at"] > 0
        and all(1 <= w <= 4 for w in c["weights"])
    ):
        raise ValueError("unsupported-aggregation-model")
    if (c["parent_release"] is None) != (c["parent"]["sequence"] == 0):
        raise ValueError("parent-release-mismatch")
    if not c["clients"][0] < c["clients"][1] < c["clients"][2]:
        raise ValueError("canonical-roster")
    encryption = c["recipient_encryption_keys"]
    if (
        any(len({bytes(k) for k in keys}) != 3 for keys in (c["recipients"], encryption))
        or ZERO in encryption
    ):
        raise ValueError("recipient-identity-duplicates")
    if c["client_snapshot_root"] == ZERO:
        raise ValueError("data-binding-missing")
    if c["corrects"] is not None and (
        c["corrects"] == c["supersedes"] or c["parent"]["sequence"] == 0
    ):
        raise ValueError("supersedes-lineage-mismatch")


def context_id(context: dict[str, Any], profile: bytes) -> str:
    validate_context(context, profile)
    return v2.rust_hash("aggregation-context-v3", context).hex()


def child(context: dict[str, Any], model: int) -> dict[str, Any]:
    return s02.released_child(context["parent"], model, bytes(context["client_snapshot_root"]))


# ---------------------------------------------------------------------------
# Synthetic vector

CONSENT_VERSION = "0.3.0"  # fixed, so that a later policy version leaves the vector alone
PROFILE = hashlib.sha256(b"context-v3-candidate-synthetic-profile").digest()


def _commitments(round_index: int) -> list[str]:
    """Public fixture only: real salts are random and stay with the client."""
    return [
        snapshot_commitment(bytes([40 + i]).hex() * 32, bytes([20 + 3 * round_index + i]) * 32)
        for i in (1, 2, 3)
    ]


def _context(parent: dict[str, Any], **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "version": VERSION,
        "profile_digest": list(PROFILE),
        "relation_id": list(relation_id()),
        "key_epoch": FIRST_KEY_EPOCH,
        "session": [8] * 32,
        "round": parent["sequence"],
        "parent": parent,
        "clients": [[1] * 32, [2] * 32, [3] * 32],
        "weights": [1, 2, 1],
        "client_snapshot_root": ZERO,
        "recipients": [[11] * 32, [12] * 32, [13] * 32],
        "recipient_encryption_keys": [[21] * 32, [22] * 32, [23] * 32],
        "issuer": [14] * 32,
        "authority": [15] * 32,
        "proof_key": [16] * 32,
        "dimensions": 1,
        "encoding": "dense-rne-offset80-v1",
        "max_corrupt_recipients": 1,
        "max_unavailable_recipients": 1,
        "max_contributions_per_entity": 1,
        "supersedes": None,
        "corrects": None,
        "expires_at": 4294967295,
        "parent_release": None,
    } | changes
    values["client_snapshot_root"] = list(roster_root(values, _commitments(values["round"])))
    return {k: values[k] for k in CONTEXT_FIELDS}


# One substituted value per field; the context is the correcting round (sequence 2).
CONTEXT_CHANGES: dict[str, Any] = {
    "version": 2,
    "profile_digest": [9] * 32,
    "relation_id": [9] * 32,
    "key_epoch": 6,
    "session": [9] * 32,
    "round": 1,
    "clients": [[1] * 32, [2] * 32, [4] * 32],
    "weights": [1, 1, 1],
    "client_snapshot_root": [9] * 32,
    "recipients": [[11] * 32, [12] * 32, [19] * 32],
    "recipient_encryption_keys": [[21] * 32, [22] * 32, [29] * 32],
    "issuer": [9] * 32,
    "authority": [9] * 32,
    "proof_key": [9] * 32,
    "dimensions": 2,
    "encoding": "other",
    "max_corrupt_recipients": 0,
    "max_unavailable_recipients": 0,
    "max_contributions_per_entity": 2,
    "supersedes": [9] * 32,
    "corrects": None,
    "expires_at": 4294967294,
    "parent_release": [9] * 32,
}
STATE_CHANGES: dict[str, Any] = {
    "version": 2,
    "sequence": 3,
    "model_id": "other",
    "model_version": "2",
    "model": 7,
    "optimizer": "other",
    "momentum": [0],
    "error_feedback": [0],
    "schema": [9] * 32,
    "preprocessing": [9] * 32,
    "initialization": [9] * 32,
    "local_steps": 2,
    "policy": [9] * 32,
    "snapshot": [9] * 32,
    "value_kind": "other",
}
EXTRA_CHANGES: list[tuple[str, Any]] = [
    ("key_epoch", 4),
    ("relation_id", "v2"),
    ("profile_digest", "v2"),
    ("client_snapshot_root", ZERO),
    ("parent_release", None),
    ("supersedes", [31] * 32),
    ("clients", [[2] * 32, [1] * 32, [3] * 32]),
    ("recipients", [[11] * 32, [11] * 32, [13] * 32]),
    ("parent.schema", ZERO),
    ("parent.model", 33),
]


def _substitute(context: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    changed: dict[str, Any] = copy.deepcopy(context)
    target, _, field = path.rpartition(".")
    (changed[target] if target else changed)[field] = value
    return changed


def build() -> dict[str, Any]:
    policy = Policy()
    schema, dag = s02.approved_schema(policy), canonical(policy.dag)
    versions = json.loads(v2.HISTORY_PATH.read_text(encoding="utf-8"))["versions"]
    fixed = s02.fixed_binding(schema, dag, bytes.fromhex(versions[CONSENT_VERSION]))
    first = _context(s02.genesis_state(8, fixed))
    second = _context(child(first, 9), parent_release=[31] * 32)
    correcting = _context(
        child(second, 10), parent_release=[32] * 32, corrects=[31] * 32, session=[7] * 32
    )
    # Round 0 was reserved, aborted and skipped: the next parent still has a zero snapshot.
    after_skip = _context(
        s02.skipped_child(first["parent"]), parent_release=[33] * 32, supersedes=[33] * 32
    )
    # Round 0 released, round 1 was a correction that was aborted and skipped: this is its retry.
    retry = _context(
        s02.skipped_child(second["parent"]),
        parent_release=[34] * 32,
        supersedes=[34] * 32,
        corrects=[31] * 32,
    )
    pinned = {
        "relation_id": list(
            v2.rust_hash(
                "protected-relation-v2",
                (v2.ROOT / "specs/aggregation-v2.json").read_text(encoding="utf-8"),
            )
        ),
        "profile_digest": list(hashlib.sha256(PROFILE_PATH.read_bytes()).digest()),
    }
    changes = [
        *CONTEXT_CHANGES.items(),
        *((f"parent.{k}", v) for k, v in STATE_CHANGES.items()),
        *((k, pinned[k] if v == "v2" else v) for k, v in EXTRA_CHANGES),
    ]
    substitutions = []
    for path, value in changes:
        try:
            result = {"id": context_id(_substitute(correcting, path, value), PROFILE)}
        except ValueError as error:
            result = {"code": str(error)}
        substitutions.append({"path": path, "value": value} | result)
    return {
        "notice": "Synthetic public vector for a candidate encoding. NOT ACTIVATED; no key, "
        "proof, receipt or data. Regenerate: PYTHONPATH=. python -m python.fzkml_math.context_v3",
        "relation_id": relation_id().hex(),
        "profile_digest": PROFILE.hex(),
        "schema_json": schema.decode(),
        "dag_json": dag.decode(),
        "fixed": {name: value.hex() for name, value in fixed.items()},
        "contexts": [
            {
                "name": name,
                "context": context,
                "json_sha256": hashlib.sha256(v2.compact(context)).hexdigest(),
                "parent_state_id": s02.state_id(context["parent"]),
                "context_id": context_id(context, PROFILE),
                "commitments": _commitments(context["round"]),
            }
            for name, context in (
                ("genesis", first),
                ("second", second),
                ("correcting", correcting),
                ("after-skipped-genesis-round", after_skip),
                ("correcting-after-skip", retry),
            )
        ],
        "substitutions": substitutions,
    }


def render() -> str:
    return json.dumps(build(), separators=(",", ":"), ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(render(), end="")
