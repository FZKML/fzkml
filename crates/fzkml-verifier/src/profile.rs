//! Pinned pilot-a1 profile (OS-01). A context, fixture or credential that does not
//! match is rejected with `unsupported-profile` before any key lookup or proof.
use crate::proof::relation_id;
use crate::{Context, ContractError, Credential, Id, Result, ensure};
use alloc::borrow::ToOwned;
use alloc::boxed::Box;
use alloc::string::String;
use alloc::vec::Vec;
use once_cell::race::OnceBox;
use serde_json::Value;
use sha2::{Digest, Sha256};

/// Exact bytes of `specs/profiles/pilot-a1.json`; their SHA-256 is the profile digest.
pub const PILOT_A1: &str = include_str!("../../../specs/profiles/pilot-a1.json");
pub const PILOT_A1_REGISTRY_ID: &str = "protected-aggregation-v1-candidate";

const UNSUPPORTED: ContractError = ContractError("unsupported-profile");

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Profile {
    pub digest: Id,
    pub registry_profile: String,
    pub relation_id: Id,
    pub training_clients: usize,
    pub recipients: usize,
    pub threshold: usize,
    pub max_colluding_recipients: u32,
    pub max_unavailable_recipients: u32,
    pub max_contributions_per_entity: u32,
    pub features: u32,
    pub optimizer: String,
    pub encoding: String,
    pub value_kind: String,
    pub local_steps: u32,
    pub input_range: (i64, i64),
    pub weight_range: (u32, u32),
    pub version: u32,
    pub state_version: u32,
}

fn field<'a>(value: &'a Value, pointer: &str) -> Result<&'a Value> {
    value.pointer(pointer).ok_or(UNSUPPORTED)
}
fn text(value: &Value, pointer: &str) -> Result<String> {
    Ok(field(value, pointer)?
        .as_str()
        .ok_or(UNSUPPORTED)?
        .to_owned())
}
fn number(value: &Value, pointer: &str) -> Result<u32> {
    let n = field(value, pointer)?.as_u64().ok_or(UNSUPPORTED)?;
    u32::try_from(n).map_err(|_| UNSUPPORTED)
}
fn range(value: &Value, pointer: &str) -> Result<(i64, i64)> {
    let pair = field(value, pointer)?.as_array().ok_or(UNSUPPORTED)?;
    ensure(pair.len() == 2, "unsupported-profile")?;
    let low = pair[0].as_i64().ok_or(UNSUPPORTED)?;
    let high = pair[1].as_i64().ok_or(UNSUPPORTED)?;
    ensure(low <= high, "unsupported-profile")?;
    Ok((low, high))
}
pub fn hex_id(text: &str) -> Result<Id> {
    ensure(
        text.len() == 64
            && text
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
        "unsupported-profile",
    )?;
    let mut out = [0u8; 32];
    for (i, byte) in out.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[2 * i..2 * i + 2], 16).map_err(|_| UNSUPPORTED)?;
    }
    Ok(out)
}
pub fn hex(id: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    id.iter()
        .flat_map(|b| [DIGITS[(b >> 4) as usize], DIGITS[(b & 15) as usize]])
        .map(char::from)
        .collect()
}

impl Profile {
    /// SHA-256 of the pinned profile file compiled into this build.
    pub fn pinned_digest() -> Id {
        static DIGEST: OnceBox<Id> = OnceBox::new();
        *DIGEST.get_or_init(|| Box::new(Sha256::digest(PILOT_A1.as_bytes()).into()))
    }
    pub fn pilot_a1() -> Result<Self> {
        Self::load(PILOT_A1.as_bytes())
    }
    /// Accepts only the exact pinned bytes; any other file is `unsupported-profile`.
    pub fn load(bytes: &[u8]) -> Result<Self> {
        let digest: Id = Sha256::digest(bytes).into();
        ensure(digest == Self::pinned_digest(), "unsupported-profile")?;
        let value: Value = serde_json::from_slice(bytes).map_err(|_| UNSUPPORTED)?;
        let input_range = range(&value, "/computation/input_range")?;
        let weights = range(&value, "/computation/weight_range")?;
        let profile = Self {
            digest,
            registry_profile: text(&value, "/registry_profile")?,
            relation_id: hex_id(&text(&value, "/relation/relation_id")?)?,
            training_clients: number(&value, "/roles/training_clients")? as usize,
            recipients: number(&value, "/roles/aggregation_recipients")? as usize,
            threshold: number(&value, "/roles/release_threshold")? as usize,
            max_colluding_recipients: number(&value, "/roles/max_colluding_recipients")?,
            max_unavailable_recipients: number(&value, "/roles/max_unavailable_recipients")?,
            max_contributions_per_entity: number(&value, "/roles/max_contributions_per_entity")?,
            features: number(&value, "/computation/features")?,
            optimizer: text(&value, "/computation/optimizer")?,
            encoding: text(&value, "/computation/encoding")?,
            value_kind: text(&value, "/computation/value_kind")?,
            local_steps: number(&value, "/computation/local_steps")?,
            input_range,
            weight_range: (
                u32::try_from(weights.0).map_err(|_| UNSUPPORTED)?,
                u32::try_from(weights.1).map_err(|_| UNSUPPORTED)?,
            ),
            version: number(&value, "/computation/context_version")?,
            state_version: number(&value, "/computation/state_version")?,
        };
        // The compiled relation and fixed array sizes must describe the same profile.
        ensure(
            profile.registry_profile == PILOT_A1_REGISTRY_ID
                && profile.relation_id == relation_id()?
                && profile.version == crate::CONTEXT_VERSION
                && profile.state_version == crate::STATE_VERSION
                && profile.training_clients == 3
                && profile.recipients == 3
                && profile.threshold == 2,
            "unsupported-profile",
        )?;
        Ok(profile)
    }

    /// Checks everything `Context` holds against the profile. Pure; touches no key or proof.
    /// It also binds the v2 identifiers: the context must name this profile's digest and
    /// relation, and pass `Context::validate` (key epoch, expiry, parent range and parent
    /// release), so this one call is the complete OS-01 gate for a v2 context.
    pub fn check(&self, context: &Context) -> Result<()> {
        let parent = &context.parent;
        ensure(
            context.version == self.version
                && parent.version == self.state_version
                && context.clients.len() == self.training_clients
                && context.weights.len() == self.training_clients
                && context.recipients.len() == self.recipients
                && context.dimensions == self.features
                && context.encoding == self.encoding
                && context.max_corrupt_recipients == self.max_colluding_recipients
                && context.max_unavailable_recipients == self.max_unavailable_recipients
                && context.max_contributions_per_entity == self.max_contributions_per_entity
                && parent.optimizer == self.optimizer
                && parent.value_kind == self.value_kind
                && parent.local_steps == self.local_steps
                && parent.momentum.is_none()
                && parent.error_feedback.is_none()
                && (self.input_range.0..=self.input_range.1).contains(&parent.model)
                && context
                    .weights
                    .iter()
                    .all(|w| (self.weight_range.0..=self.weight_range.1).contains(w)),
            "unsupported-profile",
        )?;
        let mut keys = context.recipients.to_vec();
        keys.push(context.issuer);
        keys.push(context.authority);
        for (i, key) in keys.iter().enumerate() {
            ensure(!keys[..i].contains(key), "unsupported-profile")?;
        }
        ensure(context.profile_digest == self.digest, "unsupported-profile")?;
        ensure(context.relation_id == self.relation_id, "relation-mismatch")?;
        context.validate()
    }

    /// Credential-time role-key check: a client key is no recipient, issuer or authority key.
    pub fn check_credential(&self, context: &Context, credential: &Credential) -> Result<()> {
        self.check_client_key(context, credential.public_key)
    }

    /// The same rule for a bare client key (a run's `hello`, before any credential is
    /// shown): the context passes `check` and the key is no recipient, issuer or
    /// authority key.
    pub fn check_client_key(&self, context: &Context, key: [u8; 32]) -> Result<()> {
        self.check(context)?;
        ensure(
            !context.recipients.contains(&key) && key != context.issuer && key != context.authority,
            "unsupported-profile",
        )
    }

    /// Structural gate for untrusted context JSON: wrong role counts or feature counts
    /// are `unsupported-profile`, not a decoding error, and are rejected before parsing.
    pub fn context_from_json(&self, bytes: &[u8]) -> Result<Context> {
        let value: Value = serde_json::from_slice(bytes).map_err(|_| UNSUPPORTED)?;
        let count = |name: &str| value.get(name).and_then(Value::as_array).map(Vec::len);
        ensure(
            count("clients") == Some(self.training_clients)
                && count("weights") == Some(self.training_clients)
                && count("recipients") == Some(self.recipients)
                && value.get("dimensions").and_then(Value::as_u64)
                    == Some(u64::from(self.features)),
            "unsupported-profile",
        )?;
        let context: Context = serde_json::from_value(value).map_err(|_| UNSUPPORTED)?;
        self.check(&context)?;
        context.validate()?;
        Ok(context)
    }
}
