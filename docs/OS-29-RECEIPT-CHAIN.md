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

## Local validity, global consistency and liveness (#51)

What follows are protocol-conformance facts on main plus stated assumptions. It is
not a reviewed security claim; the cryptographic argument still needs the
independent review that #51 lists in its EXTERNAL_REVIEW tier.

| Property | Status on main |
| --- | --- |
| (a) Local validity of two receipts | Checked by `verify_receipt` and `verify_chain` |
| (b) Global consistency of one ledger's history | **Not provided**; holds only under the assumptions below |
| (c) Liveness and certificate availability | **Not addressed** |

**(a) Local validity.** `verify_receipt` checks one receipt against the trust
anchors. `verify_chain` (`crates/fzkml-core/src/aggregation/receipt.rs`) checks the
links of exactly two receipts first, in this order, so each broken variant names its
rule: round and sequence follow (`receipt-chain-order`); receipt 2's parent is receipt
1's released child (`receipt-chain-parent`); round 2's context is valid
(`unsupported-complete-state`, `parent-release-mismatch`); certificate 2 names
certificate 1 as predecessor (`receipt-chain-predecessor`); round 2's v2
`parent_release` is release 1 (`receipt-chain-parent`); the authority keys of both
releases follow the certified rotation chain (`receipt-chain-authority`,
`authority-rotation-chain`). Then both receipts must verify in full. Tests:
`crates/fzkml-run/tests/chain.rs` `two_round_chain_multiprocess_releases_twice`,
`round2_with_stale_parent_rejected`, `reordered_receipts_rejected`,
`receipt2_without_certificate1_rejected`,
`receipt2_linking_other_ledger_certificate_rejected`,
`receipt2_with_other_parent_release_rejected`,
`released_model_outside_next_context_range_rejected`; and, as related ledger and
context checks (not `verify_chain` itself), in
`crates/fzkml-core/src/aggregation/chain_tests.rs`
`second_round_must_name_the_release_of_its_parent`,
`certified_rotations_fix_release_keys_in_a_chain`,
`key_retired_before_release_one_cannot_sign_release_two`.

**(b) Global consistency: not provided.** A valid chain says that one authority key
signed two linked releases. It does not say that this is the only history signed
under that key. It is consistent only if (1) one authority key signs for exactly one
ledger, (2) that ledger is never rolled back, and (3) the verifier trusts that
authority: there is no consensus, quorum, witness or transparency log. Counterexample
on main: `receipt2_linking_other_ledger_certificate_rejected` releases the same child
state on an independent ledger with a different certificate, each receipt valid on its
own; only a chain check that pairs the other ledger's receipt 1 with receipt 2
rejects it (`receipt-chain-predecessor`). Two complete chains under one key
(equivocation) are each accepted on their own against the same anchors:
`equivocating_ledgers_under_one_authority_key_each_verify_alone`. Only a mixed pair is
refused. Nothing here detects two histories shown to two different verifiers.
Rollback: the signed checkpoint of
`crates/fzkml-run/src/ops.rs` lets an authority refuse a rolled-back ledger
(`authority_with_checkpoint_refuses_rolled_back_ledger`, `stale-ledger`), but the
checkpoint holder is the operator until DEC-5 names one, and an attacker holding both
the ledger and the checkpoint defeats it. A receipt verifier never sees the
checkpoint.

**(c) Liveness and availability: not addressed.** Nothing makes the authority or a
predecessor certificate available. A withheld or missing predecessor certificate is
refused, not tolerated: `receipt2_without_certificate1_rejected` (exit 3,
`receipt-chain-predecessor`), and `--chain` with one receipt is a usage error (exit
2). A stopped authority answers nothing: `status --sockets` gives `role-unavailable`
([`RUNBOOK-PILOT-A1.md`](RUNBOOK-PILOT-A1.md) section 3).

## More than two rounds

The verifier takes exactly two receipts; there is no N-round command. A longer history
is checked as overlapping pairs, (1, 2), (2, 3) and so on, always against round 1's
anchors. The holder must pass the same middle receipt to both checks: the verifier does
not compare one run with another.

`three_rounds_with_two_rotations_verify_as_overlapping_pairs` runs three releases
(models 9, 10, 11) with the authority key rotated before rounds 2 and 3, every role and
operator command as its own process. Both pairs are accepted. These are refused:

| Change | Code |
| --- | --- |
| Round 2 left out, or a pair reversed | `receipt-chain-order` |
| Round 3's parent altered | `receipt-chain-parent` |
| First hand-over missing from receipt 3 | `receipt-chain-authority` |
| Second hand-over missing from receipt 3 | `authority-rotation-chain` |
| Round 3 signed by either retired key | `receipt-chain-authority` |
| `next-round` from a setup whose key was rotated away | `wrong-ledger-authority-or-genesis` |

## Limitations

One authority, one host, synthetic inputs. A chain shows order under one trusted
non-rollbackable authority, not global consistency or liveness.
