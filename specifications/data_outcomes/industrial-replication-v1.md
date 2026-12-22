# Industrial synthetic replication pilot

This #104 follow-up wraps the existing #128 ridge fixture in a runnable,
closed-schema evidence bundle. It retains the exact generated data, partition
IDs, predictions, residuals, summary and execution manifest. The generator
and both coefficients of the ridge fit are original Apache-2.0 material.
No source-paper dataset or external model is imported.

| Partition | Rows | Entities | Virtual sites | Rule |
| --- | ---: | ---: | ---: | --- |
| Train | 96 | 32 | 4 | Earlier timestamps and selected machines |
| Future time | 16 | 16 | 4 | Later timestamp and new entities at known sites |
| Held-out sites | 24 | 24 | 2 | Later timestamp and two unobserved sites |
| Excluded | 152 | — | — | Other rows kept out of the fit and endpoints |

One local CPU process fits a fixed rational two-coefficient ridge model at
lambda 1. It compares unitless target MSE against the training-label mean.
There is no tuning. Input, split and prediction digests bind the result.
The threat model gives that one process access to all original public synthetic
records. Protected training, native proof coverage and deployment evaluation
are unavailable. The expected budget is one process, 288 rows, under 10 seconds
and under 128 MiB process peak RSS on the tested class of host. These are expected
limits, not OS-enforced quotas. The manifest contains the actual environment,
locked dependencies, local measurements and original input/output terms.

```sh
PYTHONPATH=.:src uv run --locked python -m specifications.data_outcomes.industrial_pilot --output /tmp/new-industrial-pilot
PYTHONPATH=.:src uv run --locked python -m specifications.data_outcomes.industrial_pilot --verify /tmp/new-industrial-pilot
```

The [retained bundle](../../experiments/s03_industrial_evidence/) is synthetic
engineering evidence. Its future-time and held-out-site MSEs are approximately
0.010018 and 0.010007 versus 32.6425 and 31.6458 for the mean baseline. These values
characterize the generated target only. The validator regenerates the expected
bytes or exact content rather than trusting self-reported metrics. The real
FedCMAPSS endpoint and other sector studies keep their historical replication
status. Domain review, external source rights and actual sector evaluation
remain open.

The bundle was produced at signed source `83683d517d39caa70fbca2142d9425995fce6de0`
and retained in #184 at `8e984b47190ceb377bf52356a44e69299f880251`.
Verify the archived bundle at the #184 revision. Its manifest pins that
revision's dependency lock. On the main-target port, run the commands above
with a fresh output directory and compare the data, split, prediction and
result digests to the archive. The archived CPU, memory and execution source
remain those of the original run.
