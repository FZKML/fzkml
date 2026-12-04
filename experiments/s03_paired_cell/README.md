# Paired local and federated baseline on one cell (#148)

This directory holds the pilot for #148 (parent #103), landed under DEC-3
([record](https://github.com/FZKML/fzkml/issues/234#issuecomment-7421353657)).
It runs two arms on one preregistered cell. It does not decide the four-arm
hypothesis, the source-diversity contrast or any claim. The intervals below are
descriptive.

## What runs

- **Cell.** 32 consumed records, 4 sources, exact labels. This is one of the
  eight cells in the #128 preregistration
  [`specifications/data_outcomes/factorial-v1.json`](../../specifications/data_outcomes/factorial-v1.json).
  That file is byte-identical to the #128 commit 62404a6 (blob `a4470ae`), and the
  pilot refuses to run if its SHA-256 changes. The earlier #148 branch selected
  the same cell. It has the most records and the most sources at exact labels,
  so its realized counts can be checked directly: 32 unique entities, 8 per
  source and no corrupted labels.
- **Seeds.** The preregistered paired seeds 0–19. Both arms use the same seeds.
- **Arms.** L (local-only) and F (ordinary federation) run on CPU in one
  process. P (protected aggregation) and Z (P with proofs) are recorded as
  `unexecuted`, with a reason, and are `not-run` in the #15 rows. No simulator
  or mock proof stands in for them.
- **Same inputs.** Each seed has one synthetic population and two holdout
  splits, which both arms use. The splits are 24 future-time entities and 24
  entities at two unseen sites. Both arms start from the zero state in
  `specs/models/initial-state-s03-paired-cell.json`. Each runs six full-batch
  steps per participant at rate 1/4 on four participants, which is 192 row
  gradients and 48 held-out predictions per completed attempt. The preregistered
  budget applies: at most two attempts per seed, 300 s per attempt, one CPU
  worker and no GPU.
- **Intentional differences** (also in `result.intentional_differences`):
  - L keeps four per-participant models and predicts each holdout row with the
    model of its fixed public route. F predicts every row with one global model.
  - F count-weights one update per participant after each step. L does not
    aggregate.
  - F seed 0 attempt 1 is stopped on purpose after 2 of 6 steps. It is kept as
    `incomplete`, with 64 row gradients and no quality. Attempt 2 reruns it.
- **Rejected comparisons.** A pair is compared only when both arms completed
  and their paired split digests, population digest and budget all match.
  Otherwise `pair` rejects it. The result lists seven negative controls that
  were checked and rejected. A seed without a completed attempt in both arms
  becomes a missing pair, and its quality is not imputed.

The generator, the training loops and the split checks are adapted from
`experiments/s03_paired_outcomes/run.py` (commit 39d82b9) and
`specifications/data_outcomes/design.py` on
`codex/s03/authoritative-research-registry`. Both are Apache-2.0 and DCO-signed.
On seeds 0–3 this code gives the same numbers that branch reported. Future MSE
is L 0.293535 and F 0.318172. Site MSE is L 0.285594 and F 0.301660.

## Result ([cell-v1.json](cell-v1.json))

Recorded at source `c4cc240` with a clean tree, Python 3.11.14 and Linux x86_64.

| Arm | Completed | Failed | Incomplete | Row gradients | Future-time MSE | Site MSE | Worst-site MSE (future / site) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| L | 20 | 0 | 0 | 3,840 | 0.289324 | 0.265315 | 0.599875 / 0.411306 |
| F | 20 | 0 | 1 | 3,904 | 0.292780 | 0.284234 | 0.668065 / 0.507355 |
| P | not executed | | | | | | |
| Z | not executed | | | | | | |

- MSE values are means over the 20 completed attempts per arm. All 20 seeds
  form complete pairs, and there are no missing pairs.
- The L − F differences use a whole-seed paired bootstrap with 10,000 resamples
  and analysis seed 20261124, as fixed in preregistration v0.1.
  - Future-time: mean −0.00346 (median −0.01418), 95% interval
    [−0.01962, 0.01363]. L was lower on 13 of 20 seeds.
  - Site: mean −0.01892, 95% interval [−0.03163, −0.00543]. L was lower on
    15 of 20 seeds.
- Per-seed train and split digests are in `result.realized_population` and on
  every attempt. For example, seed 0 has train `3a333e6c…`, future `f762d66f…`
  and site `187f95d8…`.
- `result_digest`: `sha256:74b4df5878253ac400c8d53af2c61b465fad848cc13a4fdffb758bd653bd4521`.

The F arm's mean future-time MSE is the measured utility
(`promotions/utility/s03-paired-cell-148.json`) of a #220 promotion candidate,
`promotions/candidates/s03-paired-cell-148.json`. The candidate is checked
against the only preregistered quality bound in the repository, the M0
preregistration's surrogate MSE ≤ 0.05 (`promotions/thresholds/s03-paired-cell-148.json`),
and `scripts/check_promotion.py` reports it `rejected`. It is not in the
promotion log. A different threshold for this model is a maintainer decision,
and appending any entry needs a named approver.

## Reproduce

From the repository root:

```sh
PYTHONPATH=src uv run --locked python experiments/s03_paired_cell/paired_cell.py run --output <new-dir>/cell.json
PYTHONPATH=src uv run --locked python experiments/s03_paired_cell/paired_cell.py check
```

`run` writes the record and prints a summary that includes `result_digest`.
`check` recomputes the result and requires the digest checked in here.

- **Deterministic.** The `result` member is deterministic: two runs give the same
  digest. It uses Python's seeded `random`, `math.fsum` and binary64.
- **Not deterministic.** The `run` block (time, platform, source commit) and the
  `result_1_1_0` block vary between runs.
  - `result_1_1_0` holds the same attempts as #15 result-1.1.0 rows. There is one
    row per arm and seed, validated with `fzkml_ci.validate.validate_bundle`.
  - Held-out MSE is not in those rows, because the result-1.1.0 quality quantity
    is a ratio in [0, 1].
- **Cost.** One run takes about 0.06 s of compute inside a 0.6 s process.

Tests: `PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_paired_cell.py -v`.
