# #62 — Conditional fairness confidence evidence

This independently reviewable continuation reuses PR #124's frozen
`s02-book-1.0.0`, vector `fairness-ch56-4`, and the unchanged PR #71 mathematical
reference in `src/fzkml_research/evaluation.py`. Live #62 and its comments were
read on 2026-12-01. No shared implementation, source registry or scientific
status changes. Base: `7dc673aa3519bb2b82020fa189e7b85656e54d98`.

The existing fixture refers to historical observation `MS20261124`, section56.4,
source version `text-e33a203f59359c1b3ef1dd956e47e4bc38cbab242d479e332f2f86617d9d48b0`.
Its source equation/section IDs and exact fixture hash are retained in `run.json`.
This reuses inspected numerical facts; it does not re-inspect or assert the
current manuscript edition, and contains no private manuscript prose/export.

## Supported and inconclusive cases

The already-released noisy subgroup denominators are (1000,100), noisy gap .04,
epsilon1, sampling failure alpha .04 and noise failure beta .01. Fixed model,
group definitions and positive-label condition are required. The conditional
confidence is `1-alpha-beta=.95`.

For the ideal four-coordinate count release with L1 sensitivity2, Laplace scale
is `2/epsilon` and the four-coordinate tail radius is
`b=(2/epsilon)*log(4/beta)=11.982929094215963`. The denominator rule requires
**both noisy denominators strictly greater than `2b=23.965858188431927`**.
This rule uses the already released noisy values, not an extra disclosure of
exact private subgroup sample sizes.

On the stated noise event the true denominator is at least `noisy_n-b`.
The ratio-error term for each group is `2b/(noisy_n-2b)` and the sampling radius
is `sqrt(log(4/alpha)/(2*(noisy_n-b)))`. Add both groups' terms to the noisy gap,
plus externally justified missingness and group-conditional total-variation
allowances, then cap the bound at1. Independent evaluation of these inequalities
matches the existing implementation and the fixture tolerance (5e-5).

| Case | Result | Bound/confidence |
| --- | --- | --- |
| Noisy denominators (1000,100) | conditional-confidence | U=.5897709241361999; 95% |
| (10,10), (1000,1), (1,100) | inconclusive | no upper bound |
| One denominator exactly2b | inconclusive | strict threshold enforced; no upper bound |
| Fixed-classifier, IID or ideal-noise assumption absent, each separately | inconclusive | no upper bound |
| Original allowances: missing(.01,.02), shift(.03,.04) | conditional-confidence | U=.6897709241361999; 95%, if allowances valid |

These are floating-point evaluations of analytic inequalities, not statistical
training observations or machine-checked floating-point enclosure proofs. The
noisy measured gap .04, conditional upper bound .58977, and a deployment fairness
claim are distinct. A small observed gap with inadequate denominators must not
be promoted into a confidence certificate.

## Reproduction

```sh
PYTHONPATH=.:src .venv/bin/python scripts/reproduce_s02_fairness.py --output /tmp/s02-fairness.json
```

Python3.11.14; one tiny fixture and boundary cases, CPU limit10s, no network,
backend, GPU, training or new data. `run.json` retains source/runner SHA,
verified inputs, formulas, assumptions and every checked result. The frozen
[PR #124 vector](https://github.com/FZKML/fzkml/blob/435561a614edc9e5092f8802b4d0e47d47c3de41/tests/vectors/book/manuscript-v1.json)
and [PR #71 evaluation reference](https://github.com/FZKML/fzkml/blob/46161a8a0b82652958a7cf87d6ff0ce94eb425a8/src/fzkml_research/evaluation.py)
are the source interfaces, rather than a new implementation of private release.

## Remaining private-evaluation work

The reference assumes a fixed classifier and IID units within the conditional
groups, a valid ideal independent-Laplace release, record add/remove adjacency,
and justified missing-attribute/shift allowances. Clusters, shifted or biased
holdouts, adaptive classifier selection and repeated validation require separate
design/accounting; asserting IID in a manifest is not evidence for it.

The existing synthetic holdout ledger binds model/content/query identifiers,
charges new queries, caches identical replays and retains failed reservations.
It is an in-memory teaching ledger and consumes externally supplied noise tapes.
Its tests do not implement private evaluation. Remaining work includes:

* Reviewed finite-arithmetic sampler, actual entropy hidden from the observer,
  and a complete implemented mechanism/accountant contract.
* Protected count computation and authenticated data/model/group/preprocessor
  binding; private denominator policy with no additional count disclosures.
* Durable concurrent holdout/query/retry/release accounting for the full observer,
  with adaptive validation/generalization treatment.
* Real evaluation-unit/missingness/shift evidence and independent statistical,
  privacy and security review.

No deployment fairness, production DP or real protected evaluation is claimed;
the issue remains open. This PR is separate from the #81 and #59 evidence updates.
New commits await this continuation's explicit DCO authorization.
