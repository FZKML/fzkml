# Certified frontier and fixed-trace sampling (#80)

An exact discrete-event simulation of speculative training with a bounded
uncertified window, and exact sampling probabilities. It uses rational arithmetic,
runs no training or proof and measures no hardware.

## Reproduce

```sh
python3 experiments/s05_certified_frontier/run.py
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_s07_certified_frontier.py -v
```

The first command prints `observation-v1.json`; a test requires an exact match.

## Provenance

The model comes from PR #126 at `45345c6b5b0d222fe43979b90eaa4a8edec651dc`, ported by
PR #276 at `bc2cd554797e`. The trace labels and the retained observation are additions.

PR #276 also carries `tests/vectors/book/progress-v1.json`, whose metadata comes from
a private manuscript. It is not included here. Its SHA-256 is
`54150d5ddf0cc3ef025823a613a6bb4d1866f3b38496068925bc3347427dbd61`, for comparison
by someone who holds it. The tests use original arithmetic instead.

## Model

Modeled costs per round are 1/5 s to compute, 2 s to prove on one of 8 workers,
1/5 s to verify and 1/100 s to certify. The rate bound is `min(5, 8/2) = 4` rounds a
second. An invalid round is injected at height 1, 4 or 16 and found by verification.
The quality target is certified height 16, a modeled threshold.

- A model at an uncertified height is never released as certified.
- An invalid round discards it and every later uncertified round.
- Retraining after a rollback issues new proof jobs, which count as extra work.

## Results

Seconds to certified height 16, without a failure and with one at height 4:

| Window | No failure | Failure at 4 | Discarded rounds |
| --- | --- | --- | --- |
| 1 | 176/5 | 187/5 | 1 |
| 2 | 89/5 | 20 | 2 |
| 4 | 47/5 | 58/5 | 4 |
| 8 | 29/5 | 8 | 8 |

A wider window shortens the modeled time and discards more work on failure. Every
window stays below the bound of 4 rounds a second.

## Fixed-trace checks

For `B` bad steps fixed in advance among `N`, `k` distinct uniform samples miss them all
with probability `C(N-B,k)/C(N,k)`. With one bad step, detection is `k/N`. An adversary
who learns the sample first is outside this result. Only `k = N` is labelled
`every-step-checked`; every smaller sample is `sampled-audit`, even when detection is
certain.

## Limits

One modeled cohort, constant service times and a scripted failure. Excluded clients are
reported by reason and count, and nothing here shows that exclusion leaves the training
distribution unbiased. `approved` is false.
