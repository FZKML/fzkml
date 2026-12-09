"""#101 criterion 3 (S02-E6): deletion effects on snapshots, caches and privacy accounting.

Follows one tombstone through the S02 references on main: the stream snapshot chain and
event log (`streaming_data`), the exact summary cache (`summary_cache`) and the observer
ledger. Public synthetic rows only; outputs are exact and explicitly unprotected.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from python.fzkml_math.data_lineage import ORGS, Row
from python.fzkml_math.streaming_data import Stream
from python.fzkml_math.summary_cache import FeatureModel, SummaryCache, cache_key, stats

MODEL = FeatureModel()
VALUES = {"synthetic:del0": 1, "synthetic:del1": 2, "synthetic:del2": 3}
DELETED = "synthetic:del1"


def row(i: int) -> Row:
    key = f"synthetic:del{i}"
    return Row(key, f"synthetic:p{i}", ORGS[i], 2, VALUES[key], 1, "cm", "train")


def event(r: Row, version: int = 1, previous: str | None = None, op: str = "upsert") -> Any:
    return {
        "id": r.id,
        "version": version,
        "previous": previous,
        "operation": op,
        "row": asdict(r),
        "arrival_time": 20,
    }


def snapshot_record(s: Stream, snapshot_id: str) -> dict[str, Any]:
    found = s.db.execute(
        "SELECT parent, manifest, payload FROM snapshots WHERE id=?", (snapshot_id,)
    ).fetchone()
    assert found is not None
    return {"parent": found[0], "manifest": json.loads(found[1]), "payload": json.loads(found[2])}


def live_rows(manifest: dict[str, Any]) -> tuple[tuple[F, F], ...]:
    """Summary input from the snapshot's own active versions: (value/2, label) per live record.

    The feature model bounds |x| <= 2, so the synthetic cm values 1..3 are halved.
    """
    return tuple(
        (F(VALUES[record], 2), F(1))
        for record, _version, tombstoned in manifest["active_versions"]
        if not tombstoned
    )


def summary_key(snapshot_id: str) -> str:
    return cache_key(snapshot_id, MODEL, "exact-cm-mm-v1", "synthetic-policy-1", "raw-row-1")


class DeletionEffects(unittest.TestCase):
    def test_one_tombstone_through_snapshots_caches_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = Stream(Path(d) / "state.sqlite", create=True)
            heads = [s.ingest(event(row(i))) for i in range(3)]
            before = s.advance(10, expected_parent="genesis")
            s.reserve("synthetic:before", before["snapshot"])
            s.recover_release("synthetic:before")
            cache = SummaryCache(Path(d) / "cache")
            old_key = summary_key(before["snapshot"])
            old_manifest = snapshot_record(s, before["snapshot"])["manifest"]
            old_stats = stats(live_rows(old_manifest), MODEL)
            cache.put(old_key, old_stats)
            ledger_before = s.status()["observer_ledger"]["events"]

            s.ingest(event(row(1), 2, heads[1], "tombstone"), allow_closed_revision=True)
            # Ingesting a deletion changes neither the release ledger nor any old snapshot.
            self.assertEqual(s.status()["observer_ledger"]["events"], ledger_before)
            after = s.advance(12, expected_parent=before["snapshot"])

            # 1. Snapshots: a new identity naming the old one; the old one is unchanged and
            #    still includes the deleted record.
            self.assertNotEqual(after["snapshot"], before["snapshot"])
            new = snapshot_record(s, after["snapshot"])
            old = snapshot_record(s, before["snapshot"])
            self.assertEqual(new["parent"], before["snapshot"])
            self.assertEqual(old["payload"], before)
            self.assertEqual((before["count"], before["sum_mm"]), (3, 60))
            self.assertEqual((after["count"], after["sum_mm"]), (2, 40))
            old_versions = {v[0]: v[1:] for v in old["manifest"]["active_versions"]}
            new_versions = {v[0]: v[1:] for v in new["manifest"]["active_versions"]}
            self.assertEqual(old_versions[DELETED], [1, 0])
            self.assertEqual(new_versions[DELETED], [2, 1])

            # 2. Event log: the tombstone is appended; the deleted row's original event body
            #    is still stored (deletion in this reference is logical, not erasure).
            bodies = s.db.execute(
                "SELECT version, body FROM events WHERE id=? ORDER BY version", (DELETED,)
            ).fetchall()
            self.assertEqual([v for v, _ in bodies], [1, 2])
            self.assertEqual(json.loads(bodies[0][1])["row"]["value"], VALUES[DELETED])

            # 3. Cache: the key binds the snapshot, so the new snapshot misses rather than
            #    reusing the stale summary; the old entry is not purged and still includes
            #    the deleted record.
            new_key = summary_key(after["snapshot"])
            self.assertNotEqual(new_key, old_key)
            with self.assertRaises(FileNotFoundError):
                cache.get(new_key)
            self.assertEqual(cache.get(old_key), old_stats)
            self.assertEqual(old_stats["n"], 3)
            new_stats = stats(live_rows(new["manifest"]), MODEL)
            cache.put(new_key, new_stats)
            # The recomputed summary equals the exact downdate of the old one.
            removed = stats(((F(VALUES[DELETED], 2), F(1)),), MODEL)
            for field, value in old_stats.items():
                self.assertEqual(F(value) - F(removed[field]), F(new_stats[field]), field)

            # 4. Privacy accounting: the earlier release stays accounted; the post-deletion
            #    release is a new event. Nothing is refunded.
            s.reserve("synthetic:after", after["snapshot"])
            self.assertEqual(s.recover_release("synthetic:before"), before)
            s.recover_release("synthetic:after")
            status = s.status()
            self.assertEqual(status["observer_ledger"]["events"], ledger_before + 1)
            self.assertEqual(status["accounted_release_count"], 2)
            self.assertTrue(status["observer_ledger"]["unprotected_transcript"])
            s.close()

    def test_tombstone_is_terminal_and_must_bind_the_current_version(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = Stream(Path(d) / "state.sqlite", create=True)
            first = s.ingest(event(row(1)))
            stale = event(row(1), 2, "0" * 64, "tombstone")
            with self.assertRaisesRegex(ValueError, "out-of-order-event-lineage"):
                s.ingest(stale)
            changed = event(Row(**(asdict(row(1)) | {"value": 9})), 2, first, "tombstone")
            with self.assertRaisesRegex(ValueError, "tombstone-must-bind-current-record"):
                s.ingest(changed)
            tombstone = s.ingest(event(row(1), 2, first, "tombstone"))
            with self.assertRaisesRegex(ValueError, "tombstone-is-terminal"):
                s.ingest(event(row(1), 3, tombstone))
            s.close()


if __name__ == "__main__":
    unittest.main()
