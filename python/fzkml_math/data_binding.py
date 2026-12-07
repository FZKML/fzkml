"""OS-05 pilot-a1 data binding: public digests of snapshot, schema, preprocessing and policy.

This module is the v1 stand-in. It models the Rust `State` v1 with the constants
preprocessing=[1;32], initialization=[2;32] and policy=[3;32], and a digest-bound wrapper
beside the proved context, checked against those constants. Since Context/State v2 (OS-27,
#215) the Rust proved state carries preprocessing, policy, snapshot and initialization
digests itself (docs/DATA-BINDING.md); this module does not model v2. Digests bind
representations, not truth, consent, completeness or rights. Synthetic research code; no
privacy claim.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from .data_lineage import Policy, digest
from .data_policy import policy_digest
from .state_v2 import policy_version_for_digest
from .state_v2 import state_id as state_v2_id

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schemas/data-binding-1.0.0.json"
SCHEMA_ID = "https://fzkml.org/schemas/data-binding-1.0.0.json"
PROFILE_ID = "protected-aggregation-v1-candidate"
COMMITMENT_DOMAIN = b"FZK-S02-DATA-BINDING-01\0snapshot-commitment\0"
V1_CONSTANTS = {"preprocessing": [1] * 32, "initialization": [2] * 32, "policy": [3] * 32}
DEVIATION = (
    "Binding carried beside the proved context; Rust State v1 still holds constant "
    "preprocessing/initialization/policy IDs (crates/fzkml-core/src/aggregation/mod.rs). "
    "Not signed by this module. Moves into the proved context with Context/State v2 (OS-27)."
)


def _schema() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return value


def _validator(definition: str) -> Draft202012Validator:
    schema = _schema()
    registry: Registry[Any] = Registry().with_resource(SCHEMA_ID, Resource.from_contents(schema))
    return Draft202012Validator({"$ref": SCHEMA_ID + definition}, registry=registry)


def _hexid(value: list[int]) -> str:
    return bytes(value).hex()


# ---------------------------------------------------------------------------
# Rust State v1 identity, byte-compatible with State::id() in aggregation/mod.rs


def rust_state(model: int, sequence: int = 0) -> dict[str, Any]:
    """The field order and values of Rust `State::new(model)` with a given sequence."""
    return {
        "version": 1,
        "sequence": sequence,
        "model": model,
        "optimizer": "sgd-rne-v1",
        "momentum": None,
        "error_feedback": None,
        "preprocessing": list(V1_CONSTANTS["preprocessing"]),
        "initialization": list(V1_CONSTANTS["initialization"]),
        "local_steps": 1,
        "policy": list(V1_CONSTANTS["policy"]),
        "value_kind": "full-state",
    }


def rust_state_id(state: dict[str, Any]) -> str:
    """SHA-256("complete-state-v1" || 0x00 || serde_json compact bytes), as in Rust `hash`."""
    if (
        list(state) != list(rust_state(0))
        or state["version"] != 1
        or type(state["sequence"]) is not int
        or not 0 <= state["sequence"] <= 1000
        or type(state["model"]) is not int
        or not -80 <= state["model"] <= 80
        or state["optimizer"] != "sgd-rne-v1"
        or state["momentum"] is not None
        or state["error_feedback"] is not None
        or state["local_steps"] != 1
        or state["value_kind"] != "full-state"
        or any(
            len(state[k]) != 32 or any(type(b) is not int or not 0 <= b <= 255 for b in state[k])
            for k in V1_CONSTANTS
        )
    ):
        raise ValueError("unsupported-complete-state")
    body = json.dumps(state, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(b"complete-state-v1\0" + body).hexdigest()


# ---------------------------------------------------------------------------
# Hiding snapshot commitments


def new_salt() -> bytes:
    return secrets.token_bytes(32)


def snapshot_commitment(snapshot_identity: str, salt: bytes) -> str:
    """Salted SHA-256 commitment; hiding only while the 32-byte salt stays with the client."""
    if len(salt) != 32 or len(snapshot_identity) != 64:
        raise ValueError("data-binding-encoding")
    return hashlib.sha256(COMMITMENT_DOMAIN + salt + bytes.fromhex(snapshot_identity)).hexdigest()


def open_commitment(commitment: str, snapshot_identity: str, salt: bytes) -> None:
    if not hmac.compare_digest(snapshot_commitment(snapshot_identity, salt), commitment):
        raise ValueError("data-binding-mismatch")


# ---------------------------------------------------------------------------
# Binding


def make_binding(
    snapshots: list[dict[str, Any]],
    salts: list[bytes],
    policy: Policy,
    consent_policy: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Build a binding with the State's declared encoding version.

    A v2 identity ties the binding to the state and its pinned consent policy.
    The per-client commitments, schema and actual preprocessing DAG still require
    matching proved fields before the receipt can attest them.
    """
    if len(snapshots) != 3 or len(salts) != 3:
        raise ValueError("data-binding-encoding")
    schema_digests = {s["manifest"]["schema_digest"] for s in snapshots}
    preprocessing_digests = {s["manifest"]["preprocessing_digest"] for s in snapshots}
    policy_ids = {s["manifest"]["policy_digest"] for s in snapshots}
    if (
        len(schema_digests) != 1
        or len(preprocessing_digests) != 1
        or policy_ids != {policy.identity}
        or preprocessing_digests != {digest("dag", policy.dag)}
    ):
        raise ValueError("data-binding-mismatch")
    consent_digest = policy_digest(consent_policy)
    if state.get("version") == 2:
        model_state_id = state_v2_id(state)
        if (
            _hexid(state["policy"]) != consent_digest
            or policy_version_for_digest(consent_digest) is None
        ):
            raise ValueError("data-binding-mismatch")
    else:
        model_state_id = rust_state_id(state)
    binding = {
        "schema_version": "data-binding-1.0.0",
        "profile_id": PROFILE_ID,
        "profile_label": "pilot-a1",
        "commitment_scheme": "sha256-salted-snapshot-v1",
        "clients": [
            {"index": i + 1, "snapshot_commitment": snapshot_commitment(s["identity"], salt)}
            for i, (s, salt) in enumerate(zip(snapshots, salts, strict=True))
        ],
        "schema_digest": schema_digests.pop(),
        "preprocessing_digest": preprocessing_digests.pop(),
        "consent_policy_digest": consent_digest,
        "model_state_id": model_state_id,
    }
    validate_binding(binding)
    return binding


def _keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(k) for k in value] + [k for v in value.values() for k in _keys(v)]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


def validate_binding(binding: Any, unsalted: frozenset[str] = frozenset()) -> None:
    """Reject unsalted partition/snapshot digests first, then anything off-schema."""
    if any("partition" in key for key in _keys(binding)):
        raise ValueError("unsalted-partition-digest")
    if isinstance(binding, dict) and any(
        isinstance(c, dict) and c.get("snapshot_commitment") in unsalted
        for c in binding.get("clients", [])
    ):
        raise ValueError("unsalted-partition-digest")
    if not _validator("").is_valid(binding):
        raise ValueError("data-binding-encoding")
    if [c["index"] for c in binding["clients"]] != [1, 2, 3]:
        raise ValueError("data-binding-encoding")


def binding_digest(binding: dict[str, Any]) -> str:
    validate_binding(binding)
    return digest("data-binding", binding)


def bound_context_id(context_id: str, binding: dict[str, Any]) -> str:
    """Identity of (proved context, binding). Changes with any binding field."""
    return digest("bound-context", [context_id, binding_digest(binding)])


def wrap(binding: dict[str, Any], context_id: str, state: dict[str, Any]) -> dict[str, Any]:
    if binding["model_state_id"] != rust_state_id(state):
        raise ValueError("data-binding-mismatch")
    wrapper = {
        "schema_version": "data-binding-wrapper-1.0.0",
        "context_id": context_id,
        "state_id": rust_state_id(state),
        "proved_state_constants": {k: _hexid(state[k]) for k in V1_CONSTANTS},
        "binding": binding,
        "binding_digest": binding_digest(binding),
        "bound_context_id": bound_context_id(context_id, binding),
        "deviation": DEVIATION,
    }
    if not _validator("#/$defs/wrapper").is_valid(wrapper):
        raise ValueError("data-binding-encoding")
    return wrapper


def check_wrapper(
    wrapper: dict[str, Any] | None,
    expected: dict[str, Any],
    context_id: str,
    state: dict[str, Any],
) -> str:
    """Accept only a wrapper whose binding equals the round's expected binding exactly."""
    if wrapper is None:
        raise ValueError("data-binding-missing")
    if not _validator("#/$defs/wrapper").is_valid(wrapper):
        raise ValueError("data-binding-encoding")
    validate_binding(wrapper["binding"])
    constants = {k: _hexid(v) for k, v in V1_CONSTANTS.items()}
    if (
        wrapper["context_id"] != context_id
        or wrapper["state_id"] != rust_state_id(state)
        or expected["model_state_id"] != wrapper["state_id"]
        or wrapper["proved_state_constants"] != constants
        or {k: _hexid(state[k]) for k in V1_CONSTANTS} != constants
        or wrapper["binding"] != expected
        or wrapper["binding_digest"] != binding_digest(expected)
        or wrapper["bound_context_id"] != bound_context_id(context_id, expected)
        or wrapper["deviation"] != DEVIATION
    ):
        raise ValueError("data-binding-mismatch")
    return str(wrapper["bound_context_id"])


# ---------------------------------------------------------------------------
# Change rule between rounds

FIXED_FIELDS = ("schema_digest", "preprocessing_digest", "consent_policy_digest")


class BindingLedger:
    """Python stand-in for the ledger genesis binding, extended with the fixed data fields.

    Mirrors Rust `ledger-authority-v1` (authority, issuer, genesis state ID) and adds the
    schema, preprocessing and consent-policy digests. Those three are fixed for a ledger:
    changing any of them needs a new ledger (new genesis). Snapshot commitments and the
    model state ID are per round.
    """

    def __init__(
        self,
        path: Path,
        authority: str,
        issuer: str,
        genesis: dict[str, Any],
        binding: dict[str, Any],
    ) -> None:
        validate_binding(binding)
        self.fixed = {k: binding[k] for k in FIXED_FIELDS}
        value = digest(
            "ledger-data-binding",
            {
                "authority": authority,
                "issuer": issuer,
                "genesis_state_id": rust_state_id(genesis),
                **self.fixed,
            },
        )
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"binding": value}) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        stored = json.loads(path.read_text(encoding="utf-8"))
        if not hmac.compare_digest(str(stored.get("binding")), value):
            raise ValueError("wrong-ledger-authority-or-genesis")
        self.path = path

    def begin(self, wrapper: dict[str, Any] | None, context_id: str, state: dict[str, Any]) -> str:
        if wrapper is None:
            raise ValueError("data-binding-missing")
        binding = wrapper.get("binding")
        if not isinstance(binding, dict):
            raise ValueError("data-binding-encoding")
        validate_binding(binding)
        if {k: binding[k] for k in FIXED_FIELDS} != self.fixed:
            raise ValueError("data-binding-mismatch")
        return check_wrapper(wrapper, binding, context_id, state)
