# Bounded native verifier queue (#77)

This component runs outside the runtime authority. The harness uses the owned
`VerifiedAdmission` interface from the published S03 composition at
`90c4bc94edbd48db827f4af1bbe33813e01f180a` (#272). The Rust integration test
calls the existing guarded commit API against a disposable SQLite ledger.
There are no edits to runtime hooks, the proof relation, or shared CI.

## Adapter boundary

The authority authenticates the request and supplies its context ID, bound
client nullifier, exact input digest, and measured canonical encoded length.
For the harness, the digest and charged bytes cover the context, signed
contribution and availability acknowledgments. The transport should bound raw
input before decoding and normalization. Proof, context and acknowledgment
bytes require one immutable representation for an exact retry.

| Operation | Contract |
| --- | --- |
| `submit` | Caps encoded item bytes, waiting items, total outstanding items and encoded bytes. It coalesces an exact active retry and refuses conflicting bytes for a known context/client pair. Rejected work does not invoke the job factory. |
| `start` | Returns the next FIFO job if a worker slot is free. The worker runs genuine `VerifiedAdmission::verify` with the context-pinned registry verifier. |
| `cancel` | A waiting job releases its reservation once. A running cancellation occupies its worker and bytes until the matching completion. |
| `complete` | Emits at most one verdict for the exact generation and ticket. Stale callbacks and cancelled completions drop the verdict. |
| Authority commit | An accepted verifier result is still subject to the existing durable context, epoch, deadline, phase, parent, revocation and uniqueness checks. |

The authority serializes mutations of one queue instance and uses a fresh
writer generation after reopening. The adapter holds any coalesced waiters
within its own transport limits and owns enrollment, disconnects and the
mapping from verification verdict to durable response. Recent terminal
classifications have a fixed cap and do not retain proof bytes or verdicts.
After eviction or restart, the durable ledger is the source of accepted-state
idempotence. The adapter must retain or recover a pending commit if it fails
after receiving a verdict. A lost worker retains occupancy until completion or
an authority-generation change. Encoded byte reservations are not a total heap
or native library memory budget.

This carries #154's waiting, cancellation, coalescing and completion semantics
into bounded native verification. The tests verify one durable admission after
duplicate callbacks and restart. They also discard a completed genuine
verification result for a running-cancelled request. The core fixture uses one
authorized synthetic three-client cohort and a local research Groth16 setup.

## Reproduction

Use Rust 1.85.1. The first command runs conformance. The second runs a diagnostic
probe with three freshly generated fixtures, two warm verifier slots per burst,
and one submitted, correctly signed but wrong Groth16 proof per burst.

```sh
RAYON_NUM_THREADS=2 cargo test --release --locked -p fzkml-run --test s07_verifier_queue
RAYON_NUM_THREADS=2 cargo test --release --locked -p fzkml-run --test s07_verifier_queue -- --ignored --nocapture --test-threads=1
```

Every burst offers 128 oversize requests and 128 requests while the waiting
queue is full, plus 32 retries of the same pending invalid proof. The queue
measures only admitted work as verification. Timing starts before enqueuing the
burst and includes this offered rejection/coalescing work. Queue delay ends at
the worker entry and includes thread startup. The harness waits for each group
of at most two workers before dispatching the next group. It reports individual
worker wall spans and burst elapsed time as distinct quantities.

The setup and key-load timers, combined client-contribution call, HPKE packet
calls and recipient validation/ack calls are separate from the warm burst.
The latter uses the exact fixture's prepared inputs. The small fixture provides
diagnostic tail observations. It does not establish sustained traffic capacity,
fairness, a network SLO, or a hosted timing gate. Full live authority routing,
queue recovery under load and independent review remain open.

## Retained diagnostic run

[Raw observations](measurement.json) use clean source
`51757c470e837ff796d1b4b134b65d33a0c4933b` on one Apple M3 Pro, 12 logical
CPUs, 18 GiB, macOS 26.5.2, Rust 1.85.1 and locked release dependencies. Three
bursts returned six valid verdicts and three rejected proofs. The maximum
reservation was three items, 18,695 encoded bytes and two worker slots.
Across the three bursts, 384 oversize requests and 384 backpressure offers did
not start verification. Ninety-six exact retries of the pending bad proof
coalesced into the three real invalid verifier runs.

| Outcome | Queue delay p50 / p95 / p99 (µs) | Completion p50 / p95 / p99 (µs) |
| --- | ---: | ---: |
| Valid, 6 | 160 / 2,437 / 2,437 | 3,823 / 5,784 / 5,784 |
| Invalid proof, 3 | 4,189 / 6,024 / 6,024 | 7,303 / 9,889 / 9,889 |

Completion is elapsed from burst start through worker completion. Quantiles
use nearest rank. The two tail quantiles often resolve to the same sample.
Burst wall times were 5.085, 10.845 and 7.940 ms. The full measurement process
included all three fresh setups, role-key loads, preparation, proofs and warm
bursts. It took 12.13 s wall, 7.15 s user plus system CPU and 27,475,968 bytes
maximum process RSS. These are inclusive process totals. Per-worker elapsed
values can overlap and should not be added to burst wall time.

The measured fixture used 128-byte proofs and 115-byte HPKE frames. The client
contribution call includes local witness preparation, Groth16 proving and
contribution construction. Its median was 396.866 ms over nine calls. Cold
runtime setup, including the local key and role files, ranged from 842.998 to
926.797 ms. Neither this measurement nor the separate #216 packet reference
ranks another backend. The diagnostic recorded no failed measured trials and
retains the three pre-measurement harness failures in the raw report.
