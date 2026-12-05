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
mod durable_tests;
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
    Submission, VerifiedAdmission, fault_point, observation_class, verify_authority_chain,
    verify_event_chain,
};
pub use receipt::{
    RECEIPT_VERSION, Receipt, TrustAnchors, export_receipt, unhex, verify_chain, verify_receipt,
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
