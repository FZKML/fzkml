# Detached accounting attestation for pilot-a1

Proposal for #194 on top of #263. The receipt and certificate formats retain
their current bytes. This proposal needs agreement on the accountant key,
observer policy and audit audience under DEC-9 and DEC-10.

The writer reserves the disclosure and records nine observer rows in one
transaction. Successful reconstruction records two clean-sum rows.
`finish` appends three child-state rows, signs the release certificate and
commits the child, cached result, certificate and aggregate shares in one
transaction. The signed `observer_ledger_root` is an event-chain head.
The accountant root becomes available after those observation rows are replayed
by the accountant. `mark_accounted` can save a prefix root and update it when
later rows are replayed. It accepts a supplied root and cannot verify the
accountant's calculation. Redelivery returns the cached result and retains the
original certificate and share set. Adding the final root to that certificate
would change its signed bytes and certificate ID.

## Proposed contract

Publish one detached attestation per released receipt after the complete final
observation set has been replayed. Keep it within the authorized audit audience.
The signer checks that the phase is `released`, all expected rows are present
and accounted for, their release and context match the receipt, and their
recomputed root matches the stored root. A provisional prefix root cannot
authorize an attestation. The tuple of receipt digest and policy digest must
resolve to identical attestation bytes on retry. A conflicting tuple value
requires investigation.

The signed body contains exactly these fields.

| Field | Encoding and source |
| --- | --- |
| `version` | `fzkml-release-accounting-attestation-v1` |
| `receipt_sha256` | SHA-256 of the exact issued receipt file bytes |
| `release_id` | Verified receipt release identifier |
| `context_id` | Verified receipt context identifier |
| `observer_policy_sha256` | SHA-256 of the approved observer policy bytes |
| `row_count` | Number of terminal observation rows replayed for this release |
| `accountant_root` | S02 root from rule 7 of the release-identity contract (#249) |

Encode digests and identifiers as 64 lowercase hex characters. Encode
`row_count` as a positive JSON integer. Use compact UTF-8 JSON with keys in
lexicographic order. Sign the 32-byte SHA-256 of the ASCII domain
`release-accounting-attestation-v1`, one zero byte, and the encoded body.
Carry the body as `body` and the lowercase hex of the 64-byte Ed25519 signature
as `signature` in a separate JSON file of at most 2048 bytes. Unknown or duplicate
fields are invalid. Supply the accountant key and expected observer policy out
of band.

The auditor first verifies the unchanged receipt against its trust anchors.
They hash its exact bytes and compare both identifiers and the digest with the
attestation, verify the accountant signature and policy pin, then replay the
authorized rows in ordinal order against the trusted prior journal state using
the S02 policy. They compare the final row count and recomputed root. Rows that
carry a clean sum stay in the authorized view. Without the rows or trusted
journal prefix, the auditor can check the signed claim about the root only.
The root does not establish a privacy guarantee for unprotected observations.

## Conformance example

```sh
cargo test --release --locked -p fzkml-core --lib \
  crash_between_ledger_commit_and_accountant_append_recovers_same_root
```

The ledger test uses a synthetic release. It checks that accounting, restart
and repeated finish keep the receipt bytes identical, then checks an example
body signature and rejects changes to the root, receipt digest and release ID.
The Rust entry point `aggregation::verify_accounting_attestation` verifies the
original receipt before comparing its exact byte digest, release ID and context
ID. It requires an independent `FinalAccountingReplay` from the auditor and
admits only the complete pilot-a1 count of 14 rows. It rejects a signed prefix
even when the supplied replay itself covers the same prefix. The conformance
test also rejects modified receipt bytes, a correctly signed wrong policy, a
wrong root, and a signature by a different key.

The Rust conformance test supplies a fixture root. The S02 observer
journal map defines the root for the separate synthetic runtime rehearsal.

## Local runtime rehearsal

Use a stopped pilot-a1 authority and the operator key from the signed run
manifest. Inspect the ordered identity rows with the read-only command.

```sh
fzkml-run accounting-rows --setup "$SETUP" --ledger "$LEDGER"
fzkml-run accounting-ack --setup "$SETUP" --ledger "$LEDGER" \
  --policy "$POLICY" --policy-sha256 "$POLICY_SHA256" \
  --replay "$REPLAY" --replay-sha256 "$REPLAY_SHA256"
```

The commands expose the context and phase, total and covered row counts,
committed accountant root, and the observer, kind, release ID, ordinal and
status of each row. The replay count denotes a prefix length. Obtain a trusted
digest of the S02 journal's replay artifact and the approved policy digest
through the authorized audit channel. The runtime checks both digests along
with the artifact's context, release, and prefix coverage before recording it.
Re-read the ledger and compare the committed prefix. An exact acknowledgment
retry returns the same root and coverage. The acknowledgment opens a writer,
which fences a live authority. Leave the authority stopped during replay
and acknowledgment.

For prefix and terminal replay, S02's pinned artifact must contain
`context_id`, `release_id`, `observer_policy_sha256`, `row_count`,
`accountant_root` and `final_release`. Use an authorized audit directory
and set the receipt and replay files to mode `0600` without changing their
contents. Obtain the expected policy digest, replay digest and accountant
public key from the trusted audit input. A prefix can record the observed rows.
Terminal signing requires `final_release=true`, a released round, and all 14
rows acknowledged under the replay root.

```sh
fzkml-run accounting-attest --ledger "$LEDGER" --receipt "$RECEIPT" \
  --anchors "$ANCHORS" --policy "$POLICY" --policy-sha256 "$POLICY_SHA256" \
  --replay "$REPLAY" --replay-sha256 "$REPLAY_SHA256" \
  --accountant-key "$ACCOUNTANT_KEY" --accountant-public-key "$ACCOUNTANT_PUBLIC_KEY"
```

The command verifies the receipt and the final acknowledged replay, then
atomically persists the sidecar under `accounting-attestations/` next to the
ledger. A matching retry returns the same path and bytes. The sidecar remains
in the local audit directory. Audit participants must independently verify the
receipt and replay the same rows. Production key custody, policy approval and
audit audience remain pending under DEC-9 and DEC-10. The rehearsal uses an
identity-only synthetic policy and leaves unprotected observations explicit.
