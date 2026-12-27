# Matched participation, completion and release

Each arm replays the same 16 invitation masks and four equiprobable shared
environments. Selection is invitation in this design. Compute time is the
ceiling of work divided by capacity. Response latency adds a per-client base
and the common environment delay. A dropout stops work, a missed deadline
prevents completion and the separate admission decision can reject a completion.
Acceptance and release coincide. Deadline ticks and event tapes are modeled
inputs. The CPU run enumerates the finite design and does not measure networks
or production participant behavior.

For a fixed target weight wᵢ and gradient gᵢ, let Iᵢ denote final inclusion
and let dᵢ be the probability used by the estimator. Its mean is
Σ wᵢgᵢPr(Iᵢ=1)/dᵢ. The equality with the target gradient needs correct final
inclusion probabilities and positivity. Common environments induce dependence.
The exact enumeration and the existing joint-inclusion covariance calculation
agree on the corrected variance. The empirical-style summaries here are exact
finite probabilities for this design.

Invitations remain 1/2 per client. Fast participants are 1/2 of the target
population, 2/3 of pooled completions and 5/8 of pooled releases under full
stress. The final release probabilities are 3/8, 1/4, 1/4 and 1/8 in roster
order. The unadjusted nonempty survivor mean is 12/13. Invitation weighting
has bias 3/8, completion weighting has bias −1/3, and final-inclusion weighting
has bias zero. Under final-inclusion weighting, variance rises from 5/2 to 10
and the probability of gradient error at most one drops from 5/8 to 15/32.
That probability is a fixed error-band diagnostic. The smaller deadline
eliminates one client's inclusion and blocks correction for the full target.

The scalar learning calculation starts at zero and applies one step of size
1/4. The gradients are those of a quadratic with unit curvature and labels
equal to their negations. The true target parameter is zero. Expected excess
target loss is (variance + bias²)/32. Corrected stress loss is 5/16 versus 5/64
in the ideal arm. A biased estimator can have lower one-step squared error
while shifting the mean. No repeated-training efficacy, deployment coverage
or subsampling amplification follows. Actual deployment needs the paired
stage indicators, deadline/policy changes and final joint inclusion rates.

```sh
PYTHONPATH=.:src python scripts/s02_matched_completion.py --output /tmp/s02-matched-completion.json
PYTHONPATH=.:src python -m unittest discover -s tests -p test_s02_matched_completion.py -v
```

## Capped and self-normalised weights

`tests/test_s02_weight_drift.py` recomputes the stress arm from its acceptance trace and
tries two common ways to lower the variance of inverse-inclusion weights:

| Weights (stress arm) | Bias | What it estimates |
|---|---|---|
| 1/p, uncapped | 0 | the equal-share target; variance 10 |
| 1/p capped at 4 | 1/2 | client shares 1/4, 1/4, 1/4 and 1/8; lower variance |
| 1/p, self-normalised over nonempty rounds | 3629/5148 | a ratio, defined in 39 of 64 cells |

Correct inclusion probabilities do not prevent either bias, so a report must name the
estimand together with the variance.
