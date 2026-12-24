//! Private synthetic client retry state. A directory rename installs the complete
//! payload before transport starts. The receiver's signed acknowledgments are
//! journaled individually so recovery can skip recipients that already acknowledged.
use crate::api::Manifest;
use crate::keys::{path_exists, private_directory, read_private, sync_directory, write_private};
use crate::roles::Setup;
use crate::{ContractError, Result, ensure, hash, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    Availability, Contribution, Credential, Id, LedgerRead, LedgerView, SealedPacket, hex,
};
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
const MATERIAL: &str = "material.json";
/// Name prefix of a file or directory that is not installed yet.
const STAGE: &str = ".retry-";

pub(crate) struct RetryCache<'a> {
    directory: PathBuf,
    binding: Id,
    key: &'a SigningKey,
}

fn stage_path(dir: &Path) -> PathBuf {
    dir.join(format!("{STAGE}{}", hex(&rand::random::<[u8; 16]>())))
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
        let parent = self
            .directory
            .parent()
            .ok_or(ContractError("private-file-path"))?;
        if !path_exists(&self.directory)? {
            let bytes = self.encode(MATERIAL, generate()?)?;
            let stage = stage_path(parent);
            private_directory(&stage, true)?;
            let install = (|| {
                write_private(&stage.join(MATERIAL), &bytes)?;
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
        let material: Material = self.read(MATERIAL)?;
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

/// What `fzkml-run client-forget` prints.
#[derive(Debug, Serialize)]
pub struct ClientForgetReport {
    pub round: String,
    pub phase: String,
    pub client: usize,
    /// Files deleted by this call.
    pub removed: usize,
    /// Entries left in place because nothing shows that they belong to this round.
    pub left: usize,
}

/// `fzkml-run client-forget` (#196, #259; DEC-9 decision of 2026-12-23): delete client
/// `index`'s retry cache for the round of `setup` under `runtime`. The three sealed packets
/// in it are the copies `recipient-forget` cannot reach.
///
/// The authority ledger, opened read-only, must show the round ended: `released`, `aborted`
/// or `skipped` (rule D, #195). The cache must carry this client's signature for exactly
/// this round, so a wrong `runtime` cannot cost an open round its only retry material.
/// Both are checked before anything is deleted.
///
/// Interrupted writes (`.retry-*`) go first, then the acknowledgments, and the material
/// last: after a crash a rerun can still prove what it deletes. The empty directory stays.
/// A client restarted on the round finds no material there and is refused, so it cannot
/// prove and store a second contribution. Rerunning on a forgotten cache is safe.
pub fn forget_client(
    setup: &Setup,
    ledger: &Path,
    runtime: &Path,
    index: usize,
) -> Result<ClientForgetReport> {
    ensure((1..=3).contains(&index), "client-index")?;
    let manifest = setup.manifest()?;
    let round = manifest.context.id()?;
    let phase = LedgerView::open(ledger)?
        .round(round)?
        .ok_or(ContractError("recipient-forget-unknown-round"))?
        .phase;
    ensure(
        ["released", "aborted", "skipped"].contains(&phase.as_str()),
        "recipient-forget-not-terminal",
    )?;
    let mut report = ClientForgetReport {
        round: hex(&round),
        phase,
        client: index,
        removed: 0,
        left: 0,
    };
    let root = runtime.join("client-retry");
    if !path_exists(&root)? {
        return Ok(report);
    }
    private_directory(&root, false)?;
    let credential = setup.credential(index)?;
    let key = setup.key(&format!("client-{index}"))?;
    // The binding covers the test-only canary profile, so a cache matches one of the two.
    let caches = [false, true]
        .map(|canary| RetryCache::open(runtime, &manifest, index, &credential, &key, canary));
    let owned = |directory: &Path| {
        caches.iter().flatten().any(|cache| {
            let cache = RetryCache {
                directory: directory.into(),
                binding: cache.binding,
                key: &key,
            };
            cache.read::<Material>(MATERIAL).is_ok()
        })
    };
    let directory = root.join(format!("client-{index}"));
    let mut proven = false;
    if path_exists(&directory)? {
        private_directory(&directory, false)?;
        if path_exists(&directory.join(MATERIAL))? {
            ensure(owned(&directory), CORRUPT)?;
            proven = true;
        }
    }
    // A client killed while it installed its material leaves a stage with the packets in
    // it. The runtime directory serves one round, so a proven cache covers every stage.
    for stage in staged(&root)? {
        if proven || owned(&stage) {
            report.removed += entries(&stage)?.len();
            fs::remove_dir_all(&stage).map_err(|_| ContractError("private-file-write"))?;
        } else {
            report.left += 1;
        }
    }
    sync_directory(&root)?;
    if !path_exists(&directory)? {
        return Ok(report);
    }
    for path in entries(&directory)? {
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if name == MATERIAL {
            continue;
        }
        if proven && (name.starts_with("ack-") || name.starts_with(STAGE)) {
            report.removed += remove(&path)?;
        } else {
            report.left += 1;
        }
    }
    sync_directory(&directory)?;
    fzkml_core::aggregation::fault_point("F2");
    if proven {
        report.removed += remove(&directory.join(MATERIAL))?;
        sync_directory(&directory)?;
    }
    Ok(report)
}

/// Files deleted: none if another `client-forget` was faster.
fn remove(path: &Path) -> Result<usize> {
    match fs::remove_file(path) {
        Ok(()) => Ok(1),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(0),
        Err(_) => Err(ContractError("private-file-write")),
    }
}

fn entries(directory: &Path) -> Result<Vec<PathBuf>> {
    fs::read_dir(directory)
        .and_then(|entries| entries.map(|entry| Ok(entry?.path())).collect())
        .map_err(|_| ContractError(CORRUPT))
}

fn staged(root: &Path) -> Result<Vec<PathBuf>> {
    let mut found = entries(root)?;
    found.retain(|path| {
        path.file_name()
            .and_then(|name| name.to_str())
            .is_some_and(|name| name.starts_with(STAGE))
    });
    Ok(found)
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
