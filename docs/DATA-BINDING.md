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

## Check against Context/State v2 (PR #244)

`python/fzkml_math/state_v2.py` is an independent Python model of the v2 identities,
written from `docs/OS-27-CONTEXT-STATE-V2.md` and the JSON registries: `State::id()` =
`hash("complete-state-v2", State)` and `Context::id()` = `hash("aggregation-context-v2",
Context)`, with `hash` = SHA-256(domain ‖ 0x00 ‖ serde_json compact bytes).
`tests/test_state_v2.py` pins it against values printed by the Rust code of PR #244 (head
`83deb2a`): the preprocessing, snapshot and policy digests, `State::new(m).id()` for
m = 0, 8, 9, −32, the serde bytes of `State::new(0)`, and the `context_id` of that PR's frozen
vector (`specs/vectors/pilot-a1/round.json`, `positive-001/envelope.json`: `664f5906…`).
Changing the domain, a field or the field order fails the test. This is a reference
calculation that agrees with Rust; it is not review and not runtime enforcement.

`state_v2.binding_report(binding, parent)` compares a `data-binding-1.0.0` binding with
what a v2 `State` actually puts in the proved context (and therefore in the receipt, which
carries the context):

| OS-05 item | v2 field | Result for `State::new` | Why |
| --- | --- | --- | --- |
| per-client hiding snapshot commitment | `snapshot` | synthetic declaration | one public SHA-256 of the fixture plaintext `[(16,16),(-8,-16),(24,8)]` under `pilot-a1-synthetic-snapshot-v1`; not per client and not hiding |
| `schema_digest` | none | not in proved state | no State or Context field |
| `preprocessing_digest` | `preprocessing` | synthetic declaration | fixed string under `pilot-a1-synthetic-preprocessing-v1`; `data_lineage` DAG digest (`FZK-S02-DATA-01`) is a different construction |
| `consent_policy_digest` | `policy` | bound | policy document 0.3.0 → `policy_digest` → `consent-policy-history.json` 0.3.0 → `State.policy`, all `3db65f5c…`; the frozen `pilot-a1` vectors keep 0.2.0 (`89fb6e18…`, still pinned) |
| `model_state_id` | whole State | bound by version | `make_binding` computes the v2 ID for v2 input. The v1 wrapper still uses the v1 ID. |

Two items now match real declared inputs. The preprocessing and snapshot
values in the runtime fixture are synthetic stand-ins. The schema field is
absent. See the real receipt cross-check below for the remaining field requests.

`PYTHONPATH=.:src uv run --locked python -m unittest tests.test_state_v2 -v`

## Limitations

No snapshot membership is proved in-circuit; no real data; no PSI. The wrapper and the
Python ledger stand-in are not signed and are trusted local files.

### Live v2 receipt cross-check

Against PR #263 runtime `2da0d65f14b8fad31ce12dbd0824dc15bdadf53f`, the
independent Python reference recomputed the exact Context and parent State
identifiers from an actual synthetic receipt. `make_binding` now uses that
State version's identity and requires the matching, version-pinned policy
document for v2. Existing v1 inputs and the v1 wrapper keep their historical
behavior. A historical v2 policy digest is supported with its own pinned
document.

The original receipt verified with exit 0. A disposable copy with a single
bit changed in `Context.parent.policy` and all authenticated bytes preserved
failed with exit 3 and `release-certificate-mismatch`. This test covers
receipt rejection. It does not exercise a changed-binding begin or restart.

```sh
FZKML_RUN_DIR="$OUT" FZKML_VERIFY="$RUNTIME/target/release/fzkml-verify" \\
  PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_state_v2.py
```

Remaining proof fields for S01:

- Add the declared schema digest to the proved context.
- Bind the three ordered hiding snapshot commitments, or a roster-bound root
  of them, to the proof context and the receipt. The current synthetic
  snapshot digest is a single public fixture digest.
- Specify and bind the canonical data-lineage preprocessing DAG digest for
  an admitted binding. The current runtime fixture uses a separate synthetic
  preprocessing declaration.

The v2 consent-policy digest and complete State identifier already have
defined inputs. A verified State identifier alone does not attest the missing
fields in the separate Python binding.
