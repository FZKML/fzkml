"""Independent Python model of Rust Context/State v2 `State::id()` (OS-27 #215, OS-05 #193).

Written from `docs/OS-27-CONTEXT-STATE-V2.md` and the JSON registries, not by porting the
Rust code: it recomputes `hash("complete-state-v2", State)` = SHA-256(domain || 0x00 ||
serde_json compact bytes) and the three data-binding digests v2 puts in `State`
(`preprocessing`, `policy`, `snapshot`). `tests/test_state_v2.py` pins it against known
answers printed by the Rust code of PR #244.

`binding_report` then compares a `data-binding-1.0.0` binding (`data_binding.py`) with what
a v2 `State` actually binds, field by field. Synthetic declarations stay labelled as such:
the v2 `preprocessing` and `snapshot` values name the public synthetic fixture, not data.
Research code; reference calculation only, not integrated enforcement or review.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "specs/models/model-registry-v1.json"
HISTORY_PATH = ROOT / "specs/policy/consent-policy-history.json"
STATE_VERSION = 2
PARENT_RANGE = (-32, 32)
FIELDS = (
    "version",
    "sequence",
    "model_id",
    "model_version",
    "model",
    "optimizer",
    "momentum",
    "error_feedback",
    "preprocessing",
    "initialization",
    "local_steps",
    "policy",
    "snapshot",
    "value_kind",
)
DIGEST_FIELDS = ("preprocessing", "initialization", "policy", "snapshot")
SYNTHETIC_PREPROCESSING = (
    "pilot-a1-synthetic-preprocessing-v1",
    "identity: the public synthetic fixture values enter the local step unchanged",
)
SYNTHETIC_SNAPSHOT = ("pilot-a1-synthetic-snapshot-v1", [[16, 16], [-8, -16], [24, 8]])


def compact(value: Any) -> bytes:
    """serde_json::to_vec of the same value: no whitespace, field order kept, UTF-8."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def rust_hash(domain: str, value: Any) -> bytes:
    """Rust `aggregation::hash`: SHA-256(domain || 0x00 || compact JSON)."""
    return hashlib.sha256(domain.encode() + b"\0" + compact(value)).digest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def registered_models(path: Path = REGISTRY_PATH) -> list[dict[str, Any]]:
    """Registry rows whose optimizer is registered, with the initialization digest as bytes."""
    registry = _read(path)
    optimizers = {o["id"] for o in registry["optimizers"]}
    rows = []
    for row in registry["models"]:
        if row.get("optimizer") in optimizers:
            prefix, _, hexdigest = row["initialization_digest"].partition(":")
            if prefix != "sha256" or len(hexdigest) != 64:
                raise ValueError("unregistered-model")
            rows.append({**row, "initialization": bytes.fromhex(hexdigest)})
    return rows


def latest_policy_digest(path: Path = HISTORY_PATH) -> tuple[str, bytes]:
    """(version, digest) of the highest pinned consent-policy version."""
    versions: dict[str, str] = _read(path)["versions"]
    version = max(versions, key=lambda v: tuple(int(p) for p in v.split(".")))
    return version, bytes.fromhex(versions[version])


def policy_version_for_digest(digest: str, path: Path = HISTORY_PATH) -> str | None:
    """Resolve a historical consent policy by its exact pinned digest."""
    versions: dict[str, str] = _read(path)["versions"]
    return next((version for version, pinned in versions.items() if pinned == digest), None)


def synthetic_fixture_digests() -> tuple[bytes, bytes]:
    """The declared synthetic preprocessing and snapshot digests (public fixture only)."""
    return rust_hash(*SYNTHETIC_PREPROCESSING), rust_hash(*SYNTHETIC_SNAPSHOT)


def state(
    model: int,
    *,
    model_id: str = "pilot-a1-scalar",
    model_version: str = "1",
    sequence: int = 0,
    preprocessing: bytes | None = None,
    policy: bytes | None = None,
    snapshot: bytes | None = None,
) -> dict[str, Any]:
    """A v2 State in Rust field order; the defaults are those of Rust `State::new(model)`."""
    row = next(
        (
            r
            for r in registered_models()
            if (r["model_id"], r["version"]) == (model_id, model_version)
        ),
        None,
    )
    if row is None:
        raise ValueError("unregistered-model")
    fixture_pre, fixture_snap = synthetic_fixture_digests()
    values = {
        "version": STATE_VERSION,
        "sequence": sequence,
        "model_id": row["model_id"],
        "model_version": row["version"],
        "model": model,
        "optimizer": row["optimizer"],
        "momentum": None,
        "error_feedback": None,
        "preprocessing": preprocessing or fixture_pre,
        "initialization": row["initialization"],
        "local_steps": 1,
        "policy": policy or latest_policy_digest()[1],
        "snapshot": snapshot or fixture_snap,
        "value_kind": "full-state",
    }
    return {k: list(v) if k in DIGEST_FIELDS else v for k, v in values.items()}


def validate(value: dict[str, Any]) -> None:
    """Rust `State::validate` and `registered_model`, with the same rejection codes."""
    if list(value) != list(FIELDS):
        raise ValueError("unsupported-complete-state")
    for key in DIGEST_FIELDS:
        digest = value[key]
        if (
            not isinstance(digest, list)
            or len(digest) != 32
            or any(type(b) is not int or not 0 <= b <= 255 for b in digest)
        ):
            raise ValueError("unsupported-complete-state")
    if not (
        value["version"] == STATE_VERSION
        and type(value["sequence"]) is int
        and 0 <= value["sequence"] <= 1000
        and type(value["model"]) is int
        and PARENT_RANGE[0] <= value["model"] <= PARENT_RANGE[1]
        and value["optimizer"] == "sgd-rne-v1"
        and value["momentum"] is None
        and value["error_feedback"] is None
        and value["local_steps"] == 1
        and value["value_kind"] == "full-state"
    ):
        raise ValueError("unsupported-complete-state")
    row = next(
        (
            r
            for r in registered_models()
            if (r["model_id"], r["version"]) == (value["model_id"], value["model_version"])
        ),
        None,
    )
    if row is None or row["optimizer"] != value["optimizer"]:
        raise ValueError("unregistered-model")
    if bytes(value["initialization"]) != row["initialization"]:
        raise ValueError("initialization-digest-mismatch")


def state_id(value: dict[str, Any]) -> str:
    """Rust `State::id()`: validate, then `hash("complete-state-v2", State)`."""
    validate(value)
    return rust_hash("complete-state-v2", value).hex()


CONTEXT_FIELDS = (
    "version",
    "profile_digest",
    "relation_id",
    "key_epoch",
    "session",
    "round",
    "parent",
    "clients",
    "weights",
    "recipients",
    "recipient_encryption_keys",
    "issuer",
    "authority",
    "proof_key",
    "dimensions",
    "encoding",
    "max_corrupt_recipients",
    "max_unavailable_recipients",
    "max_contributions_per_entity",
    "supersedes",
    "expires_at",
    "parent_release",
)


def context_id(context: dict[str, Any]) -> str:
    """`hash("aggregation-context-v2", Context)` with fields put in Rust struct order.

    Checks only what this model needs (field set, parent State, round = parent sequence,
    parent_release null exactly for a sequence-0 parent); the profile, relation, key and
    roster checks of Rust `Context::validate` are not repeated here.
    """
    if set(context) != set(CONTEXT_FIELDS) or context["version"] != 2:
        raise ValueError("unsupported-aggregation-model")
    parent = context["parent"]
    state_id(parent)
    if context["round"] != parent["sequence"]:
        raise ValueError("unsupported-aggregation-model")
    if (context["parent_release"] is None) != (parent["sequence"] == 0):
        raise ValueError("parent-release-mismatch")
    ordered = {
        k: ({f: parent[f] for f in FIELDS} if k == "parent" else context[k]) for k in CONTEXT_FIELDS
    }
    return rust_hash("aggregation-context-v2", ordered).hex()


# ---------------------------------------------------------------------------
# What a v2 State binds of a data-binding-1.0.0 binding (#193)

VERIFIED = "bound-in-proved-state"
SYNTHETIC = "synthetic-declaration-in-proved-state"
ABSENT = "not-in-proved-state"
DIFFERENT = "different-construction"


def binding_report(binding: dict[str, Any], parent: dict[str, Any]) -> list[dict[str, str]]:
    """One row per OS-05 binding item: what the v2 `parent` State binds of `binding`.

    `binding` is a `data-binding-1.0.0` document (`data_binding.make_binding`); `parent` a
    v2 State. A row is `bound-in-proved-state` only if the State holds a value recomputed
    here from the same source; synthetic fixture digests are reported as such.
    """
    validate(parent)
    fixture_pre, fixture_snap = synthetic_fixture_digests()
    policy = bytes(parent["policy"]).hex()
    version = policy_version_for_digest(policy)
    rows = [
        {
            "item": "snapshot_commitment (per client, hiding)",
            "binding": ",".join(c["snapshot_commitment"][:16] for c in binding["clients"]),
            "state_field": "snapshot",
            "status": SYNTHETIC if bytes(parent["snapshot"]) == fixture_snap else DIFFERENT,
            "note": "State.snapshot is one public SHA-256 of the fixture plaintext, not three "
            "salted client commitments; a public digest of real data would not hide it.",
        },
        {
            "item": "schema_digest",
            "binding": binding["schema_digest"],
            "state_field": "-",
            "status": ABSENT,
            "note": "No State or Context field holds a schema digest.",
        },
        {
            "item": "preprocessing_digest",
            "binding": binding["preprocessing_digest"],
            "state_field": "preprocessing",
            "status": SYNTHETIC
            if bytes(parent["preprocessing"]) == fixture_pre
            else (
                VERIFIED
                if bytes(parent["preprocessing"]).hex() == binding["preprocessing_digest"]
                else DIFFERENT
            ),
            "note": "The data_lineage DAG digest (domain FZK-S02-DATA-01) and the v2 fixture "
            "digest (domain pilot-a1-synthetic-preprocessing-v1) are different constructions.",
        },
        {
            "item": "consent_policy_digest",
            "binding": binding["consent_policy_digest"],
            "state_field": "policy",
            "status": VERIFIED
            if policy == binding["consent_policy_digest"] and version is not None
            else DIFFERENT,
            "note": f"State policy history match: {version or 'no pinned version'}.",
        },
        {
            "item": "model_state_id",
            "binding": binding["model_state_id"],
            "state_field": "(whole State)",
            "status": VERIFIED if binding["model_state_id"] == state_id(parent) else DIFFERENT,
            "note": "The binding builder selects the state ID from the declared encoding version.",
        },
    ]
    return rows
