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
pub mod context_v3;
#[cfg(test)]
mod context_v3_tests;
#[cfg(test)]
mod continuation_tests;
mod crypto;
mod demo;
mod durable;
mod envelope;
pub use envelope::{
    Accepted, ENVELOPE_VERSION, Envelope, MAX_ENVELOPE_BYTES, Round, verify_envelope,
};
mod keys;
pub use keys::{
    GROTH16_BACKEND, KeyFiles, KeyHeader, KeyKind, KeyRecord, KeyRegistry, KeyStatus, SetupRecord,
    Verifier, setup_epoch,
};
mod profile;
pub use demo::{DemoReport, demo};
pub use profile::{PILOT_A1, Profile, hex};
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
pub use roles::{AggregateShare, Availability, Client, Credential, Packet, Permit, Recipient};
pub use wire::{
    PACKET_FORMAT, PACKET_FRAME_BYTES, PACKET_FRAME_LIMIT, PACKET_PLAINTEXT_BYTES,
    RecipientEncryptionKey, SealedPacket,
};

use crate::ContractError;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::sync::OnceLock;

pub type Id = [u8; 32];
pub(crate) type Result<T> = std::result::Result<T, ContractError>;
pub(crate) fn ensure(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(ContractError(code)) }
}
pub(crate) fn encoded<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    serde_json::to_vec(value).map_err(|_| ContractError("canonical-json"))
}
pub fn hash<T: Serialize>(domain: &str, value: &T) -> Result<Id> {
    let mut h = Sha256::new();
    h.update(domain.as_bytes());
    h.update([0]);
    h.update(encoded(value)?);
    Ok(h.finalize().into())
}

/// Context and State schema version of this relation (OS-27, #215).
pub const CONTEXT_VERSION: u32 = 2;
pub const STATE_VERSION: u32 = 2;
/// First key epoch of relation v2. Epochs 1 and 2 were issued under relation v1 (the
/// OS-02 vectors), so no v2 key shares an epoch number with a v1 key.
pub const FIRST_V2_KEY_EPOCH: u32 = 3;
/// Every state that can be released is a valid parent of the next round (parent-range
/// option A of `docs/OS-27-CONTEXT-STATE-V2.md`): the circuit takes the parent in ±32.
pub const PARENT_RANGE: (i64, i64) = (-32, 32);

/// The checked-in model registry; a state names one of its rows (OS-33, #220).
pub const MODEL_REGISTRY: &str = include_str!("../../../../specs/models/model-registry-v1.json");
const CONSENT_POLICY_HISTORY: &str =
    include_str!("../../../../specs/policy/consent-policy-history.json");

/// One row of `specs/models/model-registry-v1.json` whose optimizer is registered.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RegisteredModel {
    pub model_id: String,
    pub version: String,
    pub optimizer: String,
    pub initialization: Id,
}
fn parse_registry(text: &str) -> Result<Vec<RegisteredModel>> {
    let value: serde_json::Value =
        serde_json::from_str(text).map_err(|_| ContractError("unregistered-model"))?;
    let optimizers: Vec<&str> = value["optimizers"]
        .as_array()
        .map(|a| a.iter().filter_map(|o| o["id"].as_str()).collect())
        .unwrap_or_default();
    let mut models = Vec::new();
    for row in value["models"].as_array().into_iter().flatten() {
        let field = |name: &str| row[name].as_str().map(String::from);
        if let (Some(model_id), Some(version), Some(optimizer), Some(digest)) = (
            field("model_id"),
            field("version"),
            field("optimizer"),
            field("initialization_digest"),
        ) {
            if optimizers.contains(&optimizer.as_str()) {
                let hex = digest
                    .strip_prefix("sha256:")
                    .ok_or(ContractError("unregistered-model"))?;
                models.push(RegisteredModel {
                    model_id,
                    version,
                    optimizer,
                    initialization: profile::hex_id(hex)
                        .map_err(|_| ContractError("unregistered-model"))?,
                });
            }
        }
    }
    Ok(models)
}
/// Registered models, parsed once from the embedded registry.
pub fn registered_models() -> Result<&'static [RegisteredModel]> {
    static MODELS: OnceLock<Result<Vec<RegisteredModel>>> = OnceLock::new();
    match MODELS.get_or_init(|| parse_registry(MODEL_REGISTRY)) {
        Ok(models) => Ok(models),
        Err(error) => Err(*error),
    }
}
/// Consent-policy digest of the highest pinned version in
/// `specs/policy/consent-policy-history.json` (OS-08, #196).
pub fn pilot_consent_policy_digest() -> Result<Id> {
    let value: serde_json::Value = serde_json::from_str(CONSENT_POLICY_HISTORY)
        .map_err(|_| ContractError("data-binding-encoding"))?;
    let versions = value["versions"]
        .as_object()
        .ok_or(ContractError("data-binding-encoding"))?;
    let semver = |v: &str| -> Vec<u64> { v.split('.').filter_map(|p| p.parse().ok()).collect() };
    let (_, digest) = versions
        .iter()
        .max_by_key(|(version, _)| semver(version))
        .ok_or(ContractError("data-binding-encoding"))?;
    profile::hex_id(
        digest
            .as_str()
            .ok_or(ContractError("data-binding-encoding"))?,
    )
    .map_err(|_| ContractError("data-binding-encoding"))
}
/// Preprocessing and snapshot digests declared for the public synthetic pilot-a1 fixture
/// (clients' (x, y) = (16, 16), (-8, -16), (24, 8), used unchanged). They name a public
/// fixture; real data needs the salted OS-05 commitments (`docs/DATA-BINDING.md`).
pub fn synthetic_fixture_digests() -> Result<(Id, Id)> {
    Ok((
        hash(
            "pilot-a1-synthetic-preprocessing-v1",
            &"identity: the public synthetic fixture values enter the local step unchanged",
        )?,
        hash(
            "pilot-a1-synthetic-snapshot-v1",
            &[(16i64, 16i64), (-8, -16), (24, 8)],
        )?,
    ))
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct State {
    pub version: u32,
    pub sequence: u32,
    /// Registry `model_id` (OS-33, #220).
    pub model_id: String,
    /// Registry `version` of that model; not the state-schema `version`.
    pub model_version: String,
    pub model: i64,
    pub optimizer: String,
    pub momentum: Option<Vec<i64>>,
    pub error_feedback: Option<Vec<i64>>,
    /// Preprocessing digest (OS-05, #193).
    pub preprocessing: Id,
    /// Registry `initialization_digest` of the declared initial state (OS-33).
    pub initialization: Id,
    pub local_steps: u32,
    /// Consent-policy digest (OS-05, OS-08).
    pub policy: Id,
    /// Data snapshot digest (OS-05).
    pub snapshot: Id,
    pub value_kind: String,
}
impl State {
    /// Sequence-0 state of the registered model `model_id`/`model_version` at `model`,
    /// with the given data binding.
    pub fn registered(
        model_id: &str,
        model_version: &str,
        model: i64,
        preprocessing: Id,
        policy: Id,
        snapshot: Id,
    ) -> Result<Self> {
        let row = registered_models()?
            .iter()
            .find(|m| m.model_id == model_id && m.version == model_version)
            .ok_or(ContractError("unregistered-model"))?;
        Ok(Self {
            version: STATE_VERSION,
            sequence: 0,
            model_id: row.model_id.clone(),
            model_version: row.version.clone(),
            model,
            optimizer: row.optimizer.clone(),
            momentum: None,
            error_feedback: None,
            preprocessing,
            initialization: row.initialization,
            local_steps: 1,
            policy,
            snapshot,
            value_kind: "full-state".into(),
        })
    }
    /// The registered pilot model (`pilot-a1-scalar`, version 1) at `model`, bound to the
    /// latest pinned consent policy and the synthetic fixture digests.
    pub fn new(model: i64) -> Self {
        let state = synthetic_fixture_digests().and_then(|(preprocessing, snapshot)| {
            Self::registered(
                "pilot-a1-scalar",
                "1",
                model,
                preprocessing,
                pilot_consent_policy_digest()?,
                snapshot,
            )
        });
        match state {
            Ok(state) => state,
            Err(_) => unreachable!("the embedded registry and policy history are valid"),
        }
    }
    /// The registry row this state names; its optimizer and initialization must match.
    pub fn registered_model(&self) -> Result<&'static RegisteredModel> {
        let row = registered_models()?
            .iter()
            .find(|m| m.model_id == self.model_id && m.version == self.model_version)
            .ok_or(ContractError("unregistered-model"))?;
        ensure(row.optimizer == self.optimizer, "unregistered-model")?;
        ensure(
            row.initialization == self.initialization,
            "initialization-digest-mismatch",
        )?;
        Ok(row)
    }
    pub fn validate(&self) -> Result<()> {
        ensure(
            self.version == STATE_VERSION
                && self.sequence <= 1000
                && (PARENT_RANGE.0..=PARENT_RANGE.1).contains(&self.model)
                && self.optimizer == "sgd-rne-v1"
                && self.momentum.is_none()
                && self.error_feedback.is_none()
                && self.local_steps == 1
                && self.value_kind == "full-state",
            "unsupported-complete-state",
        )?;
        self.registered_model().map(|_| ())
    }
    pub fn id(&self) -> Result<Id> {
        self.validate()?;
        hash("complete-state-v2", self)
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Context {
    pub version: u32,
    /// SHA-256 of the pinned profile file (`specs/profiles/pilot-a1.json`, OS-01).
    pub profile_digest: Id,
    /// `Parameters::relation_id()`: `hash("protected-relation-v2", spec text)`.
    pub relation_id: Id,
    /// Key epoch resolved together with `proof_key` (OS-03); at least 3 in v2.
    pub key_epoch: u32,
    pub session: Id,
    pub round: u32,
    pub parent: State,
    pub clients: [Id; 3],
    pub weights: [u32; 3],
    pub recipients: [[u8; 32]; 3],
    /// X25519 public keys, one per recipient, each certified by that recipient's Ed25519
    /// key (OS-28, #216). Bound here; packet encryption to them is OS-28's change.
    pub recipient_encryption_keys: [[u8; 32]; 3],
    pub issuer: [u8; 32],
    pub authority: [u8; 32],
    pub proof_key: Id,
    pub dimensions: u32,
    pub encoding: String,
    pub max_corrupt_recipients: u32,
    pub max_unavailable_recipients: u32,
    pub max_contributions_per_entity: u32,
    /// Release ID of an aborted disclosure reservation this round continues from (OS-07).
    #[serde(deserialize_with = "Option::deserialize")]
    pub supersedes: Option<Id>,
    /// UNIX seconds; the authority refuses admission after it.
    pub expires_at: u64,
    /// Release ID that produced `parent`; `None` only for a sequence-0 parent.
    #[serde(deserialize_with = "Option::deserialize")]
    pub parent_release: Option<Id>,
}
impl Context {
    pub fn validate(&self) -> Result<()> {
        ensure(
            self.version == CONTEXT_VERSION,
            "unsupported-aggregation-model",
        )?;
        self.parent.validate()?;
        ensure(
            self.profile_digest == Profile::pinned_digest(),
            "unsupported-profile",
        )?;
        ensure(
            self.relation_id == Parameters::relation_id()?,
            "relation-mismatch",
        )?;
        ensure(self.key_epoch >= FIRST_V2_KEY_EPOCH, "key-epoch-mismatch")?;
        ensure(
            self.round < 1000
                && self.round == self.parent.sequence
                && (PARENT_RANGE.0..=PARENT_RANGE.1).contains(&self.parent.model)
                && self.dimensions == 1
                && self.encoding == "dense-rne-offset80-v1"
                && self.max_corrupt_recipients <= 1
                && self.max_unavailable_recipients <= 1
                && self.max_contributions_per_entity == 1
                && self.expires_at > 0
                && self.weights.iter().all(|w| (1..=4).contains(w)),
            "unsupported-aggregation-model",
        )?;
        ensure(
            self.parent_release.is_none() == (self.parent.sequence == 0),
            "parent-release-mismatch",
        )?;
        ensure(
            self.clients[0] < self.clients[1] && self.clients[1] < self.clients[2],
            "canonical-roster",
        )?;
        let distinct =
            |keys: &[[u8; 32]; 3]| keys[0] != keys[1] && keys[0] != keys[2] && keys[1] != keys[2];
        ensure(
            distinct(&self.recipients)
                && distinct(&self.recipient_encryption_keys)
                && !self.recipient_encryption_keys.contains(&[0; 32]),
            "recipient-identity-duplicates",
        )
    }
    pub fn id(&self) -> Result<Id> {
        self.validate()?;
        hash("aggregation-context-v2", self)
    }
    pub fn index(&self, serial: Id) -> Result<usize> {
        self.clients
            .iter()
            .position(|x| *x == serial)
            .ok_or(ContractError("uninvited-credential"))
    }
}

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

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Contribution {
    pub context: Id,
    pub credential: Credential,
    pub weight: u32,
    pub output: Vec<u8>,
    pub coefficient: Vec<u8>,
    pub data: Vec<u8>,
    pub child_state: Id,
    pub proof: Vec<u8>,
    pub signature: Vec<u8>,
}
impl Contribution {
    pub fn nullifier(&self, context: &Context) -> Result<Id> {
        hash(
            "admission-nullifier-v1",
            &(
                context.session,
                context.round,
                context.issuer,
                self.credential.serial,
            ),
        )
    }
    pub fn body(&self) -> Result<Id> {
        hash(
            "signed-contribution-v1",
            &(
                self.context,
                &self.credential,
                self.weight,
                &self.output,
                &self.coefficient,
                &self.data,
                self.child_state,
                &self.proof,
            ),
        )
    }
    pub fn child(&self, context: &Context) -> Result<Id> {
        hash(
            "complete-client-child-v1",
            &(
                context.parent.id()?,
                self.context,
                &self.output,
                context.parent.local_steps,
                &context.parent.optimizer,
                &context.parent.momentum,
                &context.parent.error_feedback,
                context.parent.preprocessing,
                context.parent.initialization,
                context.parent.policy,
                "full-state",
            ),
        )
    }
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

    use super::{Id, Result, encoded, ensure};
    use crate::ContractError;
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

        /// [`Self::from_admitted`] for bytes that are not yet known to be canonical.
        /// `State.schema` hashes the exact bytes, while S02's `schema_digest` hashes the
        /// parsed value, so both name one schema only if other spellings are refused.
        /// ASCII without escapes is a subset of `data_lineage.canonical`.
        pub fn admit(schema: &[u8], dag: &[u8], policy: Id) -> Result<Self> {
            for bytes in [schema, dag] {
                let value: serde_json::Value = serde_json::from_slice(bytes)
                    .map_err(|_| ContractError("data-binding-encoding"))?;
                ensure(
                    bytes.is_ascii() && encoded(&value)? == bytes,
                    "data-binding-encoding",
                )?;
            }
            Ok(Self::from_admitted(schema, dag, policy))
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
