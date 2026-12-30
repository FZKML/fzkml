"""One recorded run of the S02 data references (#20, #97-#102).

Each study repeats a reference that is already on main, measures what its issue asks for, and
executes the invalid cases. A refusal that does not happen, or happens for another reason,
fails the run. Everything is public synthetic data and plaintext arithmetic: no proof, no
private join, no differential privacy and no payment.
"""

from __future__ import annotations

import importlib
import json
import tempfile
from collections.abc import Callable
from dataclasses import asdict, replace
from fractions import Fraction as F
from pathlib import Path
from time import perf_counter
from typing import Any

from python.fzkml_math import data_lineage as dl
from python.fzkml_math import join_reference as jr
from python.fzkml_math import summary_cache as sc
from python.fzkml_math.streaming_data import Stream
from specifications.data_outcomes import reference as do

ROOT = Path(__file__).resolve().parents[2]
MODEL = sc.FeatureModel()
rf: Any = importlib.import_module("scripts.research_fixtures")  # untyped script
Call = Callable[[], Any]


def timed(call: Call, repeats: int) -> list[float]:
    """Raw wall-clock seconds of every repetition; none is dropped."""
    values = []
    for _ in range(repeats):
        start = perf_counter()
        call()
        values.append(perf_counter() - start)
    return values


def refusals(cases: dict[str, tuple[str, Call]]) -> list[dict[str, Any]]:
    rows = []
    for name, (expected, call) in cases.items():
        try:
            call()
            observed = "accepted"
        except (ValueError, FileNotFoundError) as error:
            observed = str(error) if isinstance(error, ValueError) else "missing-cache-entry"
        rows.append(
            {
                "case": name,
                "expected": expected,
                "observed": observed,
                "ok": observed == expected,
            }
        )
    return rows


def fixtures(repeats: int) -> dict[str, Any]:
    """#20: registered fixtures, and splits without shared entities or future records."""
    assets = json.loads((ROOT / "assets/manifest.json").read_text("utf-8"))["assets"]
    kinds: dict[str, int] = {}
    for asset in assets:
        kinds[asset["kind"]] = kinds.get(asset["kind"], 0) + 1
    records = rf.generate()["records"]
    train, evaluation = rf.default_entities()
    result = rf.split(records, train, evaluation)
    first = records[0]
    return {
        "measurements": {
            "assets_by_kind": kinds,
            "assets_without_every_permission": [
                a["id"] for a in assets if set(a["permissions"].values()) != {"allowed"}
            ],
            "records": len(records),
            "split": {k: len(v) for k, v in result.items()},
            "shared_entities": len(
                {r["entity_id"] for r in result["train"]}
                & {r["entity_id"] for r in result["evaluation"]}
            ),
            "latest_training_label": max(r["label_available_at"] for r in result["train"]),
            "earliest_evaluation_event": min(r["event_time"] for r in result["evaluation"]),
        },
        "raw_seconds": {"split": timed(lambda: rf.split(records, train, evaluation), repeats)},
        "refusals": refusals(
            {
                "entity in both splits": (
                    "training/evaluation entity policy overlaps",
                    lambda: rf.split(records, train | evaluation, evaluation),
                ),
                "same record twice": (
                    "duplicate record ID",
                    lambda: rf.split([*records, first], train, evaluation),
                ),
                "duplicate with another label": (
                    "inconsistent duplicate-group payload",
                    lambda: rf.split(
                        [*records, first | {"record_id": "synthetic:x", "target": 99}],
                        train,
                        evaluation,
                    ),
                ),
            }
        ),
        "not_measured": {
            "truth, consent, completeness, representativeness": "a digest binds bytes only"
        },
    }


def lineage(repeats: int) -> dict[str, Any]:
    """#97: snapshot identity, accepted records and preprocessing time."""
    parts, policy = dl.synthetic_parts(), dl.Policy()
    state = dl.snapshot(parts, policy)
    inventory = state["manifest"]["partition_inventory"]
    rows = dl.verify_partition(parts[0])
    changed = dl.partition((replace(rows[0], value=9), *rows[1:]), dl.ORGS[0])
    variants = {
        "source row": dl.snapshot((changed, *parts[1:]), policy),
        "transformation version": dl.snapshot(
            parts, replace(policy, preprocessing_version="exact-cm-mm-v2")
        ),
        "schema version": dl.snapshot(parts, replace(policy, schema_version="raw-row-2")),
        "policy version": dl.snapshot(parts, replace(policy, version="synthetic-policy-2")),
    }
    forged = dl.partition(
        tuple(replace(r, split="train") if r.split == "holdout" else r for r in rows), dl.ORGS[0]
    )
    edited = parts[0] | {"rows": [parts[0]["rows"][0] | {"value": 9}, *parts[0]["rows"][1:]]}
    no_units = json.loads(json.dumps(state))
    del no_units["manifest"]["dag"][1]
    mismatch = "snapshot-or-preprocessing-lineage-mismatch"
    return {
        "measurements": {
            "input_records": sum(len(p["rows"]) for p in parts),
            "accepted_records": state["manifest"]["selected_count"],
            "excluded_records": len(state["manifest"]["excluded"]),
            "excluded_as_future_at_cutoff_4": len(
                dl.snapshot(parts, replace(policy, cutoff=4))["manifest"]["excluded"]
            ),
            "identity": state["identity"],
            "identity_changes_with": sorted(
                k for k, v in variants.items() if v["identity"] != state["identity"]
            ),
            "claim_without_inventory": dl.verify_snapshot(state, parts, policy),
            "claim_with_inventory": dl.verify_snapshot(state, parts, policy, inventory),
        },
        "raw_seconds": {
            "preprocess": timed(lambda: dl.snapshot(parts, policy), repeats),
            "verify": timed(lambda: dl.verify_snapshot(state, parts, policy), repeats),
        },
        "refusals": refusals(
            {
                "row changed after commit": (
                    "partition-content-or-canonical-order",
                    lambda: dl.snapshot((edited, *parts[1:]), policy),
                ),
                "swapped unit": (
                    "row-unit-or-split",
                    lambda: dl.partition((replace(rows[0], unit="mm"),), dl.ORGS[0]),
                ),
                "forged split": (
                    "forged-entity-split",
                    lambda: dl.snapshot((forged, *parts[1:]), policy),
                ),
                "omitted transformation": (
                    mismatch,
                    lambda: dl.verify_snapshot(no_units, parts, policy),
                ),
                "missing source": (
                    "incomplete-approved-source-inventory",
                    lambda: dl.verify_snapshot(
                        dl.snapshot(parts[:2], policy), parts[:2], policy, inventory
                    ),
                ),
            }
        ),
        "not_measured": {"proof overhead": "no proof backend covers preprocessing"},
    }


def join(repeats: int) -> dict[str, Any]:
    """#98: accuracy, entity sensitivity, dropped rows and what each role sees."""
    policy = jr.JoinPolicy()

    def table(counts: tuple[int, int, int], entity: str = "synthetic:p0") -> tuple[dl.Row, ...]:
        return tuple(
            dl.Row(f"synthetic:{o[-1]}{n}", entity, o, 1, 1, 0, "cm", "train")
            for o, count in zip(dl.ORGS, counts, strict=True)
            for n in range(count)
        )

    def run(rows: tuple[dl.Row, ...], recipient: str = policy.recipient) -> dict[str, Any]:
        return jr.authorized_join(rows, policy, recipient=recipient, purpose=policy.purpose)

    cases = {}
    for name, counts in {
        "one row each": (1, 1, 1),
        "duplicates": (2, 3, 1),
        "missing organization": (1, 1, 0),
    }.items():
        rows = table(counts)
        full = run(rows, "synthetic:trusted-operator")
        diagnostics = full["privileged_synthetic_diagnostics"]
        uncapped = F(3 * counts[0] * counts[1] * counts[2], policy.denominator)
        value = F(full["public_output"]["value"])
        cases[name] = {
            "input_rows": len(rows),
            "matched_tuples": diagnostics["matched_pairs"]["synthetic:p0"],
            "dropped_by_cap": diagnostics["dropped_by_cap"],
            "output": str(value),
            "error_from_cap": str(uncapped - value),
        }
    rows = table((1, 1, 1))
    split_person = rows + tuple(
        replace(r, id=r.id + "-copy", entity="synthetic:p1") for r in table((2, 1, 1))
    )
    merged = replace(policy, entity_map=(("synthetic:p1", "synthetic:p0"),))
    as_two = F(run(split_person)["public_output"]["value"])
    as_one = F(
        jr.authorized_join(
            split_person, merged, recipient=policy.recipient, purpose=policy.purpose
        )["public_output"]["value"]
    )
    return {
        "measurements": {
            "cases": cases,
            "entity_sensitivity": {
                k: str(policy.sensitivity(k)) for k in ("add-remove-entity", "replace-entity")
            },
            "one_person_counted_as_two": {"output": str(as_two), "merged": str(as_one)},
            "visible_to": {
                role: sorted(run(rows, role))
                for role in (policy.recipient, "synthetic:trusted-operator")
            },
        },
        "raw_seconds": {"join": timed(lambda: run(table((2, 3, 1))), repeats)},
        "refusals": refusals(
            {
                "unauthorized recipient": (
                    "unauthorized-join-output",
                    lambda: run(rows, "synthetic:outsider"),
                ),
                "same source row twice": (
                    "duplicate-source-row-identity",
                    lambda: run((*rows, rows[0])),
                ),
                "person outside the cohort": (
                    "entity-outside-fixed-authorized-cohort",
                    lambda: run(table((1, 1, 1), "synthetic:p9")),
                ),
                "private join requested": (
                    "cryptographic-PSI-backend-unavailable",
                    lambda: jr.authorized_join(
                        rows,
                        policy,
                        recipient=policy.recipient,
                        purpose=policy.purpose,
                        require_private_psi=True,
                    ),
                ),
            }
        ),
        "not_measured": {"private join": "a trusted party sees all rows; no PSI is implemented"},
    }


def _event(i: int, version: int = 1, previous: str | None = None, op: str = "upsert") -> Any:
    row = dl.Row(f"synthetic:e{i}", f"synthetic:p{i}", dl.ORGS[i % 3], 2, i + 1, 1, "cm", "train")
    return {
        "id": row.id,
        "version": version,
        "previous": previous,
        "operation": op,
        "row": asdict(row),
        "arrival_time": 20,
    }


def stream(repeats: int) -> dict[str, Any]:
    """#99 and the accounting part of #101: replay, crash, correction, deletion and release."""
    raw: dict[str, list[float]] = {"ingest": [], "advance": []}
    result: dict[str, Any] = {}

    def crash() -> None:
        raise ValueError("synthetic-crash")

    for _ in range(repeats):
        with tempfile.TemporaryDirectory() as tmp:
            s = Stream(Path(tmp) / "state.sqlite", create=True)
            start = perf_counter()
            heads = [s.ingest(_event(i)) for i in range(3)]
            raw["ingest"].append(perf_counter() - start)
            count = "SELECT count(*) FROM events"
            stored_events = s.db.execute(count).fetchone()[0]
            replays = {s.ingest(_event(i)) for i in range(3)}
            unchanged = s.db.execute(count).fetchone()[0] == stored_events
            start = perf_counter()
            before = s.advance(10, expected_parent="genesis")
            raw["advance"].append(perf_counter() - start)
            s.reserve("synthetic:r1", before["snapshot"])
            released = s.recover_release("synthetic:r1")
            events = s.status()["observer_ledger"]["events"]
            tombstone = _event(1, 2, heads[1], "tombstone")
            rows = refusals(
                {
                    "same version, other content": (
                        "changed-event-without-new-version",
                        lambda s=s: s.ingest(_event(0) | {"arrival_time": 21}),  # type: ignore[misc]
                    ),
                    "late change without permission": (
                        "closed-window-requires-explicit-correction-policy",
                        lambda s=s, t=tombstone: s.ingest(t),  # type: ignore[misc]
                    ),
                    "crash inside a correction": (
                        "synthetic-crash",
                        lambda s=s, t=tombstone: s.ingest(  # type: ignore[misc]
                            t, allow_closed_revision=True, fault=crash
                        ),
                    ),
                }
            )
            s.ingest(tombstone, allow_closed_revision=True)
            after = s.advance(12, expected_parent=before["snapshot"])
            rows += refusals(
                {
                    "release of the old snapshot": (
                        "snapshot-already-has-an-authorized-release-slot",
                        lambda s=s, b=before: s.reserve("synthetic:r2", b["snapshot"]),  # type: ignore[misc]
                    ),
                    "stale parent": (
                        "stale-parent-or-watermark-rollback",
                        lambda s=s, b=before: s.advance(13, expected_parent=b["snapshot"]),  # type: ignore[misc]
                    ),
                }
            )
            s.reserve("synthetic:r2", after["snapshot"])
            s.recover_release("synthetic:r2")
            status = s.status()
            stored = s.db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
            result = {
                "replay_changes_nothing": unchanged and len(replays) == 1,
                "release_redelivery_identical": s.recover_release("synthetic:r1") == released,
                "effects_of_one_deletion": {
                    "snapshot_changed": after["snapshot"] != before["snapshot"],
                    "snapshots_still_stored": stored,
                    "ledger_events_before": events,
                    "ledger_events_after": status["observer_ledger"]["events"],
                    "releases_accounted": status["accounted_release_count"],
                },
            }
            s.close()
    return {
        "measurements": result,
        "raw_seconds": raw,
        "refusals": rows,
        "not_measured": {"stale proof": "no proof exists; only stale snapshots are refused"},
    }


THETAS = tuple((F(a, 4), F(b, 4)) for a in (-2, 1) for b in (-3, -1, 1, 3))


def summaries(repeats: int) -> dict[str, Any]:
    """#100: preparation, first use and reuse are timed apart."""
    snapshot = dl.snapshot(dl.synthetic_parts(), dl.Policy())
    manifest = snapshot["manifest"]
    context = (
        manifest["preprocessing_digest"],
        manifest["policy_digest"],
        manifest["schema_digest"],
    )
    sizes: dict[str, Any] = {}
    raw: dict[str, list[float]] = {}
    for n in (64, 512):
        rows = sc.examples(n)
        exact, rough = sc.stats(rows, MODEL), sc.stats(rows, MODEL, F(1, 2))
        gaps, bounded = [], True
        for theta in THETAS:
            truth = sc.direct(rows, theta, MODEL)
            gaps.append(sc.evaluate(exact, theta, MODEL) == truth)
            near, bound = sc.evaluate(rough, theta, MODEL), sc.approximation_bound(theta, MODEL)
            bounded &= abs(near["objective"] - truth["objective"]) <= bound["objective"]
            bounded &= all(
                abs(near["gradient"][i] - truth["gradient"][i]) <= bound[f"gradient{i}"]
                for i in (0, 1)
            )
        full, prepare, first, reuse = [], [], [], []
        for _ in range(repeats):
            with tempfile.TemporaryDirectory() as tmp:
                cache = sc.SummaryCache(Path(tmp))
                key = sc.cache_key(snapshot["identity"], MODEL, *context)
                full += timed(lambda r=rows: sc.direct(r, THETAS[0], MODEL), 1)  # type: ignore[misc]
                prepare += timed(lambda r=rows, c=cache, k=key: c.put(k, sc.stats(r, MODEL)), 1)  # type: ignore[misc]
                query = lambda c=cache, k=key: sc.evaluate(c.get(k), THETAS[0], MODEL)  # noqa: E731
                first += timed(query, 1)
                reuse += timed(query, len(THETAS) - 1)
        raw |= {
            f"n={n} full query": full,
            f"n={n} prepare": prepare,
            f"n={n} first query": first,
            f"n={n} reused query": reuse,
        }
        mean = [sum(v) / len(v) for v in (prepare, full, reuse)]
        sizes[str(n)] = {
            "exact_matches_full_data": all(gaps),
            "approximation_within_bound": bounded,
            "bytes_scanned_full": len(dl.canonical([[str(x), str(y)] for x, y in rows])),
            "bytes_scanned_summary": len(dl.canonical(exact)),
            "queries_to_break_even": sc.break_even(*mean),
        }
    rows = sc.examples(64)
    whole, without = sc.stats(rows, MODEL), sc.stats(rows[:-1], MODEL)
    x, y = (F(whole[k]) - F(without[k]) for k in ("s01", "t0"))
    base = {
        "snapshot_id": snapshot["identity"],
        "model": MODEL,
        "preprocessing": context[0],
        "policy": context[1],
        "schema": context[2],
    }
    changes: dict[str, Any] = {k: "0" * 64 for k in base if k != "model"}
    changes["model"] = replace(MODEL, version="affine-rational-2")

    def stale(field: str) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = sc.SummaryCache(Path(tmp))
            cache.put(sc.cache_key(**base), whole)
            cache.get(sc.cache_key(**(base | {field: changes[field]})))

    return {
        "measurements": {
            "by_records": sizes,
            "summary_numbers": len(whole),
            "queries": len(THETAS),
            "reuse_opportunities": len(THETAS) - 1,
            "summary_privacy": {
                "status": "unprotected",
                "two_summaries_reveal_a_record": (x, y) == rows[-1],
            },
        },
        "raw_seconds": raw,
        "refusals": refusals(
            {
                f"cache used after {field} changed": (
                    "missing-cache-entry",
                    lambda f=field: stale(f),  # type: ignore[misc]
                )
                for field in changes
            }
        ),
        "not_measured": {"proof amortization": "no proof backend matches this statement"},
    }


def summary_after_deletion() -> dict[str, Any]:
    """A summary cached before a deletion: missed under the new snapshot, readable under the old."""
    rows = sc.examples(64)
    names = [
        dl.digest("synthetic-rows", [[str(x), str(y)] for x, y in r]) for r in (rows, rows[:-1])
    ]
    old, new = (sc.cache_key(name, MODEL, "pre", "policy", "schema") for name in names)
    with tempfile.TemporaryDirectory() as tmp:
        cache = sc.SummaryCache(Path(tmp))
        cache.put(old, sc.stats(rows, MODEL))
        try:
            cache.get(new)
            missed = False
        except FileNotFoundError:
            missed = True
        # Deleting a row changes the key. It removes no file, so the old sums stay readable.
        readable = cache.get(old) == sc.stats(rows, MODEL)
    return {"new_snapshot_misses_the_cache": missed, "old_summary_still_readable": readable}


def deletion(repeats: int) -> dict[str, Any]:
    """#101: model removal against retraining, and the lifecycle record."""
    rows = (
        do.Row("a", (F(1), F(0)), F(1)),
        do.Row("b", (F(0), F(1)), F(2)),
        do.Row("c", (F(1), F(1)), F(3)),
    )
    everyone = {"a", "b", "c"}
    result = do.removal(rows, {"c"}, everyone, F(1))
    retrained = do.solve(*do.statistics(rows[:2], F(1)))

    def error(model: tuple[F, F]) -> str:
        gaps = (
            sum((r.x[i] * (model[i] - retrained[i]) for i in (0, 1)), F(0)) ** 2 for r in rows[:2]
        )
        return str(sum(gaps, F(0)) / 2)

    names = ["source", "cache", "checkpoint"]
    trusted = {
        "parent_model": "old",
        "expected_retained_model": "new",
        "known_artifacts": names,
        "prior_releases": ["r1"],
        "privacy_spent_before": "1/4",
    }
    record = {
        "claim_scope": "current-model-and-known-inventory-only",
        "parent_model": "old",
        "new_model": "new",
        "known_artifacts": names,
        "artifact_actions": {
            "source": "removed",
            "cache": "quarantined-not-erased",
            "checkpoint": "removed",
        },
        "prior_releases": ["r1"],
        "retained_release_history": ["r1"],
        "privacy_spent_after": "1/4",
        "unobserved_copy_status": "unknown",
        "certificate_kind": "transparent-reference-not-cryptographic-proof",
    }
    do.check_lifecycle(record, trusted)
    two = {k: v for k, v in record["artifact_actions"].items() if k != "cache"}  # type: ignore[attr-defined]
    return {
        "measurements": {
            "new_model_error_against_retraining": error(result["new"]),
            "old_model_error_against_retraining": error(result["old"]),
            "parameter_change_squared": str(result["parameter_change_squared"]),
            "residual_bound_squared": str(result["old_candidate_residual_bound_squared"]),
            "known_artifacts": record["artifact_actions"],
            "downstream_cache": summary_after_deletion(),
        },
        "raw_seconds": {
            "removal": timed(lambda: do.removal(rows, {"c"}, everyone, F(1)), repeats),
            "retraining": timed(lambda: do.solve(*do.statistics(rows[:2], F(1))), repeats),
        },
        "refusals": refusals(
            {
                "full erasure claimed": (
                    "full-erasure-unsupported",
                    lambda: do.check_lifecycle(record | {"claim_scope": "erased"}, trusted),
                ),
                "cache left out": (
                    "omitted-known-artifact",
                    lambda: do.check_lifecycle(record | {"artifact_actions": two}, trusted),
                ),
                "old model reused": (
                    "old-or-unbound-model",
                    lambda: do.check_lifecycle(record | {"new_model": "old"}, trusted),
                ),
                "budget refunded": (
                    "disclosure-history-or-accounting-refund",
                    lambda: do.check_lifecycle(record | {"privacy_spent_after": "0"}, trusted),
                ),
            }
        ),
        "not_measured": {"unobserved copies": "nothing is claimed about them"},
    }


# #102: who would see what, if a payment followed the allocation. Nothing is paid here.
REWARD_VIEWS = {
    "reward_recipients": "A, B and C are labels in a table, not people entitled to a payment",
    "credentials": "none are checked; one owner can use several labels (#47)",
    "each player": "its own payout, which can reveal its private utility",
    "payer": "every payout and which player gets it",
    "credential issuer": "who holds which credential",
    "reader of this record": "every allocation, error and utility-derived value",
    "public payment ledger": "amounts, times and links between payments, if one were used",
}


def collusion() -> dict[str, Any]:
    """A and B report a higher value for their own pair. The table stays complete."""
    table = {s: F(len(s), 3) for s in do.coalitions(("A", "B", "C"))}
    false = table | {frozenset("AB"): F(5, 6)}
    honest, moved = (do.shapley(("A", "B", "C"), t) for t in (table, false))
    return {
        "reported_value_of_AB": {"true": "2/3", "false": "5/6"},
        "change": {p: str(moved[p] - honest[p]) for p in honest},
        "total_unchanged": sum(moved.values()) == sum(honest.values()),
    }


def valuation(repeats: int) -> dict[str, Any]:
    """#102: exact allocation of a declared utility table, not a measured contribution."""
    values = do.valuation_examples()
    players = ("A", "B")
    table = {s: F(len(s), 5) for s in do.coalitions(players)}
    payout = do.shapley(players, table)
    partial = {s: v for s, v in table.items() if s != frozenset("B")}
    return {
        "measurements": values
        | {
            "replication_gain": str(
                F(values["cloned_entity_allocation"]) - F(values["original_entity_allocation"])
            ),
            "collusion": collusion(),
            "reward_views": REWARD_VIEWS,
            "payout_reveals_private_utility": payout["A"] == table[frozenset("A")],
            "utility_evaluations": len(do.coalitions(("A", "B", "C"))),
            "confidence_interval": None,
        },
        "raw_seconds": {"valuation": timed(do.valuation_examples, repeats)},
        "refusals": refusals(
            {
                "missing coalition value": (
                    "incomplete-coalition-table",
                    lambda: do.shapley(players, partial),
                )
            }
        ),
        "not_measured": {
            "confidence interval": "the table is declared and fully enumerated, not sampled",
            "truthful contribution": "the utility function is an input, not evidence",
        },
    }


STUDIES: dict[str, tuple[str, Callable[[int], dict[str, Any]]]] = {
    "FZK-R005": ("#20", fixtures),
    "FZK-R059": ("#97", lineage),
    "FZK-R060": ("#98", join),
    "FZK-R061": ("#99", stream),
    "FZK-R062": ("#100", summaries),
    "FZK-R063": ("#101", deletion),
    "FZK-R064": ("#102", valuation),
}


def run(repeats: int) -> dict[str, Any]:
    if type(repeats) is not int or not 1 <= repeats <= 100:
        raise ValueError("between 1 and 100 repetitions")
    return {
        claim: {"issue": issue, "repetitions": repeats} | study(repeats)
        for claim, (issue, study) in STUDIES.items()
    }


def failures(studies: dict[str, Any]) -> list[str]:
    return [
        f"{claim}: {row['case']}: {row['observed']}"
        for claim, study in studies.items()
        for row in study["refusals"]
        if not row["ok"]
    ]
