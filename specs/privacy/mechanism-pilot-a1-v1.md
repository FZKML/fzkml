# Discrete Laplace output noise for the pilot-a1 released function, version 1 (FZK-R027, #55)

Machine-readable record: `specs/privacy/mechanism-pilot-a1-v1.json`. Code:
`python/fzkml_math/pilot_mechanism.py`. Tests: `tests/test_pilot_mechanism.py`.

Evidence class: mathematical derivation and reference calculation. The tests are exact-law
conformance checks, not a proof. Independent review is pending. The mechanism is **not
wired into the runtime**: pilot-a1 still releases the clean weighted sum, so nothing here
is a deployed guarantee.

## The mechanism

| Part | Definition |
| --- | --- |
| Query | Weighted sum S = Σ cᵢuᵢ of the pilot-a1 released function (#54), an integer with \|S\| ≤ 408 for accepted updates |
| Adjacency | Replace one client's single record (#54). Add/remove is not an adjacency of this function. |
| Noise | Discrete Laplace on ℤ: P[L = k] = (1 − p)/(1 + p) · p^\|k\|, with p = a/b and integers 1 ≤ a < b ≤ 2¹⁶ |
| Sampler | L = G₁ − G₂. Each G counts draws `uniform(b) < a` before the first draw ≥ a, so P[G = k] = (1 − p)pᵏ. |
| Placement | Added once to the reconstructed S by the party that reconstructs it, before anything derived from S leaves that party |
| Release | The centred residue of (S + L) mod m, for odd m |
| Model | clamp(RNE(noisy S, D), −32, 32). The v2 range abort is replaced by this clamp. |

## Theorem and proof

**Claim.** Let q map inputs to ℤ with \|q(x) − q(x′)\| ≤ Δ for neighbouring x, x′. Then
M(x) = q(x) + L is (Δ·ln(b/a), 0)-differentially private.

**Proof.**
1. For every k ∈ ℤ, P[M(x) = k] / P[M(x′) = k] = p^(\|k − q(x)\| − \|k − q(x′)\|).
2. By the triangle inequality, \|k − q(x′)\| − \|k − q(x)\| ≤ \|q(x) − q(x′)\| ≤ Δ.
3. So the ratio is at most p^(−Δ) = (b/a)^Δ.
4. Summing over any output set S gives P[M(x) ∈ S] ≤ (b/a)^Δ · P[M(x′) ∈ S]. ∎

**Published source.** This is the discrete Laplace mechanism of Canonne, Kamath and
Steinke (2020), *The Discrete Gaussian for Differential Privacy*. This repository already
cites its definition and privacy lemma as Definition 28 and Lemma 29. That numbering was
not re-read in this change, because arxiv.org is unreachable from the session. The proof
above does not depend on it.

**The rest follows from the claim:**
* **Sampler.** G₁ − G₂ has exactly the law above: Σⱼ (1 − p)²pʲ⁺ᵏpʲ = (1 − p)/(1 + p) · pᵏ.
* **Post-processing.** The mod-m residue, the RNE division and the clamp are functions of
  S + L, so they keep the guarantee.
* **Accounting.** ln(b/a) ≤ (b − a)/a, so the accountant records the rational upper bound
  Δ(b − a)/a per release. k releases compose to at most kΔ(b − a)/a by basic composition.

## Theorem conditions in the finite implementation

| Effect | How it is handled | Test |
| --- | --- | --- |
| Sensitivity | Δ = 200 on S: the exact worst case over every public parent and weight vector (#54), assuming proof soundness. A forged update would leave only the declared-range bound, 640. | `test_worst_case_pair_meets_the_bound`, `test_bound_is_tight_on_z` |
| Quantization and rounding | Noise goes on the integer S before RNE, so rounding is post-processing and needs no allowance. | `test_model_sensitivity_on_the_sum_is_too_small` (the wrong placement) |
| Clipping | None beyond the proof relation's ranges, which the sensitivity already covers. | — |
| Support | Full support on ℤ. Truncating the noise breaks the bound. | `test_truncated_noise_breaks_support` |
| Modulo | The residue is post-processing, so m affects only accuracy. P[residue ≠ S + L] ≤ P[\|L\| > (m − 1)/2 − 408] = 2p^(t+1)/(1 + p), which is below 2⁻⁶⁴ for m = 2¹⁶ + 1. | `test_modulus_wrap`, `test_tail_is_exact` |
| Overflow | Exact integers in Python. A Rust port must bound L or use checked arithmetic. | — |
| Release decision | An abort that reads the clean model, as v2 does, is a deterministic function of the record and is not covered. The clamp replaces it. | `test_v2_abort_on_the_clean_model_is_not_covered`, `test_release_clamps_the_noisy_model_and_never_aborts` |

Cross-checks. The folded law of L mod m equals two independent references: the closed form
of `fzkml_protocol.geometric` (PR #70) and the polynomial convolution
`distributions.cyclic_geometric`. The sampler's law is checked exhaustively against every
draw sequence up to depth 14 for p = 2/3. Neither check proves privacy; the proof above
does.

## Results

Δ = 200, b = 2¹⁶, m = 2¹⁶ + 1, and a calibrated to the smallest value with Δ(b − a)/a ≤ the
cap. The caps are illustrative points, not a policy decision.

| ε cap per round | a | σ(L) ≈ | P[\|L\| ≤ ⌊D/2⌋] for D = 3, 4, 6, 12 |
| --- | --- | --- | --- |
| 1 | 65210 | 284 | 0.0075, 0.0124, 0.0173, 0.0319 |
| 4 | 64251 | 71 | 0.0293, 0.0483, 0.0670, 0.1208 |
| 16 | 60682 | 18 | 0.1097, 0.1756, 0.2367, 0.3940 |

P[\|L\| ≤ ⌊D/2⌋] is an accuracy indicator. It is not the probability that the released
model equals the clean one.

## What this means for pilot-a1

* **Who is protected.** Only observers that never see the clean S. In the #194 observer
  table, the authority, coordinator, operator, clients (through `status`) and auditor
  (through the receipt) all see it today. A noisy accountant elsewhere does not protect
  them. Once integrated, the mechanism could cover the public view of the released model
  and a single recipient's view. Two colluding recipients reconstruct S.
* **Accuracy.** With three clients and one record each, one record moves S by up to 200.
  Small ε and a useful model are therefore incompatible for this function. At ε ≤ 1 per
  round, the released model is close to noise across the ±32 range.
* **Accounting.** Each reserved round is one release, including aborted and skipped ones
  (#195).

## Requests

* **S01:** a Rust sampler with the same law, plus a fixed-time or bounded variant, using
  the conditions above as the interface contract.
* **S03:**
  * add the noise where S is reconstructed;
  * remove the clean S from the coordinator result, the `status` release block and the
    receipt;
  * replace the post-reconstruction range abort with the clamp;
  * charge every reservation as one release.

## Limitations

* Not integrated, so there is no runtime enforcement or deployed guarantee.
* The loop length reveals G, which is a timing channel. `secrets.randbelow` is an OS
  CSPRNG, not an ideal uniform source.
* One round only. Composition across rounds and observers is #57 and #113.
* `require_compatible` refuses the record if #54's released function changes.
