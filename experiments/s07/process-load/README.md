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

## Retained process evidence

[Raw observations](measurement.json) were executed at `889bb19` on a shared
Apple M3 Pro host with one repetition per case. Three releasing cases verified
their receipts. The unavailable-recipient case aborted before disclosure. An
earlier attempt stopped when the probe treated a partial metrics file as fatal.
The corrected run retained an unreadable-file count of one in each case.

| Case | Whole observed wall (s) | Accepted / releases | Authority fault exit | Readable role send bytes |
| --- | ---: | ---: | ---: | ---: |
| Burst | 10.751 | 3 / 1 | unavailable | 116,779 |
| Delayed client | 11.784 | 3 / 1 | unavailable | 115,665 |
| Unavailable recipient | 8.492 | 0 / 0 | unavailable | 34,103 |
| K4 restart | 14.219 | 3 / 1 | 86 | 120,480 |

Send-byte observations are a lower bound when a role stops before recording
its final counters. Role counters measure application sockets on the local
host. The wall figures describe individual runs and are not an estimate of a
delay effect or a service-level limit.

## Complete recovery cost comparison (#65)

Run the second ignored probe with the same environment and verifier, using
`--ignored --nocapture pre_send_cache_comparison`. Each arm starts from
a fresh local synthetic setup. Client one stops at C0 after proving and before
sending its contribution. The retained-cache arm reuses the exact stored
bytes. The control renames its private cache within the disposable directory
before retry. This forces another proof under the same relation and does not
delete a real cache. Client one logs its actual proof-call count. Both arms
must end with one verified release. Two pairs alternate arm order. Whole-run
timing includes setup, the interrupted attempt, retry, all three client
submissions, release and receipt verification.

[Raw observations](cache-comparison.json) were executed from clean source
`27a9a4b6347d246ec5d4798014bf638f3ab07be4` on the same class of shared
Apple M3 Pro host. All four runs released once and passed native receipt
verification.

| Pair | Retained cache wall (s) | Withheld cache wall (s) | Client one proof calls, retained / withheld |
| --- | ---: | ---: | ---: |
| 1 | 24.310 | 24.588 | 1 / 2 |
| 2 | 26.476 | 24.174 | 1 / 2 |

The cached retry avoided one proof in both pairs. Whole-run wall time was
0.277 seconds lower in the first pair and 2.301 seconds higher in the
second. Setup and role startup varied across arms. These two observations
establish the work reduction for this test and leave the end-to-end
latency effect inconclusive.
