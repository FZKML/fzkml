# Calibration when rows, sites and label quality vary apart (#103)

The other outcome studies for this issue use a regression, which has no probabilities to
calibrate. This one is a small binary classification on original synthetic data.

```sh
uv run --locked python experiments/s05_calibration/run.py
```

[plan-v1.json](plan-v1.json) fixes the seeds, conditions, training, endpoints and falsification
rule. It was committed in `14ed891`, before any planned seed was run.

**Read this first.** The generator gives each training site its own misleading feature, which
does not carry over to new sites. More sites can therefore help by design. The study shows
that the method can tell the factors apart. It is not evidence that federated learning helps
on real data, and no protected or proved training was run.

## Results

Means over 20 seeds, scored on 400 entities from two sites never used in training. Lower is
better everywhere.

| Condition | Rows | Unique entities | Brier | Calibration error | Worst group Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| One site | 40 | 40 | 0.301 | 0.245 | 0.320 |
| One site, every row copied four times | 160 | 40 | 0.301 | 0.245 | 0.320 |
| One site, more entities | 160 | 160 | 0.291 | 0.233 | 0.312 |
| Four sites | 160 | 160 | 0.164 | 0.061 | 0.171 |
| Four sites, a quarter of labels flipped | 160 | 160 | 0.189 | 0.128 | 0.193 |

Paired differences in Brier score, with 95% intervals:

| Factor | Difference | Interval | Reading |
| --- | ---: | --- | --- |
| **Diversity at equal counts (primary)** | -0.126 | -0.138 to -0.115 | Supported here |
| More unique entities, same site | -0.010 | -0.028 to 0.007 | Inconclusive |
| Copied rows | 0 | exactly 0 | More rows, no new information |
| Flipped labels | +0.024 | 0.019 to 0.030 | Worse, and calibration error doubles |

The primary claim would have been falsified if its interval had reached zero. The other three
contrasts are secondary and not corrected for multiple comparisons. All 100 runs finished. A
failed run would have been kept and would have blocked the primary conclusion.
