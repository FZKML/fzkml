//! Persisted Groth16 parameters and a local verifying-key registry (OS-03).
//!
//! One key-file header format, reused by OS-17 for role-signing keys:
//! magic `FZKMLKEY`, format version (u16 LE), key kind (u8), backend ID (u8 length +
//! ASCII), relation ID (u8 length, 0 or 32, + bytes), `key_epoch` (u32 LE), key ID
//! (32 bytes), body length (u32 LE), body. No trailing bytes. Bodies use arkworks
//! compressed canonical encodings. The key ID of a Groth16 key is SHA-256 of the
//! compressed verifying key, for both the proving and the verifying file.
//!
//! A locally generated key is a research setup: the setup process saw the trapdoor
//! and could forge proofs. Persisting the proving key does not change that.
use super::crypto::verify_proof;
use super::profile::{hex, hex_id};
use super::{Context, Contribution, Id, Parameters, Result, ensure, roles};
use crate::ContractError;
use ark_bn254::Bn254;
use ark_groth16::{PreparedVerifyingKey, ProvingKey, VerifyingKey, prepare_verifying_key};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};

pub const KEY_FILE_MAGIC: [u8; 8] = *b"FZKMLKEY";
pub const KEY_FILE_VERSION: u16 = 1;
/// Backend of every Groth16 key on this branch. A backend bump needs a new epoch.
pub const GROTH16_BACKEND: &str = "groth16-bn254-arkworks-0.5";
pub const REGISTRY_FILE: &str = "registry.json";
const MAX_KEY_FILE: usize = 16 << 20;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KeyKind {
    Proving = 1,
    Verifying = 2,
    /// Reserved for Ed25519 role keys (OS-17); no file of this kind is written here.
    RoleSigning = 3,
    /// Reserved for recipient HPKE keys (OS-28); no file of this kind is written here.
    RecipientEncryption = 4,
}
impl KeyKind {
    fn from_byte(byte: u8) -> Result<Self> {
        match byte {
            1 => Ok(Self::Proving),
            2 => Ok(Self::Verifying),
            3 => Ok(Self::RoleSigning),
            4 => Ok(Self::RecipientEncryption),
            _ => Err(ContractError("key-file-header")),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KeyHeader {
    pub kind: KeyKind,
    pub backend: String,
    /// Empty for role keys; 32 bytes for proof keys.
    pub relation_id: Vec<u8>,
    pub key_epoch: u32,
    pub key_id: Id,
}
impl KeyHeader {
    pub fn encode(&self, body: &[u8]) -> Result<Vec<u8>> {
        ensure(
            !self.backend.is_empty()
                && self.backend.len() <= 64
                && self.backend.is_ascii()
                && matches!(self.relation_id.len(), 0 | 32)
                && self.key_epoch >= 1
                && body.len() <= MAX_KEY_FILE,
            "key-file-header",
        )?;
        let mut out = Vec::with_capacity(body.len() + 128);
        out.extend_from_slice(&KEY_FILE_MAGIC);
        out.extend_from_slice(&KEY_FILE_VERSION.to_le_bytes());
        out.push(self.kind as u8);
        out.push(self.backend.len() as u8);
        out.extend_from_slice(self.backend.as_bytes());
        out.push(self.relation_id.len() as u8);
        out.extend_from_slice(&self.relation_id);
        out.extend_from_slice(&self.key_epoch.to_le_bytes());
        out.extend_from_slice(&self.key_id);
        out.extend_from_slice(&(body.len() as u32).to_le_bytes());
        out.extend_from_slice(body);
        Ok(out)
    }
    /// Splits a key file into header and body; rejects truncation and trailing bytes.
    pub fn decode(bytes: &[u8]) -> Result<(Self, &[u8])> {
        ensure(bytes.len() <= MAX_KEY_FILE + 512, "key-file-encoding")?;
        let mut at = 0usize;
        let mut take = |n: usize| -> Result<&[u8]> {
            let end = at
                .checked_add(n)
                .ok_or(ContractError("key-file-encoding"))?;
            let slice = bytes
                .get(at..end)
                .ok_or(ContractError("key-file-encoding"))?;
            at = end;
            Ok(slice)
        };
        ensure(take(8)? == KEY_FILE_MAGIC, "key-file-header")?;
        ensure(
            take(2)? == KEY_FILE_VERSION.to_le_bytes(),
            "key-file-header",
        )?;
        let kind = KeyKind::from_byte(take(1)?[0])?;
        let backend_len = take(1)?[0] as usize;
        let backend = std::str::from_utf8(take(backend_len)?)
            .map_err(|_| ContractError("key-file-header"))?
            .to_owned();
        let relation_len = take(1)?[0] as usize;
        ensure(matches!(relation_len, 0 | 32), "key-file-header")?;
        let relation_id = take(relation_len)?.to_vec();
        let key_epoch = u32::from_le_bytes(take(4)?.try_into().unwrap_or([0; 4]));
        let key_id: Id = take(32)?.try_into().unwrap_or([0; 32]);
        let body_len = u32::from_le_bytes(take(4)?.try_into().unwrap_or([0; 4])) as usize;
        let body = take(body_len)?;
        ensure(at == bytes.len(), "key-file-encoding")?;
        ensure(
            !backend.is_empty() && backend.is_ascii() && key_epoch >= 1,
            "key-file-header",
        )?;
        Ok((
            Self {
                kind,
                backend,
                relation_id,
                key_epoch,
                key_id,
            },
            body,
        ))
    }
}

fn io<T>(result: std::io::Result<T>) -> Result<T> {
    result.map_err(|_| ContractError("key-file-io"))
}
fn compressed<T: CanonicalSerialize>(value: &T, code: &'static str) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    value
        .serialize_compressed(&mut out)
        .map_err(|_| ContractError(code))?;
    Ok(out)
}
/// Decodes with subgroup checks and requires the body to be the canonical encoding.
fn canonical<T: CanonicalSerialize + CanonicalDeserialize>(body: &[u8]) -> Result<T> {
    let value = T::deserialize_compressed(body).map_err(|_| ContractError("key-file-encoding"))?;
    ensure(
        compressed(&value, "key-file-encoding")? == body,
        "key-file-encoding",
    )?;
    Ok(value)
}
fn write_new(path: &Path, bytes: &[u8], private: bool) -> Result<()> {
    let mut options = OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(if private { 0o600 } else { 0o644 });
    }
    #[cfg(not(unix))]
    let _ = private;
    let mut file = io(options.open(path))?;
    io(file.write_all(bytes))?;
    io(file.sync_all())
}
/// Same rule as the private ledger (`durable.rs`): regular file, one link, mode 0600.
fn read_private(path: &Path) -> Result<Vec<u8>> {
    let info = io(std::fs::symlink_metadata(path))?;
    ensure(
        info.is_file() && !info.file_type().is_symlink(),
        "key-file-permissions",
    )?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        ensure(
            info.mode() & 0o077 == 0 && info.nlink() == 1,
            "key-file-permissions",
        )?;
    }
    io(std::fs::read(path))
}

impl Parameters {
    /// Writes the proving key (0600) and the verifying key; both carry the same key ID.
    pub fn write(&self, dir: &Path, relation_id: Id, key_epoch: u32) -> Result<KeyFiles> {
        let short = &hex(&self.key_id)[..16];
        let files = KeyFiles {
            proving: format!("proving-e{key_epoch}-{short}.key"),
            verifying: format!("verifying-e{key_epoch}-{short}.key"),
        };
        let header = |kind| KeyHeader {
            kind,
            backend: GROTH16_BACKEND.into(),
            relation_id: relation_id.to_vec(),
            key_epoch,
            key_id: self.key_id,
        };
        let pk = compressed(self.proving_key(), "parameter-encoding")?;
        write_new(
            &dir.join(&files.proving),
            &header(KeyKind::Proving).encode(&pk)?,
            true,
        )?;
        write_new(
            &dir.join(&files.verifying),
            &self.verifying_key_file(relation_id, key_epoch)?,
            false,
        )?;
        Ok(files)
    }
    /// Bytes of the verifying-key file `write` produces (header and compressed key),
    /// for carrying the key inside a receipt without touching the file system.
    pub fn verifying_key_file(&self, relation_id: Id, key_epoch: u32) -> Result<Vec<u8>> {
        let vk = compressed(&self.proving_key().vk, "key-encoding")?;
        KeyHeader {
            kind: KeyKind::Verifying,
            backend: GROTH16_BACKEND.into(),
            relation_id: relation_id.to_vec(),
            key_epoch,
            key_id: self.key_id,
        }
        .encode(&vk)
    }
    /// Loads a proving-key file; group/other-accessible files are refused.
    pub fn load(path: &Path) -> Result<(Self, KeyHeader)> {
        let bytes = read_private(path)?;
        let (header, body) = KeyHeader::decode(&bytes)?;
        ensure(
            header.kind == KeyKind::Proving
                && header.backend == GROTH16_BACKEND
                && header.relation_id.len() == 32,
            "key-file-header",
        )?;
        let parameters = Self::from_proving_key(canonical::<ProvingKey<Bn254>>(body)?)?;
        ensure(parameters.key_id == header.key_id, "key-file-digest")?;
        Ok((parameters, header))
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct KeyFiles {
    pub proving: String,
    pub verifying: String,
}

/// Verifier-side key: no proving material.
pub struct Verifier {
    vk: PreparedVerifyingKey<Bn254>,
    pub header: KeyHeader,
    encoded: Vec<u8>,
}
impl Verifier {
    pub fn load(path: &Path) -> Result<Self> {
        Self::from_bytes(&io(std::fs::read(path))?)
    }
    /// Decodes a verifying-key file held in memory (for example inside a receipt), with
    /// the same header, backend, canonical-encoding and key-ID checks as `load`.
    pub fn from_bytes(bytes: &[u8]) -> Result<Self> {
        let (header, body) = KeyHeader::decode(bytes)?;
        ensure(
            header.kind == KeyKind::Verifying
                && header.backend == GROTH16_BACKEND
                && header.relation_id.len() == 32,
            "key-file-header",
        )?;
        let vk = canonical::<VerifyingKey<Bn254>>(body)?;
        let digest: Id = Sha256::digest(body).into();
        ensure(digest == header.key_id, "key-file-digest")?;
        Ok(Self {
            vk: prepare_verifying_key(&vk),
            header,
            encoded: bytes.to_vec(),
        })
    }
    /// The exact key-file bytes this verifier was decoded from.
    pub fn encoded(&self) -> &[u8] {
        &self.encoded
    }
    pub fn key_id(&self) -> Id {
        self.header.key_id
    }
    /// A v2 context binds its relation and key epoch; a key file of another relation or
    /// epoch (a v1 key for a v2 context, or the reverse) is `key-epoch-mismatch`.
    pub fn verify(&self, context: &Context, contribution: &Contribution) -> Result<bool> {
        ensure(
            self.header.relation_id == context.relation_id
                && self.header.key_epoch == context.key_epoch,
            "key-epoch-mismatch",
        )?;
        verify_proof(&self.vk, self.header.key_id, context, contribution)
    }
    /// Full contribution check (profile, credential, lineage, sizes, signature, proof).
    pub fn validate_contribution(&self, context: &Context, c: &Contribution) -> Result<()> {
        roles::validate_contribution_with(context, c, |context, c| self.verify(context, c))
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum KeyStatus {
    Active,
    Revoked,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KeyRecord {
    pub key_id: String,
    pub parameters_id: String,
    pub relation_id: String,
    pub key_epoch: u32,
    pub status: KeyStatus,
    pub backend: String,
    pub verifying_key: String,
    pub proving_key: Option<String>,
    pub setup_record: String,
    pub setup_record_sha256: String,
}

impl KeyRecord {
    /// Ties a registry row to the verifying-key file it names. Resolution and
    /// `fzkml-keys show` both apply it, so a stale row gets one code whichever command
    /// reads it (#192): a file whose key ID is not the row's is `key-file-digest`; a file
    /// header naming another relation, epoch or backend than the row is
    /// `key-epoch-mismatch`. `parameters_id`, `setup_record` and `setup_record_sha256` are
    /// audit fields that resolution does not read (`specs/key-file-v1.md`).
    pub fn check_file(&self, verifier: &Verifier) -> Result<()> {
        ensure(
            hex(&verifier.header.key_id) == self.key_id,
            "key-file-digest",
        )?;
        ensure(
            hex(&verifier.header.relation_id) == self.relation_id
                && verifier.header.key_epoch == self.key_epoch
                && verifier.header.backend == self.backend,
            "key-epoch-mismatch",
        )
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KeyRegistry {
    pub schema_version: String,
    pub keys: Vec<KeyRecord>,
}

fn local_name(name: &str) -> Result<&str> {
    ensure(
        !name.is_empty()
            && name.len() <= 128
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'.' || b == b'_')
            && !name.starts_with('.'),
        "key-registry-encoding",
    )?;
    Ok(name)
}

impl KeyRegistry {
    pub fn empty() -> Self {
        Self {
            schema_version: "1.0.0".into(),
            keys: vec![],
        }
    }
    pub fn path(dir: &Path) -> PathBuf {
        dir.join(REGISTRY_FILE)
    }
    pub fn load(dir: &Path) -> Result<Self> {
        let bytes = io(std::fs::read(Self::path(dir)))?;
        ensure(bytes.len() <= 1 << 20, "key-registry-encoding")?;
        let registry: Self =
            serde_json::from_slice(&bytes).map_err(|_| ContractError("key-registry-encoding"))?;
        registry.validate()?;
        Ok(registry)
    }
    pub fn validate(&self) -> Result<()> {
        ensure(self.schema_version == "1.0.0", "key-registry-encoding")?;
        for (i, record) in self.keys.iter().enumerate() {
            hex_id(&record.key_id).map_err(|_| ContractError("key-registry-encoding"))?;
            hex_id(&record.parameters_id).map_err(|_| ContractError("key-registry-encoding"))?;
            hex_id(&record.relation_id).map_err(|_| ContractError("key-registry-encoding"))?;
            hex_id(&record.setup_record_sha256)
                .map_err(|_| ContractError("key-registry-encoding"))?;
            local_name(&record.verifying_key)?;
            local_name(&record.setup_record)?;
            if let Some(name) = &record.proving_key {
                local_name(name)?;
            }
            ensure(record.key_epoch >= 1, "key-registry-encoding")?;
            for other in &self.keys[..i] {
                ensure(
                    other.key_id != record.key_id
                        && !(other.status == KeyStatus::Active
                            && record.status == KeyStatus::Active
                            && other.relation_id == record.relation_id
                            && other.key_epoch == record.key_epoch),
                    "key-registry-duplicate",
                )?;
            }
        }
        Ok(())
    }
    /// Atomic replace: write a private temporary file, sync, rename.
    pub fn save(&self, dir: &Path) -> Result<()> {
        self.validate()?;
        let mut text =
            serde_json::to_vec_pretty(self).map_err(|_| ContractError("key-registry-encoding"))?;
        text.push(b'\n');
        let temporary = dir.join(".registry.json.tmp");
        let _ = std::fs::remove_file(&temporary);
        write_new(&temporary, &text, false)?;
        io(std::fs::rename(&temporary, Self::path(dir)))
    }
    /// Resolves the verifying key for `(key_id, relation_id, key_epoch)`.
    /// Unknown → `unknown-proof-key`; revoked → `revoked-proof-key`; a key of another
    /// relation or epoch than the round's → `key-epoch-mismatch`.
    pub fn resolve(
        &self,
        dir: &Path,
        key_id: Id,
        relation_id: Id,
        key_epoch: u32,
    ) -> Result<Verifier> {
        let wanted = hex(&key_id);
        let record = self
            .keys
            .iter()
            .find(|r| r.key_id == wanted)
            .ok_or(ContractError("unknown-proof-key"))?;
        ensure(record.status == KeyStatus::Active, "revoked-proof-key")?;
        ensure(
            record.relation_id == hex(&relation_id) && record.key_epoch == key_epoch,
            "key-epoch-mismatch",
        )?;
        let verifier = Verifier::load(&dir.join(local_name(&record.verifying_key)?))?;
        record.check_file(&verifier)?;
        Ok(verifier)
    }
    pub fn revoke(&mut self, key_id: Id) -> Result<()> {
        let wanted = hex(&key_id);
        let record = self
            .keys
            .iter_mut()
            .find(|r| r.key_id == wanted)
            .ok_or(ContractError("unknown-proof-key"))?;
        record.status = KeyStatus::Revoked;
        Ok(())
    }
}

/// Setup record: what generated the key, not a ceremony transcript (DEC-5 open).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SetupRecord {
    pub schema_version: String,
    pub kind: String,
    pub backend: String,
    pub relation_id: String,
    pub profile_sha256: String,
    pub key_epoch: u32,
    pub key_id: String,
    pub parameters_id: String,
    pub trust: String,
}

/// Generates parameters for `relation_id`/`key_epoch`, writes key files, a setup record
/// and the registry entry. Refuses a second active key for the same relation and epoch.
pub fn setup_epoch(
    dir: &Path,
    profile_digest: Id,
    relation_id: Id,
    key_epoch: u32,
) -> Result<KeyRecord> {
    ensure(key_epoch >= 1, "key-file-header")?;
    io(std::fs::create_dir_all(dir))?;
    let mut registry = if KeyRegistry::path(dir).exists() {
        KeyRegistry::load(dir)?
    } else {
        KeyRegistry::empty()
    };
    ensure(
        !registry.keys.iter().any(|r| {
            r.status == KeyStatus::Active
                && r.relation_id == hex(&relation_id)
                && r.key_epoch == key_epoch
        }),
        "key-registry-duplicate",
    )?;
    let parameters = Parameters::setup()?;
    let files = parameters.write(dir, relation_id, key_epoch)?;
    let record = SetupRecord {
        schema_version: "1.0.0".into(),
        kind: "local-research-setup".into(),
        backend: GROTH16_BACKEND.into(),
        relation_id: hex(&relation_id),
        profile_sha256: hex(&profile_digest),
        key_epoch,
        key_id: hex(&parameters.key_id),
        parameters_id: hex(&parameters.parameters_id),
        trust: "One local process generated the parameters from OS randomness and saw the \
                trapdoor; it can forge proofs. No ceremony; no production use."
            .into(),
    };
    let mut text =
        serde_json::to_vec_pretty(&record).map_err(|_| ContractError("key-registry-encoding"))?;
    text.push(b'\n');
    let setup_name = format!("setup-e{key_epoch}-{}.json", &hex(&parameters.key_id)[..16]);
    write_new(&dir.join(&setup_name), &text, false)?;
    let entry = KeyRecord {
        key_id: hex(&parameters.key_id),
        parameters_id: hex(&parameters.parameters_id),
        relation_id: hex(&relation_id),
        key_epoch,
        status: KeyStatus::Active,
        backend: GROTH16_BACKEND.into(),
        verifying_key: files.verifying,
        proving_key: Some(files.proving),
        setup_record: setup_name,
        setup_record_sha256: hex(&Sha256::digest(&text)),
    };
    registry.keys.push(entry.clone());
    registry.save(dir)?;
    Ok(entry)
}
