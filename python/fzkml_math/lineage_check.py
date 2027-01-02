"""Bounded S02 lineage check: snapshot/stream replay, join fixtures and a claimed snapshot.

Trusted plaintext synthetic reference. It checks that a *claimed* snapshot identity and
stream heads are the ones the committed inputs produce, so a proof over a wrong, stale or
differently preprocessed snapshot is refused before it can be accepted. No proof, PSI or
DP mechanism is run.
"""

from __future__ import annotations

import json
import tempfile
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from .data_lineage import Policy, digest, snapshot
from .join_exhaustive import experiment as join_experiment
from .snapshot_replay import FIXTURE as REPLAY_FIXTURE
from .snapshot_replay import ROOT, load_fixture, replay, replay_case, sha

CHECK_FIXTURE = Path("tests/vectors/synthetic/s02-lineage-check-v1.json")
JOIN_FIXTURE = Path("tests/vectors/synthetic/join-exhaustive-v1.json")
RESULT_SCHEMA = Path("schemas/s02-lineage-check-result-1.0.0.json")
RETAINED_FAILURE = Path("experiments/s02-lineage-check/wrong-snapshot-result-v1.json")
CLAIMS = ("honest", "stale-head", "wrong-schema-snapshot")


def _policy(p: dict[str, Any]) -> Policy:
    values: dict[str, Any] = p | {
        "holdout": tuple(p["holdout"]),
        "organizations": tuple(p["organizations"]),
    }
    return Policy(**values)


def seed_claims() -> dict[str, Any]:
    """Derive the honest claim and the two deliberately wrong ones from the committed inputs."""
    fixture = load_fixture(ROOT / REPLAY_FIXTURE)
    initial = fixture["initial"]
    parts = tuple(initial["parts"])
    honest_heads = {case["id"]: case["expected"]["final"]["head"] for case in fixture["cases"]}
    canonical = fixture["cases"][0]
    with tempfile.TemporaryDirectory(prefix="fzkml-s02-seed-") as d:
        snapshots = replay_case(fixture, canonical, Path(d) / "s.sqlite")["snapshots"]
    stale = snapshots[-2]["payload"]["snapshot"]
    if stale == honest_heads["canonical"]:
        raise AssertionError("stale-head-must-differ")
    other_policy = Policy(schema_version="raw-row-2")
    wrong_schema = snapshot(parts, other_policy)["identity"]
    honest = {"initial_snapshot": initial["snapshot"]["identity"], "heads": honest_heads}
    return {
        "honest": honest,
        "stale-head": honest | {"heads": honest_heads | {"canonical": stale}},
        "wrong-schema-snapshot": honest | {"initial_snapshot": wrong_schema},
    }


def seed_fixture() -> dict[str, Any]:
    return {
        "schema_version": "s02-lineage-check-1.0.0",
        "provenance": "original public synthetic inputs; not manuscript or real data",
        "inputs": {
            "replay": {"path": REPLAY_FIXTURE.as_posix(), "sha256": sha(ROOT / REPLAY_FIXTURE)},
            "join": {"path": JOIN_FIXTURE.as_posix(), "sha256": sha(ROOT / JOIN_FIXTURE)},
        },
        "claims": seed_claims(),
        "expected_failures": {
            "stale-head": "claimed-stream-head-mismatch:canonical",
            "wrong-schema-snapshot": "claimed-initial-snapshot-identity-mismatch",
        },
    }


def join_checks(join_fixture: dict[str, Any]) -> dict[str, Any]:
    for name, value in join_fixture["reference_files"].items():
        if sha(ROOT / name) != value:
            raise ValueError("join-reference-code-drift")
    # The 686-state catalogs are reproduced but not pinned (as in test_s02_join_golden).
    observed = json.loads(
        json.dumps({k: v for k, v in join_experiment().items() if k != "catalogs"})
    )
    if observed != join_fixture["expected"]:
        raise ValueError("join-exhaustive-output-drift")
    multiplicity = {
        "x".join(map(str, m["rows_per_organization"])): {
            "raw": m["raw_join_multiplicity"],
            "cap": m["cap"],
            "dropped": m["discarded_join_combinations"],
            "output": m["output"],
        }
        for m in observed["multiplicity"]
    }
    if multiplicity["2x3x1"] != {"raw": 6, "cap": 2, "dropped": 4, "output": "3/4"}:
        raise ValueError("duplicate-multiplicity-not-capped-per-entity")
    if multiplicity["2x3x0"]["raw"] != 0:
        raise ValueError("missing-correspondence-joined")
    bounds = []
    for check in observed["checks"]:
        add, rep = (
            F(check["maximum_add_remove_difference"]),
            F(check["maximum_replacement_difference"]),
        )
        if add > F(check["add_remove_bound"]) or rep > F(check["replacement_bound"]):
            raise ValueError("per-entity-sensitivity-bound-exceeded")
        bounds.append(
            {
                "context": check["context"],
                "max_add_remove": str(add),
                "add_remove_bound": check["add_remove_bound"],
                "max_replacement": str(rep),
                "replacement_bound": check["replacement_bound"],
            }
        )
    rejections = observed["rejections"]
    if "same-source-row-id" not in rejections:
        raise ValueError("duplicate-source-key-accepted")
    return {
        "states_per_context": observed["universe"]["states_per_context"],
        "missing_organization_states_per_context": observed["universe"][
            "missing_organization_states_per_context"
        ],
        "multiplicity": multiplicity,
        "entity_bounds": bounds,
        "rejections": rejections,
    }


def run(fixture: dict[str, Any], claim: str) -> dict[str, Any]:
    """Return raw checks; raise ValueError at the first lineage failure."""
    if fixture.get("schema_version") != "s02-lineage-check-1.0.0" or claim not in CLAIMS:
        raise ValueError("lineage-check-fixture-or-claim")
    inputs = {}
    for name, ref in fixture["inputs"].items():
        if sha(ROOT / ref["path"]) != ref["sha256"]:
            raise ValueError(f"pinned-input-drift:{name}")
        inputs[name] = json.loads((ROOT / ref["path"]).read_text())
    outcomes = replay(load_fixture(ROOT / fixture["inputs"]["replay"]["path"]))
    checks: dict[str, Any] = {
        "replay_logical_digest": digest("snapshot-stream-replay-outcomes", outcomes),
        "replay_heads": {o["id"]: o["final"]["head"] for o in outcomes},
        "join": join_checks(inputs["join"]),
    }
    claimed = fixture["claims"][claim]
    recomputed = inputs["replay"]["initial"]
    honest_initial = snapshot(tuple(recomputed["parts"]), _policy(recomputed["policy"]))["identity"]
    checks["recomputed_initial_snapshot"] = honest_initial
    if claimed["initial_snapshot"] != honest_initial:
        raise ValueError("claimed-initial-snapshot-identity-mismatch")
    for case, head in checks["replay_heads"].items():
        if claimed["heads"].get(case) != head:
            raise ValueError(f"claimed-stream-head-mismatch:{case}")
    if set(claimed["heads"]) != set(checks["replay_heads"]):
        raise ValueError("claimed-stream-case-inventory")
    return checks
