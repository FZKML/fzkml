# Prospective participation study feasibility

This worksheet uses the institution-level randomized offer design in
[#156](https://github.com/FZKML/fzkml/pull/156) and the sensitivity scenarios in
[#182](https://github.com/FZKML/fzkml/pull/182). The primary intention-to-treat
endpoint is an authorized, delivered and novel contribution within 90 days.
Record willingness, documented authorization, delivery and novelty separately
before any downstream utility or beneficiary analysis. Offer allocation is
1:1:1, with the primary contrast between the locality-only and verified offers.

```sh
uv run --locked python experiments/s06_study_feasibility/plan.py
```

The worksheet gives a two-sided normal approximation with equal numbers per
offer, alpha 0.05 and nominal power 0.80 for the primary contrast. The null
variance uses the pooled hypothetical rates and the alternative variance uses
their separate Bernoulli variances. It varies the assumed effect at a fixed,
hypothetical 0.20 locality-only rate. The calculation assumes independent
authorizing institutions, usable outcomes and a large-sample comparison. It
excludes the effects of stratum sizes, shared authority, spillovers and an
incomplete roster. The three-arm size is the per-offer approximation times
three. It does not establish power for decisions on secondary contrasts.

With a hypothetical missing share m in both primary arms and observed-case
risk difference d, the extremal ITT difference is
`[(1-m)d-m, (1-m)d+m]`. The worksheet reports this interval independently of
the complete-outcome approximation. Additional complete-case recruitment alone
does not identify the missing outcomes.

Before launch, review feasible institution counts and strata, minimum useful
effect, attainable offer costs, concealed assignment, the stratum-conditioned
randomization calculation, attrition/interference sensitivity, and independent
endpoint adjudication. Freeze the primary analysis and obtain separate
authorization before outreach. This worksheet has zero observed institutions
and makes no empirical estimate, consent decision or recruitment commitment.
