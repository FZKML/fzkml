# From privacy assumptions to the pilot-a1 runtime, version 1

Machine-readable map: `specs/privacy/assumption-map-pilot-a1-v1.json`. Checker:
`python/fzkml_math/assumption_map.py`. Tests: `tests/test_assumption_map.py`. Issues: #55, #56,
#57, #59.

**Result: differential privacy stays unsupported for pilot-a1.** The runtime adds no noise,
charges no epsilon, and shows the clean sum to the coordinator. That is the accepted decision
for this pilot, not a fault. The map shows what a noisy mode would still need.

## What a status means

| Status | Meaning |
| --- | --- |
| verified-by-code | The runtime refuses a violation, and a named test exercises it |
| declared-by-configuration | The pinned profile states it, and the runtime relies on it |
| unsupported | The runtime does not provide it, or does the opposite |
| awaiting-review | The work is done, but the argument needs an independent reviewer |

**Rule:** DP mode stays unsupported while any obligation is unsupported or awaiting review.
`require_dp_unsupported` refuses a profile that says otherwise.

## The map

| Obligation | Status | Statement | Evidence or gap |
| --- | --- | --- | --- |
| `one-contribution-per-entity` | verified-by-code | A certified entity contributes at most once in a round. | Tests: `conflicting_retry_is_refused_by_code` |
| `one-record-per-client` | declared-by-configuration | A contribution holds exactly one record (x, y), so record and client are the same unit. | Profile: `/computation/features` = 1, `/computation/local_steps` = 1 |
| `entity-is-one-person` | unsupported | Two certified entities are two different people. | The issuer is trusted and nothing checks this. The unit is therefore a record, never a person. **Waits for:** S03 (#47). |
| `fixed-public-roster` | verified-by-code | The three clients and their weights are public, and a round needs all three. | Tests: `roster_membership_is_required_at_contribute_admit_and_freeze`, `aggregate_share_covers_every_accepted_payload` |
| `replace-one-record` | awaiting-review | Neighbouring inputs differ in one client's record. Adding or removing a client is not covered. | The derivation has no independent review. **Waits for:** reviewer (DEC-10), #54. |
| `record-range` | verified-by-code | x and y lie in [-32, 32]. | Tests: `vss_threshold_privacy_and_malformed_boundaries`, `omitted_remainder_range_and_exception_mutants_have_counterexamples` |
| `parent-range` | verified-by-code | The public parent model lies in [-32, 32]. | Tests: `released_model_outside_next_parent_range_follows_v2_rule` |
| `weight-range` | verified-by-code | Every weight lies in [1, 4]. | Tests: `ratified_profile_refuses_what_the_run_did_not_check` |
| `proof-soundness` | awaiting-review | An accepted update equals local_update(w, x, y). | Tests reject forged proofs, but the circuit, the setup and the proof system are not reviewed. Without soundness only the declared-range bound of 640 holds. **Waits for:** reviewer (DEC-10), #107. |
| `sum-sensitivity-200` | awaiting-review | Replacing one record moves the weighted sum by at most 200. | Exact enumeration and tests exist; the derivation has no independent review. **Waits for:** reviewer (DEC-10), #54. |
| `honest-entropy-source` | unsupported | A source that is independent of the data and hidden from the observer provides the noise. | The runtime has no noise source, so there is nothing to bind. **Waits for:** S01 and S03 (#55, #56). |
| `entropy-fixed-before-inputs` | unsupported | The noise instance is bound to the reservation before the adversary fixes its inputs, and is never used again. | Only the Python reference refuses a reused instance or seed. **Waits for:** S03 (#56). |
| `independent-noise-shares` | unsupported | Contributors draw independent noise, and dropout does not depend on it. | No contributor adds noise. **Waits for:** S01 and S03 (#56). |
| `discrete-laplace-sampler` | unsupported | The noise follows the discrete Laplace law on all integers. | The sampler exists only in Python. **Waits for:** S01 (#55). |
| `noise-before-rounding` | unsupported | Noise is added to the integer sum before rounding, before anything derived from the sum leaves the party. | The clean sum is rounded and exported in the receipt. **Waits for:** S03 (#55). |
| `clean-sum-does-not-wrap` | verified-by-code | The reconstructed sum is refused if it lies outside [0, 160 D]. | Tests: `decode_sum_rejects_out_of_range_and_wrapped_aggregate` |
| `noisy-sum-modulus` | unsupported | The noisy sum uses exact or checked arithmetic and a declared odd modulus. | There is no noisy sum. **Waits for:** S01 (#55). |
| `abort-keeps-its-record` | verified-by-code | An abort after a reservation keeps every reservation and exposure row. | Tests: `cancel_after_reservation_records_operator_cancel_and_keeps_rows`, `observed_sum_stays_accounted_when_aborted_and_reopened` |
| `abort-does-not-read-clean-data` | unsupported | The decision to release or abort is a function of noisy values and public facts. | The range abort reads the clean model, so the public status can separate neighbouring inputs. A noisy mode needs the clamp instead. **Waits for:** S03 (#55, #56). |
| `at-most-one-colluding-recipient` | declared-by-configuration | At most one of the three recipients colludes. | Profile: `/roles/max_colluding_recipients` = 1, `/roles/aggregation_recipients` = 3, `/roles/release_threshold` = 2 |
| `one-share-hides-the-update` | awaiting-review | One recipient's share and the commitments hide the update. | Tests cover the threshold algebra. The hiding of the whole composition is not reviewed. **Waits for:** reviewer (DEC-10), #107. |
| `sum-holder-is-protected` | unsupported | Nobody who could join a coalition sees the clean sum. | The coordinator, authority and auditor can rebuild the clean sum, so output noise would not protect against them. **Waits for:** maintainer (#57). |
| `one-honest-noise-share` | unsupported | At least one noise share stays honest and unknown to the coalition. | No noise shares exist. **Waits for:** S01 and S03 (#56). |
| `no-amplification-claimed` | declared-by-configuration | Every client takes part in every round, and no amplification is claimed. | Profile: `/roles/training_clients` = 3 |
| `random-subsampling` | unsupported | Clients are sampled at random with a hidden, independent choice. | There is no sampling. Any amplification claim is refused. **Waits for:** none planned (#59). |
| `cohort-bound-to-the-round` | verified-by-code | Only invited clients with a valid credential take part, and the roster is part of the context. | Tests: `roster_membership_is_required_at_contribute_admit_and_freeze` |
| `cohort-chosen-without-private-data` | unsupported | The operator chooses the cohort without looking at private data. | Nothing records how the roster was chosen. Without this rule a changing cohort has no bound. **Waits for:** maintainer (#57, #59). |
| `one-disclosure-per-parent` | verified-by-code | One parent state authorizes at most one disclosure. | Tests: `race_two_contexts_same_parent_one_release` |
| `identical-redelivery` | verified-by-code | Delivering the same stored output again adds no event. | Tests: `redelivery_adds_no_new_accounted_event` |
| `charge-before-disclosure` | unsupported | Every reservation is charged before any output that depends on it. | The runtime records each reservation, but it charges no epsilon. **Waits for:** S03 (#57). |
| `budget-stops-the-ledger` | unsupported | A reservation is refused when the budget is used up. | The accepted limits (epsilon 4 in total, 2 reservations) are policy values that no code enforces. **Waits for:** S03 (#57). |
| `rows-for-declared-observers` | verified-by-code | Every declared observer has a classified row; an unknown pair is refused. | Tests: `every_written_pair_is_classified_and_unlisted_pair_refused` |
| `unprotected-row-blocks-the-claim` | verified-by-code | An explicitly unprotected observation blocks a protected-release claim. | Tests: `explicitly_unprotected_row_blocks_accounted_release` |
| `transcript-is-complete` | awaiting-review | Logs, timing, status and files hold no output outside the observer table. | Canary scans cover the planted values only. Timing is not covered. **Waits for:** reviewer (DEC-10), #52. |

## What the checker does

It fails if:
* an assumption in the sensitivity, entropy, mechanism or accounting record is not mapped;
* a cited runtime line is gone, or is only a comment;
* a cited test is gone, or no longer contains the cited check;
* a profile value differs;
* a missing feature, such as a noise source, now exists. The map must then be updated.

It also asks the DP gate to evaluate a complete DP configuration on the real profile, and
expects a refusal.

## Limits

* The checker reads source text. It does not run the cited tests; the Rust suites do.
* A search for words such as `laplace` can miss a noise source with another name.
* "Verified by code" means tested refusals. It is not a proof and not a review.

```bash
PYTHONPATH=.:src uv run --locked python -m python.fzkml_math.assumption_map
```
