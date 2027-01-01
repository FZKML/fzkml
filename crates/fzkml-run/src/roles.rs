//! Role processes (OS-11 (#199)): authority, coordinator, three recipients and clients
//! run as separate OS processes with separate 0600 key files and talk over the local
//! transport. Setup (`setup`) is run by the operator (DEC-5 default); the operator
//! therefore holds the Groth16 setup trapdoor and every key it generates.
//!
//! Groth16 keys are OS-03 (#192) key files in `proof-keys/`, written by `setup_epoch`
//! with a key registry and setup record. Every role resolves its key through the
//! registry by the manifest's `(proof_key, relation_id, key_epoch)`.
use crate::api::{self, Hello, MANIFEST_VERSION, Manifest, ModelBinding};
use crate::client_retry::{Material, RetryCache};
use crate::keys::{Enrollment, RoleKeyFile, now};
use crate::load::{Bounds, Gate, retry_overload};
use crate::transport::{Connection, Message, bind, serve};
use crate::{Result, ensure, hex_id, ops, profile};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    AggregateShare, Availability, CONTEXT_VERSION, Client, Contribution, Credential,
    DurableRecipient, FIRST_V2_KEY_EPOCH, Id, KeyRegistry, Ledger, LedgerRead, LedgerView,
    Parameters, Profile, Recipient, RecipientEncryptionKey, RotationRecord, SealedPacket, State,
    TrustAnchors, VerifiedAdmission, Verifier, Witness, certify_encryption_key, hex, setup_epoch,
    skip_successor, unhex, verify_authority_chain,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

/// Original synthetic fixture inputs (x, y) for clients 1..3; no witness on the CLI.
pub const FIXTURE: [(i64, i64); 3] = [(16, 16), (-8, -16), (24, 8)];

fn json<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    serde_json::to_vec_pretty(value).map_err(|_| ContractError("frame-encoding"))
}
fn from_json<T: serde::de::DeserializeOwned>(bytes: &[u8]) -> Result<T> {
    serde_json::from_slice(bytes).map_err(|_| ContractError("frame-encoding"))
}
fn value<T: Serialize>(v: &T) -> Result<serde_json::Value> {
    serde_json::to_value(v).map_err(|_| ContractError("frame-encoding"))
}
fn take<T: serde::de::DeserializeOwned>(v: serde_json::Value) -> Result<T> {
    serde_json::from_value(v).map_err(|_| ContractError("frame-encoding"))
}
pub fn read_file(path: &Path) -> Result<Vec<u8>> {
    std::fs::read(path).map_err(|_| ContractError("setup-read"))
}

/// Paths inside an operator setup directory.
#[derive(Clone)]
pub struct Setup(pub PathBuf);
impl Setup {
    pub fn manifest(&self) -> Result<Manifest> {
        Manifest::decode(&read_file(&self.0.join("manifest.json"))?)
    }
    pub fn key(&self, role: &str) -> Result<SigningKey> {
        let (key, file) = RoleKeyFile::load(&self.0.join("keys").join(format!("{role}.key")))?;
        ensure(file.role == role, "key-file-mismatch")?;
        Ok(key)
    }
    /// Recipient `index`'s HPKE key (OS-28 (#216)), `keys/recipient-<index>-encryption.key`.
    pub fn encryption_key(&self, index: u8) -> Result<RecipientEncryptionKey> {
        let role = format!("recipient-{index}");
        let (key, file) = RoleKeyFile::load_encryption(
            &self.0.join("keys").join(format!("{role}-encryption.key")),
        )?;
        ensure(file.role == role, "key-file-mismatch")?;
        Ok(key)
    }
    /// OS-03 (#192) key directory: key files, `registry.json` and setup records.
    pub fn proof_keys(&self) -> PathBuf {
        self.0.join(PROOF_KEYS)
    }
    /// Verifying key of the manifest's proof key, resolved by the key registry: unknown
    /// key `unknown-proof-key`, revoked `revoked-proof-key`, another relation or epoch
    /// than the manifest's `key-epoch-mismatch`.
    pub fn verifier(&self) -> Result<Verifier> {
        let manifest = self.manifest()?;
        KeyRegistry::load(&self.proof_keys())?.resolve(
            &self.proof_keys(),
            manifest.proof_key,
            manifest.relation_id,
            manifest.key_epoch,
        )
    }
    /// Proving key of the manifest's proof key: resolved as in `verifier`, then loaded
    /// from the 0600 proving-key file the registry names, whose header must agree.
    pub fn parameters(&self) -> Result<Parameters> {
        let manifest = self.manifest()?;
        let dir = self.proof_keys();
        let registry = KeyRegistry::load(&dir)?;
        registry.resolve(
            &dir,
            manifest.proof_key,
            manifest.relation_id,
            manifest.key_epoch,
        )?;
        let wanted = hex(&manifest.proof_key);
        let name = registry
            .keys
            .iter()
            .find(|r| r.key_id == wanted)
            .and_then(|r| r.proving_key.clone())
            .ok_or(ContractError("unknown-proof-key"))?;
        let (parameters, header) = Parameters::load(&dir.join(name))?;
        ensure(
            header.key_id == manifest.proof_key
                && header.relation_id == manifest.relation_id
                && header.key_epoch == manifest.key_epoch,
            "key-epoch-mismatch",
        )?;
        Ok(parameters)
    }
    pub fn credential(&self, index: usize) -> Result<Credential> {
        from_json(&read_file(
            &self.0.join(format!("credentials/client-{index}.json")),
        )?)
    }
    pub fn enrollment(&self, index: usize) -> Result<Enrollment> {
        from_json(&read_file(
            &self.0.join(format!("enrollments/client-{index}.json")),
        )?)
    }
    pub fn genesis(&self) -> Result<State> {
        from_json(&read_file(&self.0.join("genesis.json"))?)
    }
}

/// Round deadline written into a v2 context (`expires_at`, UNIX seconds): admission is
/// refused after it (`round-expired`). One day after setup; a fixture value, not a policy.
pub const ROUND_LIFETIME_SECONDS: u64 = 86_400;

/// Recipients certify their encryption keys for `session` (signatures by the recipient
/// role keys, which the operator holds under DEC-5).
fn certify_recipients(
    context: &fzkml_core::aggregation::Context,
    recipient: impl Fn(usize) -> Result<SigningKey>,
) -> Result<[Vec<u8>; 3]> {
    let mut certificates: [Vec<u8>; 3] = Default::default();
    for (i, certificate) in certificates.iter_mut().enumerate() {
        *certificate = certify_encryption_key(
            &recipient(i + 1)?,
            context.session,
            (i + 1) as u8,
            context.recipient_encryption_keys[i],
        )?;
    }
    Ok(certificates)
}

/// Write `manifest.json` last and atomically: every command reads it first, so a setup
/// directory that a stop left incomplete is refused (`setup-read`) instead of starting a
/// round that cannot finish. Fault point `N1` is just before it.
fn write_manifest(dir: &Path, manifest: &Manifest) -> Result<()> {
    fzkml_core::aggregation::fault_point("N1");
    crate::commit::write_atomic(&dir.join("manifest.json"), &manifest.encode()?)
        .map_err(|_| ContractError("setup-write"))
}

#[derive(Serialize)]
pub struct SetupReport {
    pub run_id: String,
    pub session: String,
    pub proof_key: String,
    pub roles: Vec<(String, String)>,
}

/// Subdirectory of a setup holding the OS-03 (#192) Groth16 key files and registry.
pub const PROOF_KEYS: &str = "proof-keys";
/// Key epoch of the Groth16 key a fresh setup generates.
pub const KEY_EPOCH: u32 = FIRST_V2_KEY_EPOCH;

/// Operator setup for one synthetic pilot-a1 run: role keys, recipient HPKE keys,
/// Groth16 key files and registry, credentials, enrollments, signed manifest and trust anchors.
pub fn setup(dir: &Path, validity: u64, not_before: u64) -> Result<SetupReport> {
    for sub in ["", "keys", "credentials", "enrollments"] {
        std::fs::create_dir_all(dir.join(sub)).map_err(|_| ContractError("setup-write"))?;
    }
    let mut session = [0u8; 32];
    rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut session);
    let roles = [
        "authority",
        "issuer",
        "operator",
        "coordinator",
        "recipient-1",
        "recipient-2",
        "recipient-3",
        "client-1",
        "client-2",
        "client-3",
    ];
    let mut keys = Vec::new();
    for role in roles {
        let (key, file) = crate::keys::generate(role, None, 1)?;
        file.save(&dir.join("keys").join(format!("{role}.key")))?;
        keys.push(key);
    }
    let key = |role: &str| keys[roles.iter().position(|r| *r == role).unwrap_or(0)].clone();
    // Each recipient's HPKE key (OS-28 (#216)); the v2 context binds the public keys and
    // each recipient certifies its own for the session (`certify_recipients`).
    let mut encryption = [[0u8; 32]; 3];
    for (i, public) in encryption.iter_mut().enumerate() {
        let role = format!("recipient-{}", i + 1);
        let (secret, file) = crate::keys::generate_encryption(&role, None, 1)?;
        file.save(&dir.join("keys").join(format!("{role}-encryption.key")))?;
        *public = secret.public_key();
    }
    let record = setup_epoch(
        &dir.join(PROOF_KEYS),
        Profile::pinned_digest(),
        Parameters::relation_id()?,
        KEY_EPOCH,
    )?;
    let proof_key = hex_id(&record.key_id)?;
    let issuer = key("issuer");
    let genesis = State::new(8);
    let context = fzkml_core::aggregation::Context {
        version: CONTEXT_VERSION,
        profile_digest: Profile::pinned_digest(),
        relation_id: Parameters::relation_id()?,
        key_epoch: KEY_EPOCH,
        session,
        round: 0,
        parent: genesis.clone(),
        clients: [[1; 32], [2; 32], [3; 32]],
        weights: [1, 2, 1],
        recipients: std::array::from_fn(|i| {
            key(&format!("recipient-{}", i + 1))
                .verifying_key()
                .to_bytes()
        }),
        recipient_encryption_keys: encryption,
        issuer: issuer.verifying_key().to_bytes(),
        authority: key("authority").verifying_key().to_bytes(),
        proof_key,
        dimensions: 1,
        encoding: "dense-rne-offset80-v1".into(),
        max_corrupt_recipients: 1,
        max_unavailable_recipients: 1,
        max_contributions_per_entity: 1,
        supersedes: None,
        expires_at: now().saturating_add(ROUND_LIFETIME_SECONDS),
        parent_release: None,
    };
    let recipient_encryption_certificates =
        certify_recipients(&context, |i| Ok(key(&format!("recipient-{i}"))))?;
    for i in 1..=3u8 {
        let client = key(&format!("client-{i}")).verifying_key().to_bytes();
        let credential = Credential::issue(&issuer, [i; 32], [i + 10; 32], client, 0, 1000)?;
        std::fs::write(
            dir.join(format!("credentials/client-{i}.json")),
            json(&credential)?,
        )
        .map_err(|_| ContractError("setup-write"))?;
        let enrollment =
            Enrollment::issue(&issuer, "client", client, session, not_before, validity)?;
        std::fs::write(
            dir.join(format!("enrollments/client-{i}.json")),
            json(&enrollment)?,
        )
        .map_err(|_| ContractError("setup-write"))?;
    }
    let mut manifest = Manifest {
        version: MANIFEST_VERSION.into(),
        profile: profile::PROFILE.into(),
        registry_profile: profile::REGISTRY_PROFILE.into(),
        relation_id: Parameters::relation_id()?,
        proof_key,
        key_epoch: KEY_EPOCH,
        session,
        context,
        operators: vec![key("operator").verifying_key().to_bytes()],
        coordinator: key("coordinator").verifying_key().to_bytes(),
        enrollment_validity_seconds: validity,
        model: ModelBinding::pilot()?,
        recipient_encryption_certificates,
        retired_issuers: vec![],
        signature: vec![],
    };
    manifest.sign(&key("authority"))?;
    manifest.check()?;
    std::fs::write(dir.join("genesis.json"), json(&genesis)?)
        .map_err(|_| ContractError("setup-write"))?;
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: manifest.context.authority,
        issuer: manifest.context.issuer,
        proof_key: manifest.proof_key,
        relation_id: manifest.relation_id,
        profile: manifest.profile.clone(),
        key_epoch: manifest.key_epoch,
        retired_issuers: vec![],
    };
    std::fs::write(dir.join("anchors.json"), json(&anchors)?)
        .map_err(|_| ContractError("setup-write"))?;
    write_manifest(dir, &manifest)?;
    Ok(SetupReport {
        run_id: hex(&manifest.run_id()?),
        session: hex(&session),
        proof_key: record.key_id.clone(),
        roles: roles
            .iter()
            .zip(&keys)
            .map(|(r, k)| (r.to_string(), hex(&k.verifying_key().to_bytes())))
            .collect(),
    })
}

/// Current authority key file in `keys/`.
const AUTHORITY_KEY: &str = "authority.key";
/// New authority key written before the ledger commit of a rotation (#346).
pub const PENDING_AUTHORITY_KEY: &str = "authority.pending.key";

/// File name of the key retired by rotation `sequence` (#346): the ledger's rotation
/// sequence, so two rotations never share a name, also within one second.
pub fn retired_authority_key(sequence: u64) -> String {
    format!("authority.retired-{sequence}.key")
}

/// `key_epoch` in the header of the authority key that rotation `sequence` installs
/// (#346). `setup` writes epoch 1, so the first rotation's key has epoch 2. It follows
/// the ledger, not the previous key file, so it also grows for a setup whose earlier
/// rotations all wrote epoch 1. It is a label: the ledger and the hand-over records
/// identify an authority by its public key. The manifest's `key_epoch` is another
/// number (the proof parameters' epoch).
fn authority_key_epoch(sequence: u64) -> Result<u32> {
    sequence
        .checked_add(1)
        .and_then(|epoch| u32::try_from(epoch).ok())
        .ok_or(ContractError("key-file-header"))
}

fn sync_dir(dir: &Path) -> Result<()> {
    std::fs::File::open(dir)
        .and_then(|d| d.sync_all())
        .map_err(|_| ContractError("setup-write"))
}

/// What a file at a key name holds compared with the key file bytes `old` (#346).
#[derive(PartialEq)]
enum Existing {
    Absent,
    Same,
    /// A strict prefix of `old` (also empty): left by a crash while it was written.
    Torn,
    Other,
}
fn existing(path: &Path, old: &[u8]) -> Existing {
    match std::fs::symlink_metadata(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Existing::Absent,
        Ok(info) if info.is_file() => match std::fs::read(path) {
            Ok(bytes) if bytes == old => Existing::Same,
            Ok(bytes) if old.starts_with(&bytes) => Existing::Torn,
            _ => Existing::Other,
        },
        _ => Existing::Other,
    }
}

/// Write the key file bytes `old` at `path` without replacing another key: an existing
/// identical file is kept, a torn copy of `old` is rewritten, anything else is refused
/// (`setup-write`). Synced.
fn keep_copy(keys: &Path, path: &Path, old: &[u8]) -> Result<()> {
    match existing(path, old) {
        Existing::Same => return sync_dir(keys),
        Existing::Torn => {
            std::fs::remove_file(path).map_err(|_| ContractError("setup-write"))?;
        }
        Existing::Other => return Err(ContractError("setup-write")),
        Existing::Absent => {}
    }
    match crate::keys::write_private(path, old) {
        Ok(()) => sync_dir(keys),
        Err(ContractError("private-file-write")) => {
            let _ = std::fs::remove_file(path);
            Err(ContractError("setup-write"))
        }
        Err(_) => Err(ContractError("setup-write")),
    }
}

/// Rotate the authority key of `ledger` and of the setup's key files (OS-17, #346).
///
/// Order, so that every private key stays on disk at any interruption:
/// 1. write the new key to `keys/authority.pending.key` (create-new, synced);
/// 2. commit the rotation in the ledger (fault point `R1` is inside that transaction);
/// 3. copy the old key to `keys/authority.retired-<sequence>.key` (fault point `R2` is
///    just before it), then rename the pending file over `keys/authority.key` (fault
///    points `R3` just before the rename and `R4` just after it).
///
/// Until 3 ends, `keys/authority.key` still holds the old key. Before 1, a retired file
/// name that is taken by a different key is refused (`setup-write`) and nothing is
/// written. A re-run while `keys/authority.pending.key` exists repairs the files first,
/// and needs the same, existing `--ledger` (`setup-read` otherwise). If the ledger
/// already answers to the pending key (stopped after 2), step 3 is finished and the
/// committed record is returned; no second rotation happens. If the ledger still
/// answers to the current key (stopped before 2), the pending key is moved aside to
/// `keys/authority.abandoned-<public key>.key`, never deleted, and the rotation runs
/// afresh. A refusal by the ledger before its commit (for example
/// `rotation-with-active-round`) deletes the pending file this call wrote.
pub fn rotate_authority(setup: &Setup, ledger: &Path) -> Result<RotationRecord> {
    ops::ledger_present(ledger, true)?;
    let keys = setup.0.join("keys");
    let current = keys.join(AUTHORITY_KEY);
    let pending = keys.join(PENDING_AUTHORITY_KEY);
    let issuer = setup.manifest()?.context.issuer;
    let genesis = setup.genesis()?;
    let has_pending = std::fs::symlink_metadata(&pending).is_ok();
    // Repairing an interrupted rotation never creates a ledger: a mistyped path would
    // otherwise open, bound to the current key.
    ensure(
        !has_pending || std::fs::symlink_metadata(ledger).is_ok_and(|m| m.is_file()),
        "setup-read",
    )?;
    let mut writer = match Ledger::open_writer(ledger, setup.key("authority")?, issuer, &genesis) {
        Ok(writer) => writer,
        Err(ContractError("wrong-ledger-authority-or-genesis")) if has_pending => {
            // Stopped after the ledger commit: finish step 3 for the committed record.
            let (key, file) = RoleKeyFile::load(&pending)?;
            ensure(file.role == "authority", "key-file-mismatch")?;
            let public = key.verifying_key().to_bytes();
            let writer = Ledger::open_writer(ledger, key, issuer, &genesis)?;
            let record = writer
                .rotations()?
                .pop()
                .filter(|r| r.new == public)
                .ok_or(ContractError("authority-rotation-chain"))?;
            drop(writer);
            install(&keys, &current, &pending, record.sequence)?;
            return Ok(record);
        }
        Err(e) => return Err(e),
    };
    if has_pending {
        // Stopped before the ledger commit: this ledger still answers to the current key.
        // The pending key is kept aside (it may belong to another ledger), never deleted.
        let (key, _) = RoleKeyFile::load(&pending)?;
        let aside = keys.join(format!(
            "authority.abandoned-{}.key",
            hex(&key.verifying_key().to_bytes())
        ));
        keep_copy(&keys, &aside, &crate::keys::read_private(&pending)?)?;
        std::fs::remove_file(&pending).map_err(|_| ContractError("setup-write"))?;
        sync_dir(&keys)?;
    }
    let sequence = writer.rotations()?.len() as u64 + 1;
    let retired = keys.join(retired_authority_key(sequence));
    let old = crate::keys::read_private(&current)?;
    ensure(existing(&retired, &old) != Existing::Other, "setup-write")?;
    let epoch = authority_key_epoch(sequence)?;
    let (new, file) = crate::keys::generate("authority", None, epoch)?;
    match file.save(&pending) {
        Ok(()) => sync_dir(&keys)?,
        Err(ContractError("private-file-write")) => {
            let _ = std::fs::remove_file(&pending);
            return Err(ContractError("setup-write"));
        }
        // Another file already holds the name: leave it alone.
        Err(_) => return Err(ContractError("setup-write")),
    }
    let record = match writer.rotate_authority(&new) {
        Ok(record) => record,
        Err(e) => {
            drop(writer);
            // Delete the pending key only after a refusal before the commit (not a
            // database error, whose commit outcome is unknown), while the ledger still
            // answers to the current key, and only the file written here.
            let refused = e != ContractError("durable-ledger-operation");
            let still_current = setup
                .key("authority")
                .and_then(|key| Ledger::open(ledger, key, issuer, &genesis))
                .is_ok();
            let ours = RoleKeyFile::load(&pending)
                .is_ok_and(|(key, _)| key.verifying_key() == new.verifying_key());
            if refused && still_current && ours {
                let _ = std::fs::remove_file(&pending);
                let _ = sync_dir(&keys);
            }
            return Err(e);
        }
    };
    drop(writer);
    fzkml_core::aggregation::fault_point("R2");
    install(&keys, &current, &pending, record.sequence)?;
    Ok(record)
}

/// Step 3 of `rotate_authority`: keep the old key under its retired name, then move the
/// pending key over `authority.key`. Once the rename is done the rotation is complete,
/// so a later directory sync error is not reported (a re-run would rotate again).
fn install(keys: &Path, current: &Path, pending: &Path, sequence: u64) -> Result<()> {
    let old = crate::keys::read_private(current)?;
    keep_copy(keys, &keys.join(retired_authority_key(sequence)), &old)?;
    fzkml_core::aggregation::fault_point("R3");
    std::fs::rename(pending, current).map_err(|_| ContractError("setup-write"))?;
    fzkml_core::aggregation::fault_point("R4");
    let _ = sync_dir(keys);
    Ok(())
}

/// Operator setup for round 2 of a chain (OS-29 (#217)) in a new directory: the same
/// role keys, Groth16 parameters, credentials, genesis and trust anchors; a fresh
/// session; a context whose parent is `parent` (the previous round's released child)
/// at round `parent.sequence` and whose `parent_release` names the release that
/// produced it (v2); a new deadline; recipient encryption keys re-certified for the new
/// session; enrollments for the new session; and a manifest whose `context.authority`
/// is the key in `from`'s `keys/authority.key`, signed by that key (#344). Without a
/// rotation that is the previous manifest's authority; after `rotate-authority` on
/// `from` it is the new key, so the manifest passes `Manifest::check` and the rotated
/// ledger. The trust anchors are copied unchanged: they keep the ledger's first key.
/// One run per round: the ledger refuses a parent that is not its head
/// (`stale-parent`) or a `parent_release` that did not produce it
/// (`parent-release-mismatch`) when the round begins.
pub fn next_round_setup(
    from: &Setup,
    dir: &Path,
    parent: &State,
    parent_release: Option<Id>,
) -> Result<Setup> {
    derive_setup(from, dir, parent, parent_release, None)
}

/// `next_round_setup`, with the context's `supersedes`: set exactly when `parent` is a
/// skip successor, and then equal to `parent_release` (OS-07 rule D, #195). Roster,
/// weights and data binding are those of `from`.
fn derive_setup(
    from: &Setup,
    dir: &Path,
    parent: &State,
    parent_release: Option<Id>,
    supersedes: Option<Id>,
) -> Result<Setup> {
    for sub in ["", "keys", "credentials", "enrollments"] {
        std::fs::create_dir_all(dir.join(sub)).map_err(|_| ContractError("setup-write"))?;
    }
    let copy = |name: &Path| {
        // std::fs::copy keeps the 0600 mode of private files.
        std::fs::copy(from.0.join(name), dir.join(name))
            .map(|_| ())
            .map_err(|_| ContractError("setup-write"))
    };
    std::fs::create_dir_all(dir.join(PROOF_KEYS)).map_err(|_| ContractError("setup-write"))?;
    for sub in ["keys", PROOF_KEYS] {
        let entries =
            std::fs::read_dir(from.0.join(sub)).map_err(|_| ContractError("setup-read"))?;
        for entry in entries.flatten() {
            if sub == "keys" && superseded_authority_file(&entry.file_name()) {
                continue;
            }
            copy(&Path::new(sub).join(entry.file_name()))?;
        }
    }
    for name in ["genesis.json", "anchors.json"] {
        copy(Path::new(name))?;
    }
    for i in 1..=3 {
        copy(Path::new(&format!("credentials/client-{i}.json")))?;
    }
    let authority = from.key("authority")?;
    let mut manifest = from.manifest()?;
    let mut session = [0u8; 32];
    rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut session);
    manifest.session = session;
    manifest.context.session = session;
    manifest.context.authority = authority.verifying_key().to_bytes();
    manifest.context.round = parent.sequence;
    manifest.context.parent = parent.clone();
    manifest.context.parent_release = parent_release;
    manifest.context.supersedes = supersedes;
    manifest.context.expires_at = now().saturating_add(ROUND_LIFETIME_SECONDS);
    manifest.recipient_encryption_certificates =
        certify_recipients(&manifest.context, |i| from.key(&format!("recipient-{i}")))?;
    manifest.sign(&authority)?;
    manifest.check()?;
    let issuer = from.key("issuer")?;
    for i in 1..=3 {
        let credential = from.credential(i)?;
        let enrollment = Enrollment::issue(
            &issuer,
            "client",
            credential.public_key,
            session,
            now().saturating_sub(60),
            manifest.enrollment_validity_seconds,
        )?;
        std::fs::write(
            dir.join(format!("enrollments/client-{i}.json")),
            json(&enrollment)?,
        )
        .map_err(|_| ContractError("setup-write"))?;
    }
    write_manifest(dir, &manifest)?;
    Ok(Setup(dir.into()))
}

/// A `keys/` file of the authority other than its current key: retired, abandoned, pending
/// or half written. It stays in the setup that made it and no derived setup gets a copy
/// (#346; DEC-9 decision of 2026-12-23). Nothing here deletes one.
fn superseded_authority_file(name: &std::ffi::OsStr) -> bool {
    let name = name.to_string_lossy();
    name.starts_with("authority.") && name != "authority.key"
}

/// What `fzkml-run next-round` prints.
#[derive(Debug, Serialize)]
pub struct NextRoundReport {
    pub setup: String,
    pub run_id: String,
    pub parent_model: i64,
    pub parent_sequence: u32,
    pub parent_release: String,
    /// The skipped release when the head is a skip successor (rule D, #195).
    pub supersedes: Option<String>,
    pub authority: String,
}

/// `fzkml-run next-round` (#344): the next round's setup in `dir`, derived from `from`
/// and the ledger head with `next_round_setup`. The ledger is opened read-only. The
/// parent is the head and `parent_release` the release that produced it. When a skip
/// produced it (`skip_round`), the skipped release is both `parent_release` and
/// `supersedes`. A head neither produced (genesis) is refused
/// (`parent-release-mismatch`). The key in
/// `from`'s `keys/authority.key` must be the ledger's current authority: the hand-over
/// records followed from the setup's trust anchor (`verify_authority_chain`), and the
/// head's release or skip certificate must be signed by a key on that chain; otherwise
/// `wrong-ledger-authority-or-genesis`. A `dir` that exists and is not empty is refused
/// (`setup-write`). These checks come before anything is written. A refusal while the
/// setup is written (a source setup with an unreadable manifest, key or credential)
/// removes what was written: `dir` is removed if it did not exist, or emptied again
/// if it existed empty, so no partial setup or copied private key is left behind.
///
/// A `from` that holds `authority.pending.key`, an interrupted rotation, is refused
/// (`setup-read`) before anything is written, until `rotate-authority` is run again: the
/// derived setup would get a second copy of a key whose rotation is unresolved (#346).
pub fn next_round(from: &Setup, ledger: &Path, dir: &Path) -> Result<NextRoundReport> {
    let existed = match std::fs::read_dir(dir) {
        Ok(mut entries) => {
            ensure(entries.next().is_none(), "setup-write")?;
            true
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
        Err(_) => return Err(ContractError("setup-write")),
    };
    ensure(
        std::fs::symlink_metadata(from.0.join("keys").join(PENDING_AUTHORITY_KEY)).is_err(),
        "setup-read",
    )?;
    let anchors: TrustAnchors = serde_json::from_slice(&read_file(&from.0.join("anchors.json"))?)
        .map_err(|_| ContractError("setup-read"))?;
    let authority = from.key("authority")?.verifying_key().to_bytes();
    let view = LedgerView::open(ledger)?;
    let rotations = view.rotations()?;
    let current = verify_authority_chain(anchors.authority, &rotations)
        .map_err(|_| ContractError("wrong-ledger-authority-or-genesis"))?;
    ensure(authority == current, "wrong-ledger-authority-or-genesis")?;
    let parent = view.current_head()?;
    let child = parent.id()?;
    let release = view
        .releases()?
        .into_iter()
        .rev()
        .find(|r| r.certificate.child == child);
    let (parent_release, supersedes, signer, signed) = match release {
        Some(r) => {
            let signer = r.certificate.authority;
            let signed = r.certificate.verify(signer).is_ok();
            (r.release_id, None, signer, signed)
        }
        None => {
            let skip = view
                .skips()?
                .into_iter()
                .rev()
                .find(|s| s.child == child)
                .ok_or(ContractError("parent-release-mismatch"))?;
            let signed = skip.verify(skip.authority).is_ok();
            (
                skip.release_id,
                Some(skip.release_id),
                skip.authority,
                signed,
            )
        }
    };
    ensure(
        (signer == anchors.authority || rotations.iter().any(|r| r.new == signer)) && signed,
        "wrong-ledger-authority-or-genesis",
    )?;
    drop(view);
    let derived = derive_setup(from, dir, &parent, Some(parent_release), supersedes)
        .and_then(|setup| setup.manifest()?.run_id());
    let run_id = match derived {
        Ok(run_id) => run_id,
        Err(e) => {
            remove_written(dir, existed);
            return Err(e);
        }
    };
    Ok(NextRoundReport {
        setup: dir.display().to_string(),
        run_id: hex(&run_id),
        parent_model: parent.model,
        parent_sequence: parent.sequence,
        parent_release: hex(&parent_release),
        supersedes: supersedes.map(|id| hex(&id)),
        authority: hex(&authority),
    })
}

/// What `fzkml-run skip` prints. The certificate id is left out: through `predecessor`
/// it depends on the previous release certificate, which hashes the weighted sum.
#[derive(Debug, Serialize)]
pub struct SkipReport {
    pub run_id: String,
    pub skipped_release: String,
    pub round: u32,
    pub head_sequence: u32,
    pub head_model: i64,
    /// False when an earlier call had already committed the skip.
    pub created: bool,
}

/// `fzkml-run skip` (OS-07 rule D, #195): end the setup's round, aborted after it
/// reserved a disclosure, without a release, and write the authority-signed skip
/// certificate to `out` (create-new, 0600) for `fzkml-verify receipt --chain --skip`.
/// `Ledger::skip` moves the head to the same state with `sequence + 1`; the reservation
/// and its exposure rows stay counted.
///
/// Refused with `no-release-successor-state` unless the round is aborted after a
/// reservation and its parent came from a release. Without that release (a first round,
/// or a second skip in a row) `verify_chain_across_skip` could not check the lineage.
/// An `out` that exists is refused before the skip commits (`setup-write`). Re-running
/// after a lost reply or a failed `out` write exports the stored certificate again and
/// writes nothing to the ledger: an identical `out` is kept, a torn copy is rewritten,
/// other bytes are refused.
pub fn skip_round(setup: &Setup, ledger: &Path, out: &Path) -> Result<SkipReport> {
    // A mistyped path must not create a ledger.
    ensure(
        std::fs::symlink_metadata(ledger).is_ok_and(|m| m.is_file()),
        "setup-read",
    )?;
    let manifest = setup.manifest()?;
    let context = &manifest.context;
    let id = context.id()?;
    let view = LedgerView::open(ledger)?;
    view.round(id)?.ok_or(ContractError("unknown-round"))?;
    let stored = view.skip_for(id)?;
    let created = stored.is_none();
    let certificate = match stored {
        Some(certificate) => certificate,
        None => {
            let parent = context.parent.id()?;
            ensure(
                view.releases()?
                    .iter()
                    .any(|r| r.certificate.child == parent),
                "no-release-successor-state",
            )?;
            ensure(
                std::fs::symlink_metadata(out)
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
                "setup-write",
            )?;
            drop(view);
            let key = setup.key("authority")?;
            Ledger::open_writer(ledger, key, context.issuer, &setup.genesis()?)?
                .skip(context, crate::hash("skip-attempt-v1", &id)?)?
        }
    };
    let bytes = json(&certificate)?;
    match existing(out, &bytes) {
        Existing::Same => {}
        Existing::Absent => crate::keys::write_private(out, &bytes)?,
        Existing::Torn => {
            std::fs::remove_file(out).map_err(|_| ContractError("setup-write"))?;
            crate::keys::write_private(out, &bytes)?;
        }
        Existing::Other => return Err(ContractError("setup-write")),
    }
    let successor = skip_successor(&context.parent)?;
    Ok(SkipReport {
        run_id: hex(&manifest.run_id()?),
        skipped_release: hex(&certificate.release_id),
        round: certificate.round,
        head_sequence: successor.sequence,
        head_model: successor.model,
        created,
    })
}

/// Best-effort removal of a partly written `next-round` setup: `dir` itself if it did
/// not exist before, otherwise everything in it (it was checked empty before).
fn remove_written(dir: &Path, existed: bool) {
    if !existed {
        let _ = std::fs::remove_dir_all(dir);
        return;
    }
    for entry in std::fs::read_dir(dir).into_iter().flatten().flatten() {
        let path = entry.path();
        let _ = match entry.file_type() {
            Ok(kind) if kind.is_dir() => std::fs::remove_dir_all(&path),
            _ => std::fs::remove_file(&path),
        };
    }
}

fn role_name(role: &str) -> &'static str {
    match role {
        "authority" => "authority",
        "coordinator" => "coordinator",
        "recipient-1" => "recipient-1",
        "recipient-2" => "recipient-2",
        "recipient-3" => "recipient-3",
        "client-1" => "client-1",
        "client-2" => "client-2",
        "client-3" => "client-3",
        "operator" => "operator",
        _ => "role",
    }
}

// ------------------------------------------------------------------ authority

pub struct AuthorityOptions {
    pub sockets: PathBuf,
    pub setup: Setup,
    pub ledger: PathBuf,
    pub publish: PathBuf,
    pub checkpoint: Option<PathBuf>,
}
struct AuthorityState {
    ledger: Ledger,
    manifest: Manifest,
    publish: PathBuf,
    reserved_at: Option<std::time::Instant>,
}

pub fn run_authority(o: AuthorityOptions) -> Result<()> {
    ops::init("authority", &o.sockets);
    let manifest = o.setup.manifest()?;
    manifest.check()?;
    // An operator start must have admitted this exact run before a client can deliver.
    // Check before acquiring the writer epoch or listening for any role.
    let run = LedgerView::open(&o.ledger)?
        .run(manifest.run_id()?)?
        .ok_or(ContractError("unknown-run"))?;
    ensure(
        run.context == manifest.context.id()? && run.manifest == manifest.encode()?,
        "manifest-context-mismatch",
    )?;
    let key = o.setup.key("authority")?;
    let checkpoint = o
        .checkpoint
        .as_deref()
        .map(ops::Checkpoint::load)
        .transpose()?;
    let mut ledger = ops::open_checked(
        &o.ledger,
        key,
        manifest.context.issuer,
        &o.setup.genesis()?,
        checkpoint.as_ref(),
    )?;
    // Resume after any stop: republish a committed release (same release id).
    for id in crate::commit::publish_pending(&mut ledger, &o.publish)? {
        ops::log("authority", "release-republished", None, Some(id));
    }
    let listener = bind(&o.sockets, "authority")?;
    ops::log("authority", "listening", None, None);
    ops::record_metrics();
    let mut state = AuthorityState {
        ledger,
        manifest: manifest.clone(),
        publish: o.publish,
        reserved_at: None,
    };
    let verifier = o.setup.verifier()?;
    let bounds = &crate::load::PILOT_A1;
    let workers = Gate::new("verification", bounds.workers);
    serve(
        &listener,
        &manifest,
        bounds,
        &mut state,
        |_, hello, _, _| {
            ensure(
                matches!(hello.role.as_str(), "coordinator" | "operator" | "client"),
                "unknown-role",
            )
        },
        |peer, message| verify_admission(&workers, bounds, &verifier, &manifest, peer, message),
        authority_handle,
        |_| false,
    )
}

/// Check a delivered submission without the ledger lock, on one of `workers`. `None` for
/// every other frame. The inner result is the verdict, which `authority_handle` commits
/// or records; the outer error is a refusal for load, which records nothing.
fn verify_admission(
    workers: &Gate,
    bounds: &Bounds,
    verifier: &Verifier,
    manifest: &Manifest,
    peer: &Hello,
    message: &Message,
) -> Result<Option<Result<VerifiedAdmission>>> {
    let Message::Admit {
        contribution,
        acks,
        enrollment,
    } = message
    else {
        return Ok(None);
    };
    if peer.role != "coordinator" {
        return Ok(None);
    }
    // An unauthorized submission never takes a worker or a place in the line.
    if let Err(e) = api::authorize(manifest, contribution, enrollment, now()) {
        return Ok(Some(Err(e)));
    }
    let _worker = workers.submission(contribution.credential.public_key, bounds)?;
    // The wait does not extend an enrollment.
    let verdict = api::authorize(manifest, contribution, enrollment, now())
        .and_then(|_| api::verify_submission(verifier, manifest, contribution, acks));
    Ok(Some(verdict))
}

fn authority_handle(
    s: &mut AuthorityState,
    peer: &Hello,
    _: Option<&Enrollment>,
    message: Message,
    verdict: Option<Result<VerifiedAdmission>>,
) -> Result<serde_json::Value> {
    let coordinator = peer.role == "coordinator";
    let context = s.manifest.context.clone();
    let result = match message {
        Message::CheckHello {
            hello,
            enrollment,
            credential,
        } if coordinator => {
            hello.check(&s.manifest)?;
            ensure(hello.role == "client", "unknown-role")?;
            let checked = profile::check_client_key(&context, hello.key).and_then(|_| {
                enrollment
                    .ok_or(ContractError("enrollment-out-of-scope"))?
                    .check(
                        context.issuer,
                        &s.manifest.retired_issuers,
                        s.manifest.session,
                        "client",
                        hello.key,
                        now(),
                    )
            });
            // Record the refusal against the serial when the client showed a valid
            // credential for this key, so status reports `rejected` rather than pending.
            if let (Err(e), Some(credential)) = (checked, credential) {
                if credential.public_key == hello.key && credential.verify(&context).is_ok() {
                    s.ledger.reject(&context, credential.serial, e.0)?;
                }
            }
            checked.map(|_| serde_json::Value::Null)
        }
        Message::Admit { contribution, .. } if coordinator => {
            let serial = contribution.credential.serial;
            let verdict = verdict.ok_or(ContractError("unexpected-frame"))?;
            api::commit_submission(&mut s.ledger, &s.manifest, &contribution, verdict)?;
            fzkml_core::aggregation::fault_point("A1");
            value(&hex(&serial))
        }
        Message::Freeze if coordinator => {
            let id = context.id()?;
            let round = s.ledger.round(id)?.ok_or(ContractError("unknown-round"))?;
            let root = match round.root {
                Some(root) => root,
                None => s.ledger.freeze(&context)?.0,
            };
            fzkml_core::aggregation::fault_point("Z1");
            value(&(root, s.ledger.accepted_contributions(id)?))
        }
        Message::Reserve { root, attempt } if coordinator => {
            let permit = s.ledger.reserve(&context, root, attempt)?;
            fzkml_core::aggregation::fault_point("K1");
            s.reserved_at = Some(std::time::Instant::now());
            ops::log(
                "authority",
                "disclosure-reserved",
                None,
                Some(permit.release_id),
            );
            value(&permit)
        }
        Message::Finish {
            permit,
            shares,
            attempt,
        } if coordinator => {
            // A redelivered Finish (coordinator retry after a lost acknowledgement,
            // or a duplicate frame) is served from the committed release: log it as
            // such so the operator log shows one `round-released` per release.
            let redelivered = s.ledger.recovered(&context)?.is_some();
            let released = s.ledger.finish(&context, &permit, &shares, attempt)?;
            let event = if redelivered {
                "finish-redelivered"
            } else {
                if let Some(at) = s.reserved_at {
                    ops::phase("reserve-to-finish", at.elapsed().as_secs_f64());
                }
                "round-released"
            };
            ops::log("authority", event, None, Some(released.release_id));
            ops::record_metrics();
            let start = std::time::Instant::now();
            crate::commit::publish_pending(&mut s.ledger, &s.publish)?;
            ops::phase("finish-to-publish", start.elapsed().as_secs_f64());
            value(&released)
        }
        Message::Publish if coordinator => {
            let ids = crate::commit::publish_pending(&mut s.ledger, &s.publish)?;
            value(&ids)
        }
        Message::Operator { hello, credential } => {
            ensure(hello.key == peer.key, "unauthorized-reader")?;
            match hello.operation.as_str() {
                "status" => value(&api::status(&s.ledger, &hello, credential.as_ref())?),
                "cancel" => value(&api::cancel(&mut s.ledger, &hello)?),
                "resume" => value(&api::resume(&mut s.ledger, &hello, &s.publish)?),
                _ => Err(ContractError("unauthorized-operator")),
            }
        }
        Message::Packet { .. } => Err(ContractError("unexpected-frame")),
        _ => Err(ContractError("unexpected-frame")),
    };
    result
}

// ------------------------------------------------------------------ coordinator

pub struct CoordinatorOptions {
    pub sockets: PathBuf,
    pub setup: Setup,
    /// Wait for `<sockets>/release.go` before freezing (lets the operator, or the demo,
    /// stage a recipient dropout after acknowledgements).
    pub wait_trigger: bool,
}
struct CoordinatorState {
    authority: Connection,
    hello: Hello,
    sockets: PathBuf,
    admitted: BTreeSet<Id>,
}

fn authority_call(s: &mut CoordinatorState, message: &Message) -> Result<serde_json::Value> {
    for attempt in 0..3 {
        match s.authority.call(message) {
            Err(ContractError("role-unavailable")) if attempt < 2 => {
                ops::log(
                    "coordinator",
                    "authority-reconnect",
                    Some("role-unavailable"),
                    None,
                );
                s.authority = Connection::open_retry(&s.sockets, "authority", &s.hello, None, 300)?;
            }
            other => return other,
        }
    }
    Err(ContractError("role-unavailable"))
}

pub fn run_coordinator(o: CoordinatorOptions) -> Result<()> {
    ops::init("coordinator", &o.sockets);
    let manifest = o.setup.manifest()?;
    let key = o.setup.key("coordinator")?;
    let hello = Hello::new(&manifest, "coordinator", "hello", &key)?;
    let authority = Connection::open_retry(&o.sockets, "authority", &hello, None, 150)?;
    let listener = bind(&o.sockets, "coordinator")?;
    ops::log("coordinator", "listening", None, None);
    let mut state = CoordinatorState {
        authority,
        hello: hello.clone(),
        sockets: o.sockets.clone(),
        admitted: BTreeSet::new(),
    };
    serve(
        &listener,
        &manifest,
        &crate::load::PILOT_A1,
        &mut state,
        |s, peer, enrollment, credential| {
            ensure(peer.role == "client", "unknown-role")?;
            authority_call(
                s,
                &Message::CheckHello {
                    hello: peer.clone(),
                    enrollment: enrollment.cloned(),
                    credential: credential.cloned(),
                },
            )
            .map(|_| ())
        },
        |_, _| Ok(()),
        |s, peer, enrollment, message, ()| {
            match message {
                Message::Submit { contribution, acks } => {
                    ensure(
                        contribution.credential.public_key == peer.key,
                        "unknown-role-key",
                    )?;
                    let enrollment = enrollment.ok_or(ContractError("enrollment-out-of-scope"))?;
                    let serial = contribution.credential.serial;
                    authority_call(
                        s,
                        &Message::Admit {
                            contribution,
                            acks,
                            enrollment: enrollment.clone(),
                        },
                    )
                    .inspect(|_| {
                        s.admitted.insert(serial);
                    })
                }
                // Never logged beyond its kind; never forwarded.
                Message::Packet { .. } => Err(ContractError("packet-frame-at-coordinator")),
                _ => Err(ContractError("unexpected-frame")),
            }
        },
        |s| s.admitted.len() == 3,
    )?;
    drop(listener);
    let _ = std::fs::remove_file(crate::transport::socket_path(&o.sockets, "coordinator"));
    if o.wait_trigger {
        let trigger = o.sockets.join("release.go");
        while !trigger.exists() {
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
    }
    let released = release(&mut state, &manifest, &key)?;
    std::fs::write(o.sockets.join("coordinator-result.json"), json(&released)?)
        .map_err(|_| ContractError("setup-write"))?;
    ops::record_metrics();
    Ok(())
}

fn release(
    s: &mut CoordinatorState,
    manifest: &Manifest,
    key: &SigningKey,
) -> Result<fzkml_core::aggregation::Released> {
    let (root, accepted): (Id, Vec<Contribution>) = take(authority_call(s, &Message::Freeze)?)?;
    let attempt = crate::hash("coordinator-attempt-v1", &(root, std::process::id()))?;
    let permit: fzkml_core::aggregation::Permit =
        take(authority_call(s, &Message::Reserve { root, attempt })?)?;
    let hello = Hello::new(manifest, "coordinator", "hello", key)?;
    let mut shares: Vec<AggregateShare> = Vec::new();
    for i in 1..=3 {
        let role = format!("recipient-{i}");
        // A busy recipient is asked again: it still holds its share. One that does not
        // answer counts as lost at once.
        let share = retry_overload(|| {
            Connection::open(&s.sockets, &role, &hello, None)?.call(&Message::Aggregate {
                permit: permit.clone(),
                accepted: accepted.clone(),
            })
        });
        let (event, code) = match share.and_then(take::<AggregateShare>) {
            // The authority refuses the whole Finish over one bad share, so a bad one is
            // dropped here and counts as unavailable (#455).
            Ok(share) => match ensure(share.recipient == i, "aggregate-share-scope")
                .and_then(|()| share.verify(&manifest.context, &permit, &accepted))
            {
                Ok(()) => {
                    crate::canary::leak(&share);
                    shares.push(share);
                    continue;
                }
                Err(e) => ("rejected", e.0),
            },
            Err(e) => ("unavailable", e.0),
        };
        ops::log(
            "coordinator",
            &format!("share-{event}-{role}"),
            Some(code),
            None,
        );
    }
    ensure(shares.len() >= 2, "threshold-unavailable")?;
    let released: fzkml_core::aggregation::Released = take(authority_call(
        s,
        &Message::Finish {
            permit,
            shares,
            attempt,
        },
    )?)?;
    authority_call(s, &Message::Publish)?;
    ops::log("coordinator", "released", None, Some(released.release_id));
    Ok(released)
}

// ------------------------------------------------------------------ recipient

pub struct RecipientOptions {
    pub sockets: PathBuf,
    pub setup: Setup,
    pub index: u8,
    pub durable: bool,
}
enum Store {
    Memory(Recipient),
    Durable(DurableRecipient),
}
struct RecipientState {
    store: Store,
    /// HPKE key of the in-memory store; the durable store holds its own.
    encryption: Option<RecipientEncryptionKey>,
    index: u8,
    manifest: Manifest,
    parameters: Parameters,
}

pub fn run_recipient(o: RecipientOptions) -> Result<()> {
    ensure((1..=3).contains(&o.index), "recipient-index")?;
    let role = role_name(&format!("recipient-{}", o.index));
    ops::init(role, &o.sockets);
    let manifest = o.setup.manifest()?;
    let key = o.setup.key(role)?;
    // A recipient whose key is not the context's key for its slot refuses to serve.
    ensure(
        key.verifying_key().to_bytes() == manifest.context.recipients[o.index as usize - 1],
        "unknown-role-key",
    )?;
    // Its HPKE key must be the one certified for its slot in the signed manifest.
    let encryption = o.setup.encryption_key(o.index)?;
    ensure(
        manifest.encryption_key(o.index)? == encryption.public_key(),
        "recipient-encryption-key",
    )?;
    let parameters = o.setup.parameters()?;
    let (store, encryption) = if o.durable {
        let store = DurableRecipient::open(
            &o.sockets.join(format!("{role}.sqlite")),
            o.index,
            key,
            encryption,
            &parameters,
        )?;
        (Store::Durable(store), None)
    } else {
        (
            Store::Memory(Recipient::new(o.index, key)?),
            Some(encryption),
        )
    };
    let listener = bind(&o.sockets, role)?;
    ops::log(role, "listening", None, None);
    ops::record_metrics();
    let mut state = RecipientState {
        store,
        encryption,
        index: o.index,
        manifest: manifest.clone(),
        parameters,
    };
    serve(
        &listener,
        &manifest,
        &crate::load::PILOT_A1,
        &mut state,
        |s, hello, enrollment, _| {
            ensure(
                matches!(hello.role.as_str(), "client" | "coordinator"),
                "unknown-role",
            )?;
            if hello.role == "client" {
                // A client outside its enrollment never reaches a recipient store.
                enrollment
                    .ok_or(ContractError("enrollment-out-of-scope"))?
                    .check(
                        s.manifest.context.issuer,
                        &s.manifest.retired_issuers,
                        s.manifest.session,
                        "client",
                        hello.key,
                        now(),
                    )?;
            }
            Ok(())
        },
        |_, _| Ok(()),
        move |s, peer, _, message, ()| {
            let context = s.manifest.context.clone();
            match message {
                Message::Packet {
                    contribution,
                    frame,
                } if peer.role == "client" => {
                    ensure(
                        contribution.credential.public_key == peer.key,
                        "unknown-role-key",
                    )?;
                    let frame = SealedPacket::from_bytes(unhex(&frame)?)?;
                    ensure(frame.recipient() == s.index, "private-payload-routing")?;
                    // OS-30 (#236): packet-receive is open, validation and (durable) storage.
                    let start = std::time::Instant::now();
                    let ack: Availability = match &mut s.store {
                        Store::Memory(r) => {
                            let secret = s
                                .encryption
                                .as_ref()
                                .ok_or(ContractError("recipient-encryption-key"))?;
                            let open = std::time::Instant::now();
                            let packet = frame.open(secret, &context, &contribution, s.index)?;
                            ops::phase("packet-open", open.elapsed().as_secs_f64());
                            r.receive(&context, &s.parameters, &contribution, packet)?
                        }
                        Store::Durable(r) => {
                            r.receive(&context, &s.parameters, &contribution, &frame, s.index)?
                        }
                    };
                    ops::phase("packet-receive", start.elapsed().as_secs_f64());
                    value(&ack)
                }
                Message::Aggregate { permit, accepted } if peer.role == "coordinator" => {
                    let share = match &s.store {
                        Store::Memory(r) => r.aggregate(&context, &permit, &accepted)?,
                        Store::Durable(r) => r.aggregate(&context, &permit, &accepted)?,
                    };
                    value(&share)
                }
                _ => Err(ContractError("unexpected-frame")),
            }
        },
        |_| false,
    )
}

// ------------------------------------------------------------------ client

pub struct ClientOptions {
    pub sockets: PathBuf,
    pub setup: Setup,
    pub index: usize,
    /// Override the enrollment file (tests: expired or out-of-scope enrollment).
    pub enrollment: Option<PathBuf>,
    /// Prove the per-run canary input (`canary::for_manifest`) instead of `FIXTURE`.
    /// Honoured only by `fault-injection` builds; the CLI refuses the flag otherwise.
    pub canary_input: bool,
}

/// This client's private input: the fixture, or the per-run canary in test builds.
fn client_input(manifest: &Manifest, index: usize, canary: bool) -> Result<(i64, i64)> {
    if cfg!(feature = "fault-injection") && canary {
        return Ok(crate::canary::for_manifest(manifest)?[index - 1]);
    }
    Ok(FIXTURE[index - 1])
}

#[derive(Serialize, Deserialize)]
pub struct ClientOutcome {
    pub accepted: bool,
    pub code: Option<String>,
    pub serial: String,
}

/// Prove once for this run, persist the delivery material, and resume incomplete sends.
pub fn run_client(o: ClientOptions) -> Result<ClientOutcome> {
    ensure((1..=3).contains(&o.index), "client-index")?;
    let role = role_name(&format!("client-{}", o.index));
    ops::init(role, &o.sockets);
    let manifest = o.setup.manifest()?;
    let key = o.setup.key(role)?;
    let credential = o.setup.credential(o.index)?;
    let enrollment = match &o.enrollment {
        Some(path) => from_json(&read_file(path)?)?,
        None => o.setup.enrollment(o.index)?,
    };
    // Cached proofs avoid loading the proving key, but still need an active key epoch.
    o.setup.verifier()?;
    let retry = RetryCache::open(
        &o.sockets,
        &manifest,
        o.index,
        &credential,
        &key,
        o.canary_input,
    )?;
    let material = retry.material(|| {
        let parameters = o.setup.parameters()?;
        let client = Client::new(key.clone(), credential.clone())?;
        let (x, y) = client_input(&manifest, o.index, o.canary_input)?;
        let start = std::time::Instant::now();
        let (contribution, packets) =
            client.contribute(&manifest.context, &parameters, Witness::new(x, y))?;
        ops::phase("prove", start.elapsed().as_secs_f64());
        crate::canary::leak_client(o.index, (x, y), &packets)?;
        let mut frames = [Vec::new(), Vec::new(), Vec::new()];
        for (index, packet) in packets.iter().enumerate() {
            // Sealed to the recipient's HPKE key as certified in the signed manifest.
            let key = manifest.encryption_key(index as u8 + 1)?;
            let start = std::time::Instant::now();
            frames[index] = SealedPacket::seal(packet, &key)?.as_bytes().to_vec();
            ops::phase("packet-seal", start.elapsed().as_secs_f64());
        }
        Ok(Material {
            contribution,
            frames,
        })
    })?;
    let contribution = material.contribution;
    let cached_acks = || {
        (0..material.frames.len())
            .map(|index| retry.acknowledgement(index))
            .collect::<Result<Vec<_>>>()
    };
    cached_acks()?;
    fzkml_core::aggregation::fault_point("C0");
    let hello = Hello::new(&manifest, "client", "hello", &key)?;
    // A role refusing for load has recorded nothing, so the same bytes are sent again;
    // acknowledgements already kept are not asked for twice.
    let outcome = retry_overload(|| {
        let cached_acks = cached_acks()?;
        // Hello to the coordinator first: a refused client is recorded by the authority
        // (visible in status) and never sends a packet to any recipient.
        let mut coordinator = Connection::open_with(
            &o.sockets,
            "coordinator",
            &hello,
            Some(&enrollment),
            Some(&credential),
        )?;
        let mut acks = Vec::new();
        for (i, (frame, prior)) in material.frames.iter().zip(cached_acks).enumerate() {
            if let Some(ack) = prior {
                acks.push(ack);
                continue;
            }
            let mut connection = Connection::open(
                &o.sockets,
                &format!("recipient-{}", i + 1),
                &hello,
                Some(&enrollment),
            )?;
            let ack = take::<Availability>(connection.call(&Message::Packet {
                contribution: contribution.clone(),
                frame: hex(frame),
            })?)?;
            ensure(ack.recipient as usize == i + 1, "availability-scope")?;
            ack.verify(&manifest.context, &contribution)?;
            retry.record_acknowledgement(i, &ack)?;
            if i == 0 {
                fzkml_core::aggregation::fault_point("C1");
            }
            acks.push(ack);
        }
        coordinator.call(&Message::Submit {
            contribution: contribution.clone(),
            acks,
        })
    });
    ops::log(role, "submit", outcome.as_ref().err().map(|e| e.0), None);
    ops::record_metrics();
    Ok(ClientOutcome {
        accepted: outcome.is_ok(),
        code: outcome.err().map(|e| e.0.to_string()),
        serial: hex(&credential.serial),
    })
}

/// Operator request to a running authority (status, cancel, resume).
pub fn operator_request(
    sockets: &Path,
    setup: &Setup,
    operation: &str,
) -> Result<serde_json::Value> {
    let manifest = setup.manifest()?;
    let key = setup.key("operator")?;
    let hello = Hello::new(&manifest, "operator", "hello", &key)?;
    let request = Hello::new(&manifest, "operator", operation, &key)?;
    retry_overload(|| {
        Connection::open(sockets, "authority", &hello, None)?.call(&Message::Operator {
            hello: request.clone(),
            credential: None,
        })
    })
}

/// Parse a 64-hex-digit identifier from the CLI.
pub fn parse_id(text: &str) -> Result<Id> {
    hex_id(text)
}
