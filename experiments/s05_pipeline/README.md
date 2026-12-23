# Cost of a protected round from setup to recovery (#63, #84)

Each sample is one `fzkml-run demo` with real role processes and synthetic inputs: three
clients, three recipients, one coordinator, one authority. Samples run one at a time.

```bash
cargo build --release --locked -p fzkml-run --features fault-injection
cargo build --release --locked -p fzkml-core --bin fzkml-verify
uv run --locked python experiments/s05_pipeline/run.py --output RUN.json
```

`--quick` runs one sample of each kind. CI uses it. Results are in
[observed-v1.json](observed-v1.json), with raw rows, binary digests and the source revision.
Its inputs are the fixed ones built into `fzkml-run demo`; the accepted model is always 9.

## Result

Medians of five clean rounds on one shared four-core x86-64 host. Phase times are summed over
the roles that report them, so they can exceed elapsed time.

| Step | Seconds |
| --- | --- |
| Load the proving key (three clients, three recipients) | 7.8 |
| Create witnesses and prove (three clients) | 1.56 |
| Receive and check packets | 0.041 |
| Reserve to durable release | 0.025 |
| Verify the receipt | 0.017 |
| Restore from backup | 0.003 |
| Publish | 0.001 |
| Seal packets | 0.001 |
| Whole round, elapsed | 8.0 |

- **The bottleneck is key loading, not proving.** It costs five times as much as proving.
  Loading decompresses the 1.1 MB proving key and checks every point.
- Recipients use 3.97 s of CPU and spend 3.90 s loading this key. They only verify, so
  the much smaller verifying key would do. That is a change for the runtime owners, not made here.
- A faster prover, a GPU included, could remove at most the 1.56 s row.
- All five rounds whose authority was killed after the durable release (`K4`) released exactly
  once after restart. Reopening the ledger and publishing took 0.003 s.
- Rounds with an 8 s deadline timed out in 3 of 3 attempts. With 11, 13 and 16 s, all 9
  completed. Those 12 attempts locate the limit on this host; they do not estimate a rate.

Socket traffic is measured: 111 KB per round. The nine sealed packets are calculated at
9 × 115 = 1,035 bytes. The rest is proofs, statements and framing.

## Cost ledger

[cost-ledger-v1.json](cost-ledger-v1.json) lists every stage once: setup, key generation,
training, conversion, witness, proof, verification, transfer, persistence, authority work,
publication and recovery. It gives time, CPU, peak memory, proof bytes, traffic and disk.

```bash
uv run --locked python experiments/s05_pipeline/ledger.py --output LEDGER.json
```

- A stage inside another names it in `within`. Totals add only the four outer stages: setup
  (0.71 s), the round (8.03 s), one receipt check (0.017 s) and a restore (0.003 s). Together
  they take 8.76 s, and at least 10.2 s of CPU, because the restore's CPU is not measured.
- Setup's largest process uses 17 MB, the round's 23 MB and the receipt verifier's 3.6 MB.
- An unmeasured value is null and says why. Conversion has no time at all.
- Training and witness times come from the one-process run in `experiments/s05_performance`.

## Regression check

[baseline-v1.json](baseline-v1.json) fails the run when a size moves by more than 5%. Times are
printed as ratios and never fail it, because they depend on the host.

## Limits

- One host and one fixed small workload. No network link, GPU or replicated ledger was used.
- Circuit witness creation is not separated from proving, here or in `experiments/s05_performance`.
- Float-to-fixed conversion is not timed: the inputs are already integers.
- Setup is a local test setup, reported only inside `setup_and_harness` CPU time.
- CPU counters have 10 ms steps. A role that is killed keeps the value of its last write.
- CPU time of a round stopped by its deadline is a lower bound.
