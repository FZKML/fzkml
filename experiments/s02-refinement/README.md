# FZK-R047: two-parameter refinement reference

Original synthetic data X=((1,1),(1,0),(0,1)), y=(2/15,1/3,-1/5).
J(w)=sum_i(x_i.w-y_i)^2/6, w*=(1/3,-1/5), w0=(1,-1).
There are24 full-batch updates of rate1/4, compared at S=1,2,4,8,16,32.
All outputs are exact Fraction calculations. Per-step checks are finite observed
checks of stated inequalities, not measured performance or a general ML theorem.
No manuscript numbers, stochastic training, DP or proof costs are introduced.

The prior PR124 scalar quadratic and arithmetic helpers were reviewed first.
`arithmetic.rounded` supplies nearest-even rounding, including negative ties.
This reuses the RNE/no-clipping semantics and rate1/4 of fzknum-1.0.0; that
contract file, its84-byte layout, input domains, golden bytes and Rust circuit
are unchanged. Its actual wire relation remains ONE feature and scale16.
The six scales are supported by the existing Python quadratic experiment;
other scales here are Python experiment profiles, not new v1 wire contracts.
The new two-parameter experiment does not claim v1 circuit conformance.

## Operation order and derived bounds

Encode features exactly as S*x and labels as RNE(S*y). For each sample compute
P=RNE(sum_j W_j*X_j/S), residual P-Y. For each coordinate compute
G=RNE(sum_i X_ij*(P_i-Y_i)/(3S)), then W'_j=W_j-RNE(G_j/4).
Every prediction, gradient and update rounding uses ties to even. Compare this
with exact GD on the original unrounded labels and features, not a reference
that has already absorbed label quantization.

H=[[2/3,1/3],[1/3,2/3]], eigenvalues1 and1/3, so L=1 and mu=1/3.
A=I-H/4 has infinity operator norm rho=11/12. These are DERIVED quantities.
Each decoded label/prediction rounding error is at most1/(2S); two of three
rows enter each gradient coordinate. Thus gradient perturbation is bounded by
2/(3S)+1/(2S)=7/(6S), and update perturbation by
b=(1/4)*7/(6S)+1/(2S)=19/(24S). Prediction rounding is actually exact for
these integer features; allowing its half-quantum error makes this bound loose.
Against the exact trajectory, E0=0 and E_next<=rho*E+b. Consequently
|J(w_fixed)-J(w_exact)|<=||grad J(w_exact)||_1 E+E^2:
Taylor expansion is exact, and |e^T H e|/2<=E^2 in two coordinates.
These inequalities assume this fixed objective and rate; they are not inferred
from observed error maxima. The JSON stores each coordinate error, Linf error,
signed/absolute objective difference, exact/fixed objectives, derived bounds,
local update error and whether all three bounds hold at every step.

An independent eigenbasis formula in the tests checks the exact trajectory:
initial errors have symmetric/antisymmetric multipliers(3/4)^t and(11/12)^t.
For unsupported rate7 the largest-mode multiplier is-6, so a contraction
assumption is false by derivation. We do not run that rate under the supported
quarter-rate profile or misapply its bounds. The prior scalar unsafe-rate case
is retained separately.

## Overflow and classification

Python arithmetic is arbitrary precision; every fixed integer operation is also
checked against signed64 bounds. Decoded states outside[-2,2] are rejected,
never clipped or wrapped. Conditional on accepted states and this data,
feature products<=2S^2, dot sums<=4S^2, residuals<=5S, and gradient numerators
<=10S^2. The conservative12S^2 budget covers all intermediates including stored
state and update candidates. For S<=32 this is<=12288, far below2^63-1.
The report separately records the observed integer peak and the conservative
margin. This is not a field residual/no-wrap theorem for an unimplemented circuit.

The boundary readout has exact logits(score+1/1000,score), where
score=w_exact[0]+w_exact[1]; replace the first logit using the fixed trajectory.
Its uniform score perturbation is bounded by2E. Certification requires the
STRICT margin>2*(2E). The1/1000 boundary margin cannot be certified at any of
these six scales; the actual unchanged/changed result is recorded separately.
A synthetic larger-margin control does certify. This is a margin-contract
check, not task accuracy or calibration evidence.

## Reproduce and remaining criteria

The main-target port retains the #151 runner and finite vectors from
`73dbbf2b67f3fdf807a2ff6dc56f33dac421e93c`. The
[original six-precision report](https://github.com/FZKML/fzkml/blob/cb8c8e714b78a31dca461ae53c831b974befbba3/evidence/s02/multivariate-v1/run.json)
records its own source and environment. Rerun the reference on the current
checkout to measure its agreement with the retained fixture.

The [#180 dense and compressed momentum cases](https://github.com/FZKML/fzkml/pull/180)
are a separate optimizer counterexample. Their exact dense, compressed and
error-feedback trajectories do not justify applying a plain gradient map's
contraction to momentum state. Reproduction at retained main-target source
`05379f141b1d8272b851126726e28b105abfc12d` uses
`PYTHONPATH=.:src python -m unittest discover -s tests -p test_s02_compression_trajectory.py -v`.
The S02 compression port retains that implementation and its cases.

From this checkout with its locked Python3.11.14 environment:

```
PYTHONPATH=.:src .venv/bin/python -m unittest discover -s tests -p test_s02_multivariate.py -v
PYTHONPATH=.:src .venv/bin/python scripts/run_s02_refinement.py --output .tools/fresh-refinement.json
```

Use a fresh output path. Fixture: tests/vectors/synthetic/multivariate-refinement-v1.json.
Report schema: schemas/s02-refinement-run-1.0.0.json. The runner verifies final
numerical goldens, records source SHA/dirty state and input/contract hashes, and
retains all144 per-step checks. No runtime, circuit constraint count or proof
latency is measured or extrapolated.

Covered #85 slice: exact independent recurrence agreement, six feasible Python
precisions, objective/parameter budgets, integer margin, unsafe optimizer
assumption and certified-versus-observed class distinction. Still open: broader
optimizers/nonquadratic and attention examples, precision allocation under actual
circuit/resource cost, circuit/vector-profile implementation and no-wrap proof,
independent derivation/security review and any book-specific source review.
No issue checkbox, scientific claim or manuscript status is promoted. This work
is separate from #100 cost measurements and #142/#143 snapshot/streaming changes.
