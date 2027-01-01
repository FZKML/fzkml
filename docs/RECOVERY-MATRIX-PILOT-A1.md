# Recovery and retry matrix, pilot-a1 (#49, #77, #259)

What a stop, a retry or a race does to one round, and the test that shows it. Unless a row
says "in process", each role in the test is its own `fzkml-run` process, and a crash is a
real process exit (code 86) at a named fault point. All inputs are synthetic.

Command: `cargo test --release --locked -p fzkml-run --features fault-injection`.

**Invariant.** One logical release is one ledger release, one `round-released` event, one
`release-published` event and one published file, all under the release ID that was
reserved. A retry returns the committed release; it never makes another one.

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

`K1` and `K2` stop between steps that the authority process does in one call. They are
covered in process, by `commit::tests::restart_k1_*` and `restart_k2_*`.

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

## Not covered

- Power loss, disk corruption, or a file system that ignores syncs. Faults are process exits.
- More than one host.
- How long retry caches and recipient stores are kept. Nothing is forgotten automatically;
  `recipient-forget` runs only when an operator calls it on a finished round (DEC-9: at most 7 days
  after the round ends; nothing enforces it).
- Final accounting evidence for a round that failed after its reservation: the final
  attestation exists for released rounds only (S01 and S02).
- A bounded verification queue inside the authority (#77). The queue in
  `experiments/s07/verifier-queue` is tested on its own; the authority verifies one
  submission at a time under its state lock and has no connection limit.
