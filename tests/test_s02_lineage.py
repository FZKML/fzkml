"""FZK-R059 (#97) and FZK-R061 (#99): snapshot identity, completeness and stream semantics.

Tests the lineage modules on main (`data_lineage`, `streaming_data`, `snapshot_replay`) with
public synthetic rows only. Ported from the Session 02 PR #132 and PR #142 tests, without the
book-derived vectors, and extended with explicit old/new snapshot bindings. The outputs are
exact and explicitly unprotected; nothing here is a proof, a hiding commitment or DP.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from python.fzkml_math.data_lineage import (
    ORGS,
    Policy,
    Row,
    partition,
    snapshot,
    synthetic_parts,
    verify_snapshot,
)
from python.fzkml_math.snapshot_replay import FIXTURE, ROOT, load_fixture, replay
from python.fzkml_math.streaming_data import Stream


def row(i: int = 0, value: int = 1, org: str = ORGS[0], time: int = 2) -> Row:
    return Row(
        f"synthetic:event{i}",
        f"synthetic:p{i}",
        org,
        time,
        value,
        1,
        "cm",
        "holdout" if i == 3 else "train",
    )


def event(
    r: Row, version: int = 1, previous: str | None = None, operation: str = "upsert"
) -> dict[str, Any]:
    return {
        "id": r.id,
        "version": version,
        "previous": previous,
        "operation": operation,
        "row": asdict(r),
        "arrival_time": 20,
    }


def stored(s: Stream, snapshot_id: str) -> dict[str, Any]:
    found = s.db.execute(
        "SELECT parent, manifest, payload FROM snapshots WHERE id=?", (snapshot_id,)
    ).fetchone()
    assert found is not None
    return {
        "parent": found[0],
        "manifest": json.loads(found[1]),
        "payload": json.loads(found[2]),
    }


class SnapshotIdentity(unittest.TestCase):
    """#97 criterion 1: changed partitions, transformation versions or schema alter identity."""

    def test_partition_transform_schema_and_policy_each_change_the_identity(self) -> None:
        parts = synthetic_parts()
        base = Policy()
        changed_rows = tuple(Row(**r) for r in parts[0]["rows"])
        new_partition = (
            partition((replace(changed_rows[0], value=9), *changed_rows[1:]), ORGS[0]),
            *parts[1:],
        )
        identities = {
            "base": snapshot(parts, base)["identity"],
            "partition-content": snapshot(new_partition, base)["identity"],
            "partition-source-version": snapshot(
                (partition(changed_rows, ORGS[0], source_version="source-2"), *parts[1:]), base
            )["identity"],
            "transform-version": snapshot(
                parts, replace(base, preprocessing_version="exact-cm-mm-v2")
            )["identity"],
            "schema-version": snapshot(parts, replace(base, schema_version="raw-row-2"))[
                "identity"
            ],
            "policy-version": snapshot(parts, replace(base, version="synthetic-policy-2"))[
                "identity"
            ],
            "cutoff": snapshot(parts, replace(base, cutoff=base.cutoff - 1))["identity"],
        }
        self.assertEqual(len(set(identities.values())), len(identities), identities)
        # Each change moves its own manifest field, not only the policy digest.
        before = snapshot(parts, base)["manifest"]
        own_field = {
            "partition_inventory": snapshot(new_partition, base),
            "preprocessing_digest": snapshot(
                parts, replace(base, preprocessing_version="exact-cm-mm-v2")
            ),
            "schema_digest": snapshot(parts, replace(base, schema_version="raw-row-2")),
            "dag": snapshot(parts, replace(base, cutoff=base.cutoff - 1)),
        }
        for field, changed in own_field.items():
            with self.subTest(field=field):
                self.assertNotEqual(changed["manifest"][field], before[field])
        self.assertNotEqual(
            snapshot(
                (partition(changed_rows, ORGS[0], source_version="source-2"), *parts[1:]), base
            )["manifest"]["partition_inventory"],
            before["partition_inventory"],
        )
        # Deterministic: the same inputs give the same identity.
        self.assertEqual(snapshot(synthetic_parts(), Policy())["identity"], identities["base"])

    def test_tampered_rows_units_splits_and_dag_are_refused(self) -> None:
        parts = synthetic_parts()
        mutated = copy.deepcopy(parts)
        mutated[0]["rows"][0]["value"] += 1  # row changed after its partition digest
        with self.assertRaisesRegex(ValueError, "partition-content-or-canonical-order"):
            snapshot(mutated, Policy())
        with self.assertRaisesRegex(ValueError, "row-unit-or-split"):
            partition((replace(row(), unit="m"),), ORGS[0])
        with self.assertRaises(ValueError):
            snapshot((partition((replace(row(3), split="train"),), ORGS[0]),), Policy())
        state = snapshot(parts, Policy())
        omitted = copy.deepcopy(state)
        omitted["manifest"]["dag"].pop(1)  # a transformation step dropped from the manifest
        with self.assertRaises(ValueError):
            verify_snapshot(omitted, parts, Policy())
        late = snapshot((partition((replace(row(), time=11),), ORGS[0]),), Policy())
        self.assertEqual(late["manifest"]["selected_count"], 0)  # outside the event-time cutoff


class MembershipVersusCompleteness(unittest.TestCase):
    """#97 criterion 2: membership in a committed selection is not population completeness."""

    def test_selection_verifies_only_membership_without_a_trusted_inventory(self) -> None:
        parts = synthetic_parts()
        policy = Policy()
        inventory = {p["organization"]: p["digest"] for p in parts}
        full = snapshot(parts, policy)
        self.assertEqual(verify_snapshot(full, parts, policy), "selection-membership-only")
        self.assertIn("trusted-inventory", verify_snapshot(full, parts, policy, inventory))
        partial = snapshot(parts[:2], policy)
        # A selection missing an organization still verifies as a selection ...
        self.assertEqual(verify_snapshot(partial, parts[:2], policy), "selection-membership-only")
        # ... and is refused only against an externally trusted inventory.
        with self.assertRaises(ValueError):
            verify_snapshot(partial, parts[:2], policy, inventory)


class MetadataLeakage(unittest.TestCase):
    """#97 criterion 3: commitments are unsalted content hashes, so they are not hiding."""

    def test_small_domain_partition_digest_is_recovered_by_dictionary_search(self) -> None:
        committed = partition((row(value=3),), ORGS[0])["digest"]
        guesses = [
            v for v in range(-32, 33) if partition((row(value=v),), ORGS[0])["digest"] == committed
        ]
        self.assertEqual(guesses, [3])
        manifest = snapshot(synthetic_parts(), Policy())["manifest"]
        # Public metadata discloses counts and inventory digests by design.
        self.assertIn("selected_count", manifest)
        self.assertIn("partition_inventory", manifest)


class StreamSemantics(unittest.TestCase):
    """#99: late input, replay, correction and deletion against old/new snapshot identities."""

    def test_late_correction_and_deletion_bind_old_and_new_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = Stream(Path(d) / "state.sqlite", create=True)
            h0 = s.ingest(event(row()))
            h1 = s.ingest(event(row(1, 2, ORGS[1], 5)))
            first = s.advance(10, expected_parent="genesis")
            s.reserve("synthetic:r1", first["snapshot"])
            self.assertEqual(s.recover_release("synthetic:r1")["sum_mm"], 30)

            late = event(row(2, 3, ORGS[2], 4))  # event time 4, already closed by watermark 10
            with self.assertRaisesRegex(ValueError, "closed-window"):
                s.ingest(late)
            s.ingest(late, allow_closed_revision=True)
            second = s.advance(10, expected_parent=first["snapshot"])
            s.reserve("synthetic:r2", second["snapshot"])
            s.recover_release("synthetic:r2")

            correction = event(replace(row(), value=4), 2, h0)
            with self.assertRaisesRegex(ValueError, "closed-window"):
                s.ingest(correction)
            s.ingest(correction, allow_closed_revision=True)
            third = s.advance(10, expected_parent=second["snapshot"])
            s.reserve("synthetic:r3", third["snapshot"])
            s.recover_release("synthetic:r3")

            deletion = event(row(1, 2, ORGS[1], 5), 2, h1, "tombstone")
            s.ingest(deletion, allow_closed_revision=True)
            fourth = s.advance(12, expected_parent=third["snapshot"])
            s.reserve("synthetic:r4", fourth["snapshot"])
            self.assertEqual(s.recover_release("synthetic:r4")["sum_mm"], 70)

            chain = [first, second, third, fourth]
            self.assertEqual([r["sum_mm"] for r in chain], [30, 60, 90, 70])
            self.assertEqual([r["count"] for r in chain], [2, 3, 3, 2])
            ids = [r["snapshot"] for r in chain]
            self.assertEqual(len(set(ids)), 4)
            parents = ["genesis", *ids[:-1]]
            sources = []
            for snap, parent, payload in zip(ids, parents, chain, strict=True):
                record = stored(s, snap)
                self.assertEqual(record["parent"], parent)  # each new snapshot names the old one
                self.assertEqual(record["payload"], payload)  # old snapshots are kept unchanged
                sources.append(record["manifest"]["source_snapshot"])
            self.assertEqual(len(set(sources)), 4)  # every change moves the source identity
            versions = {v[0]: v[1:] for v in stored(s, ids[3])["manifest"]["active_versions"]}
            self.assertEqual(versions["synthetic:event0"], [2, 0])  # corrected
            self.assertEqual(versions["synthetic:event1"], [2, 1])  # tombstoned
            self.assertEqual(stored(s, ids[0])["manifest"]["active_versions"][0][1], 1)

            status = s.status()
            # Each authorized release is accounted once; deletion refunds nothing.
            self.assertEqual(status["reserved_release_count"], 4)
            self.assertEqual(status["accounted_release_count"], 4)
            self.assertEqual(status["observer_ledger"]["events"], 4)
            self.assertTrue(status["observer_ledger"]["unprotected_transcript"])
            self.assertEqual(status["accepted_event_versions"], 5)
            s.close()

            reopened = Stream(Path(d) / "state.sqlite", expected_head=ids[3])
            self.assertEqual(reopened.recover_release("synthetic:r1"), first)  # cached redelivery
            self.assertEqual(reopened.status()["observer_ledger"]["events"], 4)
            reopened.close()
            with self.assertRaisesRegex(ValueError, "stale-or-rolled-back-head"):
                Stream(Path(d) / "state.sqlite", expected_head=ids[2])

    def test_exactly_once_effects_under_at_least_once_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = Stream(Path(d) / "state.sqlite", create=True)
            e = event(row())
            h0 = s.ingest(e)
            self.assertEqual(s.ingest(e), "identical-transport-retry-no-new-effect")
            fix = event(replace(row(), value=2), 2, h0)
            s.ingest(fix)
            self.assertEqual(s.ingest(fix), "identical-transport-retry-no-new-effect")
            self.assertEqual(s.status()["accepted_event_versions"], 2)
            with self.assertRaisesRegex(ValueError, "changed-event-without-new-version"):
                s.ingest(event(replace(row(), value=5), 2, h0))
            with self.assertRaisesRegex(ValueError, "out-of-order-event-lineage"):
                s.ingest(event(replace(row(), value=6), 3, h0))  # stale parent digest
            with self.assertRaisesRegex(ValueError, "missing-event-parent"):
                s.ingest(event(row(4), 2, "0" * 64))
            first = s.advance(10, expected_parent="genesis")
            with self.assertRaisesRegex(ValueError, "stale-parent-or-watermark-rollback"):
                s.advance(9, expected_parent=first["snapshot"])
            with self.assertRaisesRegex(ValueError, "stale-parent-or-watermark-rollback"):
                s.advance(11, expected_parent="genesis")
            s.reserve("synthetic:out", first["snapshot"])
            with self.assertRaises(ValueError):
                s.reserve("synthetic:second", first["snapshot"])  # double release
            with self.assertRaisesRegex(ValueError, "recover-pending-disclosure"):
                s.advance(11, expected_parent=first["snapshot"])
            out = s.recover_release("synthetic:out")
            self.assertEqual(s.recover_release("synthetic:out"), out)
            self.assertEqual(s.status()["observer_ledger"]["events"], 1)
            with self.assertRaisesRegex(ValueError, "DP-or-proof-backend-unavailable"):
                s.reserve("synthetic:dp", first["snapshot"], require_dp=True)
            s.close()

    def test_concurrent_identical_deliveries_have_one_accepted_effect(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.sqlite"
            Stream(path, create=True).close()
            barrier = threading.Barrier(2)

            def deliver() -> str:
                state = Stream(path)
                try:
                    barrier.wait(timeout=5)
                    return state.ingest(event(row()))
                finally:
                    state.close()

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: deliver(), range(2)))
            self.assertEqual(sum("retry" in x for x in results), 1)
            s = Stream(path)
            self.assertEqual(s.status()["accepted_event_versions"], 1)
            s.close()

    def test_process_crashes_keep_roster_lineage_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.sqlite"
            Stream(p, create=True).close()
            program = (
                "import os,sys,json\nfrom pathlib import Path\n"
                "from python.fzkml_math.streaming_data import Stream\n"
                "s=Stream(Path(sys.argv[1]));case=sys.argv[2];e=json.loads(sys.argv[3])\n"
                "if case=='before':s.ingest(e,fault=lambda:os._exit(91))\n"
                "elif case=='after':s.ingest(e,after_commit=lambda:os._exit(92))\n"
                "else:s.recover_release('synthetic:out',fault_after_journal=lambda:os._exit(93))\n"
            )

            def crash(case: str) -> int:
                return subprocess.run(
                    [sys.executable, "-c", program, str(p), case, json.dumps(event(row()))],
                    cwd=ROOT,
                    env={**os.environ, "PYTHONPATH": ".:src"},
                    timeout=20,
                    check=False,
                ).returncode

            self.assertEqual(crash("before"), 91)
            s = Stream(p)
            self.assertEqual(s.status()["accepted_event_versions"], 0)
            s.close()
            self.assertEqual(crash("after"), 92)
            s = Stream(p)
            self.assertEqual(s.status()["accepted_event_versions"], 1)
            self.assertIn("retry", s.ingest(event(row())))
            r = s.advance(10, expected_parent="genesis")
            s.reserve("synthetic:out", r["snapshot"])
            s.close()
            self.assertEqual(crash("ledger"), 93)
            s = Stream(p)
            self.assertEqual(s.status()["roster"], list(ORGS))
            self.assertEqual(s.status()["accounted_release_count"], 0)
            self.assertEqual(s.status()["observer_ledger"]["events"], 1)
            self.assertEqual(s.recover_release("synthetic:out"), r)
            self.assertEqual(s.status()["observer_ledger"]["events"], 1)
            s.close()

    def test_tampered_cached_output_or_active_state_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.sqlite"
            s = Stream(p, create=True)
            s.ingest(event(row()))
            r = s.advance(10, expected_parent="genesis")
            s.reserve("synthetic:out", r["snapshot"])
            s.recover_release("synthetic:out")
            s.db.execute("UPDATE releases SET body=?", (json.dumps(dict(r, sum_mm=999)),))
            with self.assertRaisesRegex(ValueError, "cached-release-payload-drift"):
                s.recover_release("synthetic:out")
            active = asdict(row())
            active["value"] = 2
            s.db.execute("UPDATE active SET body=?", (json.dumps(active),))
            s.close()
            with self.assertRaises(ValueError):
                Stream(p)


class ReplayFixture(unittest.TestCase):
    """The checked-in replay fixture, delivered in order, with retries and reordered."""

    def test_orders_converge_and_correction_first_keeps_a_different_history(self) -> None:
        fixture = load_fixture(ROOT / FIXTURE)
        first = replay(fixture)
        self.assertEqual(first, replay(fixture))
        canonical, retries, reordered, corrected_first = first
        for run in first:
            self.assertEqual(run["final"]["accepted_event_versions"], 5)
            self.assertEqual(run["final"]["accounted_release_count"], 4)
        for run in (retries, reordered):
            self.assertEqual(run["snapshots"], canonical["snapshots"])
            self.assertEqual(run["final"], canonical["final"])
        self.assertEqual([s["payload"]["sum_mm"] for s in canonical["snapshots"]], [30, 60, 90, 70])
        self.assertEqual(
            [s["payload"]["count"] for s in corrected_first["snapshots"]], [2, 2, 3, 2]
        )
        self.assertEqual(
            corrected_first["snapshots"][-1]["source_snapshot"],
            canonical["snapshots"][-1]["source_snapshot"],
        )
        self.assertNotEqual(corrected_first["final"]["head"], canonical["final"]["head"])
        self.assertIn(
            "missing-event-parent", [o["error"] for o in reordered["outcomes"] if "error" in o]
        )

    def test_committed_source_and_expected_output_mutations_fail(self) -> None:
        original = load_fixture(ROOT / FIXTURE)
        for mutation in ("row", "unit", "split", "dag", "expected", "duplicate-case"):
            f = copy.deepcopy(original)
            if mutation in ("row", "unit", "split"):
                key, value = {
                    "row": ("value", 2),
                    "unit": ("unit", "mm"),
                    "split": ("split", "holdout"),
                }[mutation]
                f["initial"]["parts"][0]["rows"][0][key] = value
            elif mutation == "dag":
                f["initial"]["snapshot"]["manifest"]["dag"].pop(1)
            elif mutation == "expected":
                f["cases"][0]["expected"]["snapshots"][1]["payload"]["sum_mm"] += 1
            else:
                f["cases"][1] = f["cases"][0]
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                replay(f)


if __name__ == "__main__":
    unittest.main()
