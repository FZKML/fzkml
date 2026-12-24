//! Persisted Groth16 parameters and key setup (OS-03). The key-file format, the registry
//! and key resolution are in `fzkml-verifier`; this module creates and stores the keys.
//!
//! A locally generated key is a research setup: the setup process saw the trapdoor
//! and could forge proofs. Persisting the proving key does not change that.
use super::{
    GROTH16_BACKEND, Id, KeyHeader, KeyKind, KeyRecord, KeyRegistry, KeyStatus, Parameters, Result,
    ensure, hex,
};
use crate::ContractError;
use ark_bn254::Bn254;
use ark_groth16::ProvingKey;
use fzkml_verifier::hosted::{io, write_new};
use fzkml_verifier::primitives::{canonical, compressed};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::path::Path;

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

#[cfg(test)]
pub(super) use super::Verifier;
