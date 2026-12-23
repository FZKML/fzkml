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
use core::fmt;
use serde::de::{DeserializeSeed, Deserializer, Error, MapAccess, SeqAccess, Visitor};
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
        let mut stream = serde_json::Deserializer::from_slice(bytes).into_iter::<Outline>();
        let outline = match stream.next() {
            Some(Ok(outline)) => outline,
            _ => return Err(ContractError("envelope-encoding")),
        };
        let end = stream.byte_offset();
        ensure(
            bytes[end..].iter().all(u8::is_ascii_whitespace),
            "envelope-trailing-bytes",
        )?;
        let Outline::Object { version } = outline else {
            return Err(ContractError("envelope-encoding"));
        };
        ensure(version == Some(ENVELOPE_VERSION), "envelope-version")?;
        // Fields are decoded from the bytes: `Outline` keeps only the last of two equal
        // keys, so another parser keeping the first would read a different envelope.
        // Decoding into the derived structs refuses a repeated key at every level (#35,
        // noncanonical encodings).
        serde_json::from_slice(&bytes[..end]).map_err(|_| ContractError("envelope-encoding"))
    }
}

/// What the checks before the fields need to know of a JSON value. It is read exactly as
/// `serde_json::Value` is, with the same errors, but nothing is stored: a `Value` of a
/// hostile envelope within the size bound can take about 100 times its size in memory.
enum Outline {
    /// `version` is the last `envelope_version`, if that is an unsigned integer.
    Object {
        version: Option<u64>,
    },
    Unsigned(u64),
    Other,
}
impl<'de> Deserialize<'de> for Outline {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> core::result::Result<Self, D::Error> {
        deserializer.deserialize_any(OutlineVisitor)
    }
}
struct OutlineVisitor;
impl<'de> Visitor<'de> for OutlineVisitor {
    type Value = Outline;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("any valid JSON value")
    }
    fn visit_unit<E: Error>(self) -> core::result::Result<Outline, E> {
        Ok(Outline::Other)
    }
    fn visit_bool<E: Error>(self, _: bool) -> core::result::Result<Outline, E> {
        Ok(Outline::Other)
    }
    fn visit_u64<E: Error>(self, value: u64) -> core::result::Result<Outline, E> {
        Ok(Outline::Unsigned(value))
    }
    fn visit_i64<E: Error>(self, value: i64) -> core::result::Result<Outline, E> {
        Ok(u64::try_from(value).map_or(Outline::Other, Outline::Unsigned))
    }
    fn visit_f64<E: Error>(self, _: f64) -> core::result::Result<Outline, E> {
        Ok(Outline::Other)
    }
    fn visit_str<E: Error>(self, _: &str) -> core::result::Result<Outline, E> {
        Ok(Outline::Other)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> core::result::Result<Outline, A::Error> {
        while seq.next_element::<Outline>()?.is_some() {}
        Ok(Outline::Other)
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> core::result::Result<Outline, A::Error> {
        let mut version = None;
        while let Some(is_version) = map.next_key_seed(IsVersionKey)? {
            let value = map.next_value::<Outline>()?;
            if is_version {
                version = match value {
                    Outline::Unsigned(value) => Some(value),
                    _ => None,
                };
            }
        }
        Ok(Outline::Object { version })
    }
}
/// Compares a key without copying it.
struct IsVersionKey;
impl<'de> DeserializeSeed<'de> for IsVersionKey {
    type Value = bool;
    fn deserialize<D: Deserializer<'de>>(self, key: D) -> core::result::Result<bool, D::Error> {
        key.deserialize_str(self)
    }
}
impl Visitor<'_> for IsVersionKey {
    type Value = bool;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a string key")
    }
    fn visit_str<E: Error>(self, key: &str) -> core::result::Result<bool, E> {
        Ok(key == "envelope_version")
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

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::vec::Vec;

    /// `Envelope::decode` as it was before `Outline`, with a full `Value`: the oracle.
    fn decode_with_value(bytes: &[u8]) -> Result<Envelope> {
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
        serde_json::from_slice(&bytes[..end]).map_err(|_| ContractError("envelope-encoding"))
    }
    fn same(bytes: &[u8]) -> Result<Envelope> {
        let decoded = Envelope::decode(bytes);
        assert_eq!(
            decoded,
            decode_with_value(bytes),
            "{}",
            String::from_utf8_lossy(&bytes[..bytes.len().min(200)])
        );
        decoded
    }

    /// Pieces that end up in different branches of a JSON reader.
    const PIECES: [&[u8]; 44] = [
        b"{",
        b"}",
        b"[",
        b"]",
        b",",
        b":",
        b" ",
        b"\n",
        b"\"",
        b"\\",
        b"null",
        b"true",
        b"false",
        b"nul",
        b"0",
        b"1",
        b"-1",
        b"-0",
        b"01",
        b"1.0",
        b"1e0",
        b"1e999",
        b"-1e999",
        b"18446744073709551615",
        b"18446744073709551616",
        b"-9223372036854775809",
        b"\"\"",
        b"\"envelope_version\"",
        b"\"envelope_version\":1",
        b"\"envelope_version\":2",
        b"\"envelope_version\":1,\"envelope_version\":2,",
        b"\"envelope\\u005fversion\":1",
        b"\"\\ud800\"",
        b"\"\\ud83d\\ude00\"",
        b"\"\\x\"",
        b"\xff",
        b"\"\xff\"",
        b"\"\x01\"",
        b"[[[]]]",
        b"{\"a\":{\"envelope_version\":7}}",
        b"\0",
        b"/",
        b"\xef\xbb\xbf",
        b"\"$serde_json::private::Number\":\"1\"",
    ];

    #[test]
    fn decoding_without_a_value_gives_the_same_result() {
        let valid: &[u8] =
            include_bytes!("../../../specs/vectors/pilot-a1/positive-001/envelope.json");
        assert!(same(valid).is_ok());
        for depth in [126, 127, 128, 129, 40_000] {
            let mut nested: Vec<u8> = Vec::new();
            nested.resize(depth, b'[');
            let _ = same(&nested);
            nested.resize(2 * depth, b']');
            let _ = same(&nested);
        }
        // The last of two equal keys decides the version check, at the top level only.
        for (text, code) in [
            (
                r#"{"envelope_version":1,"envelope_version":2}"#,
                "envelope-version",
            ),
            (
                r#"{"envelope_version":2,"envelope_version":1}"#,
                "envelope-encoding",
            ),
            (
                r#"{"envelope_version":1,"envelope_version":null}"#,
                "envelope-version",
            ),
            (r#"{"envelope\u005fversion":1}"#, "envelope-encoding"),
            (r#"{"a":{"envelope_version":1}}"#, "envelope-version"),
            (
                r#"{"envelope_version":{"envelope_version":1}}"#,
                "envelope-version",
            ),
            (r#"{"envelope_version":1.0}"#, "envelope-version"),
            (r#"[{"envelope_version":1}]"#, "envelope-encoding"),
            ("1", "envelope-encoding"),
            ("1 1", "envelope-trailing-bytes"),
            ("", "envelope-encoding"),
        ] {
            assert_eq!(same(text.as_bytes()), Err(ContractError(code)), "{text}");
        }
        // xorshift64 with a fixed seed.
        let mut state = 0x9e37_79b9_7f4a_7c15_u64;
        let mut next = |bound: usize| {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state % bound as u64) as usize
        };
        let mut seen = alloc::collections::BTreeMap::new();
        for round in 0..40_000 {
            let mut bytes = if round % 2 == 0 {
                valid.to_vec()
            } else {
                Vec::new()
            };
            for _ in 0..=next(if bytes.is_empty() { 12 } else { 3 }) {
                let piece = PIECES[next(PIECES.len())];
                // Half of the edits hit the start, where the version is.
                let span = if next(2) == 0 {
                    bytes.len().min(64)
                } else {
                    bytes.len()
                };
                let at = next(span + 1);
                let removed = if next(2) == 0 {
                    next(8).min(bytes.len() - at)
                } else {
                    0
                };
                bytes.splice(at..at + removed, piece.iter().copied());
            }
            *seen
                .entry(same(&bytes).map_or_else(|e| e.0, |_| "decoded"))
                .or_insert(0) += 1;
        }
        // The comparison means little unless every outcome occurred.
        for outcome in [
            "decoded",
            "envelope-encoding",
            "envelope-trailing-bytes",
            "envelope-version",
        ] {
            assert!(seen.get(outcome).copied().unwrap_or(0) >= 50, "{seen:?}");
        }
    }
}
