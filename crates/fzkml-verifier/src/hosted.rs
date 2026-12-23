//! Hosted conveniences, compiled only with the `hosted` feature: a key directory on disk
//! (OS-03) as a [`KeySource`]. The portable build contains none of this.
extern crate std;
use crate::primitives::local_name;
use crate::{ContractError, Id, KeyRegistry, KeySource, Result, Verifier};
use alloc::vec::Vec;
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};

pub const REGISTRY_FILE: &str = "registry.json";

pub fn io<T>(result: std::io::Result<T>) -> Result<T> {
    result.map_err(|_| ContractError("key-file-io"))
}
pub fn write_new(path: &Path, bytes: &[u8], private: bool) -> Result<()> {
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

/// A key directory as `fzkml-keys setup` writes it.
#[derive(Clone, Copy, Debug)]
pub struct KeyDirectory<'a>(pub &'a Path);
impl KeySource for KeyDirectory<'_> {
    fn registry(&self) -> Result<Vec<u8>> {
        io(std::fs::read(KeyRegistry::path(self.0)))
    }
    fn key_file(&self, name: &str) -> Result<Vec<u8>> {
        io(std::fs::read(self.0.join(local_name(name)?)))
    }
}

impl Verifier {
    pub fn load(path: &Path) -> Result<Self> {
        Self::from_bytes(&io(std::fs::read(path))?)
    }
}
impl KeyRegistry {
    pub fn path(dir: &Path) -> PathBuf {
        dir.join(REGISTRY_FILE)
    }
    pub fn load(dir: &Path) -> Result<Self> {
        Self::from_slice(&KeyDirectory(dir).registry()?)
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
    /// [`KeyRegistry::resolve_from`] with the key files in `dir`.
    pub fn resolve(
        &self,
        dir: &Path,
        key_id: Id,
        relation_id: Id,
        key_epoch: u32,
    ) -> Result<Verifier> {
        self.resolve_from(&KeyDirectory(dir), key_id, relation_id, key_epoch)
    }
}
