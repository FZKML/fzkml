# Pilot data policy v0.1 (DRAFT)

**Status: draft, synthetic placeholder.** The policy text, the retention periods and the
data-rights owner are maintainer decisions (DEC-9) and are written here as
`PLACEHOLDER-DEC-9`. Nothing in this document is legal advice, a statement about
consent obtained from real people, or a production, security or differential-privacy
claim. Issue: OS-08 (#196). Parents: #25, #101.

## Sources of truth

| Item | File |
| --- | --- |
| Consent-policy document (machine-readable, versioned) | `specs/policy/consent-policy-pilot-a1-0.2.0.json` (current; 0.1.0 kept) |
| Its schema | `schemas/consent-policy-1.0.0.json` |
| Version → digest pins | `specs/policy/consent-policy-history.json` |
| Digest, inventory and deletion code | `python/fzkml_math/data_policy.py` |
| Exercise command | `scripts/exercise_data_policy.py` |
| Exercise report schema | `schemas/data-policy-exercise-report-1.0.0.json` |
| Tests | `tests/test_data_policy.py` |

The `consent_policy_digest` that OS-05 (#193) binds into a round is
`data_lineage.digest("consent-policy", document)`: SHA-256 over
`FZK-S02-DATA-01\0consent-policy\0` and the canonical JSON of the whole document
(sorted keys, no whitespace). Version 0.1.0 pins to
`e259a477787151d51b78e06afedadadb11020637713830c1a76ca5a8e92c6121`. Version 0.2.0
pins to `89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7`; it adds
the `fzkml-ledger-v2` tables (`runs`, `events`, `rejections`, `releases`, `outbox`,
`rotations`, OS-10/OS-12/OS-17) as receipt evidence and names the durable
recipient store (OS-14).

## Versioning rule

A pinned version maps to exactly one digest. Any change to the document, including a
typo, requires a new and higher version entry in the history file; entries are never
edited or removed. `check_history` rejects a changed document under a pinned version,
and a version that is not higher than every pinned one, with `consent-policy-version`.
A new version changes the digest, so (once the binding is inside the proved context,
OS-27 #215) a round opened under the old policy no longer verifies under the new one.

## Retention classes

| Class | Deletable | Rule |
| --- | --- | --- |
| `source-deletable` | yes, by the owning client | Source rows and snapshot openings. Deleting the salt makes the public snapshot commitment unopenable. |
| `terminal-deletable` | yes, once the round is released or aborted | Private recipient payloads; not needed to re-verify a receipt. Refused while the round is open or frozen. |
| `receipt-evidence` | no | Records a receipt or a later round depends on. Corrected only by appending. |
| `observation-permanent` | no | Reserved or released observations and observer-journal rows; deleting them would understate exposure. |
| `operational-deletable` | yes | Profiling reports, logs, temporary directories. |

Periods for every class: `PLACEHOLDER-DEC-9`.

## Inventory of durable run artifacts

| Artifact | Owner | Store | Contents | Class |
| --- | --- | --- | --- | --- |
| `client-source-partition` | training client | client file | synthetic raw rows and partition digest | source-deletable |
| `client-snapshot-opening` | training client | client file | selected rows, manifest, commitment salt | source-deletable |
| `recipient-private-packet` | recipient | `Recipient.stored`, or the durable recipient store (OS-14) | Shamir share and blinding per contribution | terminal-deletable |
| `ledger-meta` | authority | SQLite `meta` | authority/issuer/genesis binding, head state | receipt-evidence |
| `ledger-rounds` | authority | SQLite `rounds` | context, phase, accepted root, permit, result | receipt-evidence |
| `ledger-accepted` | authority | SQLite `accepted` | public contributions and availability receipts | receipt-evidence |
| `ledger-revoked` | authority | SQLite `revoked` | revoked credential serials | receipt-evidence |
| `ledger-observations` | authority | SQLite `observations` | reserved and released coordinator observations | observation-permanent |
| `ledger-attempts` | authority | SQLite `attempts` | reservation/release attempt IDs | receipt-evidence |
| `ledger-session-slots` | authority | SQLite `session_slots` | session sequence → round | receipt-evidence |
| `ledger-disclosure-slots` | authority | SQLite `disclosure_slots` | parent → disclosed round | receipt-evidence |
| `ledger-runs` | authority | SQLite `runs` | run id, session, context, signed manifest, binding | receipt-evidence |
| `ledger-events` | authority | SQLite `events` | hash-chained run events | receipt-evidence |
| `ledger-rejections` | authority | SQLite `rejections` | refusal code per round and serial | receipt-evidence |
| `ledger-releases` | authority | SQLite `releases` | signed release certificate and shares used | receipt-evidence |
| `ledger-outbox` | authority | SQLite `outbox` | publication payload and state | receipt-evidence |
| `ledger-rotations` | authority | SQLite `rotations` | authority rotation records and hand-over certificates | receipt-evidence |
| `observer-journal` | observer accountant | `ReferenceAccountant` journal | hash-chained declared observations | observation-permanent |
| `verifying-key` | setup party | key directory (OS-03) | verifying key and registry entry | receipt-evidence |
| `run-report` | operator | report file | timings, byte counts, public IDs | operational-deletable |

The ledger rows are the tables created in `crates/fzkml-core/src/aggregation/durable.rs`.
`test_inventory_covers_every_durable_ledger_table` fails if a `CREATE TABLE` statement
there changes or a table is added without an inventory entry.

## Deletion procedure (synthetic runs)

1. Load and schema-check the policy; check its version against the history file.
2. Inventory every stored artifact instance with its SHA-256.
3. Plan: every instance whose class is deletable, and for recipient payloads only when
   the round's ledger phase is `released` or `aborted`. Any request for a retained
   class is refused with `retained-artifact-deletion`.
4. Execute step by step against an append-only, fsynced log (`planned`, `start`,
   `done`, `resumed`). A step whose target bytes changed since planning stops the run.
   An interrupted run resumes from the log and completes each step exactly once.
5. Report deleted and retained instances with digests and check that every retained
   instance is byte-identical before and after.

Correction: a wrong record is corrected by appending a new signed record that
references it; the original stays.

## Reproduction

```sh
PYTHONPATH=.:src uv run --locked python scripts/exercise_data_policy.py --output "$(mktemp -d)/report.json"
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_data_policy -v
```

## Exercise on a real run (`--run`)

`python/fzkml_math/run_data_policy.py` applies this policy to the files a multi-process
run leaves (`scripts/demo-multiprocess OUT`), on a copy; the original is not modified.

```bash
PYTHONPATH=.:src uv run --locked python scripts/exercise_data_policy.py --run OUT --verifier target/release/fzkml-verify --output report.json
```

```bash
FZKML_RUN_DIR=OUT FZKML_VERIFY=target/release/fzkml-verify PYTHONPATH=.:src uv run --locked python -m unittest tests.test_data_policy_run -v
```

It inventories every ledger row, every recipient-store packet row and every file, deletes
the packets of terminal rounds with the SQL of `DurableRecipient::forget`
(`crates/fzkml-core/src/aggregation/recipient_store.rs`), logged and resumable, then
re-verifies the receipt with `fzkml-verify receipt`. Result on a demo run from main
`ffebb22` (one released round, K4 restart, durable recipients):

| Check | Result |
| --- | --- |
| terminal-round packets deleted | 9 of 9 (3 per recipient store); no packet of a non-terminal round is touched (synthetic test) |
| deleted share and blind scalars still on disk after the `forget()` SQL | **6 of 18** (WAL and freed pages); 0 after `secure_delete`, `VACUUM` and a WAL checkpoint |
| retained artifacts (`receipt-evidence`, `observation-permanent`) | byte-identical before and after; every deletion request refused with `retained-artifact-deletion` |
| `deleted_run_still_verifies_receipt` | `fzkml-verify receipt` exit 0, `"accepted":true` after the deletion |
| files the inventory does not name | 54 (logs, metrics, publication, receipt, coordinator result, setup files and keys, checkpoint, backup); reported with a proposed class and `decision: open`, never deleted |

So deleting rows is not deleting data: `forget()` (called by no `fzkml-run` command on
main) leaves deleted share bytes in the store files until the freed pages are
overwritten. Request to S03: `forget` sets `PRAGMA secure_delete=ON`, then runs `VACUUM`
and `PRAGMA wal_checkpoint(TRUNCATE)` (or deletes the store file once no context
remains), with a Rust test that searches the store files for a deleted frame's scalars.

## Open items

* DEC-9: policy text, retention periods, data-rights owner (maintainer). The real-run
  exercise reports both as unresolved and does not decide them.
* The policy inventory names 20 artifacts; a real run has 54 further files (above). Only
  a new policy version can classify them; the proposed classes are S02's and need the
  maintainer's decision. A new version changes `consent_policy_digest`, which Context/State
  v2 (OS-27 #215, PR #244) binds into the proved state, so S01 must be told first.
* The synthetic exercise (`--output` without `--run`) still mirrors the `durable.rs`
  tables with synthetic rows; the real-run exercise reads a ledger written by the Rust
  demo.
* Published exports and their tombstones are OS-24 (#212).

## Limitations

Deletion does not reach copies held by other parties, nor already-released aggregates
and models. Digests bind representations, not truth, consent, completeness or rights.
