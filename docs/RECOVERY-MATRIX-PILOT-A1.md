# Recovery and retry matrix, pilot-a1 (#49, #77, #259)

What a stop, a retry or a race does to one round, and the test that shows it. Unless a row
says "in process", each role in the test is its own `fzkml-run` process, and a crash is a
real process exit (code 86) at a named fault point. All inputs are synthetic.

Command: `cargo test --release --locked -p fzkml-run --features fault-injection`.

**Invariant.** One logical release is one ledger release, one `round-released` event, one
`release-published` event and one published file, all under the release ID that was
reserved. A retry returns the committed release; it never makes another one.

## Every transition, before and after

Each row stops a real process at a named fault point (`FZKML_FAULT`, exit 86) and then
repeats the same command or restarts the same role. Tests are in `crates/fzkml-run/tests/`.

| Transition | Stop before it is durable | Stop after | Test |
| --- | --- | --- | --- |
| Setup | `N1`: no manifest, so every command refuses the directory | the manifest is the last write | `recovery.rs` `interrupted_setup_start_and_next_round_leave_nothing_usable` |
| Start | `G0`: no run, no round | repeated `start` prints `created: false` | same test |
| Contribution | `C0`: nothing sent | `C1`: one recipient has it; same bytes are sent again | `roles.rs` `client_retry_survives_both_delivery_boundaries_and_rejects_bad_cache` |
| Recipient persistence | client redelivers | `S1`: stored, not acknowledged; same acknowledgment later | `roles.rs` `durable_recipient_crash_after_store_before_ack_s1` |
| Admission | `A0`: absent | `A1`: accepted once | `recovery.rs` `crash_*` |
| Roster freeze | `Z0`: still open | `Z1`: same accepted root | `recovery.rs` `crash_*` |
| Reservation | `K0`: nothing reserved | `K1`: `possibly-exposed-clean-sum` | `recovery.rs` `crash_*` |
| Reconstruction | `K1` | `K2` (in process), `K3`: `exposed-clean-sum`, no release | `recovery.rs` `crash_*`, `commit::tests` |
| Release commit | `K3` | `K4`: released, outbox pending | `recovery.rs` `crash_*` |
| Publication | `K4` | `K5`: file there, not marked; `K6`: marked, answer lost | `recovery.rs` `crash_*` |
| Receipt check | reads only; a fresh verifier process runs after every crash above | the same | `recovery.rs`, `lifecycle.rs` |
| Next round | `N1`: no manifest; the source setup is unchanged | the manifest is the last write | `recovery.rs`, same test as setup |
| Skip | `D1`: no skip recorded | repeated `skip` returns the same certificate | `skip.rs`, `lifecycle.rs` |
| Backup | `B1`: only `<out>.partial` | the rename is the last write | `recovery.rs` `interrupted_backup_and_restore_keep_the_released_round` |
| Restore | `X1`: old ledger in place | `X2`, `X3`: no ledger; all writers refuse until `restore` is repeated | same test, and `replaced_ledger_keeps_commits_that_are_only_in_its_wal` |
| Key rotation | `R1`: ledger keeps the old key | `R2`, `R3`, `R4`: ledger has the new key; the repeat installs it once | `chain.rs` `rotation_interrupted_at_every_step_recovers_and_round_two_chains` |
| Forgetting shares | client redelivers nothing | `F1` recipient, `F2` client: the repeat finishes the purge | `roles.rs` |

`lifecycle.rs` joins these in one history on one ledger: release, rotation (`R2`), release,
restore (`X2`), a round aborted after its sum was observed (`K3`), skip (`D1`), rotation
(`R3`), release. Fresh verifier processes accept every link and refuse a broken parent, a
wrong authority, a missing hand-over, a repeated release and modified receipts.

## Authority

| Condition | Result | Test (`crates/fzkml-run/tests/roles.rs`) |
| --- | --- | --- |
| Crash inside the reservation (`K0`) | nothing reserved; restart releases once | `read_only_status_after_k0_crash_changes_nothing_and_restart_releases_once` |
| Killed after the reservation | exposure class kept; same release ID after restart | `authority_killed_after_reservation_keeps_exposure_and_same_release_id` |
| Sum observed, release not committed (`K3`) | coordinator redelivers Finish; one release | `finish_redelivered_after_k3_and_k6_crash_releases_once` |
| Outbox pending (`K4`), file written but not marked (`K5`) | restart publishes once | `duplicate_finish_after_k4_restart_releases_once`, `duplicate_finish_after_k5_restart_releases_once` |
| Published, response lost (`K6`) | redelivered Finish returns the same release; file and events unchanged | `finish_redelivered_after_k3_and_k6_crash_releases_once` |
| Five coordinators at once | one release, five equal answers | `concurrent_coordinators_get_one_release` |
| Finish against cancel | one decision; the loser is refused, also after a restart | `finish_and_cancel_race_leaves_one_decision` |
| Missing, repeated, altered or re-signed shares; another permit | refused; reservation stands; honest shares still release | `substituted_shares_release_nothing_and_honest_shares_still_do` |
| Second writer on the ledger | the first is fenced | `second_authority_process_fences_first`, `restore_fences_a_running_authority` |
| Older ledger put back | refused with a current checkpoint (`stale-ledger`) | `authority_with_checkpoint_refuses_rolled_back_ledger` |
| Abort before, and after, the sum was observed | class `none`, or `exposed-clean-sum` kept with its evidence | `abort_before_reservation_reports_no_disclosure_across_authority_restarts`, `abort_after_observed_clean_sum_keeps_exposed_class_across_authority_restarts` |

`K2` stops between two steps of one call. It is covered in process, by
`commit::tests::restart_k2_*`.

## Client and recipients

| Condition | Result | Test |
| --- | --- | --- |
| Client stopped before sending (`C0`) or after one acknowledgment (`C1`) | re-run sends the same bytes; acknowledged recipients are not contacted again | `client_retry_survives_both_delivery_boundaries_and_rejects_bad_cache` |
| Retry cache altered, foreign or readable by others | refused before anything is sent | same test |
| Retry cache gone | the client proves a new body; every recipient that holds the first refuses it (`recipient-equivocation`); ledger and stores unchanged | `lost_retry_cache_never_yields_a_second_contribution` |
| Two runs of one client at once | one accepted body | `concurrent_retry_commits_one_exact_body_and_truncation_fails_closed` |
| Durable recipient stopped after storing, or after acknowledging | same acknowledgment bytes after restart | `durable_recipient_crash_after_store_before_ack_s1`, `durable_recipient_restart_after_ack_resends_same_ack` |
| Recipient without `--durable` restarted | `committed-payload-unavailable`; no invented share | `recipient_restart_reports_committed_payload_unavailable` |
| Two recipients lost | `threshold-unavailable`; reserved, not released | `cancel_after_reservation_keeps_disclosure_class_across_authority_restart` |
| One recipient sends a bad share: wrong value, bad signature, or another recipient, release or context | the coordinator drops it (`share-rejected-recipient-N` in its log) and releases once from the other two | `coordinator_drops_signed_wrong_share_and_releases_once`, `coordinator_drops_share_with_bad_signature`, `coordinator_drops_another_recipients_share`, `coordinator_drops_share_for_another_release`, `coordinator_drops_share_for_another_context` |
| One bad share and one recipient lost | `threshold-unavailable`; reserved, not released | `bad_share_and_lost_recipient_release_nothing` |
| Recipient on an older store | refuses its share; nothing released | `durable_recipient_on_older_store_refuses_share_and_nothing_releases` |

A client that lost its cache after a recipient stored its packet cannot finish that round.
It is refused rather than counted twice, so the cost is availability. The operator cancels
the round and starts another ([RUNBOOK-PILOT-A1.md](RUNBOOK-PILOT-A1.md) §7).

If the cache is lost before any recipient stored a packet, the new body is the first one
and is accepted. The lost one was never delivered.

## Load

The bounds are in [LOAD-BOUNDS-PILOT-A1.md](LOAD-BOUNDS-PILOT-A1.md). A refusal for load
writes no ledger row and uses no release slot.

| Condition | Result | Test |
| --- | --- | --- |
| Too many connections from clients | `connection-limit`; the operator is still served | `a_client_flood_leaves_room_for_the_operator` |
| Too many submissions at once | `verification-queue-full`; each client is accepted once | `live_authority_bounds_verification_and_commits_each_client_once` |
| Silent peers, oversized frames and invalid proofs during a round | one release, one publication | `a_round_releases_once_under_mixed_hostile_load` |
| Idle or trickling peers while a role stops | the stop is not held up | `an_idle_or_trickling_peer_does_not_hold_up_a_stop` |

## Not covered

- Power loss, disk corruption, or a file system that ignores syncs. Faults are process exits.
- More than one host.
- How long retry caches and recipient stores are kept. Nothing is forgotten automatically;
  `recipient-forget` runs only when an operator calls it on a finished round (DEC-9: at most 7 days
  after the round ends; nothing enforces it).
- A signed final accounting statement for a round that failed after its reservation: it
  exists for released rounds only. The rows of a failed round can all be acknowledged, and
  the acknowledgment survives a restart
  (`failed_round_accounting_is_acknowledged_in_full_and_survives_restart`). The ledger
  stores the accountant's root; it cannot check how the root was calculated.
