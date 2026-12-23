"""Independent Python model of the candidate Context/State v3 identities (#193). NOT ACTIVATED.

Written from `docs/CONTEXT-STATE-V3-CANDIDATE.md`. Data digests come from S02's
`data_lineage`, the shared v2 state rules from `state_v2`. `python -m
python.fzkml_math.state_v3` prints the synthetic vector that the Rust tests read
(`tests/vectors/synthetic/context-state-v3-candidate.json`). Research code; reference
calculation only, not integrated enforcement or review.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from . import state_v2 as v2
from .data_binding import snapshot_commitment
from .data_lineage import SCHEMA, Policy, canonical, digest

VERSION = 3
FIRST_KEY_EPOCH = 5
RELATION_PATH = v2.ROOT / "specs/aggregation-v3-candidate.json"
PROFILE_PATH = v2.ROOT / "specs/profiles/pilot-a1.json"
VECTOR_PATH = v2.ROOT / "tests/vectors/synthetic/context-state-v3-candidate.json"
ROSTER_DOMAIN = b"FZKML/roster-snapshot-root/v1\0"
ZERO = [0] * 32


def _after(fields: tuple[str, ...], anchor: str, new: str) -> tuple[str, ...]:
    at = fields.index(anchor) + 1
    return (*fields[:at], new, *fields[at:])


STATE_FIELDS = _after(v2.FIELDS, "error_feedback", "schema")
CONTEXT_FIELDS = _after(
    _after(v2.CONTEXT_FIELDS, "weights", "client_snapshot_root"), "supersedes", "corrects"
)


def relation_id() -> bytes:
    return v2.rust_hash("protected-relation-v3", RELATION_PATH.read_text(encoding="utf-8"))


def roster_root(context: dict[str, Any], commitments: list[str]) -> bytes:
    """Root over the frozen roster of `context` and one commitment per client slot."""
    body = bytes(context["issuer"]) + bytes(context["session"])
    body += context["round"].to_bytes(4, "little")
    rows = zip(context["clients"], context["weights"], commitments, strict=True)
    for slot, (serial, weight, commitment) in enumerate(rows, 1):
        body += bytes([slot]) + bytes(serial) + weight.to_bytes(4, "little")
        body += bytes.fromhex(commitment)
    if len(body) != 275:
        raise ValueError("data-binding-roster-encoding")
    return hashlib.sha256(ROSTER_DOMAIN + body).digest()


def _is_id(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 32
        and all(type(b) is int and 0 <= b <= 255 for b in value)
    )


def validate_state(state: dict[str, Any]) -> None:
    if tuple(state) != STATE_FIELDS or state["version"] != VERSION or not _is_id(state["schema"]):
        raise ValueError("unsupported-complete-state")
    v2.validate({k: state[k] for k in v2.FIELDS} | {"version": v2.STATE_VERSION})
    if (state["snapshot"] == ZERO) != (state["sequence"] == 0):
        raise ValueError("data-binding-mismatch")


def state_id(state: dict[str, Any]) -> str:
    validate_state(state)
    return v2.rust_hash("complete-state-v3", state).hex()


def validate_context(context: dict[str, Any], profile: bytes) -> None:
    c = context
    if tuple(c) != CONTEXT_FIELDS or c["version"] != VERSION:
        raise ValueError("unsupported-aggregation-model")
    validate_state(c["parent"])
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
        raise ValueError("data-binding-mismatch")
    if c["corrects"] is not None and (c["supersedes"] is not None or c["parent"]["sequence"] == 0):
        raise ValueError("supersedes-lineage-mismatch")


def context_id(context: dict[str, Any], profile: bytes) -> str:
    validate_context(context, profile)
    return v2.rust_hash("aggregation-context-v3", context).hex()


def child(context: dict[str, Any], model: int) -> dict[str, Any]:
    state: dict[str, Any] = copy.deepcopy(context["parent"])
    state |= {
        "sequence": state["sequence"] + 1,
        "model": model,
        "snapshot": list(context["client_snapshot_root"]),
    }
    validate_state(state)
    return state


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
    ("clients", [[2] * 32, [1] * 32, [3] * 32]),
    ("recipients", [[11] * 32, [11] * 32, [13] * 32]),
    ("parent.snapshot", ZERO),
    ("parent.model", 33),
]


def _substitute(context: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    changed: dict[str, Any] = copy.deepcopy(context)
    target, _, field = path.rpartition(".")
    (changed[target] if target else changed)[field] = value
    return changed


def build() -> dict[str, Any]:
    policy = Policy()
    schema = SCHEMA | {"version": policy.schema_version}
    versions = json.loads(v2.HISTORY_PATH.read_text(encoding="utf-8"))["versions"]
    consent = bytes.fromhex(versions[CONSENT_VERSION])
    row = next(r for r in v2.registered_models() if r["model_id"] == "pilot-a1-scalar")
    genesis = {
        "version": VERSION,
        "sequence": 0,
        "model_id": row["model_id"],
        "model_version": row["version"],
        "model": 8,
        "optimizer": row["optimizer"],
        "momentum": None,
        "error_feedback": None,
        "schema": list(bytes.fromhex(digest("schema", schema))),
        "preprocessing": list(bytes.fromhex(digest("dag", policy.dag))),
        "initialization": list(row["initialization"]),
        "local_steps": 1,
        "policy": list(consent),
        "snapshot": ZERO,
        "value_kind": "full-state",
    }
    first = _context(genesis)
    second = _context(child(first, 9), parent_release=[31] * 32)
    correcting = _context(
        child(second, 10), parent_release=[32] * 32, corrects=[31] * 32, session=[7] * 32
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
        "proof, receipt or data. Regenerate: PYTHONPATH=. python -m python.fzkml_math.state_v3",
        "relation_id": relation_id().hex(),
        "profile_digest": PROFILE.hex(),
        "schema_json": canonical(schema).decode(),
        "schema_digest": digest("schema", schema),
        "schema_file_pin_not_an_identity": hashlib.sha256(canonical(schema)).hexdigest(),
        "dag_json": canonical(policy.dag).decode(),
        "preprocessing_digest": digest("dag", policy.dag),
        "contexts": [
            {
                "name": name,
                "context": context,
                "json_sha256": hashlib.sha256(v2.compact(context)).hexdigest(),
                "parent_state_id": state_id(context["parent"]),
                "context_id": context_id(context, PROFILE),
                "commitments": _commitments(context["round"]),
            }
            for name, context in (
                ("genesis", first),
                ("second", second),
                ("correcting", correcting),
            )
        ],
        "substitutions": substitutions,
    }


def render() -> str:
    return json.dumps(build(), separators=(",", ":"), ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(render(), end="")
