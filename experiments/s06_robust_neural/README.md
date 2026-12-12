# Bounded robust and neural vectors

The vectors retain the public input and expected outputs used by
[#129](https://github.com/FZKML/fzkml/pull/129) at
`4205c94131dcc364b6482838982c46ff19a6d3a0`. The additional neural vector
checks the derivative convention at a zero ReLU and the half-to-even update.
An independent Python calculation freezes the forward branch and computes the
exact derivative of the resulting one-coordinate quadratic.

```sh
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_s06_robust_neural.py -v
```

For the fixed cohort of five vectors in the integer radius-four disk,
the three records supporting either median coordinate in its signed direction
must intersect. One original record therefore dominates both median coordinate
magnitudes. The output lies in the same disk, giving squared replacement L2
sensitivity at most 64 and L1 sensitivity at most 10. The finite slice
enumerates replacements and attains both bounds. Equal scalar sums with
unequal medians demonstrate the limit of a sum-only aggregate. The scalar
geometric median example has distance 1 with derived bound 8/3.

The original #129 median proof exposes the aggregate and a salted commitment.
Its joint prover sees the individual updates. The original neural proofs
separately cover forward score and one two-layer update. Neither reference
provides protected transport, authenticated membership, model training
beyond the fixed update, or a privacy guarantee.

Requested from S01: port the retained `model_workloads` median, inference and
train relations and the existing proof executable into an isolated main-target
change, preserving their tags, input order, commitments and integer bounds.
The retained public inputs should reproduce median `[1,0]`, score `-2`
and next weights `[-2,3,0,3]`. Request from S05: check those outputs against
the independent vectors, retain wrong-commitment, wrong-output and malformed
proof negatives, and report the zero-ReLU vector as unavailable until a proof
for that input executes. Keep proof metrics scoped to the actual relation.
