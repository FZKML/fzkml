# Sensitivity of the released pilot-a1 function, version 1 (FZK-R026, #54)

Machine-readable record: `specs/privacy/sensitivity-pilot-a1-v1.json`. Code:
`python/fzkml_math/pilot_sensitivity.py`. Tests: `tests/test_pilot_sensitivity.py`. Evidence
class: mathematical derivation and reference calculation, cross-checked against the Rust
functions over their full domains. Independent review is pending. pilot-a1 has no DP
mechanism, so nothing here is a privacy guarantee.

## The function

The function is the one the runtime actually computes and releases, not the declared ranges:

| Step | Rust source | Definition |
| --- | --- | --- |
| local update | `aggregation/crypto.rs:78-88` | u = w − RNE(RNE((RNE(w·x, 16) − y)·x, 16), 4), with w, x, y ∈ [−32, 32]; refused outside [−80, 80] |
| aggregate | `aggregation/durable.rs:1558-1579` (`decode_sum`) | S = Σ cᵢuᵢ, D = Σ cᵢ (public), model = RNE(S, D) |
| rounding | `lib.rs:104-110` (`round_even`) | ties to even |
| v2 only | PR #244 `abort_out_of_range` | if the model is outside [−32, 32], the reserved round aborts after reconstruction |

The Python model is written from these definitions. Its full tables and those of the Rust
functions must have the digests in the record. `tests/test_pilot_sensitivity.py` checks the
Python side and `crates/fzkml-core/tests/sensitivity_tables.rs` the Rust side:
* `local_update` over all 65³ inputs: SHA-256 `98bbcf9b…`.
* `round_even` for every d ∈ [1, 16] and n ∈ [−80d, 80d]: SHA-256 `cb7dcdf2…`.

The demo round (w = 8, weights (1, 2, 1), records (16, 16), (−8, −16), (24, 8)) gives updates
(10, 10, 6), S = 36, D = 4 and model 9. These are the values `demo.rs` asserts.

## Adjacency, counts and ranges

* **Unit:** replacing one client's single record (x, y). With one record per client and
  one contribution per issuer-attested entity, record, client and credential coincide.
  Person-level adjacency is not supported, because there is no one-person claim.
* **Add/remove is not an adjacency of this function.** The roster, the weights and D are
  public context, and a round with a missing client aborts before freeze. The
  private-denominator counterexample in `tests/test_s02_sensitivity.py` (#225) shows why D
  must stay public: substituting the private non-empty count changes the function.
* **Assumptions** (also in the record): three clients; public cᵢ ∈ [1, 4]; x, y ∈ [−32, 32];
  public parent w ∈ [−32, 32]; a sound proof relation (so an accepted u equals
  `local_update(w, x, y)`); all three contributions are required.

## Results

All values are exact over the reachable updates, and maxima are taken over every parent and
every weight vector.

| Quantity | Value |
| --- | --- |
| reachable updates, all parents | [−34, 34] (the declared output check allows [−80, 80]) |
| largest update width for one parent | 50 (w = ±32) |
| weighted-sum sensitivity (coordinator view) | **200** (w = −32, c = (1, 1, 4)). Bounding by the declared range would give 4·160 = 640. |
| model sensitivity, v1 (`main`) | **34** (w = −32, c = (1, 1, 4)) |
| model sensitivity, v2, both neighbours released | 34 |
| demo parameters (w = 8, c = (1, 2, 1)) | sum 64, model 16; the declared-cap bound of #225 (`FixedMean(80, c)`) gives 80 |
| v2 release/abort split | **256** neighbouring cases at w ∈ {−32, −31, 31, 32}, where one input releases and its neighbour aborts. None for \|w\| ≤ 30. |

How the bounds relate. Exact ≤ lattice bound (`rounded_change_bound(max cᵢ · width, D)`)
≤ declared-cap bound, in every case. The lattice bound is not attained in 16 of the 4160
(parent, weights) cases.

Exactness. The other two clients range over every reachable update. The replaced client's
change is maximal at the extremes because RNE is monotone. Tests recheck this by brute force
without the monotonicity shortcut, and rebuild the maximizing pair and a release/abort pair
from concrete records.

## What this means for the evidence rules

* The coordinator sees the clean S. A change in one record moves it by up to 200. A noisy
  output accountant elsewhere does not protect it.
* The public model moves by up to 34 for one record, which is about half of the parent
  range. At extreme parents the model alone reveals much of one client's update.
* Under v2, the post-reconstruction range abort is a public event that depends on the data.
  Neighbouring records can turn a release into an abort, so release status is itself an
  output. No numeric sensitivity describes it, and #195's rule 7 classifies such an abort
  reason as explicitly unprotected.

## Extension rule

`released_function` in the record lists every property the bound depends on.
`pilot_sensitivity.require_compatible` refuses a released function that differs in any of
them, or adds a new property, with `sensitivity-extension-required`. This covers a join,
compression, a robust estimator, hidden optimizer state, more local steps or dimensions,
other ranges or weights, the client count, the encoding and the rounding. Each needs its own
record and tests before it can rely on a sensitivity claim.

## Limitations

* The result relies on proof soundness. A forged update would have only the declared-range
  bound (cᵢ · 160).
* Only one round is covered. Composition across rounds and across observers is #57 and
  #113.
* The Rust test covers `local_update` and `round_even`, not `decode_sum`, which is not
  public. The demo round checks the aggregate on one input.
