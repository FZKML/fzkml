# Lifecycle of pilot-a1 artifacts (#193, #196)

**Status: draft.** It follows consent policy 0.4.0, which is accepted but not active. It covers
synthetic runs only and is not legal advice.

Machine-readable contract: `specs/policy/draft/lifecycle-pilot-a1-v1.json`. Checker:
`python/fzkml_math/lifecycle.py`. Tests: `tests/test_lifecycle.py`.

"Readers" is a rule, not an access check. On one host, the operator can read every file.

## Digests bound into each round

| Field | Where | Changes | Private opening | If the opening is deleted |
| --- | --- | --- | --- | --- |
| snapshot | State.snapshot: v2 a synthetic digest; v3 the root over the three salted commitments | per-round | `client-snapshot-opening` | the receipt still verifies; nobody can show which rows the commitment covers |
| salted-commitment | v3 only: one per client in the roster encoding | per-round | `client-snapshot-opening` | as for the snapshot; without the salt a small data domain cannot be searched either |
| schema | v3 only; v2 binds no schema | fixed-per-ledger | none | not applicable |
| preprocessing | State.preprocessing: v2 a synthetic digest; v3 the digest of the admitted steps | fixed-per-ledger | none | not applicable |
| consent-policy | State.policy: the digest of the highest version in the history file | fixed-per-ledger | none | not applicable |
| round-metadata | Context: session, round, parent, parent_release, supersedes, expires_at | per-round | none | not applicable |

These digests are public and part of a signed context, so nobody can delete them. v3 is a
candidate only (#193).

## Deletable artifacts

| Artifact | Owner | Readers | When | How | Other copies | Effect |
| --- | --- | --- | --- | --- | --- | --- |
| `client-source-partition` | training-client | training-client | the round is released, aborted or skipped | the client deletes its own file (by hand) | external: released aggregates and models derived from the rows | the public commitment can no longer be opened; the receipt still verifies |
| `client-snapshot-opening` | training-client | training-client | the round is released, aborted or skipped | the client deletes its own file (by hand) | external: released aggregates and models derived from the rows | the public commitment can no longer be opened; the receipt still verifies |
| `recipient-private-packet` | aggregation-recipient | aggregation-recipient | the round is released, aborted or skipped | fzkml-run recipient-forget | client-retry-cache | the holder can no longer resend or open packets; the receipt still verifies |
| `client-retry-cache` | training-client | training-client | the round is released, aborted or skipped | fzkml-run client-forget (in PR #432, not on `main`) | recipient-private-packet | the holder can no longer resend or open packets; the receipt still verifies |
| `recipient-store-meta` | aggregation-recipient | aggregation-recipient | the round is released, aborted or skipped | fzkml-run recipient-forget | none listed | the holder can no longer resend or open packets; the receipt still verifies |
| `run-report` | operator | operator | 30 days have passed | the operator deletes the file (by hand) | none listed | faults are harder to trace |
| `coordinator-result` | coordinator | coordinator, operator | 30 days have passed | the operator deletes the file (by hand) | exported-receipt | faults are harder to trace |
| `role-logs` | operator | operator | 30 days have passed | the operator deletes the files (by hand) | none listed | faults are harder to trace |
| `enrollments` | training-client | training-client, issuer | 30 days have passed | the operator deletes the files (by hand) | none listed | faults are harder to trace |
| `retired-authority-key` | authority | authority | the rotation is confirmed and a ledger backup exists | the authority destroys the file (by hand) | external: setups copied by next-round before PR #397 | none |
| `active-authority-key` | authority | authority | the key is replaced; custody is not decided (DEC-5) | none (undecided) | none listed | the ledger cannot be opened for writing, and no release, checkpoint or hand-over can be signed |
| `set-aside-authority-key` | authority | authority | not decided (DEC-5); at least the rotation has finished and no ledger uses the key | none (undecided) | none listed | a ledger that uses the key can no longer continue |
| `interrupted-ledger-copy` | authority | authority, operator | the interrupted command was run again and finished | running the command again replaces the file (undecided) | none listed | none |
| `active-private-keys` | each role | training-client, aggregation-recipient, issuer | the key is replaced; custody is not decided (DEC-5) | none (undecided) | none listed | the holder can no longer resend or open packets; the receipt still verifies |

## Artifacts that are never deleted

A wrong record is corrected by adding a new one.

| Artifact | Owner | Readers | Other copies | Why it stays |
| --- | --- | --- | --- | --- |
| `recipient-forgotten-marker` | aggregation-recipient | aggregation-recipient, operator | none listed | without it, a past exposure or change would be hidden |
| `ledger-meta` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-rounds` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-accepted` | authority | authority, operator | ledger-backup; exported-receipt | without it, a receipt or the round chain can no longer be checked |
| `ledger-revoked` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-attempts` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-session-slots` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-disclosure-slots` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-runs` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-events` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-rejections` | authority | authority, operator | ledger-backup | without it, a receipt or the round chain can no longer be checked |
| `ledger-releases` | authority | authority, coordinator, operator, auditor | ledger-backup; exported-receipt | without it, a receipt or the round chain can no longer be checked |
| `ledger-outbox` | authority | authority, operator | ledger-backup; published-release | without it, a receipt or the round chain can no longer be checked |
| `ledger-rotations` | authority | authority, operator | ledger-backup; exported-receipt | without it, a receipt or the round chain can no longer be checked |
| `ledger-skips` | authority | authority, operator | ledger-backup; external: exported skip certificates | without it, a receipt or the round chain can no longer be checked |
| `ledger-observations` | authority | authority, operator, observer-accountant | ledger-backup; observer-journal | without it, a past exposure or change would be hidden |
| `observer-journal` | observer-accountant | observer-accountant | none listed | without it, a past exposure or change would be hidden |
| `verifying-key` | setup-party | public | setup-public | without it, a receipt or the round chain can no longer be checked |
| `published-release` | authority | public | external: anyone who downloaded it | without it, a receipt or the round chain can no longer be checked |
| `exported-receipt` | operator | coordinator, auditor | external: anyone who received it | without it, a receipt or the round chain can no longer be checked |
| `setup-public` | issuer | public | none listed | without it, a receipt or the round chain can no longer be checked |
| `client-credentials` | issuer | training-client, authority, auditor | ledger-accepted; exported-receipt | without it, a receipt or the round chain can no longer be checked |
| `ledger-backup` | authority | authority, operator | none listed | without it, a receipt or the round chain can no longer be checked |
| `correction-record` | data-rights-owner | authority, auditor, operator | none listed | without it, a past exposure or change would be hidden |
| `deletion-log` | operator | operator, auditor | none listed | without it, a past exposure or change would be hidden |
| `replaced-ledger` | authority | authority, operator | none listed | without it, a past exposure or change would be hidden |

Some rows cover several files:

- `role-logs` includes `run/metrics/` and `run/output/`.
- `client-retry-cache` is `material.json`, the `ack-*` files and interrupted `.retry-*` writes.
  `client-forget` deletes them for one client. The empty directory stays on purpose: it blocks a
  second contribution.
- `ledger-backup` includes the signed checkpoint. A restore needs it to refuse an old backup.
- `set-aside-authority-key` covers `authority.abandoned-<public key>.key` and `authority.pending.key`.
  An abandoned key can still be the active key of another ledger.
- `replaced-ledger` (`ledger.replaced-<time>`) and `interrupted-ledger-copy` (`<backup>.partial`,
  `<ledger>.restoring`) come with PR #436, which is not on `main`. Each can hold a full ledger. A
  replaced ledger may hold the only copy of events after the backup.
- `active-private-keys` covers all role keys except the authority key.

## Deletion and correction requests

The data-rights owner approves. The approver is never the person who asks, and never the
operator of the run. The owner operates the pilot runs (decided on 2026-12-23), and no second
approver is named. So every request for a pilot run stays refused. Deletions listed above under
"When" need no request.

A deletion does not reach released models, aggregates, exported receipts or downloads. It gives
no privacy budget back.

## Deadlines are the operator's job

| Rule | Deadline | Enforced by a program? |
| --- | --- | --- |
| Packets and retry copies (`terminal-deletable`) | 7 days after the round ends | no |
| Logs, role output, reports (`operational-deletable`) | 30 days | no |
| A round must have ended before its packets go | not a deadline | **yes**, both commands refuse otherwise |
| Receipts and observations are kept | the ledger's lifetime | no command deletes them; the operator still can |

`lifecycle.overdue` says whether an artifact is late. It deletes nothing, and nothing calls it on
a schedule.

## Demonstration on a synthetic run

Run on 2026-12-23 with the runtime of PR #432 (`7088dd2`), on a copy of one released round:

| Check | With `client-forget` | Runtime without it |
| --- | --- | --- |
| Sealed packets left in the recipient stores | 0 of 9 | 0 of 9 |
| Packet slices found in any other file | **0 of 18** | **18 of 18**, in the three client caches |
| Retry files deleted | 12 | 0 |
| Ledger, observations and published files | byte-identical | byte-identical |
| Requests to delete a retained artifact | refused | refused |
| Receipt check after deletion | accepted | accepted |

The recipient keys, disk blocks and backups are outside this check.

```bash
PYTHONPATH=.:src uv run --locked python scripts/exercise_data_policy.py --run RUN_DIR \
  --runtime fzkml-run --verifier fzkml-verify --output report.json
```

### Scenarios

`scripts/exercise_deletion_scenarios.py` starts its own synthetic rounds and deletes only what it
created. `scripts/validate-aggregation` runs it on every pull request. `client-forget` (PR #432)
is not on `main` yet. Until then, that run leaves the client copies in place, and its report says
so.

Result with PRs #393, #432 and #436 (a local merge with `main`, 2026-12-23):

| Scenario | Result |
| --- | --- |
| Active round, open or reserved | refused with `recipient-forget-not-terminal`; every copy unchanged |
| Released | no sealed packet slice left in any file |
| Aborted after a reservation | same |
| Skipped | same |
| Deletion stopped halfway, then run again | same |
| Deletion repeated | nothing more to delete, no error |
| Unknown round, or another run's ledger | refused with `recipient-forget-unknown-round` |
| Another client's cache | refused with `private-file-read`; the cache stays |
| Unknown file in a client's directory | kept and counted under `left` |
| Unknown file beside the client directories | kept, but **not** counted |
| Ledger rows and the receipt | rows identical; the receipt still verifies |

Unauthorized corrections are refused by the reference (`tests/test_correction_log.py`). The runtime
has no correction command.

The same run stops a backup and a restore at each fault point. These files appear, and the
inventory lists all of them:

| File | When | Deletable? |
| --- | --- | --- |
| `backup.sqlite.partial` | the backup was stopped | not decided; the next backup replaces it |
| `ledger.sqlite.restoring` | the restore was stopped | not decided; the next restore replaces it |
| `ledger.replaced-<time>`, `-wal`, `-shm` | after every restore | no |
| `ledger.sqlite-wal`, `-shm` | while a process has the ledger open, or after a crash | no; the `-wal` can hold committed rows |

```bash
PYTHONPATH=.:src uv run --locked python scripts/exercise_deletion_scenarios.py \
  --runtime fzkml-run --verifier fzkml-verify --output report.json
```

## Still to decide (DEC-9 and DEC-5)

1. Nothing to decide now: the role of second approver stays empty on purpose
   ([decision of 2026-12-23](https://github.com/FZKML/fzkml/issues/234#issuecomment-8012682803)).
   The maintainer operates the pilot runs and so cannot approve. Requests for them stay refused.
2. Who holds private keys, and when are they destroyed? (DEC-5)
3. What happens to old setups that still hold a retired authority key (#346)?
   The accepted rule also does not cover abandoned authority keys. Another ledger may still use one.
4. Should a program enforce the 7 and 30 days? Today the operator must remember them.
5. Which key signs an approval? The reference log is chained by hash and not signed.
