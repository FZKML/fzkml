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
| Independent Python model | `python/fzkml_math/state_v3.py` |
| Synthetic vector (written by Python, read by Rust) | `tests/vectors/synthetic/context-state-v3-candidate.json` |
| Tests | `aggregation/context_v3_tests.rs`, `tests/test_state_v3.py` |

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
| State | `schema` | before `preprocessing` | digest of the admitted schema |
| Context | `client_snapshot_root` | after `weights` | root of this round's three hiding snapshot commitments |
| Context | `corrects` | after `supersedes` | `null`, or the release ID of a released round that this round corrects |

`State.snapshot` changes meaning: 32 zero bytes at sequence 0, otherwise the
`client_snapshot_root` of the round that produced the state.

## Canonical bytes and digest domains

`‖` is concatenation and `0x00` one zero byte. A typed structure is encoded as in v2:
compact JSON in field order, 32-byte values as arrays of 32 integers.

| Identity | SHA-256 input |
| --- | --- |
| State v3 ID | `complete-state-v3` ‖ 0x00 ‖ State JSON |
| Context v3 ID | `aggregation-context-v3` ‖ 0x00 ‖ Context JSON |
| Relation v3 ID | `protected-relation-v3` ‖ 0x00 ‖ JSON string of the relation file's text |
| `schema` | `FZK-S02-DATA-01` ‖ 0x00 ‖ `schema` ‖ 0x00 ‖ canonical schema JSON |
| `preprocessing` | `FZK-S02-DATA-01` ‖ 0x00 ‖ `dag` ‖ 0x00 ‖ canonical DAG JSON |
| `client_snapshot_root` | `FZKML/roster-snapshot-root/v1` ‖ 0x00 ‖ 275 bytes (below) |

The canonical schema and DAG JSON are those of `data_lineage.canonical`: sorted keys, no
whitespace. The 275 bytes are issuer (32), session (32), round (u32 little-endian), then for
each client in `Context.clients` order: slot 1 to 3 (u8), serial (32), weight (u32
little-endian), snapshot commitment (32).

### Schema digest: one identity, one file pin

Two values existed for the same schema bytes:

| Construction | Value | Used by |
| --- | --- | --- |
| Domain-separated `data_lineage.digest("schema", …)` | `671215e1…` | S02 snapshots, `data-binding-1.0.0` |
| Plain SHA-256 of the bytes | `68dd30c0…` | the first Rust candidate |

This candidate uses the domain-separated value as the identity everywhere. A plain SHA-256
may pin a file, but is never a `schema` value. Relation v2 already follows this rule: the
registry pins the file with a plain digest, and the context binds the domain-separated
relation ID. The choice needs no change to S02's published digests. It replaces the plain
digest proposed in the #193 comment of 2026-12-05.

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
- `corrects` names an earlier release. It is refused at sequence 0, and together with
  `supersedes`.
- The types cannot check that the named release exists, was released and is an ancestor. The
  ledger must check this at `begin` (S03).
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
| Rust and Python agree on bytes and identities | `v3_identities_match_the_independent_python_vector`, `test_checked_in_vector_is_reproduced` |
| Every field, substituted alone, changes the identity or is refused with a registered code | `v3_every_substituted_field_changes_the_identity_or_is_refused` |
| Changed genesis binding, replayed and stale declarations | `v3_data_binding_refuses_changed_genesis_and_replayed_declarations` |
| A correction advances the sequence | `v3_correction_is_a_successor_and_never_a_rollback` |
| v2 and v3 objects are refused across versions | `v3_and_v2_objects_are_refused_across_versions`, `test_v2_and_v3_objects_are_refused_across_versions` |
| Keys and real proofs do not cross versions, rounds, sessions or data identities | `v3_keys_and_proofs_do_not_cross_versions_rounds_or_fields` |

The last test makes Groth16 proofs with fresh research keys through a test-only helper, because
`Parameters::prove` accepts only Context v2.

```sh
cargo test --release --locked -p fzkml-core --lib -- v3
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_state_v3.py -v
```

Limits: all data is synthetic. The Python model and the Rust code were written in the same
session, so their agreement is not independent review. Nothing here proves snapshot membership,
schema conformance or that a commitment is salted. Ledger, receipt and run behavior under v3 is
not implemented.

## Decisions needed before activation

All are open.

| Decision | Recommendation | Who |
| --- | --- | --- |
| Activate v3, with these fields and domains | After independent review | maintainer, DEC-10 reviewer |
| Schema digest construction | Domain-separated, as above | maintainer, S02 |
| Whether a released round may be corrected, and how its disclosure is counted | Allow it as a new successor, and count it as a full additional disclosure | maintainer |
| 248-bit context input | Keep; ask the reviewer to confirm | DEC-10 reviewer |
| New profile version, ledger genesis, declaration admission and receipt format | Design after the first decision | S01, S02, S03 |
