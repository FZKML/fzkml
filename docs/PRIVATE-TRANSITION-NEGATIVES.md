# Private transition: relation-by-relation negative matrix

This matrix maps each constraint and check of the private transition candidate
(`docs/PRIVATE-TRANSITION.md`, `specs/private-transition-v1.json`) to the test that
exercises its failure. It is kept outside the digest-pinned specification on
purpose: editing `specs/private-transition-v1.json` changes the contract digest
compiled into the circuit.

Scope and limits:

- Every row is a finite, hand-picked negative case on a public synthetic fixture.
  None of it is fuzzing, SMT, exhaustive search or a soundness argument. A mutant
  with no counterexample found is recorded as such; that is not evidence of
  soundness.
- Gadget-level mutants (`gadget_mutants.rs`) restate `proof.rs::rounded` with an
  injectable witness. With no fault, the restatement is asserted to produce the
  same R1CS matrices as the real gadget, and the adversarial assignment is then
  checked against the real gadget's matrices.
- Bound mutants on the real private circuit count violated constraint rows: when
  exactly the targeted bound's rows fail, omitting that bound would admit the
  out-of-range witness.
- Review status: no reviewer has examined this matrix. Disposition is pending
  under EXTERNAL_REVIEW issue #107 (checklist items A02 and V01 in
  `reviews/fzk-r069-v2/checklist.json`); the reviewer decision DEC-10 is open.

`tests/test_private_negatives.py` checks that every test named below exists in the
cited file and that each status is one of `covered`, `no-counterexample` or
`missing`.

Each reference is a full path from the repository root followed by `::name`. A
quoted name (`file::"code"`) is an error code or mutation key that appears
verbatim in that file.

CI tiers: `pr-debug` is `scripts/validate` (debug `cargo test --workspace`);
`pr-release` is `scripts/validate-aggregation` (release `cargo test -p fzkml-core`);
`pr-smoke` is `scripts/s04-private` (`fzkml-private smoke 0`); `main` is
`scripts/validate-language` (push to main, weekly and dispatch only).

## Negative matrix

| ID | Constraint or check (code) | Negative test | Outcome | Oracle | Tier | Status |
| --- | --- | --- | --- | --- | --- | --- |
| R-in-w | `proof.rs::arithmetic` `bound(w, -32, 32)` | `crates/fzkml-core/src/private_transition/tests.rs::private_circuit_rejects_out_of_range_private_witness`; `crates/fzkml-core/src/private_transition/gadget_mutants.rs::input_bounds_are_the_sole_guard_for_out_of_range_private_values` | w = +/-33: circuit unsatisfied, exactly one violated row | `evaluate` returns `input-range` | pr-debug, pr-release | covered |
| R-in-x | `proof.rs::arithmetic` `bound(x, -32, 32)` | `crates/fzkml-core/src/private_transition/tests.rs::private_circuit_rejects_out_of_range_private_witness`; `crates/fzkml-core/src/private_transition/gadget_mutants.rs::input_bounds_are_the_sole_guard_for_out_of_range_private_values` | x = +/-33: unsatisfied, exactly one violated row | `evaluate` returns `input-range` | pr-debug, pr-release | covered |
| R-in-y | `proof.rs::arithmetic` `bound(y, -32, 32)` | `crates/fzkml-core/src/private_transition/tests.rs::private_circuit_rejects_out_of_range_private_witness`; `crates/fzkml-core/src/private_transition/gadget_mutants.rs::input_bounds_are_the_sole_guard_for_out_of_range_private_values` | y = +/-33: unsatisfied, exactly one violated row | `evaluate` returns `input-range` | pr-debug, pr-release | covered |
| R-count | `proof.rs::arithmetic` `bound(count, 1, 4)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::count_bounds_reject_zero_and_five` | count 0 or 5: exactly two violated rows | `evaluate` returns `count-range` | pr-debug, pr-release | covered |
| R-mid-range | `proof.rs::arithmetic` prediction +/-64, residual +/-96, gradient +/-192, update +/-80 bounds | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::intermediate_bounds_are_implied_and_each_rejects_one_past_its_limit` | prediction 66, residual 97, gradient 198 and update 81 each violate their own row in addition to the input row. The bounds are implied by the input bounds: over all 65^3 in-range (w, x, y) the largest magnitudes are 64, 96, 192 and 34, so the first three are attained and the update bound is loose. No in-range witness exceeds them | `round_even`; `evaluate` returns `input-range` | pr-debug, pr-release | covered |
| R-rne-div | `proof.rs::rounded` `n == d*q + r` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::division_mutant_admits_an_unrelated_quotient`; `crates/fzkml-core/src/proof.rs::constraints_reject_changed_output_and_witness`; `crates/fzkml-core/src/private_transition/tests.rs::omitted_remainder_range_and_exception_mutants_have_counterexamples` | 36/4: q = 10, r = 0 admitted by mutant, real rejects (one row); changed gradient witness unsatisfied; toy missing-divisor check admits 0 = 0*q | `round_even` rejects d = 0 | pr-debug, pr-release | covered |
| R-rne-q-range | `proof.rs::rounded` `bound(q, -1024, 1024)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::quotient_range_mutant_admits_a_wrapped_quotient` | 17/16 with q = 17/16 in the field: mutant satisfied, real gadget rejects. Downstream circuit bounds not exercised | `round_even(17, 16)` = 1 | pr-debug, pr-release | covered |
| R-rne-r-low | `proof.rs::rounded` `bound(r, 0, max_d - 1)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::remainder_range_mutants_admit_wrong_rounding_that_the_gadget_rejects`; `crates/fzkml-core/src/private_transition/tests.rs::omitted_remainder_range_and_exception_mutants_have_counterexamples` | 36/4 (d < max_d = 12): q = 10, r = -4 admitted by mutant, real rejects (one row) | `round_even(36, 4)` = 9 | pr-debug, pr-release | covered |
| R-rne-r-low-const | `proof.rs::rounded` `bound(r, 0, 15)` with constant d = 16 | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::constant_divisor_still_rejects_negative_remainder_without_low_bound` | 104 = 16*7 - 8 still rejected without bound(r): `bound(d - 1 - r)` and the gap range also exclude r < 0 | `round_even(104, 16)` = 6 | pr-debug, pr-release | no-counterexample |
| R-rne-r-high | `proof.rs::rounded` `bound(d - 1 - r, 0, max_d - 1)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::remainder_range_mutants_admit_wrong_rounding_that_the_gadget_rejects` | 36/4: q = 7, r = 8 admitted by mutant, real rejects (two rows) | `round_even(36, 4)` = 9 | pr-debug, pr-release | covered |
| R-rne-gap | `proof.rs::rounded` `bound(gap, 0, max_d - 1)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::gap_range_mutant_flips_rounding_direction` | 17/16 with greater = 1, gap = -15: mutant gives 2, real rejects | `round_even(17, 16)` = 1 | pr-debug, pr-release | covered |
| R-rne-select | `proof.rs::rounded` `less + equal + greater == 1` and the sign products | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::selector_mutants_flip_rounding_that_the_gadget_rejects` | selector sum omitted: 25/16 gives 1; `less` product: 25/16 gives 1; `equal` product: 17/16 gives 2; `greater` product: 17/16 gives 2. The real gadget rejects each (one row) | `round_even(25, 16)` = 2, `round_even(17, 16)` = 1 | pr-debug, pr-release | covered |
| R-rne-tie | `proof.rs::rounded` `greater \| (equal & parity)` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::tie_parity_mutant_rounds_half_down`; `tests/test_assurance.py::test_actual_native_zero_exit_disagrees_with_each_mutated_oracle`; `scripts/mutation_conformance.py::"rounding"` | 24/16 tie: mutant gives 1, real rejects; host mutant fails conformance | `round_even(24, 16)` = 2 | pr-debug, pr-release, main | covered |
| R-output-eq | `private.rs::PrivateCircuit` `output == claimed` | `crates/fzkml-core/src/private_transition/tests.rs::actual_private_circuit_binds_model_data_initialization_and_output`; `crates/fzkml-core/src/bin/fzkml-private.rs::"substitution-accepted"` | claimed 10: unsatisfied; `OmitOutputEquality` admits it; smoke output substitution rejected | `evaluate` output 9 | pr-debug, pr-release, pr-smoke | covered |
| R-output-range | `private.rs::PrivateCircuit` `bound(claimed, -80, 80)`; `Statement::decode` | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::output_bound_alone_rejects_81_when_output_equality_is_omitted`; `crates/fzkml-core/src/private_transition/tests.rs::private_circuit_rejects_out_of_range_private_witness` | claimed +/-81 with equality omitted: one violated row; decode returns `output-range`. No consistent witness reaches +/-81 | update bounds | pr-debug, pr-release | covered |
| R-model-commit | `private.rs::PrivateCircuit` SHA-256 `FZKMOD01` root and signed-byte link | `crates/fzkml-core/src/private_transition/tests.rs::actual_private_circuit_binds_model_data_initialization_and_output` | w = 9 under a commitment to 8: unsatisfied; `DetachedModel` admits it | `evaluate` output 10 | pr-debug, pr-release | covered |
| R-data-commit | `private.rs::PrivateCircuit` SHA-256 `FZKDAT01` root and signed-byte link | `crates/fzkml-core/src/private_transition/tests.rs::actual_private_circuit_binds_model_data_initialization_and_output` | changed x under the original data root: unsatisfied; `DetachedData` admits it | `evaluate` output 8 | pr-debug, pr-release | covered |
| R-context | `private.rs::PrivateCircuit` public context digest bytes | `crates/fzkml-core/src/private_transition/tests.rs::canonical_context_and_statement_are_unambiguous`; `tests/test_private_transcript.py::test_every_context_field_is_distinct_or_rejected`; `crates/fzkml-core/src/bin/fzkml-private.rs::"proof-reuse-accepted"` | context field changes alter the digest or fail decode; a substituted context fails Groth16 under its own precommit | `reference/private_transcript.py` | pr-debug, pr-release, pr-smoke, main | covered |
| R-domain | `private.rs::PrivateCircuit` domain input equals the contract-derived constant | `crates/fzkml-core/src/private_transition/gadget_mutants.rs::wrong_domain_input_violates_only_the_domain_equality` | domain + 1, 0 and 1 in instance position 1 of an otherwise satisfied assignment: exactly one violated row | `proof.rs::domain` | pr-debug, pr-release | covered |
| R-public-layout | `private.rs::public_inputs`; w, x, y and blindings allocated as witnesses | `crates/fzkml-core/src/private_transition/tests.rs::private_witness_values_are_not_public_inputs`; `crates/fzkml-core/tests/private_expected_state.rs::genuine_proof_for_other_opening_or_model_state_is_refused_under_expected`; `crates/fzkml-core/src/bin/fzkml-private.rs::"private-circuit-oracle-mismatch"` | instance vector equals `[1] ++ public_inputs(statement)` (102); key expects 101 fields | `specs/private-transition-v1.json` `public_field_count` | pr-debug, pr-release, main | covered |
| E-encoding | `private.rs::Context::encode`, `Statement::encode`, `commit` | `crates/fzkml-core/src/private_transition/transcript_vector.rs::rust_encodings_match_python_private_transcript_vector`; `tests/test_private_transcript.py::test_public_vectors_and_exact_lengths` | Rust bytes equal the Python-generated public vector | `reference/private_transcript.py` | pr-debug, pr-release, main | covered |
| V-expected-context | `private.rs::ExpectedTransition::matches` context | `crates/fzkml-core/src/bin/fzkml-private.rs::"fresh-wrong-statement-accepted"` | genuine proof for another session refused under the expected record | none | pr-smoke | covered |
| V-expected-commitments | `private.rs::ExpectedTransition::matches` model and data commitments | `crates/fzkml-core/tests/private_expected_state.rs::genuine_proof_for_other_opening_or_model_state_is_refused_under_expected` | genuine proof for a fresh opening or for w = 9 refused; each commitment comparison checked alone | none | pr-release | covered |
| V-config | `private.rs::Context::validate` model, policy, optimizer, relation and contract IDs | `crates/fzkml-core/src/private_transition/tests.rs::canonical_context_and_statement_are_unambiguous`; `crates/fzkml-core/tests/private_expected_state.rs::genuine_proof_for_other_opening_or_model_state_is_refused_under_expected`; `crates/fzkml-core/src/bin/fzkml-private.rs::"unsupported-optimizer-accepted"` | each ID flip fails decode with `unsupported-configuration` | none | pr-debug, pr-release, pr-smoke | covered |
| V-key-id | `private.rs::PrivateSession::prepare` and `verify` key ID check | `crates/fzkml-core/src/bin/fzkml-private.rs::"wrong-key-accepted"`; `crates/fzkml-core/src/proof.rs::proof_roundtrip_rejects_other_public_statement_and_key` | wrong key ID refused before proving; other key rejects (public circuit) | none | pr-debug, pr-release, pr-smoke | covered |
| P-framing | `private.rs::Envelope::decode` lengths and version | `crates/fzkml-core/src/private_transition/tests.rs::bounded_seeded_parser_fuzz_and_noncanonical_points_fail_closed`; `crates/fzkml-core/src/bin/fzkml-private.rs::"framing-mutation-accepted"` | truncated, oversized, random and framing-flipped inputs fail closed | none | pr-debug, pr-release, pr-smoke | covered |
| P-noncanonical | `private.rs::Envelope::decode` canonical re-serialization | `crates/fzkml-core/src/private_transition/tests.rs::bounded_seeded_parser_fuzz_and_noncanonical_points_fail_closed`; `crates/fzkml-core/src/bin/fzkml-private.rs::"noncanonical-envelope-accepted"` | invalid point bytes rejected | none | pr-debug, pr-release, pr-smoke | covered |
| P-subgroup | `private.rs::Envelope::decode` subgroup check | `crates/fzkml-core/src/private_transition/tests.rs::on_curve_but_wrong_subgroup_point_is_rejected` | on-curve G2 point outside the subgroup rejected | none | pr-debug, pr-release | covered |
| S-replay | `private.rs::ConsumptionState::accept` | `crates/fzkml-core/src/bin/fzkml-private.rs::"replay-consumed-twice"`; `crates/fzkml-core/src/bin/fzkml-private.rs::"validity-confused-with-consumption"` | second use in one process refused; validity unchanged | none | pr-smoke | covered |
| S-fresh-opening | `private.rs::PrivateSession::prepare` OS-entropy blindings | `crates/fzkml-core/src/bin/fzkml-private.rs::"fresh-opening-reused"` | two prepares give different commitments | none | pr-smoke | covered |
| H-input-range | `lib.rs::Batch::validate` | `crates/fzkml-core/src/lib.rs::rejects_exceptions`; `scripts/mutation_conformance.py::"range"` | w = 33 and count 0 rejected; widened host range fails conformance | `reference/numeric.py` | pr-debug, pr-release, main | covered |

## Protected-aggregation relation C

`aggregation/crypto.rs::Circuit` is a separate circuit for one client. It calls the
same `proof.rs::rounded` and `proof.rs::bound` gadgets, so the `R-rne-*` rows above
apply to its rounding. It does not call `proof.rs::arithmetic`: the `R-in-*` and
`R-mid-range` rows do not cover it. Its own negatives each change one value and keep
the others:

- Output point, output blinding, parent model, label, feature and context, plus an
  output commitment without the context term:
  `crates/fzkml-core/src/aggregation/crypto.rs::private_relation_rejects_each_changed_statement_and_opening`.
- Data point, data blinding, and output and data points swapped: the same test, and
  `crates/fzkml-core/src/aggregation/crypto.rs::private_relation_rejects_forged_output_and_data`.
- Context input of 2^248 or more, with 2^248 - 1 accepted as the control:
  `crates/fzkml-core/src/aggregation/crypto.rs::context_input_above_248_bits_is_rejected`.

`crates/fzkml-core/src/aggregation/crypto/circuit_mutants.rs` restates the whole
circuit with injected witness values and one omitted constraint.
`crates/fzkml-core/src/aggregation/crypto/circuit_mutants.rs::mirror_without_a_fault_is_the_real_circuit` asserts that, without a fault, its R1CS
matrices and assignment equal those of the real circuit. Each fault marked *covered*
has a witness that the mutant admits, whose statement is false under `local_update` and
`commit`, and for which the real circuit fails only in omitted rows
(`crates/fzkml-core/src/aggregation/crypto/circuit_mutants.rs::each_omitted_constraint_of_relation_c_admits_a_false_statement`). The others are in
`crates/fzkml-core/src/aggregation/crypto/circuit_mutants.rs::implied_bounds_of_relation_c_have_no_counterexample`.

| Omitted constraint | Admitted false statement | Rows that reject it | Status |
| --- | --- | --- | --- |
| context bits 248 and above are zero | context + 2^248 with the same output commitment | 1 | covered |
| `bound(w, -32, 32)` | w = +/-33 | 1 | covered |
| `bound(x, -32, 32)` | x = +/-33; (33, 0) has the data commitment of (-32, 1) | 1 | covered |
| `bound(update + 80, 0, 160)` | commitment to update + 1 | 2 | covered |
| `bound(packed data, 0, 4224)` | data commitment to another record | 2 | covered |
| `n == d*q + r` in each of the three roundings | update from another prediction, gradient or step | 1 each | covered |
| output point equality; data point equality | any other point | 2 each | covered |
| `bound(y, -32, 32)` | none: the prediction, residual and packed-data bounds imply it | y row and packed-data row | no-counterexample |
| prediction +/-64, residual +/-96, gradient +/-192 | none: the input bounds imply them, checked over all 65^3 inputs | its own row and the input rows | no-counterexample |

A fault without a counterexample means that this constraint repeats others. The circuit
keeps it: removing a constraint changes the relation and its keys.

## Known gaps

- The omitted-constraint mutants drop one constraint at a time. Combinations, and the
  constraints inside the arkworks curve, bit-decomposition and Boolean gadgets, are not
  mutated.
- The `pr-smoke` rows run only `smoke 0`; the 256-case fuzz and the private
  circuit audit run in the `main` tier only.
