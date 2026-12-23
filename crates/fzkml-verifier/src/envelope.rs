//! Contribution envelope v1 and its stateless verifier (OS-02, `specs/contribution-envelope-v1.json`).
//!
//! The envelope wraps one `Contribution` with the profile, relation, key and parent it
//! claims. Since Context/State v2 (OS-27, #215) profile digest, relation ID and
//! `key_epoch` are also fields of the proved context, so the envelope's copies must equal
//! the round context's and a proof made under another context fails verification. The
//! verifier holds no state: the same inputs give the same output bytes.
use crate::profile::{hex, hex_id};
use crate::{
    Context, ContractError, Contribution, Id, KeyRegistry, KeySource, Profile, Result, ensure,
};
use alloc::string::String;
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const ENVELOPE_VERSION: u64 = 1;
/// Same bound as a durable ledger record (`durable.rs`).
pub const MAX_ENVELOPE_BYTES: usize = 65_536;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Envelope {
    pub envelope_version: u64,
    /// Registry profile ID, e.g. `protected-aggregation-v1-candidate`.
    pub profile_id: String,
    pub profile_sha256: String,
    pub relation_id: String,
    pub proof_key: String,
    pub key_epoch: u32,
    /// Parent complete-state ID the client trained on.
    pub parent: String,
    pub context_id: String,
    pub contribution: Contribution,
}

/// Trusted round expectation (from the run manifest), not from the client.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Round {
    pub round_version: u32,
    pub key_epoch: u32,
    pub context: Context,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Accepted {
    pub accepted: bool,
    pub profile_sha256: String,
    pub relation_id: String,
    pub proof_key: String,
    pub key_epoch: u32,
    pub context_id: String,
    pub parent: String,
    pub serial: String,
    pub contribution_body: String,
}

impl Envelope {
    pub fn new(
        profile: &Profile,
        key_epoch: u32,
        context: &Context,
        c: Contribution,
    ) -> Result<Self> {
        Ok(Self {
            envelope_version: ENVELOPE_VERSION,
            profile_id: profile.registry_profile.clone(),
            profile_sha256: hex(&profile.digest),
            relation_id: hex(&profile.relation_id),
            proof_key: hex(&context.proof_key),
            key_epoch,
            parent: hex(&context.parent.id()?),
            context_id: hex(&context.id()?),
            contribution: c,
        })
    }
    /// Strict decoding: size, then JSON with no trailing bytes, then version, then fields
    /// (missing, unknown, repeated or mistyped).
    pub fn decode(bytes: &[u8]) -> Result<Self> {
        ensure(bytes.len() <= MAX_ENVELOPE_BYTES, "envelope-oversized")?;
        let mut stream = serde_json::Deserializer::from_slice(bytes).into_iter::<Value>();
        let value = match stream.next() {
            Some(Ok(value)) => value,
            _ => return Err(ContractError("envelope-encoding")),
        };
        let end = stream.byte_offset();
        ensure(
            bytes[end..].iter().all(u8::is_ascii_whitespace),
            "envelope-trailing-bytes",
        )?;
        ensure(value.is_object(), "envelope-encoding")?;
        ensure(
            value.get("envelope_version").and_then(Value::as_u64) == Some(ENVELOPE_VERSION),
            "envelope-version",
        )?;
        // Fields are decoded from the bytes, not from `value`: a `Value` map keeps only
        // the last of two equal keys, so another parser keeping the first would read a
        // different envelope. Decoding into the derived structs refuses a repeated key
        // at every level (#35, noncanonical encodings).
        serde_json::from_slice(&bytes[..end]).map_err(|_| ContractError("envelope-encoding"))
    }
}

fn id_field(text: &str, code: &'static str) -> Result<Id> {
    hex_id(text).map_err(|_| ContractError(code))
}

/// Verifies one envelope against a pinned profile, a local key registry and a trusted
/// round. Order: envelope encoding → profile → round → key → parent → context → contribution.
pub fn verify_envelope(
    profile_bytes: &[u8],
    keys: &(impl KeySource + ?Sized),
    round_bytes: &[u8],
    envelope_bytes: &[u8],
) -> Result<Accepted> {
    let envelope = Envelope::decode(envelope_bytes)?;
    let profile = Profile::load(profile_bytes)?;
    ensure(
        envelope.profile_id == profile.registry_profile
            && envelope.profile_sha256 == hex(&profile.digest)
            && envelope.relation_id == hex(&profile.relation_id),
        "unsupported-profile",
    )?;
    let value: Value =
        serde_json::from_slice(round_bytes).map_err(|_| ContractError("unsupported-profile"))?;
    ensure(
        value.get("round_version").and_then(Value::as_u64) == Some(1),
        "unsupported-profile",
    )?;
    // Decoded again from the bytes, not from `value`: a `Value` map keeps only the last
    // of two equal keys, so the trusted round file would be read differently by a parser
    // keeping the first. The derived structs refuse a repeated key at every level, before
    // the profile reads the context (#191).
    let round: Round =
        serde_json::from_slice(round_bytes).map_err(|_| ContractError("unsupported-profile"))?;
    let context = profile.context_from_json(
        &serde_json::to_vec(
            value
                .get("context")
                .ok_or(ContractError("unsupported-profile"))?,
        )
        .map_err(|_| ContractError("unsupported-profile"))?,
    )?;
    ensure(round.context == context, "unsupported-profile")?;
    // The round file's epoch is the one its v2 context binds.
    ensure(round.key_epoch == context.key_epoch, "unsupported-profile")?;
    // Wrong-key codes come from the registry (OS-03), before any context comparison.
    ensure(envelope.key_epoch == round.key_epoch, "key-epoch-mismatch")?;
    let proof_key = id_field(&envelope.proof_key, "envelope-encoding")?;
    let registry = KeyRegistry::from_slice(&keys.registry()?)?;
    let verifier = registry.resolve_from(keys, proof_key, profile.relation_id, round.key_epoch)?;
    ensure(proof_key == context.proof_key, "key-epoch-mismatch")?;
    let parent = id_field(&envelope.parent, "envelope-encoding")?;
    ensure(parent == context.parent.id()?, "stale-parent")?;
    let context_id = id_field(&envelope.context_id, "envelope-encoding")?;
    ensure(
        context_id == context.id()? && envelope.contribution.context == context_id,
        "envelope-context-mismatch",
    )?;
    verifier.validate_contribution(&context, &envelope.contribution)?;
    Ok(Accepted {
        accepted: true,
        profile_sha256: envelope.profile_sha256,
        relation_id: envelope.relation_id,
        proof_key: envelope.proof_key,
        key_epoch: envelope.key_epoch,
        context_id: envelope.context_id,
        parent: envelope.parent,
        serial: hex(&envelope.contribution.credential.serial),
        contribution_body: hex(&envelope.contribution.body()?),
    })
}
