# Bounded CPU queueing and local recovery (#84)

This extends the queue simulation and public SQLite authority from PR #127.
It does not change the native cryptographic/ML implementation or study
time-to-quality (#106). The [fixed protocol](../specs/models/queue-recovery-v1.json)
is an original synthetic engineering study, not a book-derived deployment claim.

Run from a clean checkout with Rust 1.85.1, Python 3.11.14 and uv 0.13.17:

```sh
uv sync --locked
./scripts/queue-recovery run --output "$PWD/reports/queue84"
./scripts/queue-recovery validate --run reports/queue84/run.json --artifact reports/queue84/proof-bundle.json
```

The driver refuses dirty source or an existing output directory, records source,
program/contract/fixture/lock hashes, software and hardware, and checks source
cleanliness again afterwards. Three repetitions alternate burst/steady ordering.
Generation of one fresh genuine ridge/fixed-factor proof bundle is timed once
outside queue service; every scheduled job cryptographically re-verifies that
same exact bundle using the same native binary, keys and public inputs. This is
72 verification jobs (144 proof verifications), not 72 independent contributions,
proof generations or release consumptions. Native Rayon pools are capped at two;
one verifier child runs at a time. The controller and OS are additional overhead.

Each schedule submits 12 jobs. Burst arrivals all have time zero; steady arrivals
are 50 ms apart. The arrival-relative deadline is 100 ms in both schedules.
Late completions still execute and remain in all counts. The separate hard
two-second subprocess timeout kills/reaps stuck work. Waiting depth excludes the
one active subprocess and is sampled after immediate dispatch; raw queue-change
observations and each planned arrival/enqueue/start/finish are retained.

Queue recovery means backlog drain after the final **scheduled** arrival,
including late/failed/killed jobs. It does not mean all work succeeded on time.
Process startup, key decoding/preparation, verification and controller polling
are included; this is not isolated pairing throughput or a warm server profile.
Observed completion can lag actual exit by roughly the one-millisecond poll
interval plus OS scheduling; raw arrival lag is recorded. No arrival rate is tuned
to observed service times. The separate exact simulation assumes 20 ms service;
its synthetic times are never called CPU measurements.

The recovery probe uses public payloads 2 and 3 and one local SQLite WAL/FULL
authority. An actual child process exits with code 86 from a trace callback just
before COMMIT. A fresh child then opens the authority, confirms zero surviving
output records, finalizes sum 5, retries the same output, and confirms one stored
record/identical receipt. Conflicting retries and changed context reject.
Restart recovery includes fresh Python-process startup and confirmation after
abort detection; authority-open/finalize/check timings are also retained. No
SQLite state, secret keys, private openings or private manuscript enters the artifact.

## Results and remaining obligations

The primary completed run tested **`8eeb3ed371f7dd34df1fb02731c74c741cf3a393`**.
Its [raw run](../assets/public/queue-recovery-84/attempt-02/run.json) contains every
job and queue-change observation; the sibling [public proof bundle](../assets/public/queue-recovery-84/attempt-02/proof-bundle.json)
contains the actual canonical proof/key bytes. The bundle hash is recorded in the
run manifest. The native verifier, simulator, model contract and original model
fixture are byte-for-byte unchanged from PR127 candidate
`b602197104d810bc1a41a2ea24085b25484272b7`.

Hardware: Apple M3 Pro, arm64, 12 logical CPUs, 19,327,352,832 bytes RAM (18 GiB),
macOS 26.5.2 / Darwin 25.5.0. Rust 1.85.1, Python 3.11.14, uv 0.9.11. One native
verifier child ran at a time with Rayon capped at two threads. The fresh
proof-bundle generation took 16.610470 seconds, excluded from the queue rows.
No remote clients, GPU or network service were involved. CPU affinity, frequency
and thermal/power state were not controlled or instrumented. No per-job CPU/RSS,
network or energy counters were collected.

The observer/key assumptions are inherited from the pinned PR127 contract: the
verifier sees clean ridge statistics/model and adapter aggregates; one synthetic
prover sees all tiny witnesses. The exact local bundle and verification keys are
pinned, not externally authorized production keys. This queue study supplies no
new soundness, hiding, protected-vector aggregation or DP argument.

| Repetition | Arrival | Peak waiting | Completed / verified jobs | Deadline misses | Hard process timeouts | Drain after last arrival (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | burst | 11 | 12 / 12 | 3 | 0 | 119.260 |
| 1 | steady | 0 | 12 / 12 | 0 | 0 | 9.967 |
| 2 | burst | 11 | 12 / 12 | 1 | 0 | 108.217 |
| 2 | steady | 0 | 12 / 12 | 0 | 0 | 9.256 |
| 3 | burst | 11 | 12 / 12 | 2 | 0 | 110.823 |
| 3 | steady | 0 | 12 / 12 | 0 | 0 | 13.069 |

Completed means the child exited without a hard kill; verified counts actual
successful cryptographic checks. Deadline misses remain verified late work,
not silently excluded observations. Both schedules executed the same 12 jobs.
The steady makespans include the 550 ms arrival window; the drain column starts
at the final scheduled arrival, so it is not total makespan. No inference about a
sustainable arrival rate or deployment SLA follows from these three short pairs.

| Restart repetition | Recovery wall time (ms) | Output rows before → after | Identical cached receipt |
| --- | ---: | --- | --- |
| 1 | 71.490 | 0 → 1 | yes |
| 2 | 67.797 | 0 → 1 | yes |
| 3 | 89.173 | 0 → 1 | yes |

These wall times include fresh process startup and the local authority checks.
They exclude crash detection latency before the controller observes exit 86.
The authority-open/finalize components are recorded separately in the raw data.

The **separate deterministic simulation**, with assumed 20 ms service, completes
all 12 jobs in both schedules: burst peak 11, seven deadline misses and 240 ms
drain; steady peak zero, no deadline misses and 20 ms drain. These are simulated
schedule times, not measured CPU performance, and are not fitted to this run.

The [first raw attempt](../assets/public/queue-recovery-84/attempt-01/run.json)
remains **failed** at source `64e21ba6c0842084a6f779d3415d62e461dea88c`.
Its measurements finished, but the initial output schema incorrectly expected an
unprefixed receipt digest; the existing ledger returns `sha256:<hex>`. All three
receipt fields failed that original schema. The fix changes the schema and adds
a regression check; workload, deadlines, verifier and measurement code are
unchanged. No failed journal was relabelled or overwritten. That attempt's
[proof bundle](../assets/public/queue-recovery-84/attempt-01/proof-bundle.json) is
also retained. Its burst deadline misses were 3, 4, 5 and drain times
120.702, 152.176, 166.641 ms; steady had no deadline misses. All 72 verifications
succeeded. These observations remain visible but are not promoted to the
schema-valid primary result above. Across the two attempts there were 144 jobs
and six restart probes; the failed attempt is not hidden from the denominator.

Validate the committed primary artifact and cryptographically reverify its bundle:

```sh
./scripts/queue-recovery validate --run assets/public/queue-recovery-84/attempt-02/run.json --artifact assets/public/queue-recovery-84/attempt-02/proof-bundle.json
```

For the exact measured implementation, check out the tested SHA above, run
`uv sync --locked`, then use the original `run` command with a new output
folder. New keys, proofs and timings will differ. Shallow clones need
`git fetch --no-tags --depth=2 origin 8eeb3ed371f7dd34df1fb02731c74c741cf3a393`
for the immutable provenance checks.

The validator checks the archived lockfile and validator code against their
recorded Git blobs. It binds the stored proof bundle to that lockfile digest
and re-verifies the proofs with the current native verifier.

Failed/incomplete attempts remain failed in the incremental journal; schema
validity is not an independent scientific review or publication approval.

The study cannot establish deployment capacity, population fairness, saturation,
multi-machine scaling, real network bytes/tail latency, per-job CPU/RSS/energy,
physical dropout/straggler behavior, production distributed recovery, malicious
rollback resistance, power-loss durability, exactly-once external delivery, DP,
real-model quality or independent cryptography review. Those obligations remain
open even when this tiny run and CI pass. Scientific claim IDs remain empty and
publication approval remains false.

No new canonical manuscript extraction or current-edition numerical review was
performed. PR127's analytic payload/proof-traffic examples remain hypothetical
budgets; this verifier bundle is not a measurement of those large workloads.
GitHub-hosted CPU and multi-machine hardware distributions have not been measured
by this study. Queue overload, physical stragglers/dropouts and deadline-selection
bias in real enrolled populations still need evidence. Independent review of the
ridge/fixed-factor relations and this workload study remains pending.
