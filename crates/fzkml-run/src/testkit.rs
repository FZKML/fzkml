//! Shared synthetic fixture for fzkml-run unit tests (original public values only).
use crate::api::{MANIFEST_VERSION, Manifest, ModelBinding};
use crate::keys::Enrollment;
use crate::profile;
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    AggregateShare, CONTEXT_VERSION, Client, Context, Credential, FIRST_V2_KEY_EPOCH, Id, Ledger,
    LedgerRead, Parameters, Permit, Profile, Recipient, RecipientEncryptionKey, Released, State,
    TrustAnchors, Verifier, Witness, certify_encryption_key,
};
use rand::{RngCore, rngs::OsRng};
use serde::{Deserialize, Serialize};
use std::{
    path::{Path, PathBuf},
    sync::{Arc, OnceLock},
};

pub const INPUTS: [(i64, i64); 3] = [(16, 16), (-8, -16), (24, 8)];

pub fn parameters() -> Arc<Parameters> {
    static SHARED: OnceLock<Arc<Parameters>> = OnceLock::new();
    SHARED
        .get_or_init(|| Arc::new(Parameters::setup().unwrap()))
        .clone()
}

pub struct Kit {
    dir: PathBuf,
    pub authority: SigningKey,
    first_authority: [u8; 32],
    pub issuer: SigningKey,
    pub operator: SigningKey,
    pub coordinator: SigningKey,
    pub recipient_keys: Vec<SigningKey>,
    pub recipients: Vec<Recipient>,
    pub client_keys: Vec<SigningKey>,
    pub clients: Vec<Client>,
    pub context: Context,
    pub manifest: Manifest,
    pub parameters: Arc<Parameters>,
    genesis: State,
}
impl Drop for Kit {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[derive(Serialize, Deserialize)]
pub struct Saved {
    pub issuer: [u8; 32],
    pub genesis: State,
}
#[derive(Serialize, Deserialize)]
struct FinishInput {
    saved: Saved,
    authority: [u8; 32],
    context: Context,
    permit: Permit,
    shares: Vec<AggregateShare>,
}

fn key() -> SigningKey {
    SigningKey::generate(&mut OsRng)
}
/// Fixed test-only HPKE key of recipient `index` (1..=3), certified in the kit manifest.
pub fn encryption_key(index: u8) -> RecipientEncryptionKey {
    RecipientEncryptionKey::from_bytes(&[0x40 + index; 32]).unwrap()
}

impl Kit {
    pub fn new() -> Self {
        let mut id = [0u8; 16];
        OsRng.fill_bytes(&mut id);
        let dir = std::env::temp_dir().join(format!("fzkml-run-{:x}", u128::from_le_bytes(id)));
        std::fs::create_dir(&dir).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        }
        let parameters = parameters();
        let (authority, issuer, operator, coordinator) = (key(), key(), key(), key());
        let recipient_keys: Vec<_> = (0..3).map(|_| key()).collect();
        let recipients = recipient_keys
            .iter()
            .enumerate()
            .map(|(i, k)| Recipient::new(i as u8 + 1, k.clone()).unwrap())
            .collect();
        let client_keys: Vec<_> = (0..3).map(|_| key()).collect();
        let clients = client_keys
            .iter()
            .enumerate()
            .map(|(i, k)| {
                let i = i as u8 + 1;
                let credential = Credential::issue(
                    &issuer,
                    [i; 32],
                    [i + 10; 32],
                    k.verifying_key().to_bytes(),
                    0,
                    1000,
                )
                .unwrap();
                Client::new(k.clone(), credential).unwrap()
            })
            .collect();
        let mut session = [0u8; 32];
        OsRng.fill_bytes(&mut session);
        let context = Context {
            version: CONTEXT_VERSION,
            profile_digest: Profile::pinned_digest(),
            relation_id: Parameters::relation_id().unwrap(),
            key_epoch: FIRST_V2_KEY_EPOCH,
            session,
            round: 0,
            parent: State::new(8),
            clients: [[1; 32], [2; 32], [3; 32]],
            weights: [1, 2, 1],
            recipients: std::array::from_fn(|i| recipient_keys[i].verifying_key().to_bytes()),
            recipient_encryption_keys: std::array::from_fn(|i| {
                encryption_key(i as u8 + 1).public_key()
            }),
            issuer: issuer.verifying_key().to_bytes(),
            authority: authority.verifying_key().to_bytes(),
            proof_key: parameters.key_id,
            dimensions: 1,
            encoding: "dense-rne-offset80-v1".into(),
            max_corrupt_recipients: 1,
            max_unavailable_recipients: 1,
            max_contributions_per_entity: 1,
            supersedes: None,
            expires_at: u64::from(u32::MAX),
            parent_release: None,
        };
        let recipient_encryption_certificates = std::array::from_fn(|i| {
            certify_encryption_key(
                &recipient_keys[i],
                session,
                i as u8 + 1,
                context.recipient_encryption_keys[i],
            )
            .unwrap()
        });
        let mut manifest = Manifest {
            version: MANIFEST_VERSION.into(),
            profile: profile::PROFILE.into(),
            registry_profile: profile::REGISTRY_PROFILE.into(),
            relation_id: Parameters::relation_id().unwrap(),
            proof_key: parameters.key_id,
            key_epoch: FIRST_V2_KEY_EPOCH,
            session,
            context: context.clone(),
            operators: vec![operator.verifying_key().to_bytes()],
            coordinator: coordinator.verifying_key().to_bytes(),
            enrollment_validity_seconds: 3600,
            model: ModelBinding::pilot().unwrap(),
            recipient_encryption_certificates,
            retired_issuers: vec![],
            signature: vec![],
        };
        manifest.sign(&authority).unwrap();
        Self {
            dir,
            first_authority: authority.verifying_key().to_bytes(),
            authority,
            issuer,
            operator,
            coordinator,
            recipient_keys,
            recipients,
            client_keys,
            clients,
            genesis: context.parent.clone(),
            context,
            manifest,
            parameters,
        }
    }
    pub fn dir(&self) -> PathBuf {
        self.dir.clone()
    }
    pub fn ledger_path(&self) -> PathBuf {
        self.dir.join("ledger.sqlite")
    }
    pub fn writer(&self) -> Ledger {
        Ledger::open_writer(
            &self.ledger_path(),
            self.authority.clone(),
            self.context.issuer,
            &self.genesis,
        )
        .unwrap()
    }
    pub fn first_authority(&self) -> [u8; 32] {
        self.first_authority
    }
    pub fn saved(&self) -> Saved {
        Saved {
            issuer: self.context.issuer,
            genesis: self.genesis.clone(),
        }
    }
    /// The OS-03 (#192) verifying key of the kit's parameters, as a receipt carries it.
    pub fn verifying(&self) -> Verifier {
        Verifier::from_bytes(
            &self
                .parameters
                .verifying_key_file(self.context.relation_id, self.context.key_epoch)
                .unwrap(),
        )
        .unwrap()
    }
    pub fn anchors(&self, authority: [u8; 32]) -> TrustAnchors {
        TrustAnchors {
            version: "fzkml-anchors-v1".into(),
            authority,
            issuer: self.context.issuer,
            proof_key: self.parameters.key_id,
            relation_id: Parameters::relation_id().unwrap(),
            profile: profile::PROFILE.into(),
            key_epoch: self.manifest.key_epoch,
            retired_issuers: vec![],
        }
    }
    pub fn enrollment(&self, index: usize, not_before: u64, validity: u64) -> Enrollment {
        Enrollment::issue(
            &self.issuer,
            "client",
            self.client_keys[index].verifying_key().to_bytes(),
            self.context.session,
            not_before,
            validity,
        )
        .unwrap()
    }
    fn contribution(
        &mut self,
        index: usize,
    ) -> (
        fzkml_core::aggregation::Contribution,
        Vec<fzkml_core::aggregation::Availability>,
    ) {
        let (x, y) = INPUTS[index];
        let (c, packets) = self.clients[index]
            .contribute(&self.context, &self.parameters, Witness::new(x, y))
            .unwrap();
        let acks = packets
            .into_iter()
            .enumerate()
            .map(|(i, p)| {
                self.recipients[i]
                    .receive(&self.context, &self.parameters, &c, p)
                    .unwrap()
            })
            .collect();
        (c, acks)
    }
    pub fn submit_with(
        &mut self,
        ledger: &mut Ledger,
        index: usize,
        enrollment: &Enrollment,
    ) -> crate::Result<()> {
        let (c, acks) = self.contribution(index);
        crate::api::submit(
            ledger,
            &self.parameters.clone(),
            &self.manifest,
            &c,
            &acks,
            enrollment,
            crate::keys::now(),
        )
    }
    pub fn submit(&mut self, ledger: &mut Ledger, index: usize) -> crate::Result<()> {
        let enrollment = self.enrollment(index, crate::keys::now() - 10, 3600);
        self.submit_with(ledger, index, &enrollment)
    }
    pub fn admit_all(&mut self, ledger: &mut Ledger) {
        for i in 0..3 {
            let (c, acks) = self.contribution(i);
            ledger
                .admit(&self.context, &self.parameters, &c, &acks)
                .unwrap();
        }
    }
    pub fn reserved(&mut self, ledger: &mut Ledger) -> (Permit, Vec<AggregateShare>) {
        for i in 0..3 {
            self.submit(ledger, i).unwrap();
        }
        let (root, accepted) = ledger.freeze(&self.context).unwrap();
        let permit = ledger.reserve(&self.context, root, [1; 32]).unwrap();
        let shares = self
            .recipients
            .iter()
            .map(|r| r.aggregate(&self.context, &permit, &accepted).unwrap())
            .collect();
        (permit, shares)
    }
    /// Registered run already started: submit all, freeze, reserve, finish.
    pub fn finish_registered(&mut self, ledger: &mut Ledger) -> Released {
        let (permit, shares) = self.reserved(ledger);
        ledger
            .finish(&self.context, &permit, &shares[..2], [1; 32])
            .unwrap()
    }
    /// Register the run (if needed) and release it.
    pub fn release(&mut self, ledger: &mut Ledger) -> Released {
        ledger
            .register_run(
                &self.manifest.encode().unwrap(),
                &self.manifest.binding().unwrap(),
                &self.context,
            )
            .unwrap();
        self.finish_registered(ledger)
    }
    /// Next round from `released` (its child is the parent, its release ID the v2
    /// `parent_release`) under `authority` in a new session.
    pub fn next_round(&mut self, released: &Released, authority: SigningKey, session: Id) {
        self.context.authority = authority.verifying_key().to_bytes();
        self.context.parent = released.child.clone();
        self.context.round = released.child.sequence;
        self.context.parent_release = Some(released.release_id);
        self.context.session = session;
        self.manifest.context = self.context.clone();
        self.manifest.session = session;
        self.recertify_encryption_keys_into_manifest();
        self.manifest.sign(&authority).unwrap();
        self.authority = authority;
    }
    /// Re-sign the recipient encryption-key certificates for `self.manifest`'s session.
    pub fn recertify_encryption_keys_into_manifest(&mut self) {
        let mut manifest = self.manifest.clone();
        self.recertify(&mut manifest);
        self.manifest = manifest;
    }
    /// Recipients certify `manifest.context`'s encryption keys for its session (v2).
    pub fn recertify(&self, manifest: &mut Manifest) {
        manifest.recipient_encryption_certificates = std::array::from_fn(|i| {
            certify_encryption_key(
                &self.recipient_keys[i],
                manifest.context.session,
                i as u8 + 1,
                manifest.context.recipient_encryption_keys[i],
            )
            .unwrap()
        });
    }
    pub fn save_finish_input(&self, permit: &Permit, shares: &[AggregateShare]) {
        let input = FinishInput {
            saved: self.saved(),
            authority: self.authority.to_bytes(),
            context: self.context.clone(),
            permit: permit.clone(),
            shares: shares.to_vec(),
        };
        std::fs::write(
            self.dir.join("finish-input.json"),
            serde_json::to_vec(&input).unwrap(),
        )
        .unwrap();
    }
}

/// Subprocess body: open the writer and finish (a fault point may end the process).
pub fn finish_worker(dir: &Path) {
    let input: FinishInput =
        serde_json::from_slice(&std::fs::read(dir.join("finish-input.json")).unwrap()).unwrap();
    let mut ledger = Ledger::open_writer(
        &dir.join("ledger.sqlite"),
        SigningKey::from_bytes(&input.authority),
        input.saved.issuer,
        &input.saved.genesis,
    )
    .unwrap();
    let _ = ledger.finish(&input.context, &input.permit, &input.shares, [9; 32]);
    let _ = ledger.event_head();
    std::process::exit(1); // reached only if no fault point fired
}
