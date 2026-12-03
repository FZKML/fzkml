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
