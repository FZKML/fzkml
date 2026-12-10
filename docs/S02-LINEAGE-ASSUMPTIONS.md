# S02 data lineage: what a snapshot identity proves and what it assumes

Scope: `python/fzkml_math/data_lineage.py` (batch snapshots) and
`python/fzkml_math/streaming_data.py` (late, corrected and deleted events), both
already on main. This document covers #97 (versioned snapshots and preprocessing
lineage) and #99 (late data, replay, correction and deletion). The tests are in
`tests/test_s02_lineage.py`. All inputs are the public synthetic fixtures in those
modules. No private manuscript data or real records are used.

This is a statement of the reference's guarantees and assumptions. It is not a
privacy policy decision. Policy choices, such as which source inventory is
trusted, the retention period, or who may authorise a correction, stay with the
policy owners.

## 1. What changes the snapshot identity (#97 criterion 1)

The snapshot identity is `digest("snapshot", manifest)`. The manifest binds:

| Input | Manifest field | Test |
| --- | --- | --- |
| Row content of any source partition | `partition_inventory[org]` (the partition digest), `selected_row_digests` | `test_partition_transform_schema_and_policy_each_change_the_identity` |
| Partition source version (same rows, new `source-N`) | `partition_inventory[org]` | same |
| Preprocessing (transform) version | `preprocessing_digest`, `dag` | same |
| Schema version | `schema_digest`, and the first DAG node | same |
| Authorisation policy version | `policy_digest` | same |
| Split cutoff | `dag` split node, `selected_*`, `excluded` | same |

The test builds seven snapshots: the base and one for each change in the table.
It checks that all seven identities are distinct. It also checks that each change
moved its own manifest field.

A changed raw row, a changed unit, a forged split, an omitted preprocessing step
or a rewritten selected row is refused. Verification recomputes the snapshot from
the partitions, so any mismatch raises
`snapshot-or-preprocessing-lineage-mismatch`, or one of the earlier
partition and split errors (`test_tampered_rows_units_splits_and_dag_are_refused`).

## 2. Membership is not completeness (#97 criterion 2)

`verify_snapshot(state, parts, policy)` without an inventory returns
`selection-membership-only`. That means: these selected rows are exactly what
the policy selects from *these* partitions. It does **not** mean every partition
that should exist was supplied.

A snapshot built from only two of the three organisations verifies this way too
(`MembershipVersusCompleteness`).

Completeness is checked only *relative to an inventory the caller trusts*. When
`expected_inventory` is given, a missing or substituted partition raises
`incomplete-approved-source-inventory`. A matching inventory returns
`complete-relative-to-trusted-inventory-not-real-world-population`. The returned
string itself says the limit: an inventory says which partitions were approved,
not that the approved partitions cover the real-world population.

Assumptions that are not checked:

- **A1 Inventory authority.** Some party outside the relation publishes the
  approved partition inventory. The reference does not say who that party is or
  how the inventory is authenticated.
- **A2 Population coverage.** The approved partitions represent the intended
  population. Coverage, sampling and selection bias are outside the relation.
- **A3 Source truth.** Each partition's rows are truthful records of the source.
  A content digest binds what was supplied, not whether it is correct.
- **A4 Rights and consent.** Each organisation has the right to contribute its
  partition for this policy. The policy digest binds a *declared* authorisation
  policy. It does not check that the declared rights exist. The consent and
  rights decisions belong to the data-policy owners (see `docs/DATA-POLICY.md`).
- **A5 Clock and cutoff.** Event times are as declared by the source. The cutoff
  filters on the declared `time`, not on a trusted clock.

## 3. Metadata leakage (#97 criterion 3)

The commitments are domain-separated SHA-256 over canonical JSON. They have **no
salt or blinding**. They bind content, but they do not hide it.

- **L1 Dictionary recovery.** Row values are small bounded integers in
  `[-32, 32]`. Anyone holding a published row digest and the row's other fields
  can recover the value by trying all 65 candidates. `MetadataLeakage` does
  exactly that and recovers the value.
- **L2 Public counts.** The manifest publishes `selected_count`, the excluded
  row digests with their reason, and every partition digest. The count and the
  number of excluded future events are therefore public.
- **L3 Equality linkage.** Two identical rows give identical digests across
  snapshots, so publishing manifests links unchanged rows between rounds.

Therefore manifests from this reference must not be published for real data.
Doing so first needs per-row salting or hiding commitments, and an accounting
of count disclosure. That accounting belongs to the privacy policy and observer
decisions, and is not made here. The module docstring already states that the
hashes are not private set intersection.

## 4. Late data, replay, correction and deletion (#99)

`streaming_data.Stream` keeps an append-only event log in SQLite. It derives the
active state from that log and advances a chain of snapshots. Each snapshot
binds its parent snapshot, a monotone watermark round, and the `source_snapshot`
over the active versions.

`StreamSemantics` in `tests/test_s02_lineage.py` checks the following.

- **Old and new identities.** The canonical chain is two initial events, a late
  event, a correction and a deletion. It gives sums 30, 60, 90 and 70 mm and
  counts 2, 3, 3 and 2, with four distinct snapshot identities. Each stored
  snapshot keeps its parent and its payload unchanged after later rounds. Old
  identities are never rewritten. A correction or deletion produces a *new*
  identity whose parent is the old one.
- **Exactly-once accepted effects.**
  - An identical transport retry has no new effect.
  - A changed payload under the same version is refused.
  - A stale parent, a missing parent, a watermark rollback, a second release for
    one snapshot, advancing over a pending disclosure, and a release that requires
    DP while the DP backend is unavailable are each refused.
  - Concurrent identical deliveries produce one accepted effect.
  - A simulated crash before commit, after commit, or between the two ledger
    writes recovers to exactly one effect.
  - Tampered cached releases or active state are refused on reopen.
- **Replay determinism.** `snapshot_replay.replay` runs the fixture in canonical
  order, with retries, reordered, and with the correction first. The final source
  state is the same in every run. The head identity is *different* when the
  correction arrives first, because the chain of rounds is different. This is
  intended: two histories that agree on the final data are still different
  lineages. Mutating a row, unit, split, DAG node, expected value or duplicate
  case makes the replay fail.

Further assumptions that are not checked:

- **A6 Correction authority.** A correction or deletion carries a boolean
  authority flag. The reference checks that the flag is present and that the
  correction is versioned. It does not check *who* may set the flag.
- **A7 Deletion scope.** A tombstone removes the record from later snapshots
  only. Earlier snapshot identities, their payloads and any released aggregates
  stay as they were. Deletion is not retroactive erasure. Retention and erasure
  of past releases are policy decisions outside this reference.
- **A8 Single writer and trusted store.** The SQLite file is trusted local
  storage with a single logical writer. Rollback of the whole file is detected
  only against a head that the caller remembers (`stale-or-rolled-back-head`).

## 5. Not established here

- Real-proof binding of these identities. The relation is checked in Python
  only.
- Performance at realistic data sizes. The fixtures have a few rows per
  partition.
- Any statement about a real dataset, the real-world population, or the privacy
  of released counts.
- Review: these tests are written by the same session that maintains the
  modules. Independent review is still required by the issues' `EXTERNAL_REVIEW`
  tier.

## Reproduction

```bash
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_s02_lineage.py -v
```
