# S02: joint covariance of two rounds with overlapping cohorts (#58)

Tests: `tests/test_transcript_privacy_cross_round.py`. Code used:
`src/fzkml_transcript/algebra.py`. The geometry and its assumptions are in
`specs/privacy/transcript-v0.1.md`, "Gaussian geometry (#58)". That file is not changed.

**This is an analytic fixture.** Noise is continuous Gaussian, arithmetic is exact and
rational, and there is no eigenvalue tolerance. It gives no DP statement for a discrete or
finite-precision sampler (#55), and it is not an independent review.

## The example

Round 1 has the fixed cohort {a, b} and round 2 has {b, c}. Each present client adds
unit-variance noise to its round's sum, and the observer sees both sums. In the *fresh*
design b draws new noise in round 2. In the *reused* design b adds the same draw twice.

| | Fresh | Reused |
| --- | --- | --- |
| Covariance of (N1, N2) | [[2, 0], [0, 2]] | [[2, 1], [1, 2]] |
| Cost of a unit change by b in one round | 1/2 | 2/3 |
| Cost of b changing both rounds, same sign | 1 | 2/3 |
| Cost of b changing both rounds, opposite sign | 1 | 2 |
| Cost of a unit change by a or c | 1/2 | 2/3 |
| Variance of N1 given N2 | 2 | 3/2 |

Cost is the squared separation dᵀΣ†d.

* **Round-by-round accounting fails.** Each round alone costs 1/2 in both designs, so
  adding rounds gives 1. With reused noise the true joint cost reaches 2.
* **Reuse affects others.** a and c reuse nothing, but their cost rises from 1/2 to 2/3.
* **Full reuse is singular.** If both rounds have cohort {a, b} and both clients reuse
  their noise, the difference of the sums has no noise. That direction is outside the
  support, which is not a zero cost.

## Participation and recovery patterns

* **Participation.** All 3 × 3 nonempty presence sets are checked. With fresh noise every
  pattern has cost at most 2. With reused noise the pattern where only b is present in both
  rounds is singular, so no bound holds. Leaving that pattern out is refused.
* **Recovery.** Suppose recovery reveals b's round-2 draw. With fresh noise, round 1 keeps
  variance 2. With reused noise it keeps only a's draw, and if a also colludes, nothing.

## Not covered

* Cohorts or dropout that depend on data or noise (#59).
* Inputs chosen adaptively from earlier outputs.
* More than two rounds, vector-valued contributions, or partly correlated draws.
* Whether the runtime reuses noise. It adds none today, and `EntropyUseRegistry` detects
  reuse only when it is declared.
