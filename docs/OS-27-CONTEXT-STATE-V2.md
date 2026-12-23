# Design note: Context and State v2 for the pilot relation (OS-27, #215)

Status: implemented as designed (OS stage 3 change, research only). DEC-7 was decided
on 2026-12-04: "v2 proceeds as designed in docs/OS-27-CONTEXT-STATE-V2.md: model ID,
model version and initialization digest go inside the proved context, under a new
relation ID and key epoch" (record: FZKML/fzkml#234, comment 7421353657).
Independent review: none. DEC-10 is open; under DEC-2 the maintainer reviews, which is
not independent review. No privacy, security or production claim follows from this change.
Single editor of the change: S01. S02 and S03 sent the field requests listed below.

What the change carries: `specs/aggregation-v2.json` (relation ID
`215c455bd9a1fa20c6873698a4edcbcc48fe747879bff5d158f026265a4dd83f`, key epochs from 3),
the v2 `Context`/`State` types in `crates/fzkml-core/src/aggregation/mod.rs`, parent
range option A in `finish`, lineage checks (`parent_release`, `supersedes`) and the
deadline (`expires_at`) in the durable ledger, the run manifest check that its model
binding equals the proved context, regenerated `specs/vectors/pilot-a1` (epochs 3 and 4),
and the registry entry with both pins (`specifications/protocol-v1.json`). The code
implements v2 only: v1 evidence (Context/State v1, key epochs 1 and 2) is refused by this
build and verifies with the build at the registry's superseded commit.

What remains:

- The data-binding digests in the pilot state are declared synthetic stand-ins (consent
  policy: highest version of `specs/policy/consent-policy-history.json`; preprocessing and
  snapshot: fixed digests of the synthetic fixture). Nothing measures real data, and
  `python/fzkml_math/data_binding.py` still models the v1 wrapper (`docs/DATA-BINDING.md`).
- Recipient encryption keys are generated, certified and bound, but packets are not yet
  encrypted with them (OS-28, #216).
- OS-07 (#195) continuation rule D is implemented in the ledger, not in the relation
  (S01, stacked on #272). `Ledger::skip` ends an aborted round that reserved disclosure:
  it signs a `SkipCertificate` and moves the head to the parent with `sequence + 1`. The
  reservation stays counted, and one public `no-release-successor` row is added. The
  next round names the skipped release as both `parent_release` and `supersedes`:
  `supersedes` is set exactly then (`supersedes-lineage-mismatch`). A new round on the
  consumed parent is refused at `begin` (`parent-already-authorized-other-disclosure`
  before the skip, `stale-parent` after it). `fzkml-verify receipt --chain ... --skip`
  checks two receipts across one skip. `specs/aggregation-v2.json` still lists the
  no-release successor as unsupported. Its bytes are the relation ID, so correcting
  that line needs a new relation ID and key epoch.
- `fzkml-keys setup` refuses epochs 1 and 2; there is no v1 build in this tree.
- Independent review (DEC-10).

The change itself (OS stage 3) is one pull request that carries the v2 spec, the
Rust types, a new relation ID, a new key epoch, regenerated vectors and the updated
registry pin together. Nothing in this note changes v1: `specs/aggregation-v1.json`
stays byte-identical and v1 evidence stays valid for v1 only.

## Facts on main (written against `3ee01dd`)

| Fact | Location |
| --- | --- |
| `State` holds constants for `preprocessing` (`[1; 32]`), `initialization` (`[2; 32]`) and `policy` (`[3; 32]`) | `crates/fzkml-core/src/aggregation/mod.rs:58-61` |
| `State.version` is the state-schema version; no model version exists; the optimizer is the one string `sgd-rne-v1` | `mod.rs:52,55,70` |
| `State::validate` allows a model in ±80 | `mod.rs:69` |
| `Context` carries `proof_key` but no profile, relation or key-epoch field | `mod.rs:86-102` |
| `Context::validate` requires the parent model in ±32 | `mod.rs:110` |
| The circuit takes the parent model as `w`, checked in ±32 | `crypto.rs:75-78` (`local_update`), `crypto.rs:250` |
| `finish` builds the child at `sequence + 1` and validates it at ±80 only | `durable.rs:415-418` |
| `begin` rejects a parent that is not the ledger head with `stale-parent` | `durable.rs:150-154` |
| `relation_id` hashes the bytes of `specs/aggregation-v1.json` under `protected-relation-v1` | `crypto.rs:294-299` |
| The registry pins the plain SHA-256 of that file | `specifications/protocol-v1.json:80-81` |
| The specification already says the context binds profile, relation, model version, initialization, data policy and key epoch | `specifications/protocol-v1.md:37-40` |

Consequence of the last three rows of the first block: a released model in
33…80 or −80…−33 is a valid v1 child state but can never be the parent of the
next round, because the next `Context::validate` rejects it. v1 chains can dead-end.

## Field changes

### `State` (version 1 → 2; hash domain `complete-state-v1` → `complete-state-v2`)

| Field | v1 | v2 | Requested by |
| --- | --- | --- | --- |
| `version` | `1` | `2` | — |
| `model_id` | absent | `String`, a `model_id` of `specs/models/model-registry-v1.json` | OS-33 (#220) |
| `model_version` | absent | `String`, the registry `version` of that model | OS-33 (#220) |
| `initialization` | constant `[2; 32]` | the registry `initialization_digest` (SHA-256 of the canonical declared initial state) | OS-33 (#220) |
| `preprocessing` | constant `[1; 32]` | preprocessing digest | OS-05 (#193) |
| `policy` | constant `[3; 32]` | consent-policy digest | OS-05 (#193), OS-08 (#196) |
| `snapshot` | absent | data snapshot digest | OS-05 (#193) |
| `optimizer` | `sgd-rne-v1` | unchanged value, now checked against the registry | OS-33 (#220) |
| `model` | ±80 | ±32 for every state that can be released (see parent range) | this note |

`sequence`, `momentum` (`None`), `error_feedback` (`None`), `local_steps` (`1`) and
`value_kind` (`full-state`) are unchanged.

### `Context` (version 1 → 2; hash domain `aggregation-context-v1` → `aggregation-context-v2`)

| Field | v1 | v2 | Requested by |
| --- | --- | --- | --- |
| `version` | `1` | `2` | — |
| `profile_digest` | absent | `Id`: SHA-256 of `specs/profiles/pilot-a1.json` | OS-01 (#190) |
| `relation_id` | absent (computed, not bound) | `Id`: `hash("protected-relation-v2", spec bytes)` of `specs/aggregation-v2.json` | this note, DEC-7 |
| `key_epoch` | absent | `u32`, resolved together with `proof_key` | OS-03 (#192) |
| `recipient_encryption_keys` | absent | `[[u8; 32]; 3]`, one per recipient, certified by that recipient's Ed25519 key | OS-28 (#216) |
| `supersedes` | absent | `Option<Id>`: release ID of an aborted disclosure reservation this round continues from | S02-E5 via OS-07 (#195) |
| `expires_at` | absent | `u64` UNIX seconds; admission refused after it | "extend #47" |
| `parent_release` | absent | `Option<Id>`: release ID that produced `parent` (`None` only for genesis) | OS-29 (#217), OS-12 (#200) |

`proof_key`, `session`, `round`, `parent`, `clients`, `weights`, `recipients`,
`issuer`, `authority`, `dimensions`, `encoding` and the three budgets
(`max_corrupt_recipients`, `max_unavailable_recipients`,
`max_contributions_per_entity`) are unchanged.
OS-33 (#220) identifiers not supplied before this note freezes wait for a v3.

### Proved statement

The circuit already absorbs the context into its public input through
`context_field` (`crypto.rs:71-73`, the first 31 bytes of `Context::id`), so every
new `Context` and `State` field is bound to the proof once the hash domain and
struct change. No new public input is needed. The circuit's input ranges are
unchanged, so the parent range rule below needs no constraint change.

## Parent range (settled here, DEC-7 confirms)

| Option | Effect | Cost |
| --- | --- | --- |
| A. Release only children in ±32 (recommended) | `finish` refuses to release a child outside the next parent range with a registry code; the reservation is aborted and recorded as such. Every released state is a valid parent. | No circuit change; a round can abort on an out-of-range aggregate. |
| B. Widen the parent input to ±80 | Every released state is a valid parent. | Circuit range checks and `local_update` bounds change; products grow; new setup and vectors. |
| C. Keep v1 behaviour | Chains can dead-end. | None now; OS-29 (#217) must treat a dead-end as a rejected chain. |

## Identifiers and pins

- New relation ID: `hash("protected-relation-v2", bytes of specs/aggregation-v2.json)`.
  The registry entry keeps the plain file SHA-256 as a file pin and records the
  relation ID too, so `specifications/validate.py` checks both describe one file
  (`registry_rejects_relation_digest_drift`).
- New key epoch: v2 proofs verify only under the v2 epoch; the OS-03 (#192) key
  resolver refuses a v1 key for a v2 context and the reverse.
- Durable ledger: a v1 ledger refuses a v2 context, also after reopen. Any
  `durable.rs` change is a request to S03; `compliance/files.json` entries go to S04.

## Tests the change must carry

Success: `context_v2_id_roundtrip`, `v2_round_proves_and_verifies_under_new_key_epoch`.
Negative: `v1_context_rejected_by_v2_verifier`, `v1_proof_rejected_under_v2_key_epoch`,
`changed_profile_digest_changes_context_id`, `changed_data_binding_rejects_old_proof`,
`supersedes_unknown_release_rejected`, `released_model_outside_next_parent_range_follows_v2_rule`,
`registry_rejects_relation_digest_drift` (Python).
Restart: `v1_ledger_refuses_v2_context_after_reopen`.
Command: `cargo test --release --locked -p fzkml-core --lib aggregation::tests:: -- --nocapture && PYTHONPATH=src uv run --locked python specifications/validate.py`.
The Rust tests live in `crates/fzkml-core/src/aggregation/v2_tests.rs`
(`aggregation::tests::v2::*`), with the OS-33 (#220) in-proof negatives
`initialization_digest_mismatch_rejected_by_relation` and
`unregistered_model_version_rejected_by_relation`; the Python test is
`tests/test_specification_registry.py::test_registry_rejects_relation_digest_drift`.

## Entry conditions for the change

DEC-7 recorded; OS-01 (#190) profile file on main (profile digest); OS-02 (#191)
vectors frozen on v1; OS-03 (#192) key epochs; field lists from OS-05 (#193),
OS-28 (#216) and OS-33 (#220) received; an independent reviewer named (DEC-10).
Since this note was written, `specs/profiles/pilot-a1.json` (OS-01), the OS-02 envelope
and `fzkml-verify contribution`, and the OS-03 key registry (`aggregation/keys.rs`) reached
`main` without changing `Context` or `State`; DEC-7 was then decided (2026-12-04) and the
change above implements the field tables as written. No reviewer is named (DEC-10).
Fallback while blocked: the signed run-manifest wrapper (OS-10, #198) carries the
identifiers as a recorded deviation, and no privacy-labelled evidence is produced.

## Limitations

v1 evidence stays valid for v1 only. Digests bind representations, not truth: a
bound consent-policy digest does not show that consent was obtained.
## Proposed v3 data-binding follow-up

The complete candidate (types, digests, vectors, migration and open decisions) is
[CONTEXT-STATE-V3-CANDIDATE.md](CONTEXT-STATE-V3-CANDIDATE.md); it is not activated,
and where the two texts differ the candidate note applies.

The #193 candidate in `aggregation::binding_v3` validates the ordered roster
against already authenticated declarations. It computes S02's domain-separated digests
of the canonical admitted schema and DAG bytes. It compares those digests and
the consent-policy digest against one fixed genesis binding. The receipt and
proof path still use v2. S02's independent source is
`1f05a0812da317ec74ec2f80a9d24059a62512bb`.

The snapshot roster root is SHA-256 of ASCII
`FZKML/roster-snapshot-root/v1`, one zero byte and 275 payload bytes. The
payload starts with issuer and session IDs (32 bytes each), followed by the
round as u32 little-endian. It then carries three ordered entries. Each is a
one-based slot byte, a 32-byte serial, the admitted weight as u32
little-endian, and a 32-byte hiding commitment. Order and weights come from
the trusted frozen roster. The authenticated declaration scope includes
issuer, session and round. Known unsalted identities can be denied. Salts and
openings remain with the clients.

### Prepared activation decision

- Use `complete-state-v3` and `aggregation-context-v3` as the new hash domains.
  Use the v2 field layout with version 3, add `schema` before
  `preprocessing` in State, and add `client_snapshot_root` after
  `weights` in Context. Encode with the existing compact typed JSON rules.
  Keep the v2 field encodings and state-ID rules intact.
- Use `protected-relation-v3` with the existing domain-NUL-JSON-string
  hashing convention and a separately reviewed `specs/aggregation-v3.json`.
  The candidate relation would bind the v3 Context ID to the existing
  arithmetic public input construction. Its review must cover which Context
  ID bits reach the circuit, the proof statement, and the existing Pedersen
  input/output checks. The arithmetic parameters and data-membership scope
  remain the same. The registry, profile and verifier must explicitly admit
  the new relation before any key setup.
- Epochs 3 and 4 are used by the pinned v2 registry. Reserve 5 only if it is
  still unused in the reviewed registry. A new relation-specific key record
  must accompany the new verifier dispatch. A v3 context with any v2 key,
  and a v2 context with any v3 key, must fail at key resolution. No key has
  been generated or registered by this candidate.
- Genesis uses an all-zero snapshot lineage. A released v3 child records the
  current roster root, so a later snapshot can change the next Context without
  rewriting its parent. Schema, DAG and policy remain fixed. A different
  fixed binding or a v2 ledger requires a separately authorized genesis.
  Preserve the v2 receipt verifier and define a separate v3 receipt
  interpretation with the exact authenticated Context and release.

Activation needs approval of these domains, relation and epoch, and an
S03-owned decision on authenticated declarations, ledger admission and receipt
composition. Reuse the canonical negative cases for stale parent, changed
genesis, missing or reordered declarations, substituted credentials and
weights, and cross-relation verification. The current preflight tests cover
the encoding and binding checks. They do not establish snapshot truth,
membership or v3 proof verification.
