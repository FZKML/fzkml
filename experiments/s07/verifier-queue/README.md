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
