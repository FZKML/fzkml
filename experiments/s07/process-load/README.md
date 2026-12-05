# Bounded local role workloads (#84)

The harness reuses the published S03 runtime at
`90c4bc94edbd48db827f4af1bbe33813e01f180a` and its existing process cluster.
It runs each scenario once on one physical host. The three clients are real
child processes on that one host. The synthetic participant inputs do not
represent independent institutions, virtual devices, or a real workload mix.
The Unix sockets are local. These probes are separate from the verifier-queue
component and use the existing authority admission path.

| Case | Expected outcome |
| --- | --- |
| Burst | Launch three clients without an imposed delay and publish one release. |
| Delayed client | Sleep for 200 ms before launching client three. All three ultimately contribute and one release is published. |
| Unavailable recipient | Keep recipient three absent before acknowledgment. All three clients fail with a recipient unavailable result. The explicit abort has zero accepted contributions, disclosures or publications. |
| K4 restart | The authority exits 86 after the durable release commit. Restart on the same ledger publishes its pending outbox once and returns the original release. |

Build and run with Rust 1.85.1. The harness uses a 120-second wait ceiling for
a client or coordinator exit and the inherited 600-second role-start ceiling.
It uses one fresh synthetic setup per case and two requested
Rayon threads per process.

```sh
cargo build --release --locked -p fzkml-core --bin fzkml-verify
RAYON_NUM_THREADS=2 S07_VERIFY_BIN="$PWD/target/release/fzkml-verify" \
  cargo test --release --locked -p fzkml-run --features fault-injection \
    --test s07_process_load -- --ignored --nocapture --test-threads=1
```

Phase wall intervals include process launch and observation overhead. The
delay applies to client launch and is separate from measured computation.
Receipt verification runs in a separate process; its output is not retained
by the probe. The probe emits outcome fields and role counters. Counters from
processes cut off by a fault can be incomplete. A killed role can interrupt
its metrics write. The probe counts unreadable records and retains readable
application counters. Missing or incomplete counters remain diagnostic. The records omit raw ledgers,
proofs, private role material and individual client inputs. Network transfer,
energy, spend and hardware-isolated tail distributions are unavailable.
