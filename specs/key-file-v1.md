# Key files and key registry, version 1 (OS-03, #192)

Status: research contract. Parameters come from a local randomized setup; the
setup process saw the trapdoor and can forge proofs. Persisting the proving key
does not change this. Who runs setup and who may hold its output is DEC-5 (open).
Whether zero knowledge holds against the setup party is not claimed.

## Header (one format for every key kind)

All integers little-endian. No trailing bytes are accepted.

| Field | Size | Rule |
| --- | --- | --- |
| magic | 8 | `FZKMLKEY` |
| format version | 2 | `1` |
| key kind | 1 | `1` Groth16 proving, `2` Groth16 verifying, `3` Ed25519 role-signing (OS-17, #205), `4` recipient HPKE encryption (OS-28, #216); kinds 3 and 4 are written by `fzkml-run`, see "Role key files" |
| backend ID | 1 + n | length, then ASCII; `groth16-bn254-arkworks-0.5` for proof keys on this branch, `ed25519` for kind 3, `hpke-dhkem-x25519-hkdf-sha256` for kind 4 |
| relation ID | 1 + 0/32 | length 32 for proof keys (`relation_id` of `specs/profiles/pilot-a1.json`); length 0 for role keys |
| `key_epoch` | 4 | ≥ 1 in the format; relation v2 keys use ≥ 3 (epochs 1 and 2 were relation v1) |
| key ID | 32 | proof keys: SHA-256 of the compressed verifying key (same value in the proving and the verifying file); kinds 3 and 4: "Role key files" |
| body length | 4 | bytes that follow |
| body | n | proof keys: arkworks compressed canonical encoding (`ProvingKey` or `VerifyingKey`); kinds 3 and 4: "Role key files" |

A body is decoded with subgroup checks and re-encoded; any difference is
`key-file-encoding`. A key ID that does not match the body is `key-file-digest`.
An unknown magic, version, kind or backend is `key-file-header`; a backend bump
(for example open PR #138, ark-bn254 0.6) therefore needs a new epoch.

Proving-key files are created with mode 0600 and loaded only if they are regular
files with one link and no group or other permission bits (the rule of
`aggregation/durable.rs` for the private ledger); otherwise `key-file-permissions`.

## Role key files (kinds 3 and 4)

`crates/fzkml-run/src/keys.rs` writes the role signing keys (kind 3) and the
recipient HPKE keys (kind 4) of a run setup with the header above. The body is the
JSON array `[role, created_run, secret]` without whitespace: the role name, the hex
context ID the key was created for (or an empty string) and the 32-byte secret in
hex. A body that is not in this form is `key-file-encoding`. The key ID is
`SHA-256(domain 0x00 JSON(public key bytes))` with domain `role-signing-key-id-v1`
or `recipient-encryption-key-id-v1`; a key ID that does not match the secret is
`key-file-mismatch`. Each kind has its own loader, which refuses the other kind
(`key-file-header`). For these kinds `key_epoch` is a label of the role key, not the
proof parameters' epoch.

Files are created with mode 0600 and read under the same file rules; the refusal
code is `private-file-permissions`. JSON role key files (`fzkml-key-v1`) written
before this format stay readable for recovery, with the same key ID check. They are
not rewritten, and no JSON key file is written any more.

## Field names

`proof_key` (the key ID) and `key_epoch`, both carried by Context v2, are the
only names used for these values in the envelope (OS-02), the run manifest and
`hello`.

## Registry (`<keys dir>/registry.json`)

```json
{"schema_version": "1.0.0", "keys": [{
  "key_id": "<hex>", "parameters_id": "<hex SHA-256 of compressed proving key>",
  "relation_id": "<hex>", "key_epoch": 3, "status": "active | revoked",
  "backend": "groth16-bn254-arkworks-0.5",
  "verifying_key": "<file name>", "proving_key": "<file name> | null",
  "setup_record": "<file name>", "setup_record_sha256": "<hex>"}]}
```

At most one active key per `(relation_id, key_epoch)`; key IDs are unique
(`key-registry-duplicate`). Verifier-only copies set `proving_key` to `null`.
The registry is replaced atomically (temporary file, sync, rename).

Resolution by `(proof_key, relation_id, key_epoch)`:

| Case | Code |
| --- | --- |
| key ID not in the registry | `unknown-proof-key` |
| entry marked revoked | `revoked-proof-key` |
| entry names another relation or epoch than the round's | `key-epoch-mismatch` |
| verifying-key file carries another key ID than its entry (stale or swapped file) | `key-file-digest` |
| verifying-key file header names another relation, epoch or backend than its entry | `key-epoch-mismatch` |
| prover key differs from `Context.proof_key` (prover side, kept) | `unregistered-proof-key` |

`fzkml-keys show` applies the same entry-to-file checks to every entry, then checks
`setup_record_sha256` against the setup record (`key-file-digest`; a missing record is
`key-file-io`, exit 2). `parameters_id`, `setup_record` and `setup_record_sha256` are
audit fields: resolution does not read them, so a verifier-only copy needs only the
registry and the verifying keys. Neither command checks `parameters_id`, which needs
the proving key.

Rotation means a new epoch between runs, never inside a round
(`deployment-v0.1.md:68`, `protocol-v1.md`). A contribution proved under epoch 3
fails `key-epoch-mismatch` for a round opened under epoch 4. Since Context/State v2
(OS-27 (#215), DEC-7) the context itself binds relation ID and key epoch; v2 epochs
start at 3, and `fzkml-keys setup` refuses epochs 1 and 2, which belonged to relation
v1 (`key-epoch-mismatch`).

## Commands

```sh
fzkml-keys setup --profile specs/profiles/pilot-a1.json --epoch 3 --out "$D"
fzkml-keys show "$D"
fzkml-keys revoke "$D" --key-id <hex>
```

Exit 0 with JSON on stdout; exit 3 with `{"ok":false,"code":…}` for a registered
rejection; exit 2 for usage or I/O errors. `show` recomputes each key ID as the
SHA-256 of the stored verifying key and checks the setup-record digest.

## Measured once (not a budget)

One run in the session container (x86_64, 4 vCPU, release build, this branch):
`setup` 0.58 s wall, peak child RSS 14.1 MiB; `show` 0.005 s. File sizes: proving
key 1,095,999 bytes, verifying key 567 bytes, registry 688 bytes, setup record
618 bytes. Not repeated; not a performance claim.

## Out of scope

Multi-party ceremony, hardware custody, automatic rotation during a round, the
private-transition and public arithmetic circuits, Ed25519 role keys and their
custody (OS-17).

Tests: `cargo test --release --locked -p fzkml-core --lib aggregation::tests::`
(`parameters_roundtrip_same_key_id`, `second_process_verifies_first_process_proof`,
`registry_rejects_unknown_key`, `registry_rejects_revoked_key`,
`registry_rejects_epoch_relation_mismatch`, `load_rejects_truncated_or_noncanonical_file`,
`load_rejects_world_readable_proving_key`).
