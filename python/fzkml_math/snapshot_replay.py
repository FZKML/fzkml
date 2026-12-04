"""Deterministic snapshot/correction contract for the trusted PR132 Python reference."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .data_lineage import ORGS, Policy, Row, digest, partition, snapshot, verify_snapshot
from .streaming_data import Stream

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path("tests/vectors/synthetic/snapshot-stream-replay-v1.json")
FIXTURE_SCHEMA = Path("schemas/s02-snapshot-replay-1.0.0.json")
RESULT_SCHEMA = Path("schemas/s02-snapshot-replay-result-1.0.0.json")
REFERENCE_FILES = (
    "python/fzkml_math/data_lineage.py",
    "python/fzkml_math/streaming_data.py",
    "src/fzkml_transcript/ledger.py",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def event(
    row: Row, *, version: int = 1, previous: str | None = None, operation: str = "upsert"
) -> dict[str, Any]:
    return {
        "id": row.id,
        "version": version,
        "previous": previous,
        "operation": operation,
        "row": asdict(row),
        "arrival_time": 20,
    }


def seed_fixture() -> dict[str, Any]:
    """Original literal inputs; no manuscript or Rust values supplied to the oracle."""
    a = Row("synthetic:e0", "synthetic:p0", ORGS[0], 2, 1, 1, "cm", "train")
    b = Row("synthetic:e1", "synthetic:p1", ORGS[1], 5, 2, 1, "cm", "train")
    c = Row("synthetic:e2", "synthetic:p2", ORGS[2], 4, 3, 1, "cm", "train")
    events = {"a1": event(a), "b1": event(b), "c1": event(c)}
    events["a2"] = event(
        replace(a, value=4), version=2, previous=digest("versioned-event", events["a1"])
    )
    events["b2-delete"] = event(
        b, version=2, previous=digest("versioned-event", events["b1"]), operation="tombstone"
    )
    events["a2-conflict"] = copy.deepcopy(events["a2"])
    events["a2-conflict"]["row"]["value"] = 5
    policy = Policy()
    parts = tuple(
        partition(tuple(r for r in (a, b) if r.org == o), o, "source-stream-1") for o in ORGS
    )
    initial = snapshot(parts, policy)

    def ingest(name: str, error: str | None = None) -> dict[str, Any]:
        return {
            "op": "ingest",
            "event": name,
            "allow_closed_revision": True,
            **({"expect_error": error} if error else {}),
        }

    def advance(n: int) -> dict[str, Any]:
        return {
            "op": "advance_release",
            "watermark": 12 if n == 4 else 10,
            "parent": "head",
            "release_id": f"synthetic:replay-{n}",
        }

    negatives = [
        ingest("a2-conflict", "changed-event-without-new-version"),
        {
            "op": "reserve",
            "snapshot": "head",
            "release_id": "synthetic:double",
            "expect_error": "snapshot-already-has-an-authorized-release-slot",
        },
        {
            "op": "advance_release",
            "watermark": 12,
            "parent": "initial",
            "release_id": "synthetic:stale",
            "expect_error": "stale-parent-or-watermark-rollback",
        },
        {"op": "restart"},
        {"op": "redeliver", "release_id": "synthetic:replay-1"},
    ]
    canonical = [
        advance(1),
        ingest("c1"),
        advance(2),
        ingest("a2"),
        advance(3),
        ingest("b2-delete"),
        advance(4),
    ]
    retries = [
        advance(1),
        ingest("c1"),
        ingest("c1"),
        advance(2),
        ingest("a2"),
        ingest("a2"),
        advance(3),
        ingest("b2-delete"),
        advance(4),
    ]
    reordered = [
        advance(1),
        ingest("a2"),
        advance(2),
        ingest("c1"),
        advance(3),
        ingest("b2-delete"),
        advance(4),
    ]
    cases = []
    for name, bootstrap, prefix, ops in (
        ("canonical", ["a1", "b1"], [], canonical),
        ("transport-retries", ["a1", "b1"], [], retries),
        ("reordered-bootstrap", ["b1", "a1"], [ingest("a2", "missing-event-parent")], canonical),
        ("correction-before-late-arrival", ["a1", "b1"], [], reordered),
    ):
        cases.append(
            {
                "id": name,
                "before_bootstrap": prefix,
                "bootstrap": bootstrap,
                "operations": ops + negatives,
                "expected": {},
            }
        )
    return {
        "schema_version": "s02-snapshot-replay-1.0.0",
        "provenance": "original-public-synthetic; not book-derived",
        "logical_clock_tick": 20,
        "reference": {
            "pr": 132,
            "head": "026e03597a0fb69296ed9c15599168d5581a4079",
            "files": {p: sha(ROOT / p) for p in REFERENCE_FILES},
        },
        "initial": {"policy": asdict(policy), "parts": parts, "snapshot": initial},
        "events": events,
        "cases": cases,
    }


def verify_initial(fixture: dict[str, Any]) -> None:
    if [c["id"] for c in fixture["cases"]] != [
        "canonical",
        "transport-retries",
        "reordered-bootstrap",
        "correction-before-late-arrival",
    ]:
        raise ValueError("unsupported-case-inventory-or-order")
    initial = fixture["initial"]
    p = initial["policy"]
    policy = Policy(
        **(p | {"holdout": tuple(p["holdout"]), "organizations": tuple(p["organizations"])})
    )
    parts = tuple(initial["parts"])
    verify_snapshot(
        initial["snapshot"], parts, policy, {part["organization"]: part["digest"] for part in parts}
    )
    expected_rows = sorted((row for part in parts for row in part["rows"]), key=lambda r: r["id"])
    bootstrap = sorted((fixture["events"][e]["row"] for e in ("a1", "b1")), key=lambda r: r["id"])
    if expected_rows != bootstrap or policy != Policy():
        raise ValueError("bootstrap-does-not-materialize-immutable-snapshot")
    for name, value in fixture["reference"]["files"].items():
        if name not in REFERENCE_FILES or sha(ROOT / name) != value:
            raise ValueError("PR132-reference-code-drift")
    if set(fixture["reference"]["files"]) != set(REFERENCE_FILES):
        raise ValueError("reference-inventory-drift")


def replay_case(fixture: dict[str, Any], case: dict[str, Any], path: Path) -> dict[str, Any]:
    stream = Stream(path, create=True)
    outcomes: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    redeliveries: list[dict[str, Any]] = []
    releases: dict[str, dict[str, Any]] = {}
    initial_head: str | None = None
    try:
        actions = (
            case["before_bootstrap"]
            + [
                {"op": "ingest", "event": e, "allow_closed_revision": False}
                for e in case["bootstrap"]
            ]
            + case["operations"]
        )
        for i, action in enumerate(actions):
            before = stream.status()
            outcome: dict[str, Any] = {"index": i, "op": action["op"]}
            if "event" in action:
                outcome["event"] = action["event"]
            try:
                match action["op"]:
                    case "ingest":
                        outcome["result"] = stream.ingest(
                            fixture["events"][action["event"]],
                            allow_closed_revision=action["allow_closed_revision"],
                        )
                    case "advance_release":
                        parent = before["head"] if action["parent"] == "head" else initial_head
                        payload = stream.advance(action["watermark"], expected_parent=str(parent))
                        stored = stream.db.execute(
                            "SELECT manifest FROM snapshots WHERE id=?", (payload["snapshot"],)
                        ).fetchone()
                        manifest = json.loads(stored[0])
                        if initial_head is None:
                            initial_head = payload["snapshot"]
                            if (
                                manifest["source_snapshot"]
                                != fixture["initial"]["snapshot"]["identity"]
                            ):
                                raise ValueError("initial-snapshot-binding-mismatch")
                        stream.reserve(action["release_id"], payload["snapshot"])
                        observed = stream.recover_release(action["release_id"])
                        releases[action["release_id"]] = observed
                        snapshots.append(
                            {
                                "release_id": action["release_id"],
                                "source_snapshot": manifest["source_snapshot"],
                                "active_versions": manifest["active_versions"],
                                "window": manifest["event_time_window"],
                                "watermark_lag_ticks": fixture["logical_clock_tick"]
                                - action["watermark"],
                                "payload": observed,
                            }
                        )
                        outcome["result"] = payload["snapshot"]
                    case "reserve":
                        stream.reserve(action["release_id"], before["head"])
                        outcome["result"] = "reserved"
                    case "redeliver":
                        release = releases[action["release_id"]]
                        stream.reserve(action["release_id"], release["snapshot"])
                        observed = stream.recover_release(action["release_id"])
                        if observed != release or before != stream.status():
                            raise ValueError("redelivery-changed-state-or-cached-payload")
                        redeliveries.append(observed)
                        outcome["result"] = "identical-cached-payload-no-new-observation"
                    case "restart":
                        stream.close()
                        stream = Stream(path, expected_head=before["head"])
                        if before != stream.status():
                            raise ValueError("restart-state-drift")
                        outcome["result"] = "same-head-roster-lineage-observer-history"
                    case _:
                        raise ValueError("unsupported-replay-operation")
            except ValueError as error:
                if action.get("expect_error") != str(error):
                    raise
                if stream.status() != before:
                    raise ValueError("rejected-action-changed-state") from error
                outcome.update(error=str(error), state_unchanged=True)
            else:
                if "expect_error" in action:
                    raise ValueError("expected-rejection-was-accepted")
            outcome["accepted_event_versions"] = stream.status()["accepted_event_versions"]
            outcome["observer_events"] = stream.status()["observer_ledger"]["events"]
            outcomes.append(outcome)
        return {
            "id": case["id"],
            "outcomes": outcomes,
            "snapshots": snapshots,
            "redeliveries": redeliveries,
            "final": stream.status(),
            "correction_delay_ticks": fixture["events"]["a2"]["arrival_time"]
            - fixture["events"]["a2"]["row"]["time"],
        }
    finally:
        stream.close()


def replay(fixture: dict[str, Any], *, check_expected: bool = True) -> list[dict[str, Any]]:
    verify_initial(fixture)
    original = digest("replay-fixture-input", fixture)
    result = []
    with tempfile.TemporaryDirectory(prefix="fzkml-s02-replay-") as tmp:
        for i, case in enumerate(fixture["cases"]):
            observed = replay_case(fixture, case, Path(tmp) / f"case-{i}.sqlite")
            if check_expected and observed != case["expected"]:
                raise ValueError("replay-golden-mismatch:" + case["id"])
            result.append(observed)
    if digest("replay-fixture-input", fixture) != original:
        raise ValueError("immutable-input-was-modified")
    return result


def load_fixture(path: Path) -> dict[str, Any]:
    if path.is_symlink() or path.stat().st_size > 300_000:
        raise ValueError("bounded-regular-fixture-required")
    fixture: dict[str, Any] = json.loads(path.read_bytes())
    Draft202012Validator(json.loads((ROOT / FIXTURE_SCHEMA).read_text())).validate(fixture)
    return fixture
