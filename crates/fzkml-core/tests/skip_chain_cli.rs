//! OS-07 rule D (#195) through the verifier binary: `fzkml-verify receipt --chain
//! <receipt-1> <receipt-2> --skip <skip> --trust <anchors>` in a fresh process. Three
//! rounds on one ledger: round 0 releases, round 1 reserves, is aborted and skipped,
//! round 2 releases on the skip successor. Genuine Groth16 proofs; release only.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, FIRST_V2_KEY_EPOCH, Ledger, Parameters, Profile,
    Recipient, Released, SkipCertificate, State, TrustAnchors, Verifier, Witness, export_receipt,
    hex, skip_successor,
};
use rand::{RngCore, rngs::OsRng};
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;

struct Dir(PathBuf);
impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn tempdir() -> Dir {
    let mut id = [0u8; 16];
    OsRng.fill_bytes(&mut id);
    let path = std::env::temp_dir().join(format!("fzkml-skip-chain-{}", hex(&id)));
    std::fs::create_dir(&path).unwrap();
    Dir(path)
}

struct World {
    parameters: Parameters,
    authority: SigningKey,
    clients: Vec<Client>,
    recipients: Vec<Recipient>,
    genesis: Context,
}
impl World {
    fn new() -> Self {
        let authority = SigningKey::generate(&mut OsRng);
        let issuer = SigningKey::generate(&mut OsRng);
        let recipients: Vec<_> = (1u8..=3)
            .map(|i| Recipient::new(i, SigningKey::generate(&mut OsRng)).unwrap())
            .collect();
        let clients = (1u8..=3)
            .map(|i| {
                let key = SigningKey::generate(&mut OsRng);
                let credential = Credential::issue(
                    &issuer,
                    [i; 32],
                    [i + 10; 32],
                    key.verifying_key().to_bytes(),
                    0,
                    1000,
                )
                .unwrap();
                Client::new(key, credential).unwrap()
            })
            .collect();
        let parameters = Parameters::setup().unwrap();
        let genesis = Context {
            version: CONTEXT_VERSION,
            profile_digest: Profile::pinned_digest(),
            relation_id: Parameters::relation_id().unwrap(),
            key_epoch: FIRST_V2_KEY_EPOCH,
            session: [8; 32],
            round: 0,
            parent: State::new(8),
            clients: [[1; 32], [2; 32], [3; 32]],
            weights: [1, 2, 1],
            recipients: std::array::from_fn(|i| recipients[i].public_key()),
            recipient_encryption_keys: [[21; 32], [22; 32], [23; 32]],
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
        Self {
            parameters,
            authority,
            clients,
            recipients,
            genesis,
        }
    }
    /// Begin, admit three contributions, freeze and reserve; returns permit and shares.
    fn reserve(
        &mut self,
        ledger: &mut Ledger,
        context: &Context,
        attempt: u8,
    ) -> (
        fzkml_core::aggregation::Permit,
        Vec<fzkml_core::aggregation::AggregateShare>,
    ) {
        ledger.begin(context).unwrap();
        for (index, (x, y)) in [(16, 16), (-8, -16), (24, 8)].into_iter().enumerate() {
            let (contribution, packets) = self.clients[index]
                .contribute(context, &self.parameters, Witness::new(x, y))
                .unwrap();
            let acks: Vec<_> = packets
                .into_iter()
                .zip(self.recipients.iter_mut())
                .map(|(packet, recipient)| {
                    recipient
                        .receive(context, &self.parameters, &contribution, packet)
                        .unwrap()
                })
                .collect();
            ledger
                .admit(context, &self.parameters, &contribution, &acks)
                .unwrap();
        }
        let (root, accepted) = ledger.freeze(context).unwrap();
        let permit = ledger.reserve(context, root, [attempt; 32]).unwrap();
        let shares = self
            .recipients
            .iter()
            .map(|r| r.aggregate(context, &permit, &accepted).unwrap())
            .collect();
        (permit, shares)
    }
    fn release(&mut self, ledger: &mut Ledger, context: &Context, attempt: u8) -> Released {
        let (permit, shares) = self.reserve(ledger, context, attempt);
        ledger
            .finish(context, &permit, &shares[..2], [attempt; 32])
            .unwrap()
    }
}

fn verify(args: &[&Path]) -> (Option<i32>, Value) {
    let mut command = Command::new(env!("CARGO_BIN_EXE_fzkml-verify"));
    command.args(["receipt", "--chain"]);
    for (i, arg) in args.iter().enumerate() {
        match (args.len(), i) {
            (4, 2) => {
                command.arg("--skip");
            }
            (_, i) if i + 1 == args.len() => {
                command.arg("--trust");
            }
            _ => {}
        }
        command.arg(arg);
    }
    let output = command.env_clear().output().unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(Value::Null);
    (output.status.code(), value)
}

fn write(dir: &Path, name: &str, value: &impl serde::Serialize) -> PathBuf {
    let path = dir.join(name);
    std::fs::write(&path, serde_json::to_vec(value).unwrap()).unwrap();
    path
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn receipt_chain_across_skip_verifies_in_fresh_process() {
    let dir = tempdir();
    let mut world = World::new();
    let genesis = world.genesis.clone();
    let mut ledger = Ledger::open(
        &dir.0.join("ledger.sqlite"),
        world.authority.clone(),
        genesis.issuer,
        &genesis.parent,
    )
    .unwrap();
    let released0 = world.release(&mut ledger, &genesis, 1);

    let mut skipped = genesis.clone();
    skipped.parent = released0.child.clone();
    skipped.round = skipped.parent.sequence;
    skipped.session = [61; 32];
    skipped.parent_release = Some(released0.release_id);
    world.reserve(&mut ledger, &skipped, 2);
    ledger.abort(&skipped, [2; 32], "operator-cancel").unwrap();
    let skip = ledger.skip(&skipped, [2; 32]).unwrap();

    let mut next = skipped.clone();
    next.parent = skip_successor(&skipped.parent).unwrap();
    next.round = next.parent.sequence;
    next.session = [62; 32];
    next.parent_release = Some(skip.release_id);
    next.supersedes = Some(skip.release_id);
    let released2 = world.release(&mut ledger, &next, 3);

    let verifier = Verifier::from_bytes(
        &world
            .parameters
            .verifying_key_file(genesis.relation_id, genesis.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: genesis.authority,
        issuer: genesis.issuer,
        proof_key: genesis.proof_key,
        relation_id: genesis.relation_id,
        profile: "unregistered".into(),
        key_epoch: genesis.key_epoch,
        retired_issuers: Vec::new(),
    };
    let r0 = write(
        &dir.0,
        "receipt-0.json",
        &export_receipt(&ledger, genesis.id().unwrap(), &verifier).unwrap(),
    );
    let r2 = write(
        &dir.0,
        "receipt-2.json",
        &export_receipt(&ledger, next.id().unwrap(), &verifier).unwrap(),
    );
    let s = write(&dir.0, "skip.json", &skip);
    let a = write(&dir.0, "anchors.json", &anchors);

    let (code, value) = verify(&[&r0, &r2, &s, &a]);
    assert_eq!(code, Some(0), "{value}");
    assert_eq!(value["accepted"], true);
    assert_eq!(value["chain"][0]["release_id"], hex(&released0.release_id));
    assert_eq!(value["chain"][1]["release_id"], hex(&released2.release_id));
    assert_eq!(value["chain"][1]["parent_model"], released0.model);
    assert_eq!(value["skip"]["release_id"], hex(&skip.release_id));
    assert_eq!(value["skip"]["certificate_id"], hex(&skip.id().unwrap()));
    assert_eq!(value["skip"]["round"], skipped.round);

    // Without the skip the pair is out of order; a garbled or altered skip is refused.
    let (code, value) = verify(&[&r0, &r2, &a]);
    assert_eq!(
        (code, value["code"].as_str()),
        (Some(3), Some("receipt-chain-order"))
    );
    let garbled = dir.0.join("garbled.json");
    std::fs::write(&garbled, b"{\"version\":").unwrap();
    let (code, value) = verify(&[&r0, &r2, &garbled, &a]);
    assert_eq!(
        (code, value["code"].as_str()),
        (Some(3), Some("skip-certificate-encoding"))
    );
    let mut extra: Value = serde_json::to_value(&skip).unwrap();
    extra["model"] = 9.into();
    let extra = write(&dir.0, "extra.json", &extra);
    let (code, value) = verify(&[&r0, &r2, &extra, &a]);
    assert_eq!(
        (code, value["code"].as_str()),
        (Some(3), Some("skip-certificate-encoding"))
    );
    let mut altered: SkipCertificate = skip.clone();
    altered.child = skip.parent;
    let altered = write(&dir.0, "altered.json", &altered);
    let (code, value) = verify(&[&r0, &r2, &altered, &a]);
    assert_eq!(
        (code, value["code"].as_str()),
        (Some(3), Some("skip-certificate-scope"))
    );
    // Usage errors give no verdict.
    let status = Command::new(env!("CARGO_BIN_EXE_fzkml-verify"))
        .args(["receipt", "--chain"])
        .arg(&r0)
        .arg(&r2)
        .arg("--skip")
        .arg(&s)
        .arg("--trusted")
        .arg(&a)
        .env_clear()
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(2));
}
