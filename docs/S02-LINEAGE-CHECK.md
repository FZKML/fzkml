# S02 bounded lineage check (#117, #98)

One command checks that a *claimed* snapshot identity and set of stream heads
match what the committed synthetic inputs produce. It runs the S02
snapshot/stream replay and the exhaustive ideal-join fixture in the same run.
A proof or release over a wrong, stale or differently preprocessed snapshot is
refused before anything accepts it.

```bash
PYTHONPATH=.:src uv run --locked python scripts/s02_lineage_check.py --output <fresh.json>
PYTHONPATH=.:src uv run --locked python scripts/s02_lineage_check.py --claim wrong-schema-snapshot --output <fresh.json>
```

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `passed` | Every check below held for the honest claim |
| 1 | `failed` | The first failed check is in `failures`, and `checks` is `null` |
| 2 | (argparse) | Usage error, or an output file that already exists. No result is written |

Anything other than exit 0 with `status: passed` is not a pass. That includes
a timeout, a cancellation, or a missing or reused output.

## Inputs (all public synthetic)

`tests/vectors/synthetic/s02-lineage-check-v1.json` pins these inputs by SHA-256:

- `tests/vectors/synthetic/snapshot-stream-replay-v1.json`, the CI-22 replay fixture
- `tests/vectors/synthetic/join-exhaustive-v1.json`, the #98 join fixture

The same file holds three claims, each derived by `seed_fixture()` from those
inputs. The test checks that the committed file regenerates byte for byte.

| Claim | What it asserts | Expected outcome |
| --- | --- | --- |
| `honest` | The initial snapshot identity and the final head of each replay case | passed |
| `stale-head` | The canonical case's head is the round-3 snapshot, a real snapshot from before the deletion | `claimed-stream-head-mismatch:canonical` |
| `wrong-schema-snapshot` | The initial snapshot is built from the same partitions under schema `raw-row-2` | `claimed-initial-snapshot-identity-mismatch` |

## Checks

1. **Pinned inputs.** Each input file must match its pinned SHA-256, or the
   check fails with `pinned-input-drift:<name>`.
2. **Replay.** The four replay cases must reproduce their committed expected
   outcomes: canonical, retries, reordered, and correction-first. The replay
   heads and the logical digest are recorded.
3. **Join.**
   - The ideal-join experiment must reproduce the committed fixture. That covers
     343 states per context, with 127 missing-organisation states.
   - Duplicate keys: 2/3/1 rows give 6 raw tuples for one entity, capped at 2
     with 4 dropped.
   - Missing correspondence: an organisation with no row gives no join.
   - Per-entity bounds, both contexts: the maximum add/remove change is 3/4 and
     the maximum replacement change is 3/2. Neither exceeds its bound.
   - Refusals: a duplicate source key, an unauthorised recipient, and a request
     for private PSI, which is unavailable.
   - Cross-partition duplication: the source key is (organisation, row id), so
     a copy of a row placed in another organisation's partition is accepted as
     a new row. The per-entity cap still bounds its effect: one copy moves the
     output from 3/8 to 3/4, and three copies give 4 matched pairs, 2 dropped,
     and the same 3/4. Both stay within the 3/4 add/remove bound. Detecting
     the copy needs a cross-organisation key, which this reference does not
     have (`CrossPartitionDuplication` in `tests/test_s02_lineage_check.py`).
4. **Claim.** The claimed initial identity must equal the one recomputed from
   the replay fixture's partitions and policy. Each claimed head must equal the
   replayed head, and the claim must name exactly the replayed cases.

## Retained failure

`experiments/s02-lineage-check/wrong-snapshot-result-v1.json` is the result of
the `wrong-schema-snapshot` run, generated from a clean tree at the commit in
its `source` field. The tests check that it is schema-valid, failed for the
expected reason, and was made against the current fixture digest. If the
fixture changes, the retained result must be regenerated.
Its `implementation_digests` describe that source commit. `lineage_check.py` has since
gained a type annotation for mypy 2.5, so its current digest differs; its behavior does not.

## CI

`scripts/validate` runs the tests and both commands, and requires the
wrong-snapshot run to exit 1. Adding a step in `.github/workflows/` is up to
the CI owner (S04). This PR does not edit any workflow.

## Limits

- This is a trusted plaintext reference. There is no ZK proof, PSI, DP or
  authenticated source.
- Completeness is relative to the fixture inventory (see
  `docs/S02-LINEAGE-ASSUMPTIONS.md` where present, or #97).
- The entity bounds assume the fixed entity map. The alias counterexample in the
  join fixture shows what happens when the map is wrong.
- The join universe is small and exhaustive: 3 organisations, 0–2 rows each,
  values ±1. It is not a performance measurement.
