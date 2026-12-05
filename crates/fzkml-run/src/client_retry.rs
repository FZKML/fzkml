//! Private synthetic client retry state. A directory rename installs the complete
//! payload before transport starts. The receiver's signed acknowledgments are
//! journaled individually so recovery can skip recipients that already acknowledged.
use crate::api::Manifest;
use crate::keys::{path_exists, private_directory, read_private, sync_directory, write_private};
use crate::{ContractError, Result, ensure, hash, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{Availability, Contribution, Credential, Id, SealedPacket, hex};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::{
    fs,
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
        if !path_exists(&self.directory)? {
            let bytes = self.encode(SLOT, generate()?)?;
            let stage = stage_path(parent);
            private_directory(&stage, true)?;
            let install = (|| {
                write_private(&stage.join(SLOT), &bytes)?;
                sync_directory(&stage)?;
                match fs::rename(&stage, &self.directory) {
                    Ok(()) => Ok(()),
                    Err(_) if path_exists(&self.directory)? => Ok(()),
                    Err(_) => Err(ContractError("private-file-write")),
                }
            })();
            if path_exists(&stage)? {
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
        path_exists(&self.directory.join(&slot))?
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::{INPUTS, Kit};
    use fzkml_core::aggregation::Witness;

    #[test]
    fn a_valid_cache_refuses_new_context_key_and_proof_epoch() {
        let kit = Kit::new();
        let role = &kit.client_keys[0];
        let credential = &kit.clients[0].credential;
        let cache =
            RetryCache::open(&kit.dir(), &kit.manifest, 1, credential, role, false).unwrap();
        cache
            .material(|| {
                let (x, y) = INPUTS[0];
                let (contribution, packets) =
                    kit.clients[0].contribute(&kit.context, &kit.parameters, Witness::new(x, y))?;
                let frames =
                    packets
                        .into_iter()
                        .enumerate()
                        .map(|(i, packet)| {
                            Ok(SealedPacket::seal(
                                &packet,
                                &kit.manifest.encryption_key(i as u8 + 1)?,
                            )?
                            .as_bytes()
                            .to_vec())
                        })
                        .collect::<Result<Vec<_>>>()?;
                Ok(Material {
                    contribution,
                    frames: frames.try_into().map_err(|_| ContractError(CORRUPT))?,
                })
            })
            .unwrap();
        let mut other_context = kit.manifest.clone();
        other_context.context.session[0] ^= 1;
        other_context.session = other_context.context.session;
        let mut other_epoch = kit.manifest.clone();
        other_epoch.key_epoch += 1;
        other_epoch.context.key_epoch += 1;
        let other_key = SigningKey::from_bytes(&[88; 32]);
        for (manifest, key) in [
            (&other_context, role),
            (&other_epoch, role),
            (&kit.manifest, &other_key),
        ] {
            let cache = RetryCache::open(&kit.dir(), manifest, 1, credential, key, false).unwrap();
            assert_eq!(
                cache.material(|| panic!("foreign cache regenerated")).err(),
                Some(ContractError(CORRUPT)),
            );
        }
    }
}
