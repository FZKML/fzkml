# Continuing a protected-round ledger after an aborted reservation, version 1 (OS-07, #195)

Status: research specification, S02 draft. It states how the protected-aggregation
ledger behaves on main after a disclosure reservation is aborted, compares ways to
continue, and recommends one rule. It asserts no DP cost and no deployed guarantee.
It builds on `release-identity-v1.md` (OS-06, #194), whose rows and classes it
reuses. Reference model: `ReleaseLedger.skip` in
`src/fzkml_transcript/release_identity.py`; tests: class `AbortedReservationTests`
in `tests/test_release_identity.py`.

## Behaviour on main

| Step | Behaviour | Evidence |
| --- | --- | --- |
| Abort | Allowed in every phase except `released`; sets `aborted` and appends an `aborted` attempt | `durable.rs:475-496` |
| Release after abort | `observe_sum` refuses an aborted round (`unreserved-or-aborted-observation`); `finish` also requires `observing` (`immutable-abort-decision`) | `durable.rs:362-367`, `durable.rs:448` |
| Re-reserve the aborted round | Phase `aborted` is not accepted (`reserve-round-state`) | `durable.rs:290-294` |
| Other context, same parent | The parent's disclosure slot names the aborted round forever (`parent-already-authorized-other-disclosure`) | `durable.rs:92`, `durable.rs:312-327`; test `tests.rs:554-584` |
| Same session and sequence | Refused (`session-round-equivocation`) | `durable.rs:155-170` |
| Head | Only `finish` moves the head | `durable.rs:465` |
| Exposure record | The reservation row is kept after abort; an observed sum stays `exposed-clean-sum` | `durable.rs:333-336`, `tests.rs:274-352` |

Two cases follow.

* **Abort before reservation** (phase `open` or `frozen`): no disclosure slot
  exists. The ledger continues by beginning a new context with a new session ID
  on the same parent. This already works on main: `begin` accepts a new session
  on the same parent (`tests.rs:569-571`), and `reserve` inserts the parent's slot
  when none exists (`durable.rs:312-327`). No new rule is needed.
* **Abort after reservation** (phase `observing`): the parent is permanently
  bound to the aborted round. No context can release a successor of that parent,
  and the head never moves again. The ledger is at a dead end. The only way on is
  a new ledger, which `docs/PROTECTED-AGGREGATION.md:155-157` calls a new trust
  domain, not recovery of the old one. `docs/PROTECTED-AGGREGATION.md:130-134`
  records this as deliberate.

A single lost recipient store after reservation (`tests.rs:554-566`) is therefore
enough to end a ledger.

## Options

| Option | Rule | Privacy consequence | Main objection |
| --- | --- | --- | --- |
| A. Dead end (today) | Start a new ledger whose genesis cites the old head and its observation rows | None beyond today | Breaks the one-authority chain; every abort after reservation costs a trust-domain change; the exposure record must be carried by hand |
| B. Resume the reserved round | Make abort after reservation non-final; allow release of the same `release_id` | Releases at most the value already reserved | Contradicts the immutable abort decision (`specifications/protocol-v1.md:89-92`, #49); abort reasons such as a revoked credential or a bad share make the old result unusable |
| C. Second disclosure for the parent | Let a new context reserve the same parent after abort | Two clean sums for the same parent model. With the fixed three-client roster, if one client changes its input or weight between the two contexts and the others do not, the difference of the sums is that client's weighted update difference | Defeats the conditional aggregate privacy the profile states; would need a new profile and theorem |
| D. No-release successor (recommended) | After abort of a reserved round, the authority commits a successor state that keeps the parent's model and advances only the sequence; the parent's slot stays consumed | No second clean sum for any parent state ID. The aborted round's exposure stays recorded and counts like a released round | The next round starts from the same model value as the aborted one, so two clean sums at that model value can exist (see accounting) |

## Recommended rule (D)

1. `skip(round, successor)` is accepted only when the round is `aborted`, it
   holds a reservation (permit and release ID), and the ledger head is the
   round's parent. Otherwise `no-release-successor-state` (requested code).
2. The successor state equals the parent state except `sequence + 1`; it must
   validate (`sequence <= 1000`). It must differ from the parent.
3. In one transaction the ledger sets the round's phase to `skipped`, stores the
   successor as the round's child, moves the head to the successor, appends a
   `skipped` attempt and inserts the public `no-release-successor` row under the
   round's release ID.
4. `skipped` is final: abort (`immutable-abort-decision`), a second skip and
   reservation (`reserve-round-state`) are refused. A released round cannot be
   aborted or skipped (`immutable-release-decision`).
5. The skipped round's disclosure slot, release ID and every observation row are
   kept. The next round reserves the slot of the successor, a new parent ID.
6. The OS-12 certificate records a skipped round with `phase: skipped`, the
   release ID and the successor as `child_state_id` (release identity rule 7),
   signed by the authority like a release.
7. Abort after reservation takes a reason. A reason from the public list
   (`operator-cancel`, `recipient-timeout`, `credential-revoked`,
   `authority-shutdown`) is a post-processing public row; any other reason, for
   example a range failure found after reconstruction, may depend on the clean sum
   and is an explicitly unprotected public row.

### Accounting consequences

* Every reserved round, released or skipped, is one possible clean-sum exposure
  to the authority and the coordinator. Any later per-ledger limit on releases
  must count reservations, not releases, as the stream reference already does
  (`python/fzkml_math/streaming_data.py:320-321`).
* A skip adds no exposure itself; its public row is post-processing of the abort.
* The next round after a skip runs at the same model value as the aborted round.
  If clients reuse their bound records (OS-05 snapshot commitments unchanged), the
  new clean sum equals the old one and adds nothing. If some clients change their
  records and others do not, the two sums differ by the changed clients' weighted
  update differences. With a single changed client this is that client's update
  difference. This is the same kind of leakage as two consecutive ordinary
  rounds, but without the model change between them that mixes the updates.
  Pilot-a1 has no DP mechanism, so the authority and coordinator journals are
  already `unprotected_transcript: true`; the rule keeps the exposures explicit and
  countable, it does not make them cheaper.
* Recipients learn that the round ended; their rows are unchanged.

## Tests

Python reference (pass now):

| Test | Rule |
| --- | --- |
| `test_today_abort_after_reservation_blocks_every_other_disclosure_for_parent` | current behaviour |
| `test_abort_before_reservation_allows_new_session_on_same_parent` | case 1, rule 1 |
| `test_no_release_successor_advances_head_and_keeps_rows` | rules 2, 3, 5 |
| `test_skip_requires_an_aborted_reservation_and_is_final` | rules 1, 2, 4 |
| `test_released_round_cannot_be_skipped` | rule 4 |
| `test_abort_reason_classification_and_accounting` | rule 7, accounting |

Requested Rust tests (S03, `durable.rs`): `skip_after_aborted_reservation_advances_head`,
`skip_without_reservation_rejected`, `skip_is_final`, `skip_keeps_disclosure_slot_and_rows`,
`round_after_skip_reserves_successor_slot`, `restart_between_abort_and_skip_recovers`,
`skip_successor_is_parent_with_next_sequence`, each asserting codes by value.

## Change request to S03

Add `Ledger::skip(&mut self, context: &Context, attempt: Id) -> Result<Skipped>`
that computes the successor from `context.parent` (sequence + 1), applies rules
1–6 in one immediate transaction and returns an authority-signed `Skipped`
record `{release_id, context, parent, successor}`. Give `Ledger::abort` a reason
argument and insert the rule 7 public row when the round has a permit. Add the
`skipped` phase to every phase check. This depends on the `(round, observer,
kind)` observation table requested in `release-identity-v1.md`.

## Rule D on Context/State v2 (reconciliation with PR #244)

**Recorded decision.** None on the continuation. The maintainer record on #234
(2026-12-04) decides DEC-2, DEC-3, DEC-4, DEC-7, DEC-8 and DEC-9. DEC-7 adopts the v2
fields, including `supersedes`. It does not adopt rule D or any other option above.
#244's design note says so itself: "OS-07 rule D is pending"
(`v2_tests.rs`, `supersedes_unknown_release_rejected`).

**What #244 does (head `83deb2a`).** `Context.supersedes`, when set, must name the
release ID of an aborted reservation of this ledger (`check_lineage`,
`supersedes-unknown-release`). Nothing else reads it. After the abort the head stays at the
parent, so a round naming `supersedes` begins on the same parent, and clients can be
admitted to it. Its `reserve` is still refused with
`parent-already-authorized-other-disclosure`. A round that leaves `supersedes` unset
behaves the same way. Today the field therefore records intent inside the proved context
and changes no transition: the ledger is option A, and the following rounds are worse
than a dead end:

* **Finding.** A round on a consumed parent opens and collects client packets, at
  recipients and in the ledger, for a round that can never release. Those packets then fall
  under the OS-08 deletion rules (`docs/DATA-POLICY.md`) without any purpose. Rule D, and
  even rule A, should refuse such a round at `begin`, before any client sends data.

**Exact transition proposed (rule D on v2 fields)**, modelled in
`python/fzkml_math/continuation_v2.py` (rule `"D"`):

| Step | Ledger | Fields |
| --- | --- | --- |
| abort after reserve | phase `aborted`. Slot, release ID and the `possibly-exposed-clean-sum` row are kept, and a reason row is added (rule 7). | — |
| `skip(context)` | Requires `aborted` with a permit and head = parent. Writes a signed certificate `{phase: skipped, release_id, child = parent with sequence + 1}`, where the child validates as a v2 State (same model, policy, snapshot). Moves the head to the child and adds a `no-release-successor` row. | — |
| next `begin` | `check_lineage` accepts a `skipped` certificate for `parent_release`. | `parent` = successor, `round` = sequence + 1, `parent_release` = aborted release ID, **`supersedes` = the same release ID** |
| `begin` refusals | `supersedes` set ⇔ parent from a skip, and then equal to `parent_release` (`supersedes-lineage-mismatch`, requested). A parent whose disclosure slot is taken cannot open a round (`parent-already-authorized-other-disclosure`, moved from `reserve` to `begin`). The old parent is `stale-parent`. | — |
| next `reserve` | Takes the successor's slot, a new parent ID. | — |

Exposure accounting is unchanged by the transition. Both reservations stay counted (two
`possibly-exposed-clean-sum` rows in the tests), and no row is removed or rewritten.

Tests (`tests/test_continuation_v2.py`, 12, reference model):
* #244 behaviour: `test_supersedes_round_collects_packets_but_never_reserves`,
  `test_supersedes_is_informational_on_the_same_parent`, `test_unknown_supersedes_rejected`,
  `test_no_skip_under_pr244`.
* Rule D: `test_skip_successor_is_parent_with_next_sequence`,
  `test_round_after_skip_reserves_successor_slot_and_keeps_exposure`,
  `test_supersedes_must_match_skip_lineage`, `test_round_on_consumed_parent_refused_at_begin`,
  `test_old_parent_is_stale_after_skip`, `test_skip_requires_an_aborted_reservation_and_is_final`,
  `test_skip_without_reservation_rejected`, `test_released_round_cannot_be_aborted_or_skipped`.

**Requests.**
* **S03** (`durable.rs`): implement `Ledger::skip` as above, with the requested Rust tests
  listed under Tests, and move the consumed-slot refusal into `begin_in`. This holds even
  if rule D is not adopted.
* **S01** (Context semantics, rejection registry):
  * choose between the `supersedes` semantics above (set exactly for a skip successor, equal
    to `parent_release`) and dropping the field;
  * accept a `skipped` certificate in `check_lineage`;
  * register `supersedes-lineage-mismatch`;
  * because the successor state equals the parent except `sequence`, confirm that the
    circuit accepts a parent whose `model` equals the previous round's parent.

## Open decisions

* Whether pilot-a1 adopts D at all, or keeps the dead end (A) on purpose — maintainer
  with S03, recorded on the OS-26 epic (#214).
* Who may order a skip: the authority alone, or the authority after a maintainer
  or operator decision (DEC-9 system of record).
* Whether the round after a skip may change the roster, the weights or the OS-05
  data binding, and whether a client may change its bound record across a skip.
* A bound on reservations per ledger (consecutive skips or total exposures), and
  whether it is a profile parameter in `specs/profiles/pilot-a1.json`.
* Rejection code `no-release-successor-state` (and `unclassified-observation` from
  OS-06) to be entered in `specs/rejection-codes-v1.json` by its single editor (S01).

## Remaining limitations

The reference model is Python and SQLite, not the Rust ledger. A skip restores
liveness only; it does not recall a disclosed clean sum, it does not bound the
leakage of two sums at one model value, and it does not protect against a
malicious authority that skips to suppress a valid round.
