# Pilot-a1 DP parameter gate, version 2 (CI-19, #114; S02-E2)

Contract: `specs/privacy/dp-gate-pilot-a1-v2.json`. Fixtures:
`specs/privacy/dp-gate-fixtures-pilot-a1-v2.json`. Result schema:
`schemas/dp-gate-result-2.0.0.json`. Code: `python/fzkml_math/pilot_dp_gate.py`. Tests:
`tests/test_pilot_dp_gate.py`. CI: `scripts/validate`, which runs the tests and the fixture
command in the `validate` job of `.github/workflows/cpu.yml`. That workflow is not changed.

**This is a reference checker.** It compares declared parameters with the #54, #55 and #57
records on main. It proves no privacy of the deployed system, and `system_dp_established`
stays false.

## What changed from version 1

Version 1 is in the Git history, last present at commit `4b7839c`. Version 2 refuses
configurations that version 1 accepted on the synthetic profile:

* **Undeclared parameters.** Version 1 ignored fields it did not know. A complete
  configuration that also declared `mechanism.truncate_noise_at`,
  `accountant.subsampling_rate` or a top-level `epsilon_override` was `accepted-synthetic`
  with no codes. The parameter set is now closed (`undeclared-parameter: <path>`). An
  unprotected configuration may not carry a DP parameter either.
* **Support and overflow.** Both are #55 theorem conditions and had no rule. The
  configuration must now declare them (`noise-support-not-full`,
  `arithmetic-may-overflow`).
* **Observer.** Version 1 accepted any observer name, including the coordinator, which
  reconstructs the clean sum. The observer must now have no explicitly unprotected view
  under the #57 target design (`observer-not-protected`).
* **Theorem conditions.** Each verdict and result row has `conditions`, which maps every
  code to a record and JSON pointer. See below.

The pilot itself is unaffected: its unprotected configuration was and is accepted, and DP
mode on the real profile was and is refused.

## The gate stays disabled for the pilot

The profile `specs/profiles/pilot-a1.json` declares `privacy.DP: unsupported`. The runtime
adds no noise (#55 is not integrated), and the coordinator, operator, clients and auditor
see the clean weighted sum (#57 finding A1). No reviewer is named (DEC-10). So:

* **Unprotected mode.** `exact-aggregate-unprotected` is the pilot as it runs. Its outcome
  is `accepted-unprotected`, which makes no DP claim, and the DP checks are
  `not-applicable`.
* **DP mode on the real profile.** `dp-discrete-laplace-v1` is always `rejected` there,
  because the `profile-admits-dp` check fails with `profile-dp-unsupported`.
* **The only accepting DP outcome.** `accepted-synthetic` needs a synthetic profile
  (`privacy.DP: synthetic-test-only`), a synthetic attestation, and an explicit
  `allow_synthetic` set in a fixture. The `--config` command never sets it.

Enabling DP for any real profile needs a new contract version, after #55 is integrated and
a reviewer is named. This version has no switch for it.

## Four digests

| Digest | Reference | Recomputed as |
| --- | --- | --- |
| `released_function_sha256` | #54 `released_function` | SHA-256 of its compact sorted-key JSON, the pin in the #55 record |
| `mechanism_theorem_sha256` | #55 record | ledger digest of `version`, `released_function_sha256`, `mechanism`, `theorem`, `conditions` |
| `accountant_policy_sha256` | #57 `policy(observer, cap, rounds)` | ledger digest of the `LedgerPolicy` record |
| `attestation_sha256` | #107 disposition shape plus `reviewed_digests` | ledger digest of the attestation |

The attestation must:

* not be a template;
* name a reviewer, a maintainer appointment and a disposition;
* have no unresolved obligations;
* list `reviewed_digests` equal to the first three digests.

The #107 v2 packet excludes DP, so this shape is a **proposed interface**, not an existing
review scope. The real `reviews/fzk-r069-v2/disposition.template.json` is a fixture, and it
is refused.

## What is checked beyond the digests

* **Released function (#54).**
  * The declared object must equal #54's. Any changed key gives
    `sensitivity-extension-required: <key>`.
  * Its digest must recompute and equal the #55 pin.
  * The local-update table is recomputed from the declared rounding and the prediction and
    step denominators, and must equal `local_update_table_sha256`.

  So half-up rounding, or a step denominator other than 4, fails semantically even when
  every digest is consistent (fixtures `rounding-half-up-semantics-only`,
  `step-denominator-2`, `step-denominator-8`).
* **Mechanism (#55).**
  * The noise family is discrete Laplace. A discrete Gaussian or a rounded continuous
    Laplace is refused with `mismatched-integer-noise-mechanism`.
  * The sampler is the G1 − G2 geometric difference.
  * The noise has full support on ℤ, and the arithmetic is exact or overflow-checked.
  * Adjacency is replace-one-client-record. Add/remove is not an adjacency of this function.
  * There is no clipping beyond the proved ranges.
  * Noise is added to S at the reconstructing party, and clamping RNE is the only model
    rule. A range abort is not post-processing.
  * Δ = 200.
  * Finite ring: 1 ≤ a < b ≤ 2^16, odd 3 ≤ m ≤ 2^20, ⌊m/2⌋ ≥ 408, and wrap probability
    < 2^−64.
  * ε per release is exactly Δ(b − a)/a. A lower figure is `epsilon-understated`, and a
    different one is `epsilon-not-the-theorem-bound`.
  * δ = 0.
* **Accountant (#57).**
  * Amplification is `none` (`amplification-claim-not-supported`).
  * Composition is basic sequential.
  * The cohort is the fixed three-client roster, matching the profile's
    `training_clients`.
  * The observer has no explicitly unprotected view under the #57 target design. Of the
    observers in that table, only `public`, `client-j` and `recipient-j` qualify.
  * a = calibrate(Δ, cap).
  * The declared ε is not below the #57 charge (`require_unamplified`).
  * Retries are charged at reservation, there is one release per parent, and the ε limit
    is at least rounds × charge. Otherwise the code is `unaccounted-repeated-release`.
  * The δ limit is 0.
  * The policy digest recomputes.

## Codes and theorem conditions

`theorem_conditions` in the contract maps each code to a `record`, a JSON `pointer` into it
and the reason. The `kind` is one of:

* `theorem`: a condition of the #55 theorem, the #54 sensitivity or the #57 accounting;
* `record-binding`: a digest or a missing part, so the declaration is not about the record;
* `gate-policy`: a rule of this gate, such as the attestation.

`tests/test_pilot_dp_gate.py` checks that every code the checks can emit is mapped, every
mapped code occurs in a fixture, every pointer resolves, and every key of the #55
`conditions` has at least one code. A code without a mapping raises an error instead of
giving a verdict. The map says which condition a code protects. Whether the conditions are
right and sufficient is the #107 review.

## Fixtures

There are 61 fixtures: 3 positive and 58 negative. Each starts from a named base that
`bases()` rebuilds from the references, applies a patch, and must give exactly the expected
outcome and codes. A `rehash` step recomputes one digest after a patch, so the semantic
check fails rather than only the digest. The expected codes were generated by this checker
and then reviewed one by one. They pin behaviour; they do not independently establish it.

## Mutation evidence

* **Mock mutants.** `test_disabling_any_check_fails_the_run` replaces each check with one
  that always passes, and the fixture run must then fail. Replacing `profile-admits-dp`
  makes `pilot-dp-gate-disabled` fail.
* **Source mutant.** A local source mutation is reported in the PR. The fixture command
  exits 1 on it.

## Limitations

These are listed in the contract and copied into every result.
