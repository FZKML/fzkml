//! Research-only Pedersen VSS + private local-transition proof + durable authority.
//! Fixed three clients, three recipients, threshold two. No deployment audit or DP.
//!
//! Context and State are version 2 (`specs/aggregation-v2.json`, OS-27 (#215), DEC-7):
//! profile digest, relation ID, key epoch, model ID and version, initialization digest
//! and the data-binding digests are fields of the proved context. Relation v1
//! (`specs/aggregation-v1.json`) is not implemented by this build; v1 evidence is valid
//! for v1 only and is refused here.
#[cfg(test)]
mod chain_tests;
#[cfg(test)]
mod continuation_tests;
mod crypto;
mod demo;
mod durable;
mod envelope;
pub use envelope::verify_envelope;
// The portable verifier (docs/PORTABLE-VERIFIER.md): types, encodings and checks.
pub use fzkml_verifier::{
    Accepted, CONTEXT_VERSION, Context, Contribution, Credential, ENVELOPE_VERSION, Envelope,
    FIRST_V2_KEY_EPOCH, GROTH16_BACKEND, Id, KeyBytes, KeyHeader, KeyKind, KeyRecord, KeyRegistry,
    KeySource, KeyStatus, MAX_ENVELOPE_BYTES, MODEL_REGISTRY, PARENT_RANGE, PILOT_A1, Profile,
    RegisteredModel, Round, STATE_VERSION, State, Verifier, hash, hex, pilot_consent_policy_digest,
    registered_models, synthetic_fixture_digests,
};
mod keys;
pub use demo::{DemoReport, demo};
pub use keys::{KeyFiles, SetupRecord, setup_epoch};
#[cfg(test)]
mod admission_tests;
#[cfg(test)]
mod durable_tests;
#[cfg(test)]
mod forward_version_tests;
mod receipt;
mod recipient_store;
mod roles;
#[cfg(test)]
mod tests;
mod wire;
pub use accounting_attestation::{
    ACCOUNTING_ATTESTATION_VERSION, AccountingAttestation, AccountingAttestationBody,
    FinalAccountingReplay, verify_accounting_attestation,
};
pub use crypto::{Parameters, Witness, local_update};
pub use durable::{
    CERTIFICATE_VERSION, Event, LEDGER_SCHEMA, Ledger, LedgerRead, LedgerView, OBSERVATION_CLASSES,
    OBSERVERS, Observation, ObservationMetadata, OutboxRecord, PUBLIC_ABORT_REASONS,
    PUBLICATION_VERSION, Publication, PublicationRoots, RESERVATION_ROWS, ReleaseBinding,
    ReleaseCertificate, ReleaseRecord, Released, RotationRecord, RoundRecord, RunRecord,
    SKIP_CERTIFICATE_VERSION, SKIP_OBSERVATION, SkipCertificate, Submission, VerifiedAdmission,
    fault_point, observation_class, skip_successor, verify_authority_chain, verify_event_chain,
};
pub use receipt::{
    RECEIPT_VERSION, Receipt, TrustAnchors, export_receipt, unhex, verify_chain,
    verify_chain_across_skip, verify_receipt,
};
pub use recipient_store::DurableRecipient;
pub use roles::{AggregateShare, Availability, Client, Packet, Permit, Recipient};
pub use wire::{
    PACKET_FORMAT, PACKET_FRAME_BYTES, PACKET_FRAME_LIMIT, PACKET_PLAINTEXT_BYTES,
    RecipientEncryptionKey, SealedPacket,
};

use crate::ContractError;
// Names the unit tests reach through `super::*`; their definitions moved to fzkml-verifier.
#[cfg(test)]
use fzkml_verifier::primitives as profile;
#[cfg(test)]
use sha2::{Digest, Sha256};

pub(crate) use fzkml_verifier::Result;
pub(crate) use fzkml_verifier::primitives::{encoded, ensure};
/// Body a recipient signs to certify its HPKE encryption key (OS-28) for one session.
pub fn encryption_key_body(session: Id, recipient: u8, key: [u8; 32]) -> Result<Id> {
    hash("recipient-encryption-key-v1", &(session, recipient, key))
}
/// Recipient side: sign this session's encryption key with the recipient's Ed25519 key.
pub fn certify_encryption_key(
    key: &ed25519_dalek::SigningKey,
    session: Id,
    recipient: u8,
    encryption_key: [u8; 32],
) -> Result<Vec<u8>> {
    Ok(roles::sign(
        key,
        encryption_key_body(session, recipient, encryption_key)?,
    ))
}
/// Each recipient's Ed25519 key certifies its encryption key in `context`.
pub fn verify_encryption_keys(context: &Context, certificates: &[Vec<u8>; 3]) -> Result<()> {
    for (i, signature) in certificates.iter().enumerate() {
        let body = encryption_key_body(
            context.session,
            (i + 1) as u8,
            context.recipient_encryption_keys[i],
        )?;
        roles::verify_signature(context.recipients[i], body, signature)
            .map_err(|_| ContractError("recipient-encryption-key-uncertified"))?;
    }
    Ok(())
}

// Detached audit evidence is separate from the publication-pinned receipt codec.
mod accounting_attestation {

    use super::roles::verify_signature;
    use super::{Id, Receipt, Result, TrustAnchors, ensure, hash, hex, unhex, verify_receipt};
    use crate::ContractError;
    use serde::{Deserialize, Serialize};
    use sha2::{Digest, Sha256};
    pub const ACCOUNTING_ATTESTATION_VERSION: &str = "fzkml-release-accounting-attestation-v1";
    const MAX_ACCOUNTING_ATTESTATION_BYTES: usize = 2048;
    const PILOT_A1_FINAL_ACCOUNTING_ROWS: u32 = 14;

    #[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
    #[serde(deny_unknown_fields)]
    pub struct AccountingAttestationBody {
        // Declaration order is the lexicographic signing order.
        pub accountant_root: String,
        pub context_id: String,
        pub observer_policy_sha256: String,
        pub receipt_sha256: String,
        pub release_id: String,
        pub row_count: u32,
        pub version: String,
    }

    impl AccountingAttestationBody {
        pub fn signing_digest(&self) -> Result<Id> {
            hash("release-accounting-attestation-v1", self)
        }
    }

    #[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
    #[serde(deny_unknown_fields)]
    pub struct AccountingAttestation {
        pub body: AccountingAttestationBody,
        /// Lowercase hex of the 64-byte Ed25519 signature.
        pub signature: String,
    }

    /// The auditor's independently replayed terminal result. Supply this from the
    /// authorized rows and trusted starting journal, never from the attestation.
    #[derive(Clone, Debug, PartialEq, Eq)]
    pub struct FinalAccountingReplay {
        pub context_id: Id,
        pub release_id: Id,
        pub observer_policy_sha256: Id,
        pub row_count: u32,
        pub accountant_root: Id,
    }

    fn lowercase_hex(text: &str, bytes: usize) -> bool {
        text.len() == bytes * 2
            && text
                .bytes()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
    }

    /// Verify the original receipt and detached accountant attestation. The replay
    /// and accountant key are trusted independently of both supplied documents.
    /// This checks a completed accounting claim, without granting any DP property.
    pub fn verify_accounting_attestation(
        receipt_bytes: &[u8],
        anchors: &TrustAnchors,
        attestation_bytes: &[u8],
        accountant_key: [u8; 32],
        replay: &FinalAccountingReplay,
    ) -> Result<Id> {
        ensure(
            attestation_bytes.len() <= MAX_ACCOUNTING_ATTESTATION_BYTES,
            "accounting-attestation-encoding",
        )?;
        let attestation: AccountingAttestation = serde_json::from_slice(attestation_bytes)
            .map_err(|_| ContractError("accounting-attestation-encoding"))?;
        let body = &attestation.body;
        ensure(
            body.version == ACCOUNTING_ATTESTATION_VERSION,
            "accounting-attestation-version",
        )?;
        ensure(
            [
                &body.accountant_root,
                &body.context_id,
                &body.observer_policy_sha256,
                &body.receipt_sha256,
                &body.release_id,
            ]
            .iter()
            .all(|value| lowercase_hex(value, 32))
                && lowercase_hex(&attestation.signature, 64),
            "accounting-attestation-encoding",
        )?;
        verify_signature(
            accountant_key,
            body.signing_digest()?,
            &unhex(&attestation.signature)?,
        )?;
        let receipt: Receipt =
            serde_json::from_slice(receipt_bytes).map_err(|_| ContractError("receipt-encoding"))?;
        let release_id = verify_receipt(&receipt, anchors)?;
        let context_id = receipt.context.id()?;
        ensure(
            body.receipt_sha256 == hex(&Sha256::digest(receipt_bytes))
                && body.release_id == hex(&release_id)
                && body.context_id == hex(&context_id),
            "accounting-attestation-receipt",
        )?;
        ensure(
            body.observer_policy_sha256 == hex(&replay.observer_policy_sha256),
            "accounting-attestation-policy",
        )?;
        ensure(
            replay.release_id == release_id
                && replay.context_id == context_id
                && replay.row_count == PILOT_A1_FINAL_ACCOUNTING_ROWS
                && body.row_count == replay.row_count
                && body.accountant_root == hex(&replay.accountant_root),
            "accounting-attestation-final-replay",
        )?;
        Ok(release_id)
    }
}

pub mod binding_v3 {
    //! Candidate #193 preflight. Inputs must come from the authenticated admission
    //! layer. These types are independent of the active v2 Context and State.

    use super::{Id, Result, ensure};
    use sha2::{Digest, Sha256};

    pub const ROSTER_BYTES: usize = 275;
    const ROSTER_DOMAIN: &[u8] = b"FZKML/roster-snapshot-root/v1\0";
    const DAG_DOMAIN: &[u8] = b"FZK-S02-DATA-01\0dag\0";

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub struct FixedDataBinding {
        pub schema: Id,
        pub preprocessing: Id,
        pub policy: Id,
    }

    impl FixedDataBinding {
        /// Hash bytes already validated by the authoritative admission policy.
        /// The admitted schema is hashed exactly. The DAG is S02's canonical JSON.
        pub fn from_admitted(
            approved_schema: &[u8],
            canonical_admitted_dag: &[u8],
            policy: Id,
        ) -> Self {
            let mut dag = Sha256::new();
            dag.update(DAG_DOMAIN);
            dag.update(canonical_admitted_dag);
            Self {
                schema: Sha256::digest(approved_schema).into(),
                preprocessing: dag.finalize().into(),
                policy,
            }
        }

        /// Any fixed binding change requires a separately admitted genesis.
        pub fn verify_genesis(&self, trusted_genesis: &Self) -> Result<()> {
            ensure(self == trusted_genesis, "data-binding-mismatch")
        }
    }

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub struct RoundScope {
        pub issuer: Id,
        pub session: Id,
        pub round: u32,
    }

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub struct RosterMember {
        pub serial: Id,
        pub weight: u32,
    }

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub struct SnapshotDeclaration {
        pub scope: RoundScope,
        pub slot: u8,
        pub member: RosterMember,
        pub commitment: Id,
    }

    /// Check already-authenticated declarations against the trusted frozen roster.
    /// A known unsalted identity can be refused. This operation cannot establish
    /// the provenance or randomness of an arbitrary 32-byte commitment.
    pub fn admitted_roster_bytes(
        scope: RoundScope,
        roster: &[RosterMember; 3],
        declarations: &[SnapshotDeclaration],
        known_unsalted: &[Id],
    ) -> Result<[u8; ROSTER_BYTES]> {
        ensure(
            declarations.len() == roster.len()
                && roster[0].serial != roster[1].serial
                && roster[0].serial != roster[2].serial
                && roster[1].serial != roster[2].serial
                && roster.iter().all(|member| (1..=4).contains(&member.weight)),
            "data-binding-roster-encoding",
        )?;
        let mut encoded = [0; ROSTER_BYTES];
        encoded[..32].copy_from_slice(&scope.issuer);
        encoded[32..64].copy_from_slice(&scope.session);
        encoded[64..68].copy_from_slice(&scope.round.to_le_bytes());
        for (index, (member, declaration)) in roster.iter().zip(declarations).enumerate() {
            let slot = (index + 1) as u8;
            ensure(declaration.scope == scope, "data-binding-mismatch")?;
            ensure(
                declaration.slot == slot && declaration.member == *member,
                "data-binding-roster-encoding",
            )?;
            ensure(
                !known_unsalted.contains(&declaration.commitment),
                "unsalted-partition-digest",
            )?;
            let offset = 68 + index * 69;
            encoded[offset] = slot;
            encoded[offset + 1..offset + 33].copy_from_slice(&member.serial);
            encoded[offset + 33..offset + 37].copy_from_slice(&member.weight.to_le_bytes());
            encoded[offset + 37..offset + 69].copy_from_slice(&declaration.commitment);
        }
        Ok(encoded)
    }

    pub fn roster_snapshot_root(bytes: &[u8; ROSTER_BYTES]) -> Id {
        let mut hash = Sha256::new();
        hash.update(ROSTER_DOMAIN);
        hash.update(bytes);
        hash.finalize().into()
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use crate::ContractError;
        use crate::aggregation::{hex, unhex};

        fn id(value: &str) -> Id {
            unhex(value).unwrap().try_into().unwrap()
        }

        // Public, synthetic S02 vector at 1f05a0812da317ec74ec2f80a9d24059a62512bb.
        fn vector() -> (RoundScope, [RosterMember; 3], [SnapshotDeclaration; 3]) {
            let scope = RoundScope {
                issuer: [4; 32],
                session: [5; 32],
                round: 7,
            };
            let roster = std::array::from_fn(|i| RosterMember {
                serial: [(i + 1) as u8; 32],
                weight: [1, 2, 1][i],
            });
            let commitments = [
                "696cd5519fecc6bf9b4d445e6fc45f1a4776e8c8c2d215668ba8f71ad540f0b4",
                "b54e3ee4c8653eaa5f141684954c200233c03eccfa309342801c11c0b82198f0",
                "975e01929321346553a361351bdd1a53206b7f254c18fa31e63c19d06c7e7521",
            ];
            let declarations = std::array::from_fn(|i| SnapshotDeclaration {
                scope,
                slot: (i + 1) as u8,
                member: roster[i],
                commitment: id(commitments[i]),
            });
            (scope, roster, declarations)
        }

        #[test]
        fn roster_matches_independent_s02_vector() {
            let (scope, roster, declarations) = vector();
            let bytes = admitted_roster_bytes(scope, &roster, &declarations, &[]).unwrap();
            assert_eq!(bytes.len(), 275);
            assert_eq!(&bytes[64..68], &7_u32.to_le_bytes());
            assert_eq!(
                hex(&roster_snapshot_root(&bytes)),
                "c0eeb6628e2a2dc85f09ae49e25273b8c59afdd10f61e1cbb816b47ac31fffb4"
            );
        }

        #[test]
        fn incorrect_scope_roster_and_known_unsalted_inputs_fail() {
            let (scope, roster, declarations) = vector();
            let mut changed = declarations;
            changed[1].scope.round += 1;
            assert_eq!(
                admitted_roster_bytes(scope, &roster, &changed, &[]),
                Err(ContractError("data-binding-mismatch"))
            );
            changed[1].scope = scope;
            changed[1].scope.session = [8; 32];
            assert_eq!(
                admitted_roster_bytes(scope, &roster, &changed, &[]),
                Err(ContractError("data-binding-mismatch"))
            );
            let mut wrong_weight = declarations;
            wrong_weight[1].member.weight = 1;
            let mut wrong_serial = declarations;
            wrong_serial[1].member.serial = [9; 32];
            let mut reordered = declarations;
            reordered.swap(0, 1);
            for proposed in [
                &declarations[..2],
                &wrong_weight[..],
                &wrong_serial[..],
                &reordered[..],
            ] {
                assert_eq!(
                    admitted_roster_bytes(scope, &roster, proposed, &[]),
                    Err(ContractError("data-binding-roster-encoding"))
                );
            }
            let duplicate = [roster[0], roster[0], roster[2]];
            assert_eq!(
                admitted_roster_bytes(scope, &duplicate, &declarations, &[]),
                Err(ContractError("data-binding-roster-encoding"))
            );
            assert_eq!(
                admitted_roster_bytes(scope, &roster, &declarations, &[declarations[0].commitment]),
                Err(ContractError("unsalted-partition-digest"))
            );
        }

        #[test]
        fn exact_schema_dag_and_policy_are_fixed_at_genesis() {
            let schema = br#"{"fields":["id","entity","org","time","value","label","unit","split"],"integers":"time[0,1000]; value,label[-32,32]","raw_unit":"cm","version":"raw-row-1"}"#;
            let dag = concat!(
                r#"[{"id":"2ad582c247b19ba6f215932224457ca5705daac4bc1449880a639e2749a933a3","op":"validate","parameters":{"schema":{"fields":["id","entity","org","time","value","label","unit","split"],"integers":"time[0,1000]; value,label[-32,32]","raw_unit":"cm","version":"raw-row-1"}},"parent":"raw-partitions","version":"raw-row-1"},"#,
                r#"{"id":"47b3956db87a31c6fc1a5dccada047e0fc6cc7b09883af9bb587aac715677c7d","op":"units","parameters":{"factor":10,"from":"cm","to":"mm"},"parent":"2ad582c247b19ba6f215932224457ca5705daac4bc1449880a639e2749a933a3","version":"exact-cm-mm-v1"},"#,
                r#"{"id":"390b8204ebbc77e61e7b2c25a0bec5f220c57f3f87ee9741950c484e56088461","op":"split","parameters":{"cutoff":10,"holdout":["synthetic:p3"]},"parent":"47b3956db87a31c6fc1a5dccada047e0fc6cc7b09883af9bb587aac715677c7d","version":"entity-time-1"}]"#,
            );
            let policy = id("89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7");
            let genesis = FixedDataBinding::from_admitted(schema, dag.as_bytes(), policy);
            assert_eq!(
                hex(&genesis.schema),
                "68dd30c07285e134363fd87d071cfe6901af5644e26d2855ef2dd598f0fc32d0"
            );
            assert_eq!(
                hex(&genesis.preprocessing),
                "390e814e6253c70becd0fc3c8f807f659acb77ba27dfc4fd246d9fdb87166e33"
            );
            genesis.verify_genesis(&genesis).unwrap();
            let padded_schema = [&schema[..], b" "].concat();
            for changed in [
                FixedDataBinding::from_admitted(&padded_schema, dag.as_bytes(), policy),
                FixedDataBinding::from_admitted(schema, b"[]", policy),
                FixedDataBinding::from_admitted(schema, dag.as_bytes(), [0; 32]),
            ] {
                assert_eq!(
                    changed.verify_genesis(&genesis),
                    Err(ContractError("data-binding-mismatch"))
                );
            }
        }
    }
}
