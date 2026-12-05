"""Pilot-readiness checklist validator (OS-25, #213).

A complete checklist is an administrative record, not a security or privacy finding.
The validator fails while any entry is empty or says TBD, so the checked-in
template fails until the maintainer completes and signs it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

OPERATOR_RULE = (
    "Local synthetic round: roles may be co-located on one host and no independence is "
    "claimed. Any multi-institution run: three distinct operators, none of which operates "
    "a training client or the coordinator. A recipient is always a separate role with its "
    "own key and is never identified with a training client."
)
COST_ROWS = ("client", "recipient", "verifier", "proof_generation")
COST_FIELDS = {"wall_seconds", "peak_rss_bytes", "repetitions", "record"}
KINDS = {"local-synthetic", "multi-institution"}
PLACEHOLDER = re.compile(r"^\s*(tbd|todo|tba|n/?a|\?+|unknown|pending|-)\s*$", re.IGNORECASE)
FIELDS = {
    "version",
    "id",
    "kind",
    "operator_rule",
    "institutions",
    "data",
    "review",
    "profile",
    "threat_model",
    "incident",
    "resource_baseline",
    "rollback_plan",
    "operators",
    "coordinator",
    "training_clients",
    "recipients",
    "signature",
}


class ReadinessError(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ReadinessError(message)


def walk(value: Any, path: str = "$") -> None:
    """Every leaf must be present, non-empty and not a placeholder."""
    if isinstance(value, dict):
        require(bool(value), "pilot-readiness-entry-empty-or-tbd: " + path)
        for key, item in value.items():
            walk(item, f"{path}.{key}")
    elif isinstance(value, list):
        require(bool(value), "pilot-readiness-entry-empty-or-tbd: " + path)
        for index, item in enumerate(value):
            walk(item, f"{path}[{index}]")
    elif isinstance(value, str):
        require(
            bool(value.strip()) and not PLACEHOLDER.match(value),
            "pilot-readiness-entry-empty-or-tbd: " + path,
        )
    else:
        require(
            value is not None and not isinstance(value, bool) and isinstance(value, int | float),
            "pilot-readiness-entry-empty-or-tbd: " + path,
        )


def registered_profiles(root: Path) -> set[str]:
    registry = json.loads((root / "specifications/protocol-v1.json").read_text(encoding="utf-8"))
    return {profile["id"] for profile in registry["profiles"]}


def check_costs(baseline: Any) -> None:
    require(
        isinstance(baseline, dict) and set(baseline) == set(COST_ROWS),
        "scale-claim-without-separate-cost-rows",
    )
    for row in COST_ROWS:
        record = baseline[row]
        require(
            isinstance(record, dict) and set(record) == COST_FIELDS,
            "scale-claim-without-separate-cost-rows: " + row,
        )
        require(
            type(record["repetitions"]) is int and record["repetitions"] >= 3,
            "cost-row-needs-three-repetitions: " + row,
        )
        for field in ("wall_seconds", "peak_rss_bytes"):
            require(
                isinstance(record[field], int | float)
                and not isinstance(record[field], bool)
                and record[field] > 0,
                f"cost-row-not-measured: {row}.{field}",
            )


def check_roles(record: dict[str, Any]) -> None:
    operators = {op["id"] for op in record["operators"]}
    clients = record["training_clients"]
    recipients = record["recipients"]
    coordinator = record["coordinator"]["operator"]
    for role in [*clients, *recipients, record["coordinator"]]:
        require(role["operator"] in operators, "role-operator-not-listed: " + role["operator"])
    client_ids = {c["id"] for c in clients}
    client_keys = {c["key"] for c in clients}
    recipient_keys = [r["key"] for r in recipients]
    for recipient in recipients:
        require(
            recipient["id"] not in client_ids and recipient["key"] not in client_keys,
            "recipient-listed-as-training-client: " + recipient["id"],
        )
    require(len(set(recipient_keys)) == len(recipient_keys), "recipient-key-shared")
    require(len(recipients) == 3, "pilot-a1-requires-three-recipients")
    if record["kind"] == "multi-institution":
        recipient_ops = [r["operator"] for r in recipients]
        client_ops = {c["operator"] for c in clients}
        require(
            len(set(recipient_ops)) == 3 and not set(recipient_ops) & (client_ops | {coordinator}),
            "multi-institution-recipient-operated-by-client-or-coordinator-operator",
        )


def check_threat_model(record: dict[str, Any], root: Path) -> None:
    # `source` is "<profile file>#<JSON pointer>", e.g.
    # specs/profiles/pilot-a1.json#/privacy/aggregate_privacy: the checklist copies the
    # sentence at that pointer verbatim, so it can state nothing stronger than the
    # profile. Without a pointer the profile's top-level `threat_model` field is used.
    source = record["threat_model"]["source"]
    file, _, pointer = source.partition("#")
    relative = Path(file)
    require(not relative.is_absolute() and ".." not in relative.parts, "threat-model-source-path")
    path = root / relative
    require(path.is_file(), "threat-model-source-missing: " + source)
    profile = json.loads(path.read_text(encoding="utf-8"))
    require(
        profile.get("registry_profile") == record["profile"]["id"],
        "threat-model-source-profile-differs",
    )
    stated: Any = profile
    for part in (pointer or "/threat_model").split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        require(
            isinstance(stated, dict) and key in stated, "threat-model-source-missing: " + source
        )
        stated = stated[key]
    require(
        isinstance(stated, str) and record["threat_model"]["statement"] == stated,
        "threat-model-not-copied-from-profile",
    )


# Who supplies each top-level entry, and which recorded decision it waits for. Only the
# maintainer can fill these; the status report names them, it never fills them.
BLOCKED_BY = {
    "kind": "maintainer: local-synthetic or multi-institution run (#213)",
    "institutions": "maintainer: named institutions and signed authorization (#213)",
    "data": "maintainer: data rights and release audience; retention and rights owner (DEC-9 "
    "remainder, OS-08 #196)",
    "review": "maintainer: independent reviewer and reviewed commit (DEC-10, #107)",
    "incident": "maintainer: incident owner and contact (DEC-5); route (OS-36 #237)",
    "resource_baseline": "S04: measured cost rows (OS-30 #236)",
    "threat_model": "S04: copied verbatim from the profile file",
    "rollback_plan": "maintainer with S03: rollback plan (#213)",
    "operators": "maintainer: operator roster (DEC-6)",
    "coordinator": "maintainer: coordinator operator (DEC-6)",
    "training_clients": "maintainer: training-client roster (#213)",
    "recipients": "maintainer: recipient operators and keys (DEC-6)",
    "signature": "maintainer: signs last, after every other entry (#213)",
}


def missing_entries(value: Any, path: str = "$") -> list[str]:
    """Every empty or placeholder leaf, by JSON path: what `walk` would reject, all at once."""
    if isinstance(value, dict):
        if not value:
            return [path]
        return [m for key, item in value.items() for m in missing_entries(item, f"{path}.{key}")]
    if isinstance(value, list):
        if not value:
            return [path]
        return [m for i, item in enumerate(value) for m in missing_entries(item, f"{path}[{i}]")]
    try:
        walk(value, path)
    except ReadinessError:
        return [path]
    return []


def readiness_status(record: Any, root: Path) -> dict[str, Any]:
    """A truthful progress report on the checklist: never says ready unless it validates.

    `filled` and `missing` are top-level entries; each missing entry names who supplies it.
    `errors` lists rule failures among filled entries (cost rows, threat-model copy).
    """
    require(isinstance(record, dict) and set(record) == FIELDS, "pilot-readiness-fields")
    gaps = missing_entries(record)
    missing: dict[str, Any] = {}
    for gap in gaps:
        top = gap[2:].split(".", 1)[0].split("[", 1)[0]
        entry = missing.setdefault(
            top, {"blocked_by": BLOCKED_BY.get(top, "maintainer"), "paths": []}
        )
        entry["paths"].append(gap)
    errors: list[str] = []
    if "resource_baseline" not in missing:
        try:
            check_costs(record["resource_baseline"])
        except ReadinessError as error:
            errors.append(str(error))
    if "threat_model" not in missing and "profile" not in missing:
        try:
            check_threat_model(record, root)
        except ReadinessError as error:
            errors.append(str(error))
    complete = not gaps and not errors
    if complete:
        try:
            validate_pilot_readiness(record, root)
        except ReadinessError as error:
            errors.append(str(error))
            complete = False
    return {
        "pilot_readiness": "complete" if complete else "incomplete",
        "filled": sorted(k for k in record if k not in missing and k not in {"version", "id"}),
        "missing": missing,
        "errors": errors,
    }


def validate_pilot_readiness(record: Any, root: Path) -> dict[str, Any]:
    require(isinstance(record, dict) and set(record) == FIELDS, "pilot-readiness-fields")
    require(
        record["version"] == 1 and record["id"] == "pilot-readiness-v1", "pilot-readiness-version"
    )
    walk(record)
    require(record["kind"] in KINDS, "pilot-readiness-kind")
    require(record["operator_rule"] == OPERATOR_RULE, "operator-rule-not-quoted-verbatim")
    require(
        record["profile"]["id"] in registered_profiles(root),
        "unregistered-profile-id: " + str(record["profile"]["id"]),
    )
    check_costs(record["resource_baseline"])
    check_roles(record)
    check_threat_model(record, root)
    return {
        "pilot_readiness": "complete",
        "kind": record["kind"],
        "profile": record["profile"]["id"],
        "recipients": len(record["recipients"]),
    }
