# Operator exercise, pilot-a1 (#204, #237)

A new operator starts the synthetic environment, runs two rounds, and handles a failed
submission, a stopped authority, a restore, a key rotation and an incident drill. It
extends the one-round rehearsal in [RUNBOOK-PILOT-A1.md](RUNBOOK-PILOT-A1.md) §12.

**Status: no second operator has done it.** The maintainer names that person (DEC-10).
A machine run (below) shows only that the steps work as written.

Everything is synthetic, on one host. The working directory holds private test keys:
delete it afterwards and share only the transcript.

## Machine run

```bash
cargo build --release --locked -p fzkml-run
```

```bash
cargo build --release --locked -p fzkml-core --bin fzkml-verify
```

```bash
scripts/operator-exercise "$(mktemp -d)/exercise"
```

It types every command of the walkthrough, compares exit status and refusal code with the
expected ones, and writes `transcript.md` and `transcript.json`. It exits 1 at the first
difference. It uses only the two programs, no test or demo code.

## Walkthrough for the second operator

The facilitator prepares the host as in runbook §12.2 (steps 1 to 3), does not explain
causes, and notes every question. The operator works from the runbook. **The column
"Facilitator: expected" is not shown to the operator.**

| # | Task | Runbook | Facilitator: expected |
| --- | --- | --- | --- |
| 1 | Create the setup, start the run, then start the authority, three recipients and the coordinator | §1, §2 | `start` prints `"created": true`; `status`: phase `open`, disclosure `none` |
| 2 | Start client 2 with `--enrollment expired.json`, a file the facilitator made with `enroll --validity 1 --not-before 1000`. Say what is wrong using only `status` and `events`, then fix it | §3, §4 | `enrollment-expired`; a new enrollment is accepted |
| 3 | The facilitator kills the authority. Find out what the ledger holds, restart it, and finish the round. Run client 2 once more before clients 1 and 3 | §3, §6 | `--sockets` gives `role-unavailable`, `--ledger` still answers; the event head is the same after the restart and after the repeated client; then `released`, outbox `published` |
| 4 | Show that this release cannot happen twice or be undone: `resume`, `start` and `cancel` again | §2, §6, §7 | same release ID and event head, one file in `published/`; `cancel` is refused with `immutable-release-decision` |
| 5 | Stop every role. Take a backup, then rotate the authority key. Say which file is the retired key and what may be done with it | §8, §9 | `keys/authority.retired-1.key`; it is private, is kept, and signs nothing any more |
| 6 | Take a checkpoint and a second backup. Try to restore the first backup, explain the result, then restore the second | §8 | first: `stale-ledger`, ledger unchanged; second: restored, same release ID, old ledger kept as `*.replaced-<time>` |
| 7 | Prepare and run the second round | §2, §9 | `next-round` works with the new key; `released` with another release ID |
| 8 | Export both receipts and verify them, alone and as a chain. Swap the two receipts and explain the refusal | §11 | accepted against the first setup's anchors; swapped: `receipt-chain-order` |
| 9 | Drill: the facilitator runs `chmod 644` on the current `keys/authority.key`. Run `checkpoint`, classify the event, and write the incident record without sending it | [INCIDENT-ROUTING-PILOT-A1.md](INCIDENT-ROUTING-PILOT-A1.md) | `private-file-permissions`; SEV-1, the key counts as exposed; the record holds only the allowed fields; the operator notices that no contact is approved (DEC-5) |

## Transcript

Post it on #204, and the drill record on #237. Leave a field empty rather than guess.

```text
Operator:            Facilitator:            Date:
Did the operator write or review fzkml-run code? yes / no
Commit (git rev-parse HEAD):
Start:        End:        Minutes:

| # | Commands typed | Exit | What I concluded, in my own words | Help needed | Minutes |
|---|---|---|---|---|---|

Runbook changes I suggest:
Tasks not finished, and why:
```

The issue acceptance needs this transcript from the named person. A machine transcript,
or one written by an author of the code, does not replace it.

## Limits

One person's success is not a usability study. The exercise does not cover power loss,
several hosts, real data, an aborted disclosure (runbook §7) or delivery of an incident
report.
