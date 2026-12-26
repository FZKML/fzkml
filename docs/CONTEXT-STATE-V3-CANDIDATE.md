# Candidate Context and State v3 (#193, #45, #220)

Status: **candidate, not activated.** The active relation is v2
([OS-27-CONTEXT-STATE-V2.md](OS-27-CONTEXT-STATE-V2.md)). No prover, verifier, ledger,
receipt or committed key registry accepts a v3 object. Activation needs a recorded
maintainer decision and an independent review; no reviewer is named (DEC-10 is open).
This note makes no privacy, security or production claim.

| Item | File |
| --- | --- |
| Draft relation text | `specs/aggregation-v3-candidate.json` |
| Rust types and checks | `crates/fzkml-core/src/aggregation/context_v3.rs`, `binding_v3` in `aggregation/mod.rs` |
| Data-binding reference by S02 (State, roster root, Context without `corrects`) | `python/fzkml_math/state_v3.py`, [DATA-BINDING.md](DATA-BINDING.md) |
| Context rules in Python, on top of the S02 reference | `python/fzkml_math/context_v3.py` |
| S02 golden vectors | `tests/vectors/synthetic/data-binding-v3-candidate.json` |
| Context vector with every substitution (written by Python, read by Rust) | `tests/vectors/synthetic/context-state-v3-candidate.json` |
| Tests | `aggregation/context_v3_tests.rs`, `tests/binding_v3_vectors.rs`, `tests/test_context_v3.py`, `tests/test_state_v3.py` |

## What v2 does not bind

1. No field holds the schema digest.
2. `State.snapshot` is one public digest of the synthetic fixture. The three hiding client
   commitments are not in the proved context.
3. `State.preprocessing` is a fixed synthetic digest, not the digest of the admitted DAG.
4. `supersedes` can name only an aborted reservation. A released round cannot be named as
   corrected (S02-E5, moved to #193 from #99).

## Changes from v2

All v2 fields keep their encoding and order. `version` is 3 in both structures.

| Structure | New field | Position | Meaning |
| --- | --- | --- | --- |
| State | `schema` | before `preprocessing` | SHA-256 of the admitted schema bytes |
| Context | `client_snapshot_root` | after `weights` | root of this round's three hiding snapshot commitments |
| Context | `corrects` | after `supersedes` | `null`, or the release ID of a released round that this round corrects |

### Snapshot lineage

| Transition | `State.snapshot` of the new state |
| --- | --- |
| Genesis, sequence 0 | 32 zero bytes (`data-binding-mismatch` otherwise) |
| Released round | the `client_snapshot_root` of that round, never zero |
| Aborted and skipped round | the parent's value, unchanged |

Zero therefore means "no round has contributed data yet", not "first round": skipping round 0
gives a zero snapshot at sequence 1. A state alone cannot show which rule applied.
`StateV3::check_child` states the rule, and the ledger has to call it (S03). An earlier revision
of this candidate refused every zero after sequence 0, which would have blocked a chain whose
first round was skipped. S02 found this.

### Consent policy

`State.policy` is the digest of the admitted consent-policy version, as in v2. It is fixed at
genesis together with `schema` and `preprocessing`: another value is refused with
`data-binding-mismatch`, and needs a new, separately authorized genesis. None of the three may
be zero (`data-binding-missing`). The digest identifies a policy text. It does not show that
anyone consented, and withdrawal during a chain is not represented in the Context.

## Canonical bytes and digest domains

`‖` is concatenation and `0x00` one zero byte. A typed structure is encoded as in v2:
compact JSON in field order, 32-byte values as arrays of 32 integers. Every field is present,
with `null` where there is no value. A reader that accepts another field order computes the
identity from the canonical bytes, not from the bytes it received.

| Identity | SHA-256 input |
| --- | --- |
| State v3 ID | `complete-state-v3` ‖ 0x00 ‖ State JSON |
| Context v3 ID | `aggregation-context-v3` ‖ 0x00 ‖ Context JSON |
| Relation v3 ID | `protected-relation-v3` ‖ 0x00 ‖ JSON string of the relation file's text |
| `schema` | the canonical schema JSON, no prefix |
| `preprocessing` | `FZK-S02-DATA-01` ‖ 0x00 ‖ `dag` ‖ 0x00 ‖ canonical DAG JSON |
| `client_snapshot_root` | `FZKML/roster-snapshot-root/v1` ‖ 0x00 ‖ 275 bytes (below) |

The canonical schema and DAG JSON are those of `data_lineage.canonical`: sorted keys, no
whitespace. The 275 bytes are issuer (32), session (32), round (u32 little-endian), then for
each client in `Context.clients` order: slot 1 to 3 (u8), serial (32), weight (u32
little-endian), snapshot commitment (32).

### Schema digest: two names, one schema

| Construction | Value | Used by |
| --- | --- | --- |
| SHA-256 of the canonical bytes | `68dd30c0…` | `State.schema` (this candidate, and `binding_v3` on main) |
| Domain-separated `data_lineage.digest("schema", …)` | `671215e1…` | `schema_digest` in S02 snapshots and `data-binding-1.0.0` |

Both are kept, as agreed on #193 and implemented by S02 in `schema_identities`. They name the
same schema only while the bytes are canonical: the first changes with whitespace, the second is
computed after parsing. `FixedDataBinding::admit` therefore refuses non-canonical bytes with
`data-binding-encoding`. It also refuses escapes and non-ASCII text, which the admitted schema
does not use. A previous revision of this candidate proposed the prefixed value instead. That
proposal is withdrawn.

## Relation, proof and keys

The circuit is unchanged. It takes the first 31 bytes (248 bits) of the Context ID as a public
input, so every new field enters the statement through that input. A reviewer should confirm
that a 248-bit truncated digest is sufficient: collision resistance is about 124 bits.

- The relation ID is computed from the draft file. Any edit to that file changes it, and the
  final value is fixed only at activation.
- Key epoch 5 is reserved here and registered nowhere. Epochs 1 and 2 are v1, 3 and 4 are v2.
- These are epochs of proof parameters. Authority signing keys have their own epochs, and a
  rotation of one does not advance the other.
- The pinned `pilot-a1` profile names relation v2. v3 therefore refuses its digest and needs a
  new profile version, which does not exist yet.

## Corrections of released rounds

A released state can be superseded, but the chain never moves back:

- `parent` and `parent_release` still name the ledger head. The correcting round adds the next
  sequence number.
- `corrects` names an earlier release. It is refused at sequence 0.
- `corrects` and `supersedes` may both be set, but not to the same ID. After a skipped round the
  ledger requires `supersedes`, so the retry of a skipped correction needs both.
- A repeated correction names the original release again. The correcting round with the highest
  sequence counts.
- A correction is not a removal. It continues from the current head, so the effect of the wrong
  round stays in the model. Removing it needs retraining from an earlier state (#101).
- The types cannot check that the named release exists, was released and is an ancestor. The
  ledger must check this at `begin` (S03). It must also require the data-rights owner's approval,
  which the Context does not carry. Until an approver's signing key is decided (DEC-9), a ledger
  has to refuse every round that sets `corrects`.
- A correction discloses another aggregate that is related to the first. Its disclosure
  accounting is an open decision (below).

## Migration and historical verification

- A v2 ledger is not converted. A v3 chain starts at sequence 0 in a new ledger with its own
  separately authorized genesis.
- To continue from a released v2 model, register that value as a new model version with its own
  `initialization_digest` and promotion record, then start the v3 genesis from it. The link to
  the v2 release is recorded in the promotion record. It is not proved.
- v2 receipts, keys and vectors keep their meaning. They are verified with the v2 verifier:
  either a build that still contains it, or the build at the commit that the registry records
  as superseded, as was done for v1.
- A v3 verifier never reinterprets a v2 object, and v2 never reads a v3 object. The key registry
  refuses a key of the other relation or epoch with `key-epoch-mismatch`.

## Evidence

| Property | Test |
| --- | --- |
| Rust agrees with S02's golden states and contexts, and with the context vector | `v3_types_match_the_s02_golden_vectors`, `v3_identities_match_the_independent_python_vector`, `test_context_is_s02s_context_plus_the_correction_field` |
| Released, skipped and genesis lineage | `v3_types_match_the_s02_golden_vectors`, `test_zero_snapshot_after_a_skipped_genesis_round_is_accepted` |
| Non-canonical schema or DAG bytes are refused | `v3_schema_or_dag_that_is_not_canonical_json_is_refused` |
| Every field, substituted alone, changes the identity or is refused with a registered code | `v3_every_substituted_field_changes_the_identity_or_is_refused` |
| Every bit of every digest and key, and every other value, in all five contexts of the vector: the identity changes (also in its first 248 bits) or the context is refused | `v3_every_changed_bit_changes_the_identity_or_is_refused` |
| An absent, unknown or repeated field is refused at both levels; another field order gives the same object and the same identity | `v3_encoding_admits_exactly_the_declared_fields` |
| Changed genesis binding, replayed and stale declarations | `v3_data_binding_refuses_changed_genesis_and_replayed_declarations` |
| Each field of each client's declaration, every order, and every other round's declarations | `v3_each_changed_declaration_is_refused` |
| A stale, repeated, skipped-ahead or edited state is not a successor, and a context cannot name an older or newer parent | `v3_stale_or_edited_parents_are_not_successors` |
| A correction advances the sequence | `v3_correction_is_a_successor_and_never_a_rollback` |
| v2 and v3 objects are refused across versions | `v3_and_v2_objects_are_refused_across_versions`, `test_v2_and_v3_objects_are_refused_across_versions` |
| Epochs 0 to 4, the v2 relation and the retained v1 round are refused | `v3_refuses_earlier_epochs_relations_and_the_retained_v1_round` |
| Keys and real proofs do not cross versions, rounds, sessions or data identities | `v3_keys_and_proofs_do_not_cross_versions_rounds_or_fields` |
| A proof for one context fails for each of the other four, and under another v3 key | `v3_proofs_hold_for_one_context_and_one_key_only` |

The last two tests make Groth16 proofs with fresh research keys through a test-only helper, because
`Parameters::prove` accepts only Context v2.

```sh
cargo test --release --locked -p fzkml-core --lib -- v3
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p 'test_*_v3.py' -v
```

Limits: all data is synthetic. S02 wrote the data-binding reference separately from
the Rust code. S01 wrote both sides of the context rules. Neither agreement is an independent
review. Nothing here proves snapshot membership,
schema conformance or that a commitment is salted. Ledger, receipt and run behavior under v3 is
not implemented.

## Decisions needed before activation

All are open.

| Decision | Recommendation | Who |
| --- | --- | --- |
| Activate v3, with these fields and domains | After independent review | maintainer, DEC-10 reviewer |
| Schema digest construction | Plain SHA-256 of canonical bytes, as above | maintainer |
| Whether a released round may be corrected, and how its disclosure is counted | Allow it as a new successor, and count it as a full additional disclosure | maintainer |
| 248-bit context input | Keep; ask the reviewer to confirm | DEC-10 reviewer |
| New profile version, ledger genesis, declaration admission and receipt format | Design after the first decision | S01, S02, S03 |
