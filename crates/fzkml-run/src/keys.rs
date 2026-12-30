//! Role signing keys, enrollment records, revocation export and authority rotation
//! (OS-17 (#205), and the key files and enrollment of OS-11 (#199)).
//!
//! Ed25519 signing files and recipient HPKE encryption files use the OS-03 binary
//! header (kinds 3 and 4) and the OS-17 role body. Existing private JSON files of both
//! kinds remain readable for recovery; no JSON key file is written (#243).
use crate::{Result, ensure, hash, hex_id, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    Id, KeyHeader as BinaryKeyHeader, KeyKind, Ledger, LedgerRead, RecipientEncryptionKey,
    RotationRecord, hex, unhex,
};
use serde::{Deserialize, Serialize};
use std::{fs, path::Path};

pub const KEY_FORMAT: &str = "fzkml-key-v1";
const SIGNING_KIND: &str = "role-signing";
const SIGNING_ALGORITHM: &str = "ed25519";
/// Key-file kind and algorithm of a recipient's OS-28 (#216) HPKE key.
pub const ENCRYPTION_KIND: &str = "recipient-encryption";
pub const ENCRYPTION_ALGORITHM: &str = "hpke-dhkem-x25519-hkdf-sha256";

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KeyHeader {
    pub format: String,
    pub kind: String,
    pub algorithm: String,
    pub relation_id: String,
    pub key_epoch: u32,
    pub key_id: String,
}
/// Role-key file: header, then role and creating run recorded beside it.
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RoleKeyFile {
    pub header: KeyHeader,
    pub role: String,
    pub created_run: String,
    pub public_key: String,
    secret_key: String,
}
pub(crate) fn path_exists(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(_) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(_) => Err(ContractError("private-file-metadata")),
    }
}

pub(crate) fn private_directory(path: &Path, create: bool) -> Result<()> {
    if create {
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        match builder.create(path) {
            Ok(()) => {}
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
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

pub(crate) fn sync_directory(path: &Path) -> Result<()> {
    fs::File::open(path)
        .and_then(|file| file.sync_all())
        .map_err(|_| ContractError("private-file-write"))
}

pub fn key_id(public: [u8; 32]) -> Result<Id> {
    hash("role-signing-key-id-v1", &public)
}
pub fn encryption_key_id(public: [u8; 32]) -> Result<Id> {
    hash("recipient-encryption-key-id-v1", &public)
}

/// Create a 0600 file that must not exist yet (no symlink following).
pub fn write_private(path: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write;
    let mut options = std::fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options
        .open(path)
        .map_err(|_| ContractError("private-file-create"))?;
    file.write_all(bytes)
        .and_then(|_| file.sync_all())
        .map_err(|_| ContractError("private-file-write"))
}
/// Read a private file with the same checks as the ledger (`durable.rs`).
pub fn read_private(path: &Path) -> Result<Vec<u8>> {
    let info =
        std::fs::symlink_metadata(path).map_err(|_| ContractError("private-file-metadata"))?;
    ensure(
        info.is_file() && !info.file_type().is_symlink(),
        "private-file-path",
    )?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        ensure(
            info.mode() & 0o077 == 0 && info.nlink() == 1,
            "private-file-permissions",
        )?;
    }
    ensure(info.len() <= 4 << 20, "private-file-size")?;
    std::fs::read(path).map_err(|_| ContractError("private-file-read"))
}

/// A legacy JSON key file starts with `{`; anything else must be the binary format.
fn is_json(bytes: &[u8]) -> bool {
    bytes.iter().find(|byte| !byte.is_ascii_whitespace()) == Some(&b'{')
}

pub fn generate(
    role: &str,
    created_run: Option<Id>,
    key_epoch: u32,
) -> Result<(SigningKey, RoleKeyFile)> {
    let key = SigningKey::generate(&mut rand::rngs::OsRng);
    let file = RoleKeyFile::new(&key, role, created_run, key_epoch)?;
    Ok((key, file))
}
/// A recipient's HPKE key pair and its 0600 key file (OS-28 (#216)).
pub fn generate_encryption(
    role: &str,
    created_run: Option<Id>,
    key_epoch: u32,
) -> Result<(RecipientEncryptionKey, RoleKeyFile)> {
    let key = RecipientEncryptionKey::generate();
    let file = RoleKeyFile::new_encryption(&key, role, created_run, key_epoch)?;
    Ok((key, file))
}
impl RoleKeyFile {
    pub fn new(
        key: &SigningKey,
        role: &str,
        created_run: Option<Id>,
        key_epoch: u32,
    ) -> Result<Self> {
        let public = key.verifying_key().to_bytes();
        Ok(Self {
            header: KeyHeader {
                format: KEY_FORMAT.into(),
                kind: SIGNING_KIND.into(),
                algorithm: SIGNING_ALGORITHM.into(),
                relation_id: String::new(),
                key_epoch,
                key_id: hex(&key_id(public)?),
            },
            role: role.into(),
            created_run: created_run.map(|r| hex(&r)).unwrap_or_default(),
            public_key: hex(&public),
            secret_key: hex(&key.to_bytes()),
        })
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        let (kind, backend) = match self.header.kind.as_str() {
            SIGNING_KIND => (KeyKind::RoleSigning, SIGNING_ALGORITHM),
            ENCRYPTION_KIND => (KeyKind::RecipientEncryption, ENCRYPTION_ALGORITHM),
            _ => return Err(ContractError("key-file-header")),
        };
        let header = BinaryKeyHeader {
            kind,
            backend: backend.into(),
            relation_id: Vec::new(),
            key_epoch: self.header.key_epoch,
            key_id: hex_id(&self.header.key_id)?,
        };
        write_private(path, &header.encode(&self.body()?)?)
    }
    /// The OS-17 role body: JSON `[role, created_run, secret]`.
    fn body(&self) -> Result<Vec<u8>> {
        serde_json::to_vec(&(&self.role, &self.created_run, &self.secret_key))
            .map_err(|_| ContractError("key-file-encoding"))
    }
    pub fn new_encryption(
        key: &RecipientEncryptionKey,
        role: &str,
        created_run: Option<Id>,
        key_epoch: u32,
    ) -> Result<Self> {
        let public = key.public_key();
        Ok(Self {
            header: KeyHeader {
                format: KEY_FORMAT.into(),
                kind: ENCRYPTION_KIND.into(),
                algorithm: ENCRYPTION_ALGORITHM.into(),
                relation_id: String::new(),
                key_epoch,
                key_id: hex(&encryption_key_id(public)?),
            },
            role: role.into(),
            created_run: created_run.map(|r| hex(&r)).unwrap_or_default(),
            public_key: hex(&public),
            secret_key: hex(&key.to_bytes()),
        })
    }
    fn read_legacy(bytes: &[u8], kind: &str, algorithm: &str) -> Result<Self> {
        let file: Self =
            serde_json::from_slice(bytes).map_err(|_| ContractError("key-file-encoding"))?;
        ensure(
            file.header.format == KEY_FORMAT
                && file.header.kind == kind
                && file.header.algorithm == algorithm
                && file.header.relation_id.is_empty(),
            "key-file-header",
        )?;
        Ok(file)
    }
    /// Load a recipient's HPKE key file; the public key and key ID must match.
    pub fn load_encryption(path: &Path) -> Result<(RecipientEncryptionKey, Self)> {
        let bytes = read_private(path)?;
        if !is_json(&bytes) {
            return Self::decode_encryption(&bytes);
        }
        let file = Self::read_legacy(&bytes, ENCRYPTION_KIND, ENCRYPTION_ALGORITHM)?;
        let key = RecipientEncryptionKey::from_bytes(&hex_id(&file.secret_key)?)?;
        let public = key.public_key();
        ensure(
            hex(&public) == file.public_key
                && hex(&encryption_key_id(public)?) == file.header.key_id,
            "key-file-mismatch",
        )?;
        Ok((key, file))
    }
    pub fn load(path: &Path) -> Result<(SigningKey, Self)> {
        let bytes = read_private(path)?;
        if !is_json(&bytes) {
            return Self::decode_signing(&bytes);
        }
        let file = Self::read_legacy(&bytes, SIGNING_KIND, SIGNING_ALGORITHM)?;
        let secret: [u8; 32] = hex_id(&file.secret_key)?;
        let key = SigningKey::from_bytes(&secret);
        let public = key.verifying_key().to_bytes();
        ensure(
            hex(&public) == file.public_key && hex(&key_id(public)?) == file.header.key_id,
            "key-file-mismatch",
        )?;
        Ok((key, file))
    }
    fn decode_signing(bytes: &[u8]) -> Result<(SigningKey, Self)> {
        Self::decode_binary(
            bytes,
            KeyKind::RoleSigning,
            SIGNING_ALGORITHM,
            |secret, role, run, epoch| {
                let key = SigningKey::from_bytes(secret);
                let file = Self::new(&key, role, run, epoch)?;
                Ok((key, file))
            },
        )
    }
    fn decode_encryption(bytes: &[u8]) -> Result<(RecipientEncryptionKey, Self)> {
        Self::decode_binary(
            bytes,
            KeyKind::RecipientEncryption,
            ENCRYPTION_ALGORITHM,
            |secret, role, run, epoch| {
                let key = RecipientEncryptionKey::from_bytes(secret)?;
                let file = Self::new_encryption(&key, role, run, epoch)?;
                Ok((key, file))
            },
        )
    }
    /// Decode a binary role key file of `kind`. `rebuild` makes the canonical file of the
    /// secret; the body and the key ID must equal it.
    fn decode_binary<K>(
        bytes: &[u8],
        kind: KeyKind,
        backend: &str,
        rebuild: impl FnOnce(&[u8; 32], &str, Option<Id>, u32) -> Result<(K, Self)>,
    ) -> Result<(K, Self)> {
        let (header, body) = BinaryKeyHeader::decode(bytes)?;
        ensure(
            header.kind == kind && header.backend == backend && header.relation_id.is_empty(),
            "key-file-header",
        )?;
        let (role, created_run, secret): (String, String, String) =
            serde_json::from_slice(body).map_err(|_| ContractError("key-file-encoding"))?;
        let context = if created_run.is_empty() {
            None
        } else {
            Some(hex_id(&created_run)?)
        };
        let (key, canonical) = rebuild(&hex_id(&secret)?, &role, context, header.key_epoch)?;
        ensure(canonical.body()? == body, "key-file-encoding")?;
        ensure(
            hex_id(&canonical.header.key_id)? == header.key_id,
            "key-file-mismatch",
        )?;
        Ok((key, canonical))
    }
    pub fn public(&self) -> Result<[u8; 32]> {
        hex_id(&self.public_key)
    }
}

/// Issuer-signed enrollment with wall-clock bounds, scoped to one run `session` and role.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Enrollment {
    pub version: u32,
    pub role: String,
    pub key: [u8; 32],
    pub session: Id,
    pub not_before: u64,
    pub not_after: u64,
    pub issuer: [u8; 32],
    pub signature: Vec<u8>,
}
impl Enrollment {
    fn body(&self) -> Result<Id> {
        hash(
            "role-enrollment-v1",
            &(
                self.version,
                &self.role,
                self.key,
                self.session,
                self.not_before,
                self.not_after,
                self.issuer,
            ),
        )
    }
    pub fn issue(
        issuer: &SigningKey,
        role: &str,
        key: [u8; 32],
        session: Id,
        not_before: u64,
        validity: u64,
    ) -> Result<Self> {
        let mut e = Self {
            version: 1,
            role: role.into(),
            key,
            session,
            not_before,
            not_after: not_before
                .checked_add(validity)
                .ok_or(ContractError("enrollment-validity"))?,
            issuer: issuer.verifying_key().to_bytes(),
            signature: vec![],
        };
        e.signature = sign(issuer, e.body()?);
        Ok(e)
    }
    /// Checked by the authority against its own clock at `hello` and at admission.
    pub fn check(
        &self,
        issuer: [u8; 32],
        retired: &[[u8; 32]],
        session: Id,
        role: &str,
        key: [u8; 32],
        now: u64,
    ) -> Result<()> {
        ensure(!retired.contains(&self.issuer), "retired-issuer")?;
        ensure(self.issuer == issuer, "untrusted-issuer")?;
        verify(self.issuer, self.body()?, &self.signature)?;
        ensure(
            self.version == 1 && self.session == session && self.role == role && self.key == key,
            "enrollment-out-of-scope",
        )?;
        ensure(
            self.not_before <= now && now < self.not_after,
            "enrollment-expired",
        )
    }
}

pub fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Authority-signed export of the ledger's revoked credential serials.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RevocationList {
    pub version: u32,
    pub authority: [u8; 32],
    pub writer_epoch: u64,
    pub serials: Vec<Id>,
    pub signature: Vec<u8>,
}
impl RevocationList {
    fn body(&self) -> Result<Id> {
        hash(
            "revocation-list-v1",
            &(
                self.version,
                self.authority,
                self.writer_epoch,
                &self.serials,
            ),
        )
    }
    pub fn export(ledger: &Ledger, authority: &SigningKey) -> Result<Self> {
        ensure(
            ledger.authority_key() == authority.verifying_key().to_bytes(),
            "untrusted-round-authority",
        )?;
        let mut list = Self {
            version: 1,
            authority: ledger.authority_key(),
            writer_epoch: ledger.writer_epoch()?,
            serials: ledger.revoked()?,
            signature: vec![],
        };
        list.signature = sign(authority, list.body()?);
        Ok(list)
    }
    pub fn verify(&self, authority: [u8; 32]) -> Result<()> {
        ensure(self.authority == authority, "untrusted-round-authority")?;
        verify(authority, self.body()?, &self.signature)
    }
}

/// Rotate the authority key of a ledger; returns the hand-over record.
pub fn rotate_authority(ledger: &mut Ledger, new: &SigningKey) -> Result<RotationRecord> {
    ledger.rotate_authority(new)
}

pub fn unhex_vec(text: &str) -> Result<Vec<u8>> {
    unhex(text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::Hello;
    use crate::testkit::Kit;
    use fzkml_core::aggregation::{
        Credential, LedgerRead, LedgerView, Permit, TrustAnchors, export_receipt, verify_receipt,
    };
    use std::collections::BTreeSet;
    use std::path::PathBuf;

    #[test]
    fn authority_rotation_chain_verifies_in_receipt() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let first = kit.release(&mut ledger);
        let new = SigningKey::generate(&mut rand::rngs::OsRng);
        let record = rotate_authority(&mut ledger, &new).unwrap();
        record.verify().unwrap();
        drop(ledger);
        // Second run under the new authority, from the released head.
        kit.next_round(&first, new.clone(), [42; 32]);
        let mut ledger = kit.writer();
        let second = kit.release(&mut ledger);
        let view = LedgerView::open(&kit.ledger_path()).unwrap();
        let receipt = export_receipt(&view, second.context, &kit.verifying()).unwrap();
        assert_eq!(receipt.authority_chain, vec![record.clone()]);
        assert_eq!(receipt.certificate.rotations, vec![record.id().unwrap()]);
        let anchors = kit.anchors(kit.first_authority());
        assert_eq!(
            verify_receipt(&receipt, &anchors).unwrap(),
            second.release_id
        );
        // Without the hand-over record the new key is not trusted.
        let mut broken = receipt.clone();
        broken.authority_chain.clear();
        assert!(verify_receipt(&broken, &anchors).is_err());
        let rotation_bytes = serde_json::to_vec(&record).unwrap().len();
        eprintln!("rotation record bytes {rotation_bytes}");
    }

    /// OS-03 (#192): the receipt carries the verifying-key file, and the verifier binds
    /// its header to the anchors' relation and key epoch.
    #[test]
    fn receipt_verifying_key_file_bound_to_relation_and_epoch() {
        use fzkml_core::aggregation::{KeyHeader, Parameters};
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let released = kit.release(&mut ledger);
        drop(ledger);
        let view = LedgerView::open(&kit.ledger_path()).unwrap();
        let receipt = export_receipt(&view, released.context, &kit.verifying()).unwrap();
        let anchors = kit.anchors(kit.first_authority());
        assert_eq!(
            verify_receipt(&receipt, &anchors).unwrap(),
            released.release_id
        );
        let file = unhex(&receipt.verifying_key).unwrap();
        assert!(file.starts_with(b"FZKMLKEY"));
        let relation = Parameters::relation_id().unwrap();
        for (relation_id, key_epoch) in [
            (relation, anchors.key_epoch + 1),
            ([7; 32], anchors.key_epoch),
        ] {
            let mut other = receipt.clone();
            other.verifying_key = hex(&kit
                .parameters
                .verifying_key_file(relation_id, key_epoch)
                .unwrap());
            assert_eq!(
                verify_receipt(&other, &anchors).err(),
                Some(ContractError("key-epoch-mismatch"))
            );
        }
        // The bare compressed key (the earlier receipt form) has no header: refused.
        let (_, body) = KeyHeader::decode(&file).unwrap();
        let mut bare = receipt.clone();
        bare.verifying_key = hex(body);
        assert_eq!(
            verify_receipt(&bare, &anchors).err(),
            Some(ContractError("key-file-header"))
        );
    }

    #[test]
    fn old_authority_key_permit_refused_after_rotation() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let first = kit.release(&mut ledger);
        let old = kit.authority.clone();
        let new = SigningKey::generate(&mut rand::rngs::OsRng);
        rotate_authority(&mut ledger, &new).unwrap();
        // A round naming the old authority is refused by the rotated ledger.
        let mut stale = kit.context.clone();
        stale.session = [43; 32];
        stale.round = 1;
        stale.parent = first.child.clone();
        stale.parent_release = Some(first.release_id);
        assert_eq!(
            ledger.begin(&stale).err(),
            Some(ContractError("untrusted-round-authority"))
        );
        drop(ledger);
        kit.next_round(&first, new, [44; 32]);
        let mut ledger = kit.writer();
        ledger.begin(&kit.context).unwrap();
        kit.admit_all(&mut ledger);
        let (root, _) = ledger.freeze(&kit.context).unwrap();
        // A permit forged with the retired key for the new context does not verify.
        let id = kit.context.id().unwrap();
        let release_id = fzkml_core::aggregation::hash("one-release-v1", &(id, root)).unwrap();
        let body =
            fzkml_core::aggregation::hash("release-permit-v1", &(id, root, release_id)).unwrap();
        let forged = Permit {
            context: id,
            accepted_root: root,
            release_id,
            signature: sign(&old, body),
        };
        let accepted = ledger.accepted_contributions(id).unwrap();
        assert_eq!(
            kit.recipients[0]
                .aggregate(&kit.context, &forged, &accepted)
                .err(),
            Some(ContractError("authentication-failed"))
        );
    }

    #[test]
    fn credential_from_retired_issuer_refused() {
        let kit = Kit::new();
        let retired = kit.issuer.clone();
        let replacement = SigningKey::generate(&mut rand::rngs::OsRng);
        let client = SigningKey::generate(&mut rand::rngs::OsRng);
        let enrollment = Enrollment::issue(
            &retired,
            "client",
            client.verifying_key().to_bytes(),
            kit.context.session,
            100,
            60,
        )
        .unwrap();
        let retired_list = [retired.verifying_key().to_bytes()];
        assert_eq!(
            enrollment
                .check(
                    replacement.verifying_key().to_bytes(),
                    &retired_list,
                    kit.context.session,
                    "client",
                    client.verifying_key().to_bytes(),
                    120
                )
                .err(),
            Some(ContractError("retired-issuer"))
        );
        // Issuer rotation by manifest: a credential signed by the retired issuer fails
        // against a context naming the replacement issuer.
        let credential = Credential::issue(
            &retired,
            [1; 32],
            [11; 32],
            client.verifying_key().to_bytes(),
            0,
            1000,
        )
        .unwrap();
        let mut context = kit.context.clone();
        context.issuer = replacement.verifying_key().to_bytes();
        assert!(credential.verify(&context).is_err());
        let mut manifest = kit.manifest.clone();
        manifest.retired_issuers = vec![context.issuer];
        manifest.context = context;
        assert_eq!(
            manifest.check().err(),
            Some(ContractError("retired-issuer"))
        );
    }

    #[test]
    fn ledger_opened_with_wrong_authority_key_refused() {
        let kit = Kit::new();
        drop(kit.writer());
        let other = SigningKey::generate(&mut rand::rngs::OsRng);
        assert_eq!(
            Ledger::open_writer(
                &kit.ledger_path(),
                other,
                kit.context.issuer,
                &kit.context.parent
            )
            .err(),
            Some(ContractError("wrong-ledger-authority-or-genesis"))
        );
    }

    // Subprocess entry: rotate with fault point R1 armed (exit inside the transaction).
    #[test]
    fn rotation_worker() {
        let Ok(dir) = std::env::var("FZKML_ROTATION_WORKER") else {
            return;
        };
        let dir = std::path::PathBuf::from(dir);
        let (old, _) = RoleKeyFile::load(&dir.join("authority.key")).unwrap();
        let (new, _) = RoleKeyFile::load(&dir.join("new-authority.key")).unwrap();
        let kit: crate::testkit::Saved =
            serde_json::from_slice(&std::fs::read(dir.join("kit.json")).unwrap()).unwrap();
        let mut ledger =
            Ledger::open_writer(&dir.join("ledger.sqlite"), old, kit.issuer, &kit.genesis).unwrap();
        let _ = ledger.rotate_authority(&new);
        std::process::exit(1); // only reached if the fault point did not fire
    }

    #[test]
    fn rotation_interrupted_before_commit_leaves_old_key_active() {
        let kit = Kit::new();
        drop(kit.writer());
        let dir = kit.dir();
        RoleKeyFile::new(&kit.authority, "authority", None, 1)
            .unwrap()
            .save(&dir.join("authority.key"))
            .unwrap();
        let new = SigningKey::generate(&mut rand::rngs::OsRng);
        RoleKeyFile::new(&new, "authority", None, 2)
            .unwrap()
            .save(&dir.join("new-authority.key"))
            .unwrap();
        std::fs::write(
            dir.join("kit.json"),
            serde_json::to_vec(&kit.saved()).unwrap(),
        )
        .unwrap();
        let status = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "keys::tests::rotation_worker", "--nocapture"])
            .env("FZKML_ROTATION_WORKER", &dir)
            .env("FZKML_FAULT", "R1")
            .status()
            .unwrap();
        assert_eq!(status.code(), Some(86));
        let ledger = kit.writer();
        assert!(ledger.rotations().unwrap().is_empty());
        assert_eq!(ledger.authority_key(), kit.first_authority());
        drop(ledger);
        assert_eq!(
            Ledger::open(
                &kit.ledger_path(),
                new,
                kit.context.issuer,
                &kit.context.parent
            )
            .err(),
            Some(ContractError("wrong-ledger-authority-or-genesis"))
        );
    }

    #[test]
    fn recipient_encryption_key_file_private_and_typed() {
        let kit = Kit::new();
        let path = kit.dir().join("recipient-1-encryption.key");
        let (key, file) = generate_encryption("recipient-1", None, 1).unwrap();
        file.save(&path).unwrap();
        let (loaded, read) = RoleKeyFile::load_encryption(&path).unwrap();
        assert_eq!(loaded.public_key(), key.public_key());
        assert_eq!(read.public().unwrap(), key.public_key());
        assert_eq!(
            (read.header.kind.as_str(), read.header.algorithm.as_str()),
            (ENCRYPTION_KIND, ENCRYPTION_ALGORITHM)
        );
        // Neither loader accepts the other kind of key file.
        assert_eq!(
            RoleKeyFile::load(&path).err().map(|e| e.0),
            Some("key-file-header")
        );
        let signing = kit.dir().join("recipient-1.key");
        generate("recipient-1", None, 1)
            .unwrap()
            .1
            .save(&signing)
            .unwrap();
        assert_eq!(
            RoleKeyFile::load_encryption(&signing).err().map(|e| e.0),
            Some("key-file-header")
        );
        // The file is the OS-03 binary header (kind 4) with the OS-17 role body.
        let bytes = read_private(&path).unwrap();
        let (mut header, body) = BinaryKeyHeader::decode(&bytes).unwrap();
        assert_eq!(header.kind, KeyKind::RecipientEncryption);
        assert_eq!(header.backend, ENCRYPTION_ALGORITHM);
        assert!(header.relation_id.is_empty());
        assert_eq!(header.key_epoch, 1);
        assert_eq!(header.key_id, encryption_key_id(key.public_key()).unwrap());
        let refused = |bytes: &[u8]| RoleKeyFile::decode_encryption(bytes).err().map(|e| e.0);
        assert_eq!(
            refused(&bytes[..bytes.len() - 1]),
            Some("key-file-encoding")
        );
        assert_eq!(
            refused(&[&bytes[..], &[0]].concat()),
            Some("key-file-encoding")
        );
        header.key_id[0] ^= 1;
        assert_eq!(
            refused(&header.encode(body).unwrap()),
            Some("key-file-mismatch")
        );
        header.key_id[0] ^= 1;
        header.backend = SIGNING_ALGORITHM.into();
        assert_eq!(
            refused(&header.encode(body).unwrap()),
            Some("key-file-header")
        );
        // A JSON file written before this format still loads as the same key.
        let legacy = kit.dir().join("legacy-encryption.key");
        write_private(&legacy, &serde_json::to_vec_pretty(&file).unwrap()).unwrap();
        let (loaded, _) = RoleKeyFile::load_encryption(&legacy).unwrap();
        assert_eq!(loaded.public_key(), key.public_key());
        assert_eq!(
            RoleKeyFile::load(&legacy).err().map(|e| e.0),
            Some("key-file-header")
        );
        // A legacy secret that does not match the recorded public key is refused.
        let mut value: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&legacy).unwrap()).unwrap();
        value["public_key"] = hex(&RecipientEncryptionKey::generate().public_key()).into();
        let edited = kit.dir().join("edited-encryption.key");
        write_private(&edited, &serde_json::to_vec(&value).unwrap()).unwrap();
        assert_eq!(
            RoleKeyFile::load_encryption(&edited).err().map(|e| e.0),
            Some("key-file-mismatch")
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                std::fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o600
            );
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o640)).unwrap();
            assert_eq!(
                RoleKeyFile::load_encryption(&path).err().map(|e| e.0),
                Some("private-file-permissions")
            );
        }
    }

    #[test]
    fn binary_role_key_header_and_legacy_recovery_keep_the_same_identity() {
        let dir = Kit::new();
        let path = dir.dir().join("accountant.key");
        let (key, file) = generate("accountant", Some([9; 32]), 4).unwrap();
        file.save(&path).unwrap();
        let bytes = read_private(&path).unwrap();
        let (mut header, body) = BinaryKeyHeader::decode(&bytes).unwrap();
        assert_eq!(header.kind, KeyKind::RoleSigning);
        assert_eq!(header.backend, SIGNING_ALGORITHM);
        assert!(header.relation_id.is_empty());
        assert_eq!(header.key_epoch, 4);
        assert_eq!(
            header.key_id,
            key_id(key.verifying_key().to_bytes()).unwrap()
        );
        let (loaded, loaded_file) = RoleKeyFile::load(&path).unwrap();
        assert_eq!(loaded.verifying_key(), key.verifying_key());
        assert_eq!(loaded_file.role, "accountant");
        assert_eq!(loaded_file.created_run, hex(&[9; 32]));

        let mut legacy = file.clone();
        legacy.header.key_epoch = 0;
        let legacy = serde_json::to_vec(&legacy).unwrap();
        let backup = dir.dir().join("legacy-accountant.key");
        write_private(&backup, &legacy).unwrap();
        let (loaded, metadata) = RoleKeyFile::load(&backup).unwrap();
        assert_eq!(loaded.verifying_key(), key.verifying_key());
        assert_eq!(metadata.header.key_epoch, 0);
        assert!(read_private(&backup).unwrap() == legacy);

        header.key_id[0] ^= 1;
        assert_eq!(
            RoleKeyFile::decode_signing(&header.encode(body).unwrap()).err(),
            Some(ContractError("key-file-mismatch"))
        );
        assert_eq!(
            RoleKeyFile::decode_signing(&bytes[..bytes.len() - 1]).err(),
            Some(ContractError("key-file-encoding"))
        );
        let mut trailing = bytes.clone();
        trailing.push(0);
        assert_eq!(
            RoleKeyFile::decode_signing(&trailing).err(),
            Some(ContractError("key-file-encoding"))
        );
    }

    #[test]
    fn revocation_list_export_signed_and_role_key_file_private() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        ledger.revoke([9; 32]).unwrap();
        let list = RevocationList::export(&ledger, &kit.authority).unwrap();
        list.verify(kit.first_authority()).unwrap();
        assert_eq!(list.serials, vec![[9; 32]]);
        let path = kit.dir().join("recipient-1.key");
        let (key, file) = generate("recipient-1", None, 1).unwrap();
        file.save(&path).unwrap();
        let (loaded, header) = RoleKeyFile::load(&path).unwrap();
        assert_eq!(loaded.to_bytes(), key.to_bytes());
        assert_eq!(header.header.kind, "role-signing");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
            assert_eq!(
                RoleKeyFile::load(&path).err().map(|e| e.0),
                Some("private-file-permissions")
            );
        }
        let anchors: TrustAnchors = kit.anchors(kit.first_authority());
        assert_eq!(anchors.version, "fzkml-anchors-v1");
    }

    // #346: `rotate-authority` key files. A real operator setup per test, rotated through
    // `roles::rotate_authority` (the CLI command's body).
    struct Rotation {
        setup: crate::roles::Setup,
        ledger: PathBuf,
        _kit: Kit,
    }
    impl Rotation {
        fn new() -> Self {
            let kit = Kit::new();
            let dir = kit.dir().join("setup");
            crate::roles::setup(&dir, 3600, now().saturating_sub(60)).unwrap();
            Self {
                setup: crate::roles::Setup(dir),
                ledger: kit.dir().join("rotation-ledger.sqlite"),
                _kit: kit,
            }
        }
        fn keys(&self, name: &str) -> PathBuf {
            self.setup.0.join("keys").join(name)
        }
        fn bytes(&self, name: &str) -> Vec<u8> {
            std::fs::read(self.keys(name)).unwrap()
        }
        fn exists(&self, name: &str) -> bool {
            std::fs::symlink_metadata(self.keys(name)).is_ok()
        }
        fn public(&self, name: &str) -> [u8; 32] {
            RoleKeyFile::load(&self.keys(name))
                .unwrap()
                .0
                .verifying_key()
                .to_bytes()
        }
        fn epoch(&self, name: &str) -> u32 {
            RoleKeyFile::load(&self.keys(name))
                .unwrap()
                .1
                .header
                .key_epoch
        }
        fn open(&self, name: &str) -> Result<Ledger> {
            let (key, _) = RoleKeyFile::load(&self.keys(name))?;
            let manifest = self.setup.manifest()?;
            Ledger::open(
                &self.ledger,
                key,
                manifest.context.issuer,
                &self.setup.genesis()?,
            )
        }
        fn rotate(&self) -> Result<RotationRecord> {
            crate::roles::rotate_authority(&self.setup, &self.ledger)
        }
        /// Run the rotation in a child process with `fault` armed; it exits with 86.
        fn rotate_with_fault(&self, fault: &str) {
            let status = std::process::Command::new(std::env::current_exe().unwrap())
                .args([
                    "--exact",
                    "keys::tests::rotation_files_worker",
                    "--nocapture",
                ])
                .env("FZKML_ROTATION_FILES_WORKER", &self.setup.0)
                .env("FZKML_ROTATION_FILES_LEDGER", &self.ledger)
                .env("FZKML_FAULT", fault)
                .status()
                .unwrap();
            assert_eq!(status.code(), Some(86), "fault {fault} did not fire");
        }
    }
    const PENDING: &str = crate::roles::PENDING_AUTHORITY_KEY;
    fn retired(sequence: u64) -> String {
        crate::roles::retired_authority_key(sequence)
    }
    fn abandoned(public: &[u8; 32]) -> String {
        format!("authority.abandoned-{}.key", hex(public))
    }

    // Subprocess entry for `Rotation::rotate_with_fault`.
    #[test]
    fn rotation_files_worker() {
        let (Ok(setup), Ok(ledger)) = (
            std::env::var("FZKML_ROTATION_FILES_WORKER"),
            std::env::var("FZKML_ROTATION_FILES_LEDGER"),
        ) else {
            return;
        };
        let _ = crate::roles::rotate_authority(
            &crate::roles::Setup(PathBuf::from(setup)),
            Path::new(&ledger),
        );
        std::process::exit(1); // only reached if the fault point did not fire
    }

    #[test]
    fn two_rotations_in_one_second_keep_both_retired_keys() {
        let r = Rotation::new();
        let k0 = r.bytes("authority.key");
        let first = r.rotate().unwrap();
        let k1 = r.bytes("authority.key");
        let second = r.rotate().unwrap();
        assert_eq!((first.sequence, second.sequence), (1, 2));
        assert_eq!(first.new, second.old);
        // Each retired file holds the key its rotation replaced, as a loadable 0600 file.
        assert_eq!(r.bytes(&retired(1)), k0);
        assert_eq!(r.bytes(&retired(2)), k1);
        assert_eq!(r.public(&retired(1)), first.old);
        assert_eq!(r.public(&retired(2)), second.old);
        assert_eq!(r.public("authority.key"), second.new);
        assert!(!r.exists(PENDING));
        let authority = r
            .setup
            .0
            .join("keys")
            .read_dir()
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .filter(|n| n.starts_with("authority"))
            .collect::<BTreeSet<_>>();
        assert_eq!(
            authority,
            BTreeSet::from(["authority.key".into(), retired(1), retired(2)])
        );
        // Only the newest key opens the ledger.
        assert_eq!(
            r.open("authority.key").unwrap().rotations().unwrap().len(),
            2
        );
        for old in [retired(1), retired(2)] {
            assert_eq!(
                r.open(&old).err(),
                Some(ContractError("wrong-ledger-authority-or-genesis"))
            );
        }
    }

    /// #346: successive authority keys carry distinct, increasing `key_epoch` values, also
    /// when an interrupted rotation is finished or replaced by a re-run.
    #[test]
    fn successive_authority_keys_have_distinct_epochs() {
        let r = Rotation::new();
        assert_eq!(r.epoch("authority.key"), 1);
        r.rotate().unwrap();
        assert_eq!((r.epoch(&retired(1)), r.epoch("authority.key")), (1, 2));
        // Stopped after the commit of rotation 2: the re-run installs that same key.
        r.rotate_with_fault("R2");
        assert_eq!(r.epoch(PENDING), 3);
        r.rotate().unwrap();
        assert_eq!((r.epoch(&retired(2)), r.epoch("authority.key")), (2, 3));
        // Stopped before the commit of rotation 3: the key that never signed for the ledger
        // is set aside, and the one that replaces it takes the same epoch.
        r.rotate_with_fault("R1");
        let stale = r.public(PENDING);
        r.rotate().unwrap();
        assert_eq!((r.epoch(&retired(3)), r.epoch("authority.key")), (3, 4));
        assert_eq!(r.epoch(&abandoned(&stale)), 4);
    }

    /// A setup rotated before #346 holds epoch 1 in its current key although the ledger
    /// has a rotation: the next key's epoch follows the ledger, so it still differs.
    #[test]
    fn authority_epoch_follows_the_ledger_not_the_previous_key_file() {
        let r = Rotation::new();
        r.rotate().unwrap();
        let (key, _) = RoleKeyFile::load(&r.keys("authority.key")).unwrap();
        std::fs::remove_file(r.keys("authority.key")).unwrap();
        RoleKeyFile::new(&key, "authority", None, 1)
            .unwrap()
            .save(&r.keys("authority.key"))
            .unwrap();
        r.rotate().unwrap();
        assert_eq!((r.epoch(&retired(2)), r.epoch("authority.key")), (1, 3));
    }

    #[test]
    fn rotation_refuses_retired_name_holding_another_key() {
        let r = Rotation::new();
        let k0 = r.bytes("authority.key");
        // A different key already sits at the name rotation 1 would use.
        generate("authority", None, 1)
            .unwrap()
            .1
            .save(&r.keys(&retired(1)))
            .unwrap();
        let foreign = r.bytes(&retired(1));
        assert_eq!(r.rotate().err(), Some(ContractError("setup-write")));
        // Nothing moved: same files, ledger still under the original key, no rotation.
        assert_eq!(r.bytes("authority.key"), k0);
        assert_eq!(r.bytes(&retired(1)), foreign);
        assert!(!r.exists(PENDING));
        assert!(
            r.open("authority.key")
                .unwrap()
                .rotations()
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn rotation_refused_by_ledger_leaves_files_unchanged() {
        let r = Rotation::new();
        let manifest = r.setup.manifest().unwrap();
        let mut ledger = Ledger::open_writer(
            &r.ledger,
            r.setup.key("authority").unwrap(),
            manifest.context.issuer,
            &r.setup.genesis().unwrap(),
        )
        .unwrap();
        let hello = Hello::new(
            &manifest,
            "operator",
            "start",
            &r.setup.key("operator").unwrap(),
        )
        .unwrap();
        crate::api::start(&mut ledger, &manifest, &hello).unwrap();
        drop(ledger);
        let k0 = r.bytes("authority.key");
        assert_eq!(
            r.rotate().err(),
            Some(ContractError("rotation-with-active-round"))
        );
        assert_eq!(r.bytes("authority.key"), k0);
        assert!(!r.exists(PENDING));
        assert!(!r.exists(&retired(1)));
    }

    #[test]
    fn rotation_interrupted_after_commit_is_finished_by_rerun() {
        let r = Rotation::new();
        let k0 = r.bytes("authority.key");
        let p0 = r.public("authority.key");
        r.rotate_with_fault("R2");
        // The ledger committed: it answers to the pending key only. The old key is still
        // `authority.key`; the new secret exists only as the pending file.
        assert_eq!(r.open(PENDING).unwrap().rotations().unwrap().len(), 1);
        assert_eq!(
            r.open("authority.key").err(),
            Some(ContractError("wrong-ledger-authority-or-genesis"))
        );
        assert_eq!(r.bytes("authority.key"), k0);
        let pending = r.bytes(PENDING);
        let p1 = r.public(PENDING);
        // The re-run finishes the install and reports the committed record; no second
        // rotation.
        let record = r.rotate().unwrap();
        assert_eq!((record.sequence, record.old, record.new), (1, p0, p1));
        assert_eq!(r.bytes("authority.key"), pending);
        assert_eq!(r.bytes(&retired(1)), k0);
        assert!(!r.exists(PENDING));
        assert_eq!(
            r.open("authority.key").unwrap().rotations().unwrap().len(),
            1
        );
        // A further run is an ordinary second rotation.
        assert_eq!(r.rotate().unwrap().sequence, 2);
        assert_eq!(r.bytes(&retired(2)), pending);
    }

    #[test]
    fn rotation_interrupted_before_commit_discards_pending_and_rotates_on_rerun() {
        let r = Rotation::new();
        let k0 = r.bytes("authority.key");
        r.rotate_with_fault("R1");
        // The transaction never committed: the ledger still answers to the old key.
        assert!(
            r.open("authority.key")
                .unwrap()
                .rotations()
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            r.open(PENDING).err(),
            Some(ContractError("wrong-ledger-authority-or-genesis"))
        );
        assert_eq!(r.bytes("authority.key"), k0);
        assert!(!r.exists(&retired(1)));
        let stale = r.public(PENDING);
        let stale_bytes = r.bytes(PENDING);
        // The re-run moves the stale pending key aside (never deletes it) and rotates
        // with a fresh one.
        let record = r.rotate().unwrap();
        assert_eq!(record.sequence, 1);
        assert_ne!(record.new, stale);
        assert_eq!(r.public("authority.key"), record.new);
        assert_eq!(r.bytes(&retired(1)), k0);
        assert!(!r.exists(PENDING));
        assert_eq!(r.bytes(&abandoned(&stale)), stale_bytes);
        // The kept-aside key is a private key file like the others (0600, one link).
        read_private(&r.keys(&abandoned(&stale))).unwrap();
    }

    #[test]
    fn rerun_after_commit_rewrites_a_torn_retired_copy() {
        let r = Rotation::new();
        let k0 = r.bytes("authority.key");
        r.rotate_with_fault("R2");
        // A crash while the retired copy was written leaves a prefix of the old key file
        // (empty, or cut short).
        for torn in [&k0[..0], &k0[..k0.len() / 2]] {
            let _ = std::fs::remove_file(r.keys(&retired(1)));
            write_private(&r.keys(&retired(1)), torn).unwrap();
            assert_eq!(r.bytes(&retired(1)), torn);
        }
        let record = r.rotate().unwrap();
        assert_eq!(record.sequence, 1);
        assert_eq!(r.bytes(&retired(1)), k0);
        assert_eq!(r.public("authority.key"), record.new);
        assert!(!r.exists(PENDING));
    }

    #[test]
    fn rerun_with_another_ledger_never_deletes_the_pending_key() {
        let r = Rotation::new();
        r.rotate_with_fault("R2");
        let pending = r.bytes(PENDING);
        let committed = r.public(PENDING);
        // A mistyped, missing ledger path is refused; nothing changes.
        let missing = r.ledger.with_extension("typo");
        assert_eq!(
            crate::roles::rotate_authority(&r.setup, &missing).err(),
            Some(ContractError("setup-read"))
        );
        assert!(!missing.exists());
        assert_eq!(r.bytes(PENDING), pending);
        // Another existing ledger still bound to the old key: that ledger rotates, and the
        // pending key, which the first ledger needs, is kept aside.
        let other = r.ledger.with_extension("other");
        let manifest = r.setup.manifest().unwrap();
        drop(
            Ledger::open_writer(
                &other,
                r.setup.key("authority").unwrap(),
                manifest.context.issuer,
                &r.setup.genesis().unwrap(),
            )
            .unwrap(),
        );
        crate::roles::rotate_authority(&r.setup, &other).unwrap();
        assert!(!r.exists(PENDING));
        assert_eq!(r.bytes(&abandoned(&committed)), pending);
        read_private(&r.keys(&abandoned(&committed))).unwrap();
        // The first ledger still opens with the kept key.
        assert_eq!(
            r.open(&abandoned(&committed))
                .unwrap()
                .rotations()
                .unwrap()
                .len(),
            1
        );
    }
}
