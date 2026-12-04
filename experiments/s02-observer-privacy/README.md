# Fixed-slot geometric observer reference

This profile composes the existing fixed-slot clipped integer query, folded
geometric sampler, entropy declarations and observer journal. One synthetic
record occupies each of four public slots. Add/remove sets one slot to zero at a
fixed denominator. Replacement changes one whole slot. The weight of each slot
is 1, the coordinate cap is 48, and rounding occurs after exact summation and
division by four. Ties round toward positive infinity. The admitted raw domain
is the symmetric integer interval from −(2³¹−1) to 2³¹−1.

A changed slot changes the clipped numerator by at most C per coordinate for
zero-slot removal and 2C per coordinate for replacement. The difference
between two shifted floors at a fixed denominator is at most the ceiling of the
shift. Thus the L1 sensitivities are 24 and 48 respectively, and both are
attained. A data-dependent roster, weight, denominator, or post-aggregation
clip is a different query. Reduce modulo M only after rounding the clean query.

For ideal independent secret integer ranks, the existing finite folded law
exactly implements the residues of discrete Laplace noise. The triangle
inequality gives a likelihood ratio bound (b/a)^Δ for L1 sensitivity Δ before
the ring map. Multiplying the independent coordinate likelihood ratios gives
the vector bound. A fixed modular map sums probabilities over common
preimages and preserves the bound. For each fresh conditional release, basic
composition adds ε = Δ ln(b/a), with δ = 0. The journal charges the exact
rational upper bound Δ(b−a)/a for each new application. Cached redelivery
reads the stored noisy value and introduces no fresh mechanism use. These
statements concern the declared fixed public output observer.
[Published scalar result, Lemma 29](https://proceedings.neurips.cc/paper/2020/file/b53b3a3d6ab90ce0268229151c9bde11-Supplemental.pdf)

The trusted executor sees the records, pre-noise query and noise. The public
observer receives the centered noisy vector and fixed public configuration.
Failure after a new attempt retains its charge, enters the inventory as
explicitly unprotected, and stops the executor. The executor serializes
attempts and writes before returning a result. The journal can be inspected
after exit, while continuation and cache recovery are unavailable. Each attempt checks the bound profile. Fresh
entropy-instance labels are declarations. Each observer/holdout budget must
be allocated once by an external trusted authority across journals. Deployment would need to enforce
actual secrecy, independence, correct admission, durable cached releases and
complete observer inventory. Timing, exception messages, service availability,
private cohort selection and all additional output channels need separate
analysis. The local journal supplies neither a trusted enrollment authority
nor attestation. No amplification or distributed sampler is enrolled.

The conformance workload uses public deterministic ranks. The bound uses
ideal random ranks and a separate argument. Conditioning on a nonnegative
secret noise value or reusing noise across releases yields support
counterexamples. In contrast, a fixed transformation of an already noisy
output has the corresponding post-processing bound. The analytic Gaussian
observer comparison lives in PR #170 and remains separate from this ring law.

```sh
PYTHONPATH=.:src python -m unittest discover -s tests -p test_s02_privacy_reference.py -v
```
