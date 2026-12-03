# Admission and concurrency fixtures, version 1.0.0

These original synthetic #77 fixtures supplement PR #125's queue/state contract.
Run `PYTHONPATH=.:src uv run --locked python -m unittest tests.test_m4_contracts -v`.
The executable cases are in `tests/test_m4_contracts.py`; they use
`specifications.m4.reference.AdmissionReference`. They are reusable adapter
conformance inputs, not genuine verification workers, a durable ledger or a load
benchmark. The reference implementation is unchanged by this follow-up.

Logical keys `a`, `b`, `c`, `one` and `two` stand for the production composite
(context, admission unit, nullifier), not authenticated identities. Payloads below
are literal public bytes. `accepted` maps each key to SHA-256 of its bound bytes.
A backend must supply authenticated context/keys, genuine verification and a
transactional durable uniqueness constraint. Test success does not supply them.
Tokens t1/t2 denote the exact active worker tokens returned by start; adapters
may use different representations with equivalent fencing semantics.

In the tables, state is `(waiting, running, reserved work, accepted records)`.
Reserved work includes waiting and active jobs. Queue rejection must leave no new
job/history entry or reservation. Worker-limit exhaustion returns no started job
and must not dequeue waiting work. Cost units are synthetic declared units; a
production adapter must derive trustworthy costs from authorized proof shape.

## admission77-waiting-cancel-v1

Test: `test_waiting_saturation_and_queued_cancel_release_once`.
Policy: workers=1, waiting=2, work=8; every job costs 2.
Payloads are `b"payload-a"`, `b"payload-b"`, `b"payload-c"`.

| Operation | Expected return | Expected state |
| --- | --- | --- |
| submit a | queued | (1,0,2,0) |
| submit b | queued | (2,0,4,0) |
| submit c | backpressure; c absent from job history | (2,0,4,0) |
| start | (a,t1) | (1,1,4,0) |
| cancel b | cancelled | (0,1,2,0) |
| cancel b again | cancelled; no second refund | (0,1,2,0) |
| submit c again | queued | (1,1,4,0) |
| start while a runs | no job | (1,1,4,0) |
| finish(a,t1,synthetic-valid=true) | true | (1,0,2,1) |
| start | (c,t2) | (0,1,2,1) |
| finish(c,t2,synthetic-valid=false) | false | (0,0,0,1) |

Waiting capacity binds while unused work budget remains. Peak waiting=2 and
peak reserved=4. Final accepted record is exactly `{a: SHA256(b"payload-a")}`.
Cancelling queued b releases its reservation once; no CPU worker was using b.

## admission77-active-cancel-v1

Test: extended `test_queue_bounds_and_work_reservation`.
Policy: workers=1, waiting=2, work=2; payload `b"fixture"`.
Submit one at cost 2, start it, then cancel while it runs. Cancellation marks the
request; it does not stop noninterruptible verification. Reserved remains 2 and
running remains 1, so submission of two at cost 1 is backpressured. A finish with
the wrong token returns false and releases nothing. Finishing with the actual
token releases work and worker capacity, returns false and records cancelled;
accepted remains empty. Repeating finish or cancellation cannot refund twice or
commit. Repeating the identical logical request returns joined-or-terminal-retry,
not a newly queued attempt. A new request two can then enter.

Commit-before-cancel is covered by the completion fixture below. The existing
`test_cancel_finish_linearization` also races cancellation and completion for 16
bounded trials. Either linearization is allowed: cancel wins -> zero commits;
completion wins -> one commit and cancel returns already-committed. The race test
does not require both schedules to occur; deterministic fixtures cover both.

## admission77-completion-two-requests-v1

Test: `test_concurrent_completion_commits_once_per_logical_request`.
Policy: workers=2, waiting=2, work=4. Submit a and b at cost 2 with their distinct
payloads, then start both. State is (0,2,4,0). Finishing a with b's token returns
false and changes no counters or accepted record.

An eight-thread barrier releases four identical completion callbacks for each
logical request. Every callback uses its request's actual token and a synthetic
true validity label. Exactly one callback per request returns true (two total),
six return false, and accepted equals `{a:SHA256(b"payload-a"),
b:SHA256(b"payload-b")}`. Final waiting/running/reserved are all zero.
The callback order and which duplicate wins are unspecified.

After completion, late finish calls return false, cancellation returns
already-committed, identical submissions return retransmission, and conflicting
bytes raise conflicting-retry. None may alter the accepted map, create work or
refund a reservation. This checks commit-return counts as well as the map's
cardinality: dictionary uniqueness alone would not detect two successful commits
or duplicate side effects. The reference map contains payload digests, not
cryptographic verification receipts.

## admission77-duplicate-admission-v1

Test: extended `test_concurrent_duplicate_completion`. Thirty-two submissions
of the same logical key, payload `b"fixture"` and cost2 run on eight threads.
Exactly one is queued and 31 join the same pending job; waiting=1 and reserved=2.
After start, 32 concurrent completion callbacks produce exactly one successful
commit and one accepted record. An identical retry is a retransmission, with
running/reserved both zero. These counts check deduplication before expensive
work as well as commit uniqueness afterward.

## What an adapter still must establish

- Genuine workers validate canonical proof/public-input/key bytes and supply
  immutable receipts; validity flags here are synthetic, with zero genuine
  verified proofs. Invalid or oversized inputs must not count as valid throughput.
- The canonical durable ledger atomically binds context/nullifier/payload/token
  and receipt, survives crashes/restarts, and fences stale workers across hosts.
  An in-memory lock and eight threads do not establish these properties.
- The existing 8/32/128 offered-submission references are deterministic schedules,
  not measured parallel load. Queue delay, p50/p95/p99, actual peak outstanding
  work, CPU/RAM/VRAM, sustained invalid/oversized floods and worker cancellation
  behavior need measured tests using real workers and representative proof costs.
- Admission fairness, completion bias, rejection privacy and complete release
  accounting remain separate. No scientific/source status is promoted here.

The barrier's ten-second timeout bounds the test's wait; it is not a latency
endpoint, performance threshold or service-level claim. No workflow, backend,
public result schema or manuscript source mapping is changed by these fixtures.
Keep #77 open for its genuine-worker, durability, load and independent-review gaps.
