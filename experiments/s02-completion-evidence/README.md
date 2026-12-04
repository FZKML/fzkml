# #59 — Completion-aware sampling evidence

This independent evidence update reuses PR #73's `transcript-analytic-1`
inclusion laws and PR #124's exact enumeration/covariance checks. It changes no
shared implementation or manuscript/source status. Live #59 and its three
comments were inspected on 2026-12-01; the original slot and open review/
deployment dependencies are preserved. Base is fetched integration snapshot
`7dc673aa3519bb2b82020fa189e7b85656e54d98`.

Sources: [PR #73 fixture and original cases](https://github.com/FZKML/fzkml/blob/be22d33427c8e4ff4abaec41467447482668e633/src/fzkml_transcript/fixtures.py),
[its five sampling tests](https://github.com/FZKML/fzkml/blob/be22d33427c8e4ff4abaec41467447482668e633/tests/test_transcript_privacy.py),
and [PR #124 cross-check](https://github.com/FZKML/fzkml/blob/435561a614edc9e5092f8802b4d0e47d47c3de41/tests/test_s02_math.py).
The original sampling implementation is reused byte-for-byte. No private text,
new book number, third-party dependency, DP sampler or production estimator is added.

## Exact estimator and equal-marginal laws

Fixed client values are `g_a=1`, `g_b=-1`, target weights both1/2, target0.
The estimator is `Z=sum_i I_i*w_i*g_i/p_i`, with **final** inclusion probability
`p_i=P(i enters the released aggregate)`. Both laws have `p_a=p_b=1/2`.

| Law | Final subset distribution | P(a,b) | Estimator outcomes | E[Z] | Var(Z) |
| --- | --- | ---: | --- | ---: | ---: |
| Exclusive | {a}:1/2; {b}:1/2 | 0 | +1,-1, each1/2 | 0 | 1 |
| Together | empty:1/2; {a,b}:1/2 | 1/2 | 0 with probability1 | 0 | 0 |

Both explicit outcome enumeration and the existing joint-inclusion covariance
formula reproduce the variance. Equal marginals therefore do not specify the
variance, completion dependence, or an amplification law. The covariance term
uses `p_ij-p_i*p_j`; it cannot be dropped by assuming independence.

## Separate invitation, completion and acceptance

The final-subset fixture does **not** identify a unique stage decomposition.
To make stage quantities executable, this note declares an original transparent
embedding: invite/select both clients; sample the completed subset from the
unchanged original law; accept and release every completed client. This is a
synthetic coupling, not an inference about the book or a deployed system.

| Law/client | P(invited) | P(selected) | P(completed) | P(accepted) | P(released) | P(accepted given completed) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Exclusive a,b, each | 1 | 1 | 1/2 | 1/2 | 1/2 | 1 |
| Together a,b, each | 1 | 1 | 1/2 | 1/2 | 1/2 | 1 |

These are unconditional stage probabilities except the last column. In this
embedding `P(completed given invited)=1/2`. A different valid embedding could
invite only the final subset and complete every invite, changing invitation
and conditional completion probabilities while preserving the final law.
No production stage rate is inferred from these fixtures.

## Completion filter and resource bias

The existing PR #73 filter law has `{a}:9/10`, `{a,b}:1/10`. Under the same
declared stage embedding, both invitation probabilities are1; completion,
acceptance and release probabilities are a:1, b:1/10.

| Weighting | Estimates on {a}/{a,b} | Expectation/bias about target0 | Variance |
| --- | --- | ---: | ---: |
| Correct final probabilities (1,1/10) | 1/2, -9/2 | 0 / 0 | 9/4 |
| Incorrect invitation probabilities (1,1) | 1/2, 0 | 9/20 / 9/20 | 9/400 |

The expected unweighted within-subset mean is9/10. Correct weighting removes
this finite-law bias but produces a rare, large contribution; small observed
variance under the wrong estimator is not evidence of correctness. As a
transparent finite error event, `P(|Z-target|<=1)` is9/10 for correct weighting
and1 for wrong weighting. This is **not** a calibrated confidence interval or
coverage guarantee for a deployed estimator. Zero final inclusion with positive
target weight is rejected; weighting cannot recover an absent population.

The separate original four-client resource trace invites/selects2 fast and2
slow clients, completes2 fast/1 slow, accepts/releases2 fast/0 slow. These are
realized deterministic fixture counts, not probability estimates. They expose
how completion and admission alter resource-class coverage.

## Reproduction and limits

```sh
PYTHONPATH=.:src .venv/bin/python scripts/reproduce_s02_completion.py --output /tmp/s02-completion.json
```

One exact Fraction enumeration, CPU limit10s, no backend/network/GPU. `run.json`
retains outcomes, joint probabilities, separate modeled stage probabilities,
source hashes and the tested commit. Scientific outputs are derived, not runtime
measurements. Existing references and new independent hand expectations must agree.

Deployment needs invitation/selection/completion/acceptance/release logs for each
unit and round, resource/deadline/proof-failure conditioning, positive final
inclusion support, the target population, joint inclusion probabilities and
adaptation across rounds. Marginal completion fractions alone supply none of
the joint/observer/adjacency conditions for DP amplification. No amplification
is claimed. Independent statistical/privacy review and empirical deployment
variance/coverage remain open; #59 is not closed.

This PR is independently reviewable and has no dependency on the parallel #81
or #62 updates. New commits await this continuation's explicit DCO certification;
earlier PR certifications are not extended automatically.
