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

## Rewards: recipients, credentials and visibility (#102)

Nobody is paid. This table says what each party would learn if a payment followed the
allocation. A real payment needs a separately approved design and experiment.

| Item or observer | What holds |
| --- | --- |
| reward_recipients | A, B and C are labels in a table, not people entitled to a payment |
| credentials | none are checked; one owner can use several labels (#47) |
| each player | its own payout, which can reveal its private utility |
| payer | every payout and which player gets it |
| credential issuer | who holds which credential |
| reader of this record | every allocation, error and utility-derived value |
| public payment ledger | amounts, times and links between payments, if one were used |
