# Decision packet: output privacy for pilot-a1 (#55, #56, #57)

**Status: the maintainer accepted the recommendation on 2026-12-23. Nothing is integrated or
reviewed.** The pilot runs without output noise. It is labelled "no DP", and that stays true
until every condition in the last section is met.

## Accepted decision

**Keep output noise off for pilot-a1.** With three clients, one client can move the weighted
sum by up to 200. Noise that hides this also hides the model. If a noisy demonstration is
wanted, it should show the accounting, not a useful model.

These values are accepted for a later noisy run. They switch nothing on and are no privacy claim:

| Decision | Accepted | Main alternative |
| --- | --- | --- |
| Privacy unit | One client's record, replaced by another valid record | One entity across all its clients |
| Epsilon per ledger | 4 in total | 1 is stronger and noisier; 16 is weak |
| Delta | 0 | 10⁻⁶ with Gaussian noise, only for 16 or more rounds |
| Maximum rounds | 2 reservations per ledger | 10, with five times the noise |
| Composition | Add up epsilon over **all** reservations, also aborted ones | None: see below |

These are policy values. No calculation can choose them.

## What each choice costs

"Noise" is the standard deviation added to the weighted sum. "Unchanged" is the chance that
the noise moves the model by at most half a unit, with all weights 4. "Clients needed" is how
many equally weighted clients would bring the model's noise down to half a unit.

| Total ε | Rounds | ε per round | Noise | Unchanged | Clients needed |
| --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 284 | 0.032 | 142 |
| 1 | 2 | 1/2 | 568 | 0.016 | 284 |
| 1 | 10 | 1/10 | 2896 | 0.003 | 1448 |
| 4 | 1 | 4 | 71 | 0.121 | 36 |
| 4 | 2 | 2 | 142 | 0.063 | 72 |
| 4 | 10 | 2/5 | 712 | 0.013 | 357 |
| 16 | 1 | 16 | 18 | 0.394 | 10 |
| 16 | 2 | 8 | 36 | 0.225 | 19 |
| 16 | 10 | 8/5 | 178 | 0.05 | 89 |

- The clean weighted sum is never larger than 408, so noise of 568 or more hides it completely.
- More than three clients needs a new relation. The pilot accepts exactly three.
- For ε = 1 over 10 rounds, the modulus 2¹⁶ + 1 is too small to keep wrap-around below 2⁻⁶⁴.

**Would δ > 0 help?** Not for short ledgers. At δ = 10⁻⁶, ideal Gaussian noise beats discrete
Laplace only from 14 rounds (ε = 1), 16 rounds (ε = 4) or 21 rounds (ε = 16). It would also
need a new sampler, a new proof and a new gate. This comparison uses the standard zCDP formula
for an ideal Gaussian.

## Privacy unit

- **One record equals one client** here, because each client holds one record.
- **One entity at several clients is not covered.** Its records can move the sum by 400 at two
  clients and 600 at three. The same noise then gives two or three times the ε.
- **Adding or removing a client is not covered.** The roster and the denominator are public.

## Rounds, aborts and changing cohorts

- **Every reservation is charged**, also when it is aborted, a noise share is missing, or no
  model comes out. An exact small example shows why: if someone sees the noisy value, aborts and
  tries again, two reservations can leak more than one ε. They never leak more than two.
- **A visible abort is itself an output.** The rule holds only if the abort depends on nothing
  but noisy values and public facts.
- **Changing cohorts:** a client's own cost is the number of reservations that include it, times
  ε. This holds only if the cohort is public and chosen without looking at private data. The
  recommended rule charges everyone for every reservation, which is never too low.

## Entropy

One noise source at the authority is enough if the authority is honest, but the authority sees
the clean sum anyway. If each client adds full noise, one honest client is enough, at 1.7 times
the noise. The reference records each seed's public tag with the reservation and refuses a seed
or instance that was used before, also after a restart. It cannot detect a service that lies
about its seed.

## Who would be protected

| Observer | With noise added as designed |
| --- | --- |
| Public verifier, honest client, one recipient | could be protected |
| Coordinator, also together with a recipient | **not protected**: it can rebuild the clean sum |
| Operator logs | **not protected**: status, events and timing depend on private data |

## Accounting rules and their tests

These rules hold in the Python reference. **The runtime has no accountant and adds no noise**, so
a passing test says nothing about a real round.

| Rule | Tests |
| --- | --- |
| Every declared observer has its own journal | `test_pilot_release_plan.test_six_observers_have_separate_journals`, `test_pilot_accounting.test_every_readable_view_is_classified` |
| An entropy instance is used once | `test_pilot_release_plan.test_reuse_is_refused_after_a_restart`, `test_pilot_entropy.test_registry_refuses_instance_reuse` |
| A seed is refused if it was used before | `test_pilot_release_plan.test_seed_reuse_leaves_a_charge_and_no_release` |
| The charge comes before the noise | `test_pilot_release_plan.test_crash_after_a_partial_charge_resumes_once`, `test_pilot_release_plan.test_seed_reuse_leaves_a_charge_and_no_release` |
| An abort chosen after seeing the noise costs every charge | `test_pilot_release_plan.test_abort_after_seeing_noise_needs_every_charge` |
| A missing noise share blocks the release and keeps the charge | `test_pilot_release_plan.test_aborts_and_missing_noise_keep_their_charge` |
| Correlated releases add up, and shared noise has no bound | `test_pilot_release_plan.test_two_releases_about_the_same_record_need_two_charges`, `test_pilot_release_plan.test_two_releases_with_the_same_noise_have_no_bound` |
| A changing cohort is public and never lowers a charge | `test_pilot_release_plan.test_changing_public_cohort_costs_only_the_rounds_with_the_client`, `test_pilot_release_plan.test_cohort_chosen_from_private_data_has_no_bound` |
| Charges add up over reservations until the budget ends | `test_pilot_accounting.test_scenario_charges_aborts_and_blocks_on_exhaustion` |
| A restart forgets no charge | `test_pilot_accounting.test_recovery_keeps_the_spent_budget`, `test_pilot_release_plan.test_aborts_and_missing_noise_keep_their_charge` |

## What a receipt should say (request to S03)

No receipt names the unsupported claims or the observer definition yet.
`specs/privacy/receipt-privacy-statement-request-v1.json` gives the exact field, both SHA-256
digests and the verifier rules. The label is `no-dp`, and the verifier refuses any other.

## Before any DP label

1. The maintainer decides to turn noise on, and names a reviewer (DEC-10). The values above are
   set.
2. S01 adds a one-shot, fixed-time sampler in Rust.
3. S03 adds the noise before release, the entropy binding, and one accountant per observer. It
   replaces the range abort with a clamp.
4. The coordinator and auditor stop receiving the shares, or are declared unprotected.
5. A person other than the author reviews the sensitivity, mechanism and accounting proofs.

## Reproduction

`python/fzkml_math/pilot_release_plan.py` computes every number.
`tests/test_pilot_release_plan.py` compares this table with it.

```bash
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_pilot_release_plan -v
```
