# pilot-a1 data binding (OS-05, stage 2)

Issue: OS-05 (#193); extends #97 and #45. Profile: `protected-aggregation-v1-candidate`
(working label `pilot-a1`, profile file `specs/profiles/pilot-a1.json`, OS-01 #190).
Research code over synthetic data. Digests bind representations, not truth, consent,
completeness or rights.

## What is bound

`schemas/data-binding-1.0.0.json`, produced by `python/fzkml_math/data_binding.py` from
`python/fzkml_math/data_lineage.py` (imported unchanged):

| Field | Source |
| --- | --- |
| `clients[i].snapshot_commitment` | SHA-256(`FZK-S02-DATA-BINDING-01\0snapshot-commitment\0` ‖ 32-byte client salt ‖ snapshot identity). Hiding only while the salt stays with the client. |
| `schema_digest` | snapshot manifest `schema_digest` (identical for all three clients) |
| `preprocessing_digest` | snapshot manifest `preprocessing_digest` = digest of the policy's preprocessing DAG |
| `consent_policy_digest` | digest of the consent-policy document of OS-08 (#196), `docs/DATA-POLICY.md` |
| `model_state_id` | Rust `State::id()` of the round's parent, recomputed byte-for-byte in Python |

Unsalted partition, row or snapshot digests are never public: `validate_binding` rejects
any field named `*partition*` and any commitment equal to a known unsalted digest with
`unsalted-partition-digest`. A single-record Pedersen commitment is the only in-circuit
snapshot commitment; the salted hash here is outside the circuit.

## Binding in the proved state (Context/State v2) and what is still a stand-in

The protocol requires the proof statement to bind the complete state. Since
Context/State v2 (OS-27 #215, DEC-7 decided 2026-12-04) Rust `State` carries
`preprocessing`, `policy` and `snapshot` digests and the registered `initialization`
digest, all inside the proved context (`crates/fzkml-core/src/aggregation/mod.rs`;
domain `complete-state-v2`). A changed digest changes the context ID, so an old proof
does not verify (`changed_data_binding_rejects_old_proof`), and a ledger reopened with
another genesis binding fails `wrong-ledger-authority-or-genesis`
(`reopen_with_different_data_binding_fails_wrong_ledger_authority_or_genesis`).

The values the pilot state carries are still synthetic declarations, not measurements:

| State field | pilot-a1 value |
| --- | --- |
| `policy` | digest of the highest version in `specs/policy/consent-policy-history.json` (`pilot_consent_policy_digest`) |
| `preprocessing`, `snapshot` | fixed digests of the synthetic fixture under the domains `pilot-a1-synthetic-preprocessing-v1` and `pilot-a1-synthetic-snapshot-v1` (`synthetic_fixture_digests`) |
| `initialization` | `initialization_digest` of `pilot-a1-scalar` version 1 in `specs/models/model-registry-v1.json` |

The Python module below is the v1 stand-in and is unchanged: it still models the v1 Rust
state with its constants and pins v1 `State::id()` values. It no longer describes the
Rust proved state. Its wrapper is what v1 rounds used:

* the binding travels in a wrapper (`$defs/wrapper`) beside the proved context, carrying
  `context_id`, the Rust `state_id`, the proved state constants, the binding, its digest
  and `bound_context_id = digest("bound-context", [context_id, binding_digest])`;
* `check_wrapper` accepts a wrapper only if every one of those equals the value the round
  expects, and the state still holds exactly the v1 constants;
* the wrapper is digest-bound but **not signed** by this module, and a mismatch is
  detected by this comparison, not by the proof.

## Change rule between rounds

* Fixed for one ledger: `schema_digest`, `preprocessing_digest`, `consent_policy_digest`.
  They are folded into the ledger's genesis binding (Python stand-in `BindingLedger`, which
  extends Rust `ledger-authority-v1`). Changing any of them needs a new ledger with a new
  genesis; reopening the old ledger with another value fails
  `wrong-ledger-authority-or-genesis`, and a round declaring another value fails
  `data-binding-mismatch`.
* Per round: `snapshot_commitment` (a new snapshot or salt each round is allowed) and
  `model_state_id` (follows the parent state).
* A consent-policy change is a new policy version (OS-08 versioning rule) and therefore a
  new ledger. Whether a binding may change inside one ledger is DEC-7; this is the default.

## Tests

`PYTHONPATH=.:src uv run --locked python -m unittest tests.test_data_binding -v`

| Acceptance test | Stage 2 (Python wrapper, v1 stand-in) | Rust v2 (OS-27) |
| --- | --- | --- |
| `binding_roundtrip_matches_rust_state_id` | passes against pinned v1 `State::id()` values | `context_v2_id_roundtrip` |
| `changed_schema_changes_context_id` | passes for `bound_context_id`; the v1 Rust state ID is unchanged | not covered: `schema_digest` is not a State v2 field; preprocessing, policy and snapshot changes change the context ID (`changed_data_binding_rejects_old_proof`) |
| `changed_consent_policy_rejects_old_proof` | passes: old wrapper rejected with `data-binding-mismatch` | `changed_data_binding_rejects_old_proof` (the proof does not verify) |
| `unsalted_partition_digest_rejected_in_public_binding` | passes | — |
| `missing_binding_rejected_at_begin` | passes against `BindingLedger.begin` | State v2 has no default for the digests; a state without them does not decode |
| `reopen_with_different_binding_fails_wrong_ledger_authority_or_genesis` | passes against `BindingLedger` (restart over the same file) | `reopen_with_different_data_binding_fails_wrong_ledger_authority_or_genesis` |

The Rust tests are in `crates/fzkml-core/src/aggregation/v2_tests.rs`. OS-05 still lacks
digests computed from real snapshots and a Python model of the v2 state.

## Limitations

No snapshot membership is proved in-circuit; no real data; no PSI. The wrapper and the
Python ledger stand-in are not signed and are trusted local files.
