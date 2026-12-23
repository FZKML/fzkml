//! Candidate Context/State v3 identities (#193, #45, #220). NOT ACTIVATED: nothing in the
//! prover, verifier, ledger, receipt or key setup accepts these types, and `Context` and
//! `State` stay version 2. Design: `docs/CONTEXT-STATE-V3-CANDIDATE.md`.
use super::binding_v3::{
    FixedDataBinding, RosterMember, RoundScope, SnapshotDeclaration, admitted_roster_bytes,
    roster_snapshot_root,
};
use super::{Context, FIRST_V2_KEY_EPOCH, Id, Parameters, Profile, Result, State, ensure, hash};
use serde::{Deserialize, Serialize};

pub const VERSION: u32 = 3;
/// Epochs 1 and 2 are v1, 3 and 4 are v2. Reserved here, not registered anywhere.
pub const FIRST_V3_KEY_EPOCH: u32 = 5;
/// "No round has contributed data yet": the snapshot of a sequence-0 state. A skip keeps the
/// parent's snapshot, so this value can also occur later and never means "first round".
pub const NO_SNAPSHOT: Id = [0; 32];

/// `hash("protected-relation-v3", text of specs/aggregation-v3-candidate.json)`.
pub fn candidate_relation_id() -> Result<Id> {
    hash(
        "protected-relation-v3",
        &include_str!("../../../../specs/aggregation-v3-candidate.json"),
    )
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StateV3 {
    pub version: u32,
    pub sequence: u32,
    pub model_id: String,
    pub model_version: String,
    pub model: i64,
    pub optimizer: String,
    /// Always `null` here, but never absent: a shorter spelling of a state is refused.
    #[serde(deserialize_with = "Option::deserialize")]
    pub momentum: Option<Vec<i64>>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub error_feedback: Option<Vec<i64>>,
    /// SHA-256 of the admitted canonical schema bytes (new in v3).
    pub schema: Id,
    pub preprocessing: Id,
    pub initialization: Id,
    pub local_steps: u32,
    pub policy: Id,
    /// `client_snapshot_root` of the last round that released a state; see `check_child`.
    pub snapshot: Id,
    pub value_kind: String,
}
impl StateV3 {
    /// The same state without the v3 field, so that the v2 rules apply unchanged.
    fn v2_part(&self) -> State {
        State {
            version: super::STATE_VERSION,
            sequence: self.sequence,
            model_id: self.model_id.clone(),
            model_version: self.model_version.clone(),
            model: self.model,
            optimizer: self.optimizer.clone(),
            momentum: self.momentum.clone(),
            error_feedback: self.error_feedback.clone(),
            preprocessing: self.preprocessing,
            initialization: self.initialization,
            local_steps: self.local_steps,
            policy: self.policy,
            snapshot: self.snapshot,
            value_kind: self.value_kind.clone(),
        }
    }
    pub fn validate(&self) -> Result<()> {
        ensure(self.version == VERSION, "unsupported-complete-state")?;
        self.v2_part().validate()?;
        ensure(
            self.sequence != 0 || self.snapshot == NO_SNAPSHOT,
            "data-binding-mismatch",
        )?;
        ensure(
            ![self.schema, self.preprocessing, self.policy].contains(&[0; 32]),
            "data-binding-missing",
        )
    }
    pub fn id(&self) -> Result<Id> {
        self.validate()?;
        hash("complete-state-v3", self)
    }
    /// The state that a release with snapshot root `root` accepts: next sequence, the root
    /// as lineage, every other field unchanged.
    pub fn released_child(&self, model: i64, root: Id) -> Result<Self> {
        ensure(root != NO_SNAPSHOT, "data-binding-missing")?;
        let child = Self {
            sequence: self.sequence + 1,
            model,
            snapshot: root,
            ..self.clone()
        };
        child.validate()?;
        Ok(child)
    }
    /// The successor of an aborted and skipped round: only the sequence changes.
    pub fn skipped_child(&self) -> Result<Self> {
        let child = Self {
            sequence: self.sequence + 1,
            ..self.clone()
        };
        child.validate()?;
        Ok(child)
    }
    /// What a ledger has to check between two states, since a state alone cannot show it:
    /// `released_root` is the round's root, or `None` when the round was skipped.
    pub fn check_child(&self, child: &Self, released_root: Option<Id>) -> Result<()> {
        self.validate()?;
        child.validate()?;
        let expected = match released_root {
            Some(root) => self.released_child(child.model, root)?,
            None => self.skipped_child()?,
        };
        ensure(*child == expected, "data-binding-mismatch")
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContextV3 {
    pub version: u32,
    pub profile_digest: Id,
    pub relation_id: Id,
    pub key_epoch: u32,
    pub session: Id,
    pub round: u32,
    pub parent: StateV3,
    pub clients: [Id; 3],
    pub weights: [u32; 3],
    /// Root of the three authenticated hiding snapshot commitments (new in v3).
    pub client_snapshot_root: Id,
    pub recipients: [[u8; 32]; 3],
    pub recipient_encryption_keys: [[u8; 32]; 3],
    pub issuer: [u8; 32],
    pub authority: [u8; 32],
    pub proof_key: Id,
    pub dimensions: u32,
    pub encoding: String,
    pub max_corrupt_recipients: u32,
    pub max_unavailable_recipients: u32,
    pub max_contributions_per_entity: u32,
    #[serde(deserialize_with = "Option::deserialize")]
    pub supersedes: Option<Id>,
    /// Release ID of the earlier released round that this round corrects (new in v3). It may
    /// be set together with `supersedes`, which names a skipped reservation instead.
    #[serde(deserialize_with = "Option::deserialize")]
    pub corrects: Option<Id>,
    pub expires_at: u64,
    #[serde(deserialize_with = "Option::deserialize")]
    pub parent_release: Option<Id>,
}
impl ContextV3 {
    /// The v2 rules applied to the shared fields. The profile, relation and epoch are
    /// checked against v3 values in `validate`; the v2 ones only satisfy the v2 checks.
    fn v2_part(&self) -> Result<Context> {
        Ok(Context {
            version: super::CONTEXT_VERSION,
            profile_digest: Profile::pinned_digest(),
            relation_id: Parameters::relation_id()?,
            key_epoch: FIRST_V2_KEY_EPOCH,
            session: self.session,
            round: self.round,
            parent: self.parent.v2_part(),
            clients: self.clients,
            weights: self.weights,
            recipients: self.recipients,
            recipient_encryption_keys: self.recipient_encryption_keys,
            issuer: self.issuer,
            authority: self.authority,
            proof_key: self.proof_key,
            dimensions: self.dimensions,
            encoding: self.encoding.clone(),
            max_corrupt_recipients: self.max_corrupt_recipients,
            max_unavailable_recipients: self.max_unavailable_recipients,
            max_contributions_per_entity: self.max_contributions_per_entity,
            supersedes: self.supersedes,
            expires_at: self.expires_at,
            parent_release: self.parent_release,
        })
    }
    /// `profile` is the digest of the admitted v3 profile. The pinned v2 profile names
    /// relation v2, so it is never a v3 profile; no v3 profile exists yet.
    pub fn validate(&self, profile: Id) -> Result<()> {
        ensure(self.version == VERSION, "unsupported-aggregation-model")?;
        self.parent.validate()?;
        ensure(
            self.profile_digest == profile && profile != Profile::pinned_digest(),
            "unsupported-profile",
        )?;
        ensure(
            self.relation_id == candidate_relation_id()?,
            "relation-mismatch",
        )?;
        ensure(self.key_epoch >= FIRST_V3_KEY_EPOCH, "key-epoch-mismatch")?;
        self.v2_part()?.validate()?;
        ensure(
            self.client_snapshot_root != NO_SNAPSHOT,
            "data-binding-missing",
        )?;
        ensure(
            self.corrects.is_none()
                || (self.corrects != self.supersedes && self.parent.sequence > 0),
            "supersedes-lineage-mismatch",
        )
    }
    pub fn id(&self, profile: Id) -> Result<Id> {
        self.validate(profile)?;
        hash("aggregation-context-v3", self)
    }
    /// Compare the bound data identities with the genesis binding and with this round's
    /// authenticated declarations. Digests bind representations, not truth.
    pub fn verify_data_binding(
        &self,
        genesis: &FixedDataBinding,
        declarations: &[SnapshotDeclaration],
        known_unsalted: &[Id],
    ) -> Result<()> {
        FixedDataBinding {
            schema: self.parent.schema,
            preprocessing: self.parent.preprocessing,
            policy: self.parent.policy,
        }
        .verify_genesis(genesis)?;
        let scope = RoundScope {
            issuer: self.issuer,
            session: self.session,
            round: self.round,
        };
        let roster = std::array::from_fn(|i| RosterMember {
            serial: self.clients[i],
            weight: self.weights[i],
        });
        let bytes = admitted_roster_bytes(scope, &roster, declarations, known_unsalted)?;
        ensure(
            roster_snapshot_root(&bytes) == self.client_snapshot_root,
            "data-binding-mismatch",
        )
    }
    /// The state this round releases at `model`.
    pub fn child(&self, model: i64) -> Result<StateV3> {
        self.parent.released_child(model, self.client_snapshot_root)
    }
}
