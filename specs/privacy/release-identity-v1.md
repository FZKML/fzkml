# Protected-round release identity, version 1 (OS-06, #194)

Status: research specification, S02 draft. It connects the protected-aggregation
ledger (`crates/fzkml-core/src/aggregation/durable.rs`), the #57 observer
accountant (`src/fzkml_transcript/ledger.py`) and the round receipt (OS-12 #200,
OS-13 #201). It asserts no DP cost, no epsilon value and no deployed privacy
guarantee. Profile: `pilot-a1` (`specs/profiles/pilot-a1.json`, OS-01 #190),
registry profile `protected-aggregation-v1-candidate`, whose DP capability is
`unsupported` in `specifications/protocol-v1.json`.

Reference model: `src/fzkml_transcript/release_identity.py`. Tests:
`tests/test_release_identity.py`. Rejection codes are taken by value from
`specs/rejection-codes-v1.json`.

## What main does today

Line references are to main `ffebb22`.

| Fact | Evidence |
| --- | --- |
| `release_id = hash("one-release-v1", (context_id, accepted_root))`; SHA-256 over the domain, one zero byte and the compact serde JSON of the pair | `aggregation/roles.rs:271`, `aggregation/mod.rs` `hash` |
| One disclosure slot per parent state ID, kept across sessions and aborts | `durable.rs:760`, `durable.rs:1159-1170` |
| One observation row per round (`round` is the primary key), observer fixed to `coordinator` | `durable.rs:757`, `durable.rs:1178-1181` |
| `observe_sum` and `finish` overwrite that single row (`UPDATE … WHERE round=`) | `durable.rs:1247`, `durable.rs:1401` |
| Attempts are append-only by `(round, attempt, outcome)`, including `redelivered` | `durable.rs:758`, `durable.rs:1184`, `durable.rs:1376`, `durable.rs:1423`, `durable.rs:1474` |
| The Rust round never calls the #57 accountant | no caller of `ReferenceAccountant` outside Python |
| The authority, coordinator, recipients and clients run as separate processes (OS-11 #199); the coordinator collects at least two aggregate shares and forwards them to the authority, which reconstructs the sum | `crates/fzkml-run/src/roles.rs:555-595` |

Consequences: recipients, the authority and the public have no row; the
`possibly-exposed-clean-sum` row is replaced, not kept beside the later
`exposed-clean-sum`; and no accountant root reaches any receipt. The runtime check
`python -m fzkml_transcript.run_privacy check --run DIR` reports the missing rows of a
real run as `rows_missing_in_rust` (13 of 14 for the demo round).

## Rules

1. **Identity.** A round's release identity is `release_id` as above. It depends
   only on the context ID and the frozen accepted root. It does not depend on the
   attempt ID, the share subset, the reconstructed sum, the child state, timing or
   the process that computes it. Python recomputes it; the known answer for
   context `00 01 … 1f` and root `c8…c8` is
   `ac73f53513b39785e5f28a8ec1d3266ad253220539d2dae01da531ac7c7aac26`
   (checked against the Rust `hash` function for this draft).
2. **One per parent.** A ledger holds at most one release identity per parent
   state ID. A second context for the same parent is refused at reservation with
   `parent-already-authorized-other-disclosure`. An export in which rows for one
   parent carry two release IDs is refused by the accountant bridge with
   `release-identity-conflict`. OS-07 (`aborted-reservation-v1.md`) defines how
   the ledger continues past a parent whose reservation aborted.
3. **Rows at reservation.** In the same durable transaction that inserts the
   disclosure slot and the permit, the ledger writes one row for every declared
   observer, keyed `(round, observer, kind)` and carrying the release ID. If the
   transaction fails, neither the slot nor any row exists. Calling `reserve`
   again for the same round with a new attempt adds an attempt row and no
   observation row (`INSERT OR IGNORE`).
4. **Append, never replace.** Later steps add rows under new kinds
   (`exposed-clean-sum`, `released-child-state`, abort and successor rows). No row
   is updated or deleted on observation, release, abort, crash or recovery, except
   its accounting `status` (`recorded` → `accounted`).
5. **Classification.** Every `(observer, kind)` has exactly one #57 class from the
   table below. A row with an unlisted pair is refused
   (`unclassified-observation`, requested code).
6. **Redelivery.** Returning an already stored release (same permit, same child)
   is post-processing of a recorded output: it adds an attempt row with outcome
   `redelivered` and no observation row and no accounted event. A different
   child for a released round is `release-decision-substitution`. Timing of a
   redelivery is public metadata that this table does not account.
7. **Receipt fields.** The OS-12 release certificate carries at least:
   `release_id`, `context_id`, `parent_state_id`, `accepted_root`,
   `child_state_id` (null when no child), `phase` (`released`, `aborted`,
   `skipped`), the sorted list of declared observers with rows, and
   `accountant_root`, the SHA-256 of the canonical JSON map from observer to that
   observer's journal root after the round's rows were replayed. The relation,
   profile and key-epoch identifiers come from OS-01/OS-03 and are added by OS-12.

## Declared observers and row classes

Declared observers with ledger rows: `authority`, `coordinator`, `public`,
`recipient-1`, `recipient-2`, `recipient-3`. The authority reconstructs the sum in
`Ledger::finish`; the coordinator holds at least two aggregate shares and receives the
released sum, so both see the clean sum. The observer table
`specs/privacy/observer-views-pilot-a1-v1.json` (S02-E1) lists these observers with
`ledger_rows: true` and adds the runtime observers `auditor`, `operator`, `client-1`,
`client-2` and `client-3`, which the runtime reaches outside the ledger (receipt and
`status`); `tests/test_observer_views.py` keeps the two lists equal to `OBSERVERS` and
`RUNTIME_OBSERVERS`.

| Observer | Kind | Written at | #57 class | Justification |
| --- | --- | --- | --- | --- |
| authority, coordinator | `possibly-exposed-clean-sum` | reserve | explicitly unprotected | the clean sum may be revealed; no DP mechanism |
| public | `reservation-metadata` | reserve | post-processing | public context only (phase and timing) |
| recipient-j | `permit-and-context` | reserve | post-processing | public context only |
| recipient-j | `held-shares-and-aggregate-share` | reserve | computationally hidden | trivial declared bound kappa = 1: no hiding claim until #107 review |
| authority, coordinator | `exposed-clean-sum` | observe | explicitly unprotected | clean sum reconstructed; no DP mechanism |
| authority, coordinator | `released-child-state` | release | post-processing | deterministic rounding of the clean sum |
| public | `released-child-state` | release | explicitly unprotected | released model; no DP mechanism |
| public | `abort-public-reason` | abort after reserve | post-processing | reason depends on public events only |
| public | `abort-private-reason` | abort after reserve | explicitly unprotected | reason may depend on the clean sum |
| public | `no-release-successor` | skip (OS-07) | post-processing | public context only |
| auditor | `receipt-coordinator-view` | each exported receipt (runtime row) | explicitly unprotected | the receipt carries the weighted sum and the aggregate shares |
| operator, client-j | `status-release-view` | release (runtime row) | explicitly unprotected | the `status` release block carries the weighted sum (observer table finding F2) |

Consequences: after any reservation, the authority and coordinator journals have
`unprotected_transcript: true`; after a release, so does the public journal. An
accounted-release claim on such a journal is refused (`unprotected-observation`).
Recipient journals stay untainted but carry kappa = 1, which is the trivial bound
and not a hiding claim. All epsilon and delta values stay `0`; the accountant
policy for every observer has zero limits and no mechanism, because pilot-a1 has
none.

## Accountant bridge

`ReleaseLedger.account(round, accountants)` replays the round's rows, in insertion
order, into one `ReferenceAccountant` journal per observer, then marks the rows
`accounted` and stores the `accountant_root` on the round. The pattern follows
`python/fzkml_math/streaming_data.py:328-345,353-384` (reserve with a stored
observation, authorize in the journal, then mark accounted with the root).
A crash between the ledger commit and the first journal append, or between the
last append and the mark, recovers to the same root: rows are deterministic, and
`ReferenceAccountant.authorize` returns the original receipt for a byte-identical
event. The journals hold synthetic identifiers and payload digests only. A digest
of a small value (the clean sum) is not hiding, so a journal is as sensitive as
the values its observer saw.

## Tests

| Test | Covers |
| --- | --- |
| `test_success_round_records_all_declared_observers` | rules 3, 5, 7 |
| `test_redelivery_adds_no_new_accounted_event` | rules 3, 6 |
| `test_second_release_id_for_same_parent_rejected` | rule 2 (ledger and bridge) |
| `test_explicitly_unprotected_row_blocks_accounted_release` | class table, `unprotected-observation` |
| `test_release_id_independent_of_attempt_and_output` | rule 1 |
| `test_release_id_matches_rust_known_answer` | rule 1 against Rust |
| `test_crash_after_reserve_keeps_possibly_exposed_for_every_observer` | rules 3, 4 (atomic reservation, retention across abort) |
| `test_crash_between_ledger_commit_and_accountant_append_recovers_same_root` | bridge recovery |
| `test_every_code_is_registered_or_requested` | codes by value |

Command: `PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_release_identity.py -v`.
Evidence: `PYTHONPATH=src uv run --locked python -m fzkml_transcript.release_identity`
prints the observation list, the per-observer `summary()` (coordinator, authority
and public with `unprotected_transcript: true`) and the rule 7 receipt fields.

## Runtime check of a real round

`src/fzkml_transcript/run_privacy.py` reads a run directory without editing it. It
recomputes `release_id` in Python and checks that the ledger release row, the disclosure
slot, the hash-chained events (one `disclosure-reserved`, `clean-sum-observed`,
`round-released` and `release-published` per release; chain recomputed), the certificate,
the outbox payload and the byte-identical publication file, the receipt (certificate,
permit and every share), the coordinator result and every log line carry that one
identity. It then replays the Rust round, attempt by attempt, into `ReleaseLedger`. The
Python attempts must equal the Rust attempts, so a redelivery adds an attempt and no
row. It accounts the rows, plus the runtime rows above, into one journal per observer.
Tests: `tests/test_observer_views.py` on the fixture
`tests/vectors/run/pilot-a1-demo-export-v1.json` exported from `scripts/demo-multiprocess`
on main `ffebb22` (authority killed at K4, so the round has a `redelivered` attempt).

## Change request to S03 (`durable.rs`, single editor)

1. Replace `observations (round BLOB PRIMARY KEY, value BLOB NOT NULL)` with
   `observations (round BLOB NOT NULL, observer TEXT NOT NULL, kind TEXT NOT NULL,
   release BLOB NOT NULL, ordinal INTEGER NOT NULL, value BLOB NOT NULL,
   status TEXT NOT NULL DEFAULT 'recorded', PRIMARY KEY(round, observer, kind))`.
   An existing single-row ledger is not migrated in place: it is a new ledger
   version (open fails on the old schema with `wrong-ledger-authority-or-genesis`
   or a new code).
2. In `reserve`, inside the existing immediate transaction and after the
   disclosure slot insert, `INSERT OR IGNORE` one row per entry of the
   reservation set above, each with the permit's `release_id`.
3. In `observe_sum`, open an immediate transaction and `INSERT OR IGNORE` the two
   `exposed-clean-sum` rows; remove the `UPDATE observations` statements in
   `observe_sum` and `finish`. In `finish`, insert the three
   `released-child-state` rows in the release transaction. A redelivery inserts no
   observation row.
4. `abort` after a reservation inserts the public abort row whose kind follows
   the public-reason list (`operator-cancel`, `recipient-timeout`,
   `credential-revoked`, `authority-shutdown`); `abort` therefore takes a reason.
5. `observation(context)` becomes `observations(context) -> Vec<Observation>`,
   and `Observation` gains `ordinal` and `status`; `Released` or the OS-12
   certificate gains `accountant_root`, written by a separate
   `mark_accounted(round, root)` call after the Python (or future Rust) bridge
   replays the rows.
6. Rust tests with the names in the table above, asserting codes by value, plus a
   test that `release_id` for context `00…1f` and root `c8…c8` equals the known
   answer.

## Remaining limitations

Rows record declared views, not what a process actually leaked. No DP cost is
assigned and no mechanism exists for pilot-a1. Storage and the local hash chain
are trusted; a journal rewrite is not detected without an external anchor. The
`accountant_root` covers the observers declared here only. Open decision: DEC-9
(release audience, system of record). Until S03 applies the change request, the
Rust ledger keeps one coordinator row per round and this specification is met by
the Python reference only.

### Runtime reader compatibility

The Python reader accepts a single synthetic round in either of these tested
layouts. Use the same reader command for each checkout.

| Runtime revision | Ledger and publication | Observed result |
| --- | --- | --- |
| `20b2da2d545e71a706021da5506130dcaa20b01f` | Historical single-row ledger and publication with a certificate | One recorded coordinator row and 22 checked canaries. The historical publication included coordinator-only fields. |
| `2da0d65f14b8fad31ce12dbd0824dc15bdadf53f` (PR #263) | Ledger v3 and `fzkml-release-publication-v2` | All 14 expected rows, one cached redelivery and 13 checked ciphertext or aggregate-share canaries with zero findings. |

```sh
# In the pinned runtime checkout, with a fresh private output directory.
./scripts/demo-multiprocess "$OUT"
# In the reader checkout.
PYTHONPATH=.:src uv run --locked python -m fzkml_transcript.run_privacy check --run "$OUT"
```

The v3 reader selects round, observer, kind, release, ordinal and status from
the declared columns. It never selects or exports the observation value.
It recomputes the release ID from the round identifier and accepted root,
cross-checks the coordinator-only ledger certificate and receipt, and matches
the published bytes to the committed outbox. The runtime v2 public object
has exactly `version`, `release_id`, `model_id`, `model` and `roots`.
The root keys are `context`, `accepted_root`, `parent_state` and `child_state`.
The runtime operator and client status release block has only `release_id`
and `model`. The pinned runtime test
`canary_client_inputs_release_computed_model_and_never_leak` exercised the
actual live views for all three clients and the operator.

On the successful run there were 9 reservation rows, 2 exposed-sum rows
and 3 released-state rows. The redacted reference root was unchanged when
the cached attempt was removed from the replay. A separate private runtime
test driver reserved disclosure, observed the sum and called operator abort.
The bridge recovered the 9 reservation rows, both existing exposure rows
and the public abort-reason row, with no release. Reserved abort history
stays visible. The exact runtime test for a private reason also passed.
No raw observations, share values or abort reasons are emitted by the bridge.

The Python root in this check is a reference commitment to the redacted
observation identifiers and classifications, including the separately
classified auditor receipt view. It is not compared to the runtime root.
The live success ledger had all 14 rows in `recorded` status and no stored
accountant root. The runtime's `mark_accounted` operation records an exact
ordinal prefix on the round after replay. The existing signed certificate
field `observer_ledger_root` commits to the event chain and has a different
scope. Binding an accountant root and its covered row count into receipt
evidence is pending #194. That field would require full replay before receipt
issuance or a separately authenticated later attestation.

These observations cover one fixed-cohort, synthetic, single-host runtime
configuration. The released model, exposed clean sum and data-dependent
private abort remain explicitly unprotected in their respective views.
No timing, subsampling amplification or deployment privacy claim follows.
