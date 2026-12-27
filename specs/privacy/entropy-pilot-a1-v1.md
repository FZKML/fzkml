# Honest entropy, noise thresholds and selective abort for pilot-a1, version 1 (FZK-R028, #56)

Machine-readable record: `specs/privacy/entropy-pilot-a1-v1.json`. Code:
`python/fzkml_math/pilot_entropy.py`. Tests: `tests/test_pilot_entropy.py`. Builds on the
#55 mechanism (`specs/privacy/mechanism-pilot-a1-v1.md`) and the existing continuous
references in `src/fzkml_transcript/entropy.py` (#73, #124, #181).

Evidence class: mathematical derivation, counterexamples and reference calculation. The
tests are exact-law checks, not a proof. Independent review is pending. Pilot-a1 adds no
output noise today (#55), so **nothing here is enforced at runtime**. A proof that a sampler
ran does not show that its seed was honest, private or used once; this document states what
the #55 guarantee needs from the entropy and what breaks without it.

## Setting

The #55 mechanism releases the centred residue of S + L mod m, where L is discrete Laplace
with p = a/b, and then clamp(RNE(·, D), −32, 32). It is (ε, 0)-DP with ε = Δ·ln(b/a) and
Δ = 200 on #54's replace-one-record adjacency, **provided** L is drawn once, independently
of the data, hidden from the observer and never reused. The witness pair below is #54's
worst case: S = −203 and S′ = −3, w = −32, c = (1, 1, 4), D = 6.

## 1. Selective retry is conditioning, not post-processing

**Derivation 1.** Let A be any set of outputs with P_x(A), P_x′(A) > 0. Redrawing until the
output lands in A releases the conditioned law. For k ∈ A,

P_x(k | A) / P_x′(k | A) = [P_x(k) / P_x′(k)] · [P_x′(A) / P_x(A)] ≤ e^ε · e^ε,

so the redraw loop is at most (2ε, 0)-DP. The counterexample below shows it is not
(ε, 0)-DP; whether the factor 2 is reached is not computed here. A decision made
on **one** draw and then published (the clamp, or "publish if in range, else publish a
fixed refusal symbol") is a function of S + L and keeps (ε, 0).

**Counterexamples (exact laws).**

| Release rule | Hockey-stick at e^ε | at e^2ε |
| --- | --- | --- |
| Redraw until RNE(r, 6) ∈ [−32, 32], profile a = 255, b = 256, m = 1025 | 0.009253 | 0 |
| One draw, clamp (#55) | 0 | 0 |
| One draw, publish if in range, else refuse | 0 | 0 |

The acceptance probabilities differ (0.421808 versus 0.565762), so a visible retry count
or retry timing is a further leak, which these numbers do not include.

**Retry on the noise sign (the half-normal counterexample).** The continuous reference
`half_normal_delta_floor(0.1) = 0.0796556…` (#73) is reproduced unchanged. Its discrete
analogue for this mechanism: redraw until L ≥ 0, so S + L has support [S, ∞). The
neighbour S + Δ puts no mass on [S, S + Δ), so for **every** finite ε,

δ = P[0 ≤ L < Δ | L ≥ 0] = 1 − p^Δ = 1 − e^(−ε).

| ε cap (#55 profile) | δ floor |
| --- | --- |
| 1 | 0.631146 |
| 4 | 0.980946 |
| 16 | 0.999999793 |

The test checks this equality exactly at three finite bounds, including 10¹².

**Rule.** One draw per reservation. Any release decision is a public function of that
draw. A redraw is a new reservation and is charged as one (#195).

## 2. Residual noise after collusion and dropout

**Model (explicit assumption).** Contributor j adds independent discrete Laplace noise with
parameter (aⱼ, bⱼ). A colluding contributor's share is known and subtracted; a dropped
contributor's share is never added. The unknown noise is the sum over U = survivors \
coalition. `residual(..., independent=False)` refuses, with the same error as the existing
`algebra.residual_covariance`.

**Derivation 2.** If U is empty there is no noise and nothing is private (hockey-stick 1
on the witness pair). If U is not empty, the pure bound per unit of sensitivity is
ln(bⱼ/aⱼ) of the **noisiest** share in U (smallest bⱼ/aⱼ): the other unknown shares are
independent, data-independent noise added to its output, which is post-processing. The
remaining variance is Σⱼ∈U 2pⱼ/(1 − pⱼ)².

**Summing shares does not lower pure ε.** For two independent shares with the same p,
P[L₁ + L₂ = k] = (1 − p)⁴ p^|k| (2q/(1 − q)³ + (|k| + 1)/(1 − q)²) with q = p², which the
test checks against the convolution. The ratio P[k]/P[k + Δ] tends to p^(−Δ) as k grows.
So splitting the noise into n weaker shares, each 1/n of the target, gives at best
approximate DP. The pure (ε, 0) guarantee needs **one full-strength honest share**.

**For pilot-a1.**
* **Central placement (#55).** One sampler, the reconstructing authority. The honest-noise
  threshold is that one party: if it is corrupt, or its seed is known to an observer, the
  residual is zero. The authority sees the clean S anyway (#194), so central noise
  protects only observers that are not the authority.
* **Dropout.** If the noise share is missing, the release has no protection. The release
  must be refused, not published clean.
* **Distributed alternative (not a decision).** Each of the three clients adds a
  full-strength share. Then the guarantee survives any coalition that leaves one honest,
  surviving client. The cost is three times the variance: σ ≈ 491, 124 and 32 for the
  ε = 1, 4 and 16 caps, against 284, 71 and 18 for one share. Inclusion must not depend
  on the noise.

## 3. Seed reuse and grinding

**Reuse.** The same noise on two releases cancels in their difference: the test recovers
S′ − S = 200 exactly from two released residues. The same seed used by two contributors
makes their shares equal, so a coalition that knows one knows both (independence fails).
`EntropyUseRegistry` refuses a declared instance bound to a second release, and refuses a
changed context or instance for the same release ID. It cannot detect covert reuse under a
fresh instance ID; that needs the entropy service. `pilot_release_plan.EntropyJournal` is a
durable version. It also refuses the same seed under a new instance ID, if the service
computes the seed tag honestly.

**Grinding.** A sampler that draws K candidate noises and keeps the one with the smallest
|L| releases L* with P[|L*| > t] = P[|L| > t]^K. In the tail, P[L* = k] decays like
p^(K|k|), so P[L* = k]/P[L* = k + Δ] = p^(−KΔ) exactly, and pure ε grows at least K-fold:

| ε cap | K = 2 | K = 4 |
| --- | --- | --- |
| 1 | ≥ 1.99 | ≥ 3.99 |
| 4 | ≥ 7.92 | ≥ 15.84 |
| 16 | ≥ 30.78 | ≥ 61.56 |

(ε here is Δ·ln(b/a), slightly below the rational cap.) Other selection rules that read
the candidates are not analysed here. The defence is that the seed is fixed, committed and
bound to the reservation **before** the sampler or the adversary sees anything that
depends on it.

## 4. The entropy gate

The existing `EntropyPolicy.require_available()` blocks the claimed guarantee unless every
assumption is declared. Each counterexample above maps to one field; the test withdraws
each field in turn and checks that the gate refuses, and that a registry cannot be built
on a withdrawn policy.

| Counterexample | Field that blocks it |
| --- | --- |
| Selective retry | `retry_rule` must be `one-shot` |
| Grinding (noise chosen after seeing it or the inputs) | `adversary_fixed_before_honest_seed` |
| Seed known to the observer (corrupt central sampler) | `hidden_from_observer` |
| Noise depends on data | `independent_of_data` |
| Correlated or reused shares | `independent_contributions` |
| Dropout or inclusion depending on the noise | `inclusion_independent_of_noise` |

A missing source reference also blocks.

**Rules for pilot-a1.**
1. One draw per reservation; decisions are public functions of that draw; a redraw is a
   new, charged reservation.
2. The entropy instance is bound to the reservation and the locked context before any
   input it could be selected against is fixed, and it is never reused.
3. The guarantee is claimed against a coalition only while at least one unknown, honest,
   surviving share remains; its parameter alone sets the pure bound.
4. If any assumption is unavailable, no DP claim is made for the release.

## Requests

* **S03 (runtime and ledger):**
  * record the entropy instance ID with the reservation in the ledger and refuse a second
    binding;
  * never redraw on clamp or abort; a redraw is a new reservation;
  * refuse the release when the noise share is missing or the entropy policy is
    unavailable;
  * keep the attempt count and timing out of every observer's view.
* **S01 (crypto and Context/State):** a one-shot sampler API with no exposed retry loop,
  seeded from a committed, reservation-bound source, plus the fixed-time variant already
  requested in #55.

## Limitations

* Not integrated: no runtime noise, gate or ledger binding exists, so there is no
  enforcement.
* Exact laws use small profiles (b = 256 or b = 3, small moduli) for cost. The
  derivations are general.
* Pure ε only. Approximate-DP accounting for split shares (Pólya or Skellam noise) is not
  computed here.
* The registry trusts declared instance IDs. Hidden reuse under new IDs, a biased OS
  source and timing channels are outside this reference.
* One round; composition is #57 and #113.
