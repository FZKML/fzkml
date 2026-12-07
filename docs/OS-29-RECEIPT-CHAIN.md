# Two connected rounds and the receipt chain (OS-29, #217)

Status: in-process half and multi-process half on main. Owner of the script and the
receipt chain: S03; tests on S01 files: S01.

## What runs today

`crates/fzkml-core/src/aggregation/chain_tests.rs` runs two connected rounds on
one durable authority in one process, with genuine Groth16 proofs and Pedersen VSS:

| Test | What it shows |
| --- | --- |
| `two_round_chain_in_process_releases_twice_and_rejects_stale_parent` | round 1 releases 36/4 → 9 from parent 8; round 2 takes round 1's released child as its parent and releases 40/4 → 10; `Released.parent` of round 2 is the ID of round 1's child; genesis and a forged round-1 parent are both refused with `stale-parent` |
| `authority_restart_between_rounds_keeps_head_and_chain` | after reopening, the head is round 1's child and round 1 is recovered unchanged; round 2 runs on the reopened ledger; a second reopen recovers both releases; a different authority key is refused with `wrong-ledger-authority-or-genesis` |
| `released_model_outside_next_parent_range_follows_v2_rule` (`aggregation::tests::v2`) | v2 (OS-27 (#215), DEC-7 option A): an aggregate child outside ±32 is not released; `finish` aborts the reservation with `released-model-outside-parent-range`, keeps the observation and leaves the head unchanged. In v1 such a child was a valid state that the next `Context` refused (the dead end) |

Both models were checked against an independent exact Fraction computation of the
same update rule (round-to-nearest-even at each step): weights 1, 2, 1 and inputs
(16, 16), (−8, −16), (24, 8) give local values 10, 10, 6 (sum 36) from parent 8
and 11, 11, 7 (sum 40) from parent 9.

Command: `cargo test --release --locked -p fzkml-core --lib aggregation::chain_tests -- --nocapture`.

## Multi-process half

Runs as `./scripts/demo-multiprocess <dir> --rounds 2` with
`fzkml-verify receipt --chain <release_id_1>.json <release_id_2>.json --trust anchors.json`;
see the section "Two connected rounds and the receipt chain" in
[`MULTIPROCESS-DEMO.md`](MULTIPROCESS-DEMO.md) for the command, the expected output,
the five broken chains and their codes, and the tests in
`crates/fzkml-run/tests/chain.rs`. Each round is its own signed run manifest on the
one authority ledger (the manifest format is unchanged; `rounds` is a demo option).
Since Context/State v2 (OS-27 (#215)) a state outside ±32 is invalid and never released,
so the chain cannot dead-end there; the fixture inputs cannot produce one anyway, so the
case is exercised on a signed manifest (`unsupported-profile` at start) and a mutated
receipt (`unsupported-complete-state`). Round 2's v2 context also names round 1's release
(`parent_release`); the ledger refuses another (`parent-release-mismatch`) and the chain
verifier checks it after the certificate predecessor (`receipt-chain-parent`). Local commit `c5b4fff8` cited on #46 and #51 is not on the remote
and nothing here depends on it (DEC-3).

## Limitations

One authority, one host, synthetic inputs. A chain shows order under one trusted
non-rollbackable authority, not global consistency or liveness.
