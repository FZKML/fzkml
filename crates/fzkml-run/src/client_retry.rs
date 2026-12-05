//! Private synthetic client retry state. A directory rename installs the complete
//! payload before transport starts. The receiver's signed acknowledgments are
//! journaled individually so recovery can skip recipients that already acknowledged.
use crate::api::Manifest;
use crate::keys::{read_private, write_private};
use crate::{ContractError, Result, ensure, hash, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{Availability, Contribution, Credential, Id, SealedPacket, hex};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::{
    fs,
    io::ErrorKind,
    path::{Path, PathBuf},
};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Material {
    pub contribution: Contribution,
    pub frames: [Vec<u8>; 3],
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Record<T> {
    value: T,
    authentication: Vec<u8>,
}

const DOMAIN: &str = "client-retry-cache-v1";
const CORRUPT: &str = "private-file-read";

pub(crate) struct RetryCache<'a> {
    directory: PathBuf,
    binding: Id,
    key: &'a SigningKey,
}

fn exists(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(_) => Ok(true),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(false),
        Err(_) => Err(ContractError("private-file-metadata")),
    }
}

fn private_directory(path: &Path, create: bool) -> Result<()> {
    if create {
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        match builder.create(path) {
            Ok(()) => {}
            Err(error) if error.kind() == ErrorKind::AlreadyExists => {}
            Err(_) => return Err(ContractError("private-file-create")),
        }
    }
    let metadata =
        fs::symlink_metadata(path).map_err(|_| ContractError("private-file-metadata"))?;
    ensure(metadata.is_dir(), "private-file-path")?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        ensure(
            metadata.permissions().mode() & 0o077 == 0,
            "private-file-permissions",
        )?;
    }
    Ok(())
}

fn sync_directory(path: &Path) -> Result<()> {
    fs::File::open(path)
        .and_then(|file| file.sync_all())
        .map_err(|_| ContractError("private-file-write"))
}

fn stage_path(dir: &Path) -> PathBuf {
    dir.join(format!(".retry-{}", hex(&rand::random::<[u8; 16]>())))
}

impl<'a> RetryCache<'a> {
    pub(crate) fn open(
        runtime: &Path,
        manifest: &Manifest,
        index: usize,
        credential: &Credential,
        key: &'a SigningKey,
        input_profile: bool,
    ) -> Result<Self> {
        let root = runtime.join("client-retry");
        private_directory(&root, true)?;
        sync_directory(runtime)?;
        let binding = hash(
            DOMAIN,
            &(
                manifest.run_id()?,
                manifest.context.id()?,
                manifest.context.version,
                manifest.proof_key,
                manifest.relation_id,
                manifest.key_epoch,
                index,
                credential,
                key.verifying_key().to_bytes(),
                input_profile,
            ),
        )?;
        Ok(Self {
            directory: root.join(format!("client-{index}")),
            binding,
            key,
        })
    }

    fn encode<T: Serialize>(&self, slot: &str, value: T) -> Result<Vec<u8>> {
        let body = hash(DOMAIN, &(self.binding, slot, &value))?;
        serde_json::to_vec(&Record {
            value,
            authentication: sign(self.key, body),
        })
        .map_err(|_| ContractError("private-file-write"))
    }

    fn read<T: DeserializeOwned + Serialize>(&self, slot: &str) -> Result<T> {
        let data = read_private(&self.directory.join(slot))?;
        let record: Record<T> =
            serde_json::from_slice(&data).map_err(|_| ContractError(CORRUPT))?;
        let body = hash(DOMAIN, &(self.binding, slot, &record.value))?;
        verify(
            self.key.verifying_key().to_bytes(),
            body,
            &record.authentication,
        )
        .map_err(|_| ContractError(CORRUPT))?;
        Ok(record.value)
    }

    pub(crate) fn material(&self, generate: impl FnOnce() -> Result<Material>) -> Result<Material> {
        const SLOT: &str = "material.json";
        let parent = self
            .directory
            .parent()
            .ok_or(ContractError("private-file-path"))?;
        if !exists(&self.directory)? {
            let bytes = self.encode(SLOT, generate()?)?;
            let stage = stage_path(parent);
            private_directory(&stage, true)?;
            let install = (|| {
                write_private(&stage.join(SLOT), &bytes)?;
                sync_directory(&stage)?;
                match fs::rename(&stage, &self.directory) {
                    Ok(()) => Ok(()),
                    Err(_) if exists(&self.directory)? => Ok(()),
                    Err(_) => Err(ContractError("private-file-write")),
                }
            })();
            if exists(&stage)? {
                let _ = fs::remove_dir_all(&stage);
            }
            install?;
        }
        // Sync even if a parallel process installed the material. No caller sends
        // until the installed name and its previously synced payload are durable.
        sync_directory(parent)?;
        private_directory(&self.directory, false)?;
        let material: Material = self.read(SLOT)?;
        for (index, frame) in material.frames.iter().enumerate() {
            let frame = SealedPacket::from_bytes(frame.clone())?;
            ensure(frame.recipient() as usize == index + 1, CORRUPT)?;
        }
        Ok(material)
    }

    fn ack_slot(index: usize) -> String {
        format!("ack-{}.json", index + 1)
    }

    pub(crate) fn acknowledgement(&self, index: usize) -> Result<Option<Availability>> {
        let slot = Self::ack_slot(index);
        exists(&self.directory.join(&slot))?
            .then(|| self.read(&slot))
            .transpose()
    }

    pub(crate) fn record_acknowledgement(&self, index: usize, ack: &Availability) -> Result<()> {
        let slot = Self::ack_slot(index);
        let staged = stage_path(&self.directory);
        let bytes = self.encode(&slot, ack)?;
        write_private(&staged, &bytes)?;
        if fs::rename(&staged, self.directory.join(slot)).is_err() {
            let _ = fs::remove_file(&staged);
            return Err(ContractError("private-file-write"));
        }
        sync_directory(&self.directory)
    }
}
