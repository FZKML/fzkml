# S02 deletion effects on snapshots, caches and accounting (#101, S02-E6)

This document makes #101's third criterion concrete for the S02 references on
main. It follows one synthetic deletion (a tombstone) through:

- `python/fzkml_math/streaming_data.py`: the snapshot chain, the event log and
  the observer ledger
- `python/fzkml_math/summary_cache.py`: the exact summary cache

Test: `tests/test_s02_deletion_effects.py`. Run-artifact deletion for pilot
runs (recipient packets, ledger tables) is covered separately in
`docs/DATA-POLICY.md` (OS-08, #196). Retained-set model removal uses the S03
reference `specifications/data_outcomes/reference.py`. Its own tests (PR #128
and PR #139) merged into an S03 session branch, not main; on main it is tested
by `tests/test_s02_retained_removal_boundary.py`.

This document reports what the references do. Retention periods, erasure
duties and who may request deletion are policy decisions, and are not made
here.

## Effects of one tombstone

The fixture has three records with values 1, 2 and 3 cm. Record `del1` is
tombstoned after the first release.

| Artifact | Effect of the deletion | Checked |
| --- | --- | --- |
| New snapshot | A new identity whose parent is the old snapshot. Count goes from 3 to 2 and sum from 60 to 40 mm. The record is version 2 and marked tombstoned. | Yes |
| Old snapshot | Unchanged. Its stored payload and manifest still include the deleted record (version 1, live). | Yes |
| Event log | The tombstone is appended. The deleted record's original event body, value included, is **still stored**. Deletion here is logical, not erasure. | Yes |
| Summary cache | The key binds the snapshot identity, so the new snapshot misses and cannot reuse the old summary. The old entry is **not purged** and still includes the record (`n = 3`). The recomputed summary equals the exact downdate of the old one. | Yes |
| Observer ledger | Ingesting the tombstone changes nothing. The earlier release stays accounted and can be redelivered from cache. The post-deletion release adds one event. **No refund.** | Yes |
| Misbound tombstone | A tombstone naming a stale parent, or carrying a changed row, is refused. A tombstoned record cannot be revived in this reference. | Yes |

Each row has a negative control:

- With an unbound cache key, the old and new keys coincide.
- Without the tombstone-binding check, a changed row is accepted.
- Without the terminal check, the record can be revived.

Each mutant makes the test fail.

## Separate claims (#101 criterion 2), for this reference only

- **Current state.** After the tombstone, the newest snapshot and any summary
  computed from it exclude the record exactly. The excluded contribution is
  computed with exact fractions, so the numerical error is zero.
- **Authorised dataset.** This is relative to the stream's own event log and
  roster. Whether the deletion request was authorised is only a flag
  (assumption A6 in `docs/S02-LINEAGE-ASSUMPTIONS.md`, added by PR #321 and
  not yet on main).
- **Undeleted records.** The old snapshot, the event body and the old cache
  entry still hold the record. Removing them needs an explicit purge step, which
  this reference does not perform. Whether and when to purge is the retention
  decision DEC-9 (#196). For a trained model, `check_lifecycle` in the S03
  reference refuses a record that omits a known downstream cache, and accepts
  `quarantined-not-erased` as that cache's action.
- **Unobserved copies.** Nothing is claimed about copies outside these files:
  backups, other parties, OS caches or physical storage.
- **Already released outputs.** A release made before the deletion stays
  observed and accounted. Deletion cannot make it secret.

## Reproduction

```bash
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_s02_deletion_effects -v
```
