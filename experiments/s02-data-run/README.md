# Recorded run of the S02 data references

`scripts/run_s02_data.py` runs the existing references for #20 and #97 to #102 and writes one
record. `schemas/s02-data-run-1.0.0.json` defines its fields.

```bash
PYTHONPATH=.:src uv run --locked python scripts/run_s02_data.py --repeats 5 --output /tmp/s02-data-run.json
```

The command never overwrites a file. It fails if an invalid case is accepted, or is refused for
an unexpected reason. `scripts/validate` runs it with three repetitions.

| Issue | What the record measures | What it does not measure |
| --- | --- | --- |
| #20 | registered fixtures, entity-disjoint and time-ordered split | whether data is true, complete or consented |
| #97 | accepted and excluded records, identity changes, preprocessing time | proof overhead |
| #98 | cap error, dropped rows, entity sensitivity, what each role sees | a private join |
| #99 | replay, crash, correction, release redelivery | stale proofs |
| #100 | time to prepare, first use, reuse; bytes; break-even | proof amortization |
| #101 | error against retraining, effect of one deletion on snapshots and ledger | copies nobody listed |
| #102 | allocation, replication gain, payout leakage | confidence interval, truthful value |

**Reading the results**

- All data is synthetic. One trusted process sees every row. No proof, private join,
  differential privacy or payment is involved.
- Every repetition is kept. Timings are from one machine and a pure Python reference, so they
  say nothing about a real system.
- A compact summary is exact, but it is not private: two summaries that differ by one record
  reveal that record.
- One person listed under two names counts as two privacy units until a trusted map joins them.
- A deletion adds a new snapshot. The old snapshot and the earlier release stay on record.
