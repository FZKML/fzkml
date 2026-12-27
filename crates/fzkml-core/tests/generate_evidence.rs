//! Writer of the frozen signed receipts under `specs/vectors/receipts-v2` (see the README
//! there). Ignored: it draws new keys, so run it only to add a set for a new key epoch or
//! relation. An existing set is evidence of an older build and is never regenerated.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, FIRST_V2_KEY_EPOCH, Ledger, Parameters, Profile,
    Recipient, RecipientEncryptionKey, ReleaseBinding, State, TrustAnchors, Verifier, Witness,
    export_receipt, hex, verify_chain,
};
use rand::{RngCore, rngs::OsRng};
use std::path::Path;

fn random() -> [u8; 32] {
    let mut bytes = [0; 32];
    OsRng.fill_bytes(&mut bytes);
    bytes
}
fn key() -> SigningKey {
    SigningKey::from_bytes(&random())
}
fn write(path: &Path, value: &impl serde::Serialize) {
    let mut text = serde_json::to_vec(value).unwrap();
    text.push(b'\n');
    std::fs::write(path, text).unwrap();
}

/// Two releases per key epoch on one ledger: round 0 under the first authority key, then an
/// authority hand-over, then round 1 under the second key with the same proof parameters.
#[test]
#[ignore = "writes specs/vectors/receipts-v2 with new random keys"]
fn generate_receipts() {
    if std::env::var("FZKML_WRITE_VECTORS").as_deref() != Ok("1") {
        return;
    }
    let out = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../specs/vectors/receipts-v2");
    for key_epoch in [FIRST_V2_KEY_EPOCH, FIRST_V2_KEY_EPOCH + 1] {
        let dir = out.join(format!("key-epoch-{key_epoch}"));
        std::fs::create_dir_all(&dir).unwrap();
        generate(key_epoch, &dir);
    }
}

fn generate(key_epoch: u32, out: &Path) {
    let (first, second, issuer) = (key(), key(), key());
    let mut recipients: Vec<_> = (1u8..=3)
        .map(|i| Recipient::new(i, key()).unwrap())
        .collect();
    let clients: Vec<_> = (1u8..=3)
        .map(|i| {
            let key = key();
            let public = key.verifying_key().to_bytes();
            let credential =
                Credential::issue(&issuer, [i; 32], [i + 10; 32], public, 0, 1000).unwrap();
            Client::new(key, credential).unwrap()
        })
        .collect();
    let parameters = Parameters::setup().unwrap();
    let relation_id = Parameters::relation_id().unwrap();
    let mut context = Context {
        version: CONTEXT_VERSION,
        profile_digest: Profile::pinned_digest(),
        relation_id,
        key_epoch,
        session: [8; 32],
        round: 0,
        parent: State::new(8),
        clients: [[1; 32], [2; 32], [3; 32]],
        weights: [1, 2, 1],
        recipients: std::array::from_fn(|i| recipients[i].public_key()),
        recipient_encryption_keys: std::array::from_fn(|_| {
            RecipientEncryptionKey::generate().public_key()
        }),
        issuer: issuer.verifying_key().to_bytes(),
        authority: first.verifying_key().to_bytes(),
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
    let verifier = Verifier::from_bytes(
        &parameters
            .verifying_key_file(relation_id, key_epoch)
            .unwrap(),
    )
    .unwrap();
    let path = std::env::temp_dir().join(format!("fzkml-evidence-{}.sqlite", hex(&random())));
    let mut ledger = Ledger::open(&path, first.clone(), context.issuer, &context.parent).unwrap();
    let mut receipts = Vec::new();
    for round in 0u8..2 {
        let binding = ReleaseBinding {
            profile: "pilot-a1".into(),
            relation_id,
            key_epoch,
            run_id: [round + 40; 32],
        };
        ledger
            .register_run(b"frozen synthetic evidence", &binding, &context)
            .unwrap();
        for (client, (x, y)) in clients.iter().zip([(16, 16), (-8, -16), (24, 8)]) {
            let (contribution, packets) = client
                .contribute(&context, &parameters, Witness::new(x, y))
                .unwrap();
            let acks: Vec<_> = packets
                .into_iter()
                .zip(recipients.iter_mut())
                .map(|(packet, r)| {
                    r.receive(&context, &parameters, &contribution, packet)
                        .unwrap()
                })
                .collect();
            ledger
                .admit(&context, &parameters, &contribution, &acks)
                .unwrap();
        }
        let (root, accepted) = ledger.freeze(&context).unwrap();
        let attempt = [round + 1; 32];
        let permit = ledger.reserve(&context, root, attempt).unwrap();
        let shares: Vec<_> = recipients[..2]
            .iter()
            .map(|r| r.aggregate(&context, &permit, &accepted).unwrap())
            .collect();
        let released = ledger.finish(&context, &permit, &shares, attempt).unwrap();
        let receipt = export_receipt(&ledger, context.id().unwrap(), &verifier).unwrap();
        write(&out.join(format!("receipt-{round}.json")), &receipt);
        receipts.push(receipt);
        if round == 0 {
            ledger.rotate_authority(&second).unwrap();
            context.authority = second.verifying_key().to_bytes();
            context.session = [9; 32];
            context.parent = released.child;
            context.round = context.parent.sequence;
            context.parent_release = Some(released.release_id);
        }
    }
    drop(ledger);
    std::fs::remove_file(&path).unwrap();
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: first.verifying_key().to_bytes(),
        issuer: context.issuer,
        proof_key: context.proof_key,
        relation_id,
        profile: "pilot-a1".into(),
        key_epoch,
        retired_issuers: Vec::new(),
    };
    verify_chain(&receipts[0], &receipts[1], &anchors).unwrap();
    write(&out.join("anchors.json"), &anchors);
}
