# Paired local and federated outcome pilot

Refs #148 and #103. This adds measured local and ordinary federated training
to the eight-cell #128 preregistration and uses its existing split checks.
The fresh platform, source commit, split and input digests are recorded.
PR #150 is a different CI fixture whose local arm uses one client's data.
Neither that fixture nor the model-family experiments in #175–#177 are reused
as outcome evidence for this pilot.

Four simulated clients process the same unique synthetic training rows in both
arms. Each arm uses zero initialization, six full-batch steps per client at
rate 0.25, the same feature operation, one fixed holdout prediction per row
and the same row-gradient budget. The local arm keeps four separate models
and uses the model assigned by a public, fixed routing map for each evaluation
row. The ordinary federated arm broadcasts one model and count-weights one
update per client each round. It incurs additional aggregation work.
All clients participate. The compute, training and evaluation loops run
sequentially in one CPU process. Recorded time is local and includes no
network or proof costs.

The input generator produces original Apache-2.0 synthetic scalar regressions
with four source slopes and bounded noise. Source diversity 1 rotates the
single source across the 20 paired seeds, five times per type. Diversity 4
assigns equal numbers of rows to the four sources. Count 8 or 32 refers to
unique training entities. The quarter-corrupted cell adds 1.5 to exactly one
quarter of training labels and keeps both evaluation splits clean. Identical
seed-specific holdouts are shared across all arms and all cells. They contain
new entities from later times, and the site split uses two unseen virtual sites.
The report includes MSE, worst-site MSE, per-site row counts and mean signed
residual. No probabilistic calibration endpoint applies.

The #148 example uses the 32-row, four-source, exact-label cell at seeds 0–3.
The factorial expands to all eight cells at seeds 0–19. One deliberately stopped
federated attempt on the selected cell logs two completed steps, its actual
row-gradient count and null quality. It is reported separately from the primary
attempts. Split, training and budget equality are checked before a pair can be
compared. Named negative controls reject evaluation leakage, split drift, repeated
participants and an inconsistent budget.

Uncertainty is the fixed 2,000-draw percentile bootstrap over whole paired seeds.
The report keeps per-cell L-minus-F differences and matched source-1-minus-
source-4 contrasts. The intervals are descriptive for this synthetic generator.
The minimum useful diversity gain and strict decision boundary remain in the
existing preregistration. This exercise has no confirmatory power or four-arm
hypothesis decision. There are no protected or proof-backed batch arms for this
workload. The honest protected trace, DP match, field performance and independent
review remain open. The paired engineering receipt records unavailable arms
explicitly. A shared proof-result row would require a circuit/key context that
does not apply to these ordinary training runs.

From the repository root:

```sh
PYTHONPATH=.:src uv run --locked python experiments/s03_paired_outcomes/run.py baseline
PYTHONPATH=.:src uv run --locked python experiments/s03_paired_outcomes/run.py factorial
```

[Baseline receipt](baseline-v1.json) · [Factorial receipt](factorial-observations-v1.json).

## Observed model quality

The selected four-seed baseline completed four attempts per arm. Each attempt
used four virtual participants and 192 row gradients. Mean future MSE was
0.293535 for local and 0.318172 for federation. On the site holdout it was
0.285594 and 0.301660, respectively. The local reference was better in this cell.

| Training count | Sources | Labels | Local site MSE | Federated site MSE |
| ---: | ---: | --- | ---: | ---: |
| 8 | 1 | Exact | 0.493209 | 0.345061 |
| 8 | 1 | Quarter-corrupted | 0.641002 | 0.370442 |
| 8 | 4 | Exact | 0.468014 | 0.328214 |
| 8 | 4 | Quarter-corrupted | 0.595743 | 0.356528 |
| 32 | 1 | Exact | 0.332794 | 0.303499 |
| 32 | 1 | Quarter-corrupted | 0.382844 | 0.314326 |
| 32 | 4 | Exact | 0.265315 | 0.284234 |
| 32 | 4 | Quarter-corrupted | 0.322194 | 0.302816 |

All 320 planned factorial attempts completed. A separate intentional stop
retained 64 row gradients and no outcome. No attempt failed unexpectedly.
In the ordinary federated arm, the four site-holdout diversity contrasts ranged
from 0.01151 to 0.01926 MSE. Every descriptive interval crossed zero and the
0.01 minimum-useful threshold. The estimates leave that threshold inconclusive.

In the local arm, all four contrasts at 32 records lie wholly above 0.01. They still
support no decision, because this pilot has no established power.

## Confirmatory run

The pilot was too small to decide, so [a new plan](confirmatory-plan-v1.json) fixed 4,000
new seeds, one primary metric, the interval and the decision rule. It was committed and
pushed in `3303521` before any of its seeds were run. All 64,000 attempts completed.

```sh
PYTHONPATH=.:src uv run --locked python experiments/s03_paired_outcomes/confirm.py
```

Primary: site-holdout MSE under federation, one source minus four sources. Intervals
cover all four contrasts jointly at 95 percent.

| Training count | Labels | Mean gain | Interval | Decision at 0.01 |
| ---: | --- | ---: | --- | --- |
| 8 | Exact | 0.00887 | 0.00532 to 0.01241 | Inconclusive |
| 8 | Quarter-corrupted | 0.00691 | 0.00263 to 0.01119 | Inconclusive |
| 32 | Exact | 0.01242 | 0.00871 to 0.01614 | Inconclusive |
| 32 | Quarter-corrupted | 0.01186 | 0.00792 to 0.01580 | Inconclusive |

Every interval is above zero, so for this generator more sources lower the error at a
matched record count. Every interval also contains 0.01, so the run neither supports nor
refutes the preregistered useful size. The plan allows no added seeds.

[The result](confirmatory-result-v1.json) also has the local arm, the future split and
worst-site error. They support no decision. The local gains are larger (0.049 to 0.061),
but in that arm one source means that all four local models learn the same slope while
the evaluation rows use four. That is a property of the generator and its routing.
