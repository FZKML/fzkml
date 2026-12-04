# Two connected rounds and the receipt chain (OS-29, #217)

Status: in-process half on main; multi-process half blocked on OS-13 (#201) and
OS-27 (#215). Owner of the script and the receipt chain: S03; tests on S01 files: S01.

## What runs today

`crates/fzkml-core/src/aggregation/chain_tests.rs` runs two connected rounds on
one durable authority in one process, with genuine Groth16 proofs and Pedersen VSS:

| Test | What it shows |
| --- | --- |
| `two_round_chain_in_process_releases_twice_and_rejects_stale_parent` | round 1 releases 36/4 → 9 from parent 8; round 2 takes round 1's released child as its parent and releases 40/4 → 10; `Released.parent` of round 2 is the ID of round 1's child; genesis and a forged round-1 parent are both refused with `stale-parent` |
| `authority_restart_between_rounds_keeps_head_and_chain` | after reopening, the head is round 1's child and round 1 is recovered unchanged; round 2 runs on the reopened ledger; a second reopen recovers both releases; a different authority key is refused with `wrong-ledger-authority-or-genesis` |
| `released_model_outside_next_context_range_rejected` | a child model in 33…80 is a valid v1 state but the next `Context` refuses it (`unsupported-aggregation-model`): the v1 dead end that OS-27 (#215) settles |

Both models were checked against an independent exact Fraction computation of the
same update rule (round-to-nearest-even at each step): weights 1, 2, 1 and inputs
(16, 16), (−8, −16), (24, 8) give local values 10, 10, 6 (sum 36) from parent 8
and 11, 11, 7 (sum 40) from parent 9.

Command: `cargo test --release --locked -p fzkml-core --lib aggregation::chain_tests -- --nocapture`.

## What waits on OS-13 (#201) and OS-27 (#215)

- `./scripts/demo-multiprocess --rounds 2 --output "$PWD/reports/demo-a1-chain"`:
  manifest `rounds: 2`, each role a separate process, one authority.
- `fzkml-verify receipt --chain <release_id_1>.json <release_id_2>.json --trust anchors.json`:
  accepts the chain when receipt 2's `previous_certificate_id` (OS-12, #200) is
  release certificate 1, receipt 2's parent state is receipt 1's child, and both
  verify under the trust anchors. Exit codes follow OS-02 (#191): 0 accepted,
  3 rejected with a registry code, 2 usage or input/output error.
- The five mutations, each exiting 3: `round2_with_stale_parent_rejected`,
  `reordered_receipts_rejected`, `receipt2_without_certificate1_rejected`,
  `receipt2_linking_other_ledger_certificate_rejected`,
  `released_model_outside_next_context_range_rejected`; and the restart case
  `authority_restart_between_rounds_keeps_head_and_chain` across processes.
- Local commit `c5b4fff8` cited on #46 and #51 is not on the remote; it is absorbed
  only if published with a DCO sign-off (DEC-3). Nothing here depends on it.

## Limitations

One authority, one host, synthetic inputs. A chain shows order under one trusted
non-rollbackable authority, not global consistency or liveness.
