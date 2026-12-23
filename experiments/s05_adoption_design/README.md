# Offer-study design check (#105)

This checks the planned analysis of the institution-level offer study on assumed rates.
**The study has not run.** No institution was contacted, no outcome was observed and no
effect is claimed.

- [Protocol](../../specifications/data_outcomes/adoption-protocol-v1.md): question, endpoint, consent and missing-outcome rules.
- [Registration draft](../../specifications/data_outcomes/adoption-registration-v1.json): the locked analysis and what still blocks launch.
- [Analysis code](../../specifications/data_outcomes/randomization.py): the exact test the protocol asks for.
- [Plan](plan-v1.json), committed before the recorded run, and [results](observed-v1.json).

```sh
PYTHONPATH=.:src uv run --locked python experiments/s05_adoption_design/run.py --output RUN.json
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_s05_adoption_design.py -v
```

The run takes about 90 seconds on four CPUs. Everything except the commit and wall time repeats exactly.

## The test

Each block has six independently authorizing institutions, two per offer. Given which two
received the third offer, every split of the other four is equally likely. If the offer
changes nothing, the positives in the verified arm are hypergeometric in each block and
independent across blocks. The p-value is exact and needs no simulation or large-sample
approximation.

An unknown outcome is set to both extremes. An effect is supported only if the least
favourable completion rejects. The tests compare this with every possible completion.

The 95% interval is a t interval over block differences. It describes the size of the
effect and never makes the decision.

## Sample size

Control rate 0.20, two-sided alpha 0.05, power 0.80, complete outcomes, no spillover:

| Assumed difference | Blocks | Institutions per offer | Three offers | Earlier approximation, per offer |
| ---: | ---: | ---: | ---: | ---: |
| 0.10 | 156 | 312 | 936 | 294 |
| 0.15 | 75 | 150 | 450 | 138 |
| 0.20 | 46 | 92 | 276 | 82 |

The [earlier approximation](../s06_study_feasibility/README.md) ignores that the test is
exact and that institutions come in blocks. The minimum useful difference is a decision
for the study owner, so the registration leaves it empty.

## What breaks the study

72 blocks, control rates 0.05, 0.20 and 0.35 by stratum, true difference 0.20, 2,000 simulated studies each:

| Case | Finds the increase | Mean estimate |
| --- | ---: | ---: |
| Complete outcomes | 96% | 0.200 |
| 2% missing | 91% | 0.195 |
| 5% missing | 74% | 0.190 |
| 10% missing | 28% | 0.180 |
| 10% of locality units behave as if given the verified offer | 92% | 0.181 |
| 25% of them | 76% | 0.148 |
| 50% of them | 41% | 0.099 |

- **Missing outcomes cost the most.** A plan sized for complete outcomes fails at 10% missing.
  The estimate in those rows is the midpoint of the two extreme completions.
- **Spillover hides the effect.** The interval covers the true 0.20 in only 55% of studies when half of
  the locality units are exposed. The analysis cannot detect this; the protocol's network inventory must prevent it.

With no true effect, the registered analysis declares one in 3.6% of studies, and in 1.8% when only
unsuccessful verified-offer institutions withdraw (30% of them). Two wrong analyses fail as they should:

| Wrong analysis, no true effect | Declares an effect |
| --- | ---: |
| Counts three sites under one authority as three units | 28.7% |
| Drops institutions with unknown outcomes | 15.3% |

## Limitations

- All rates are assumptions, not estimates from institutions.
- Outcomes are drawn independently within strata. Correlation between authorities is not modelled beyond
  the shared-authority case.
- The test and registration have had no independent statistical review.
- [The participation sensitivity](../s03_participation/README.md), recovered unchanged from
  [#182](https://github.com/FZKML/fzkml/pull/182), covers how willingness can rise while authorized contributions fall.
