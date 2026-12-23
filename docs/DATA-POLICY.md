# Pilot data policy v0.1 (DRAFT)

**Status: draft, synthetic placeholder.** The current version 0.3.0 still says
`PLACEHOLDER-DEC-9` for the retention periods and the data-rights owner. The maintainer accepted
the periods and rules on 2026-12-23. They take effect with version 0.4.0, which is only a draft.
The maintainer is the data-rights owner from that version on. Nothing in this document is legal advice, a statement about
consent obtained from real people, or a production, security or differential-privacy
claim. Issue: OS-08 (#196). Parents: #25, #101.

## Sources of truth

| Item | File |
| --- | --- |
| Consent-policy document (machine-readable, versioned) | `specs/policy/consent-policy-pilot-a1-0.3.0.json` (current; 0.1.0 and 0.2.0 kept) |
| Its schema | `schemas/consent-policy-1.0.0.json` |
| Version → digest pins | `specs/policy/consent-policy-history.json` |
| Digest, inventory and deletion code | `python/fzkml_math/data_policy.py` |
| Exercise command | `scripts/exercise_data_policy.py` |
| Exercise report schema | `schemas/data-policy-exercise-report-1.0.0.json` |
| Tests | `tests/test_data_policy.py`, `tests/test_data_policy_run.py`, `tests/test_correction_log.py` |
| Next version (draft, not in the history file, not bound by any State) | `specs/policy/draft/consent-policy-pilot-a1-0.4.0.json` |
| Accepted decisions and open points | `docs/DEC-9-RETENTION-PACKET.md` |
| Owner, readers, copies and deletion of every artifact | `docs/LIFECYCLE-PILOT-A1.md` |

The `consent_policy_digest` that OS-05 (#193) binds into a round is
`data_lineage.digest("consent-policy", document)`: SHA-256 over
`FZK-S02-DATA-01\0consent-policy\0` and the canonical JSON of the whole document
(sorted keys, no whitespace). Version 0.1.0 pins to
`e259a477787151d51b78e06afedadadb11020637713830c1a76ca5a8e92c6121`. Version 0.2.0
pins to `89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7`; it adds
the `fzkml-ledger-v2` tables (`runs`, `events`, `rejections`, `releases`, `outbox`,
`rotations`, OS-10/OS-12/OS-17) as receipt evidence and names the durable
recipient store (OS-14). Version 0.3.0 pins to
`3db65f5c0fa19a56b4c10cf55c386b2b329a4a284088ecf296fc0523fd4a831e`; it adds the
`skips` table (authority-signed skip certificates for aborted reservations, #296) as
receipt evidence. State v2 binds the digest of the highest pinned version, so every
State and Context id changes with it.

## Versioning rule

A pinned version maps to exactly one digest. Any change to the document, including a
typo, requires a new and higher version entry in the history file; entries are never
edited or removed. `check_history` rejects a changed document under a pinned version,
and a version that is not higher than every pinned one, with `consent-policy-version`.
A new version changes the digest, so (the binding is inside the proved context since
Context/State v2, OS-27 #215) a round opened under the old policy no longer verifies under
the new one.

## Retention classes

| Class | Deletable | Rule |
| --- | --- | --- |
| `source-deletable` | yes, by the owning client | Source rows and snapshot openings. Deleting the salt makes the public snapshot commitment unopenable. |
| `terminal-deletable` | yes, once the round is released, aborted or skipped | Private recipient payloads; not needed to re-verify a receipt. Refused while the round is open or frozen. |
| `receipt-evidence` | no | Records a receipt or a later round depends on. Corrected only by appending. |
| `observation-permanent` | no | Reserved or released observations and observer-journal rows; deleting them would understate exposure. |
| `operational-deletable` | yes | Profiling reports, logs, temporary directories. |

Periods in version 0.3.0: `PLACEHOLDER-DEC-9`. Accepted periods for version 0.4.0: see
`docs/DEC-9-RETENTION-PACKET.md`.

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
| `ledger-skips` | authority | SQLite `skips` | authority-signed skip certificates for aborted reservations | receipt-evidence |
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
   the round's ledger phase is `released`, `aborted` or `skipped`. A skipped round is an
   aborted round that a skip certificate ended (#195), so the policy's rule for aborted
   rounds applies to it and the policy version does not change. Any request for a retained
   class is refused with `retained-artifact-deletion`.
4. Execute step by step against an append-only, fsynced log (`planned`, `start`,
   `done`, `resumed`). A step whose target bytes changed since planning stops the run.
   An interrupted run resumes from the log and completes each step exactly once.
5. Report deleted and retained instances with digests and check that every retained
   instance is byte-identical before and after.

Correction: a wrong record is corrected by appending a new signed record that
references it; the original stays. `python/fzkml_math/correction_log.py` is a reference for
synthetic runs. It chains records by hash but does not sign them, and it refuses every
correction until the caller names an authorized person. The runtime has no correction command.

## Reproduction

```sh
PYTHONPATH=.:src uv run --locked python scripts/exercise_data_policy.py --output "$(mktemp -d)/report.json"
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_data_policy -v
```

## Exercise on a real synthetic run

On runtime PR #263 at `2da0d65f14b8fad31ce12dbd0824dc15bdadf53f`, build and
run the release demo in a private disposable directory. From the policy checkout:

```sh
PYTHONPATH=.:src uv run --locked python scripts/exercise_data_policy.py \
  --run "$OUT" --runtime "$RUNTIME/target/release/fzkml-run" \
  --verifier "$RUNTIME/target/release/fzkml-verify" --output "$PRIVATE_REPORT"
```

The exercise opens the original for copying only. The runtime command removed
three packets per copied recipient database and wrote three persistent
`forgotten` tombstones. A fresh command process returned zero removals for each.
The release receipt still verified, and the retained ledger rows, publication,
trust anchors and receipt checked by the exercise stayed byte-identical.
The pinned runtime's
`recipient_forget_after_release_purges_store_and_refuses_later_requests`
test exercised a live nonterminal refusal, in-use refusal and a fresh-process
recovery after fault F1 between deletion and purge.

The scan matched 18 distinct 32-byte ciphertext slices before deletion and
zero afterward in the copied recipient SQLite databases and sidecars. **All 18 slices are
still in the clients' retry caches** (`run/client-retry/client-N/material.json`), because
`recipient-forget` does not reach them. The report lists them under `still_in_other_files`.
The accepted rule is to delete both (`docs/DEC-9-RETENTION-PACKET.md`). With the
`client-forget` command of PR #432, the exercise deletes both and finds no slice in any file of
the copied run (`docs/LIFECYCLE-PILOT-A1.md`). The scan
does not cover backups, other recipients' copies, operating-system caches or
physical storage. The data-rights owner is the maintainer from version 0.4.0 on. The consent-policy version and digest are unchanged.
