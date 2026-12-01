# Bounded CPU queueing and local recovery (#84)

This extends the queue simulation and public SQLite authority from PR #127.
It does not change the native cryptographic/ML implementation or study
time-to-quality (#106). The [fixed protocol](../specs/models/queue-recovery-v1.json)
is an original synthetic engineering study, not a book-derived deployment claim.

Run from a clean checkout with Rust 1.85.1, Python 3.11.14 and uv 0.9.11:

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
SQLite state, keys, private openings or private manuscript enters the artifact.

## Results and remaining obligations

The measured artifact and tested source revision will be linked here after the
clean run. Failed/incomplete attempts remain failed in the incremental journal;
schema validity is not an independent scientific review or publication approval.
The study cannot establish deployment capacity, population fairness, saturation,
multi-machine scaling, real network bytes/tail latency, per-job CPU/RSS/energy,
physical dropout/straggler behavior, production distributed recovery, malicious
rollback resistance, power-loss durability, exactly-once external delivery, DP,
real-model quality or independent cryptography review. Those obligations remain
open even when this tiny run and CI pass. Scientific claim IDs remain empty and
publication approval remains false.
