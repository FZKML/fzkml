//! FZK-R026 (#54): complete rounds through the public API release exactly what the
//! sensitivity record says. The rounds are in `runtime_rounds` of
//! `specs/privacy/sensitivity-pilot-a1-v1.json`; the first two differ in one client's record
//! and reach the largest change of the weighted sum. Genuine Groth16 proofs; release only.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, FIRST_V2_KEY_EPOCH, Ledger, Parameters, Profile,
    Recipient, State, Witness, hex,
};
use rand::{RngCore, rngs::OsRng};
use serde_json::{Value, json};
use std::path::PathBuf;

struct Dir(PathBuf);
impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn tempdir() -> Dir {
    let mut id = [0u8; 16];
    OsRng.fill_bytes(&mut id);
    let path = std::env::temp_dir().join(format!("fzkml-decoding-{}", hex(&id)));
    std::fs::create_dir(&path).unwrap();
    Dir(path)
}

/// One round on its own ledger: what `finish` returns for `round`, as the record states it.
/// `shares` names the recipients whose aggregate shares are used.
fn run(parameters: &Parameters, round: &Value, shares: &[usize]) -> Value {
    let int = |value: &Value| value.as_i64().unwrap();
    let dir = tempdir();
    let authority = SigningKey::generate(&mut OsRng);
    let issuer = SigningKey::generate(&mut OsRng);
    let mut recipients: Vec<_> = (1u8..=3)
        .map(|i| Recipient::new(i, SigningKey::generate(&mut OsRng)).unwrap())
        .collect();
    let context = Context {
        version: CONTEXT_VERSION,
        profile_digest: Profile::pinned_digest(),
        relation_id: Parameters::relation_id().unwrap(),
        key_epoch: FIRST_V2_KEY_EPOCH,
        session: [8; 32],
        round: 0,
        parent: State::new(int(&round["parent"])),
        clients: [[1; 32], [2; 32], [3; 32]],
        weights: std::array::from_fn(|i| int(&round["weights"][i]) as u32),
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
    let mut ledger = Ledger::open(
        &dir.0.join("ledger.sqlite"),
        authority,
        context.issuer,
        &context.parent,
    )
    .unwrap();
    ledger.begin(&context).unwrap();
    for i in 0..3u8 {
        let key = SigningKey::generate(&mut OsRng);
        let public = key.verifying_key().to_bytes();
        let credential =
            Credential::issue(&issuer, [i + 1; 32], [i + 11; 32], public, 0, 1000).unwrap();
        let record = &round["records"][usize::from(i)];
        let (contribution, packets) = Client::new(key, credential)
            .unwrap()
            .contribute(
                &context,
                parameters,
                Witness::new(int(&record[0]), int(&record[1])),
            )
            .unwrap();
        let acks: Vec<_> = packets
            .into_iter()
            .zip(recipients.iter_mut())
            .map(|(packet, recipient)| {
                recipient
                    .receive(&context, parameters, &contribution, packet)
                    .unwrap()
            })
            .collect();
        ledger
            .admit(&context, parameters, &contribution, &acks)
            .unwrap();
    }
    let (root, accepted) = ledger.freeze(&context).unwrap();
    let permit = ledger.reserve(&context, root, [1; 32]).unwrap();
    let shares: Vec<_> = shares
        .iter()
        .map(|i| {
            recipients[*i]
                .aggregate(&context, &permit, &accepted)
                .unwrap()
        })
        .collect();
    match ledger.finish(&context, &permit, &shares, [1; 32]) {
        Ok(released) => json!({
            "status": "released",
            "weighted_sum": released.weighted_sum,
            "denominator": released.denominator,
            "model": released.model,
        }),
        Err(error) => json!({"status": error.to_string()}),
    }
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn released_rounds_match_the_sensitivity_record() {
    let record: Value = serde_json::from_str(include_str!(
        "../../../specs/privacy/sensitivity-pilot-a1-v1.json"
    ))
    .unwrap();
    let rounds = record["runtime_rounds"].as_array().unwrap();
    assert_eq!(rounds.len(), 4);
    let parameters = Parameters::setup().unwrap();
    let mut sums = Vec::new();
    for (round, shares) in rounds.iter().zip([&[0, 1][..], &[0, 2], &[1, 2], &[0, 1]]) {
        let got = run(&parameters, round, shares);
        if round["status"] == "released" {
            for field in ["status", "weighted_sum", "denominator", "model"] {
                assert_eq!(got[field], round[field], "{}: {field}", round["name"]);
            }
            sums.push(got["weighted_sum"].as_i64().unwrap());
        } else {
            // The ledger aborts after it reconstructed the sum, so this status is an output.
            assert_eq!(round["status"], "aborted-out-of-range");
            assert_eq!(got["status"], "released-model-outside-parent-range");
        }
    }
    assert_eq!(sums.len(), 3);
    let bound = &record["results"]["max_weighted_sum_sensitivity"]["weighted_sum"];
    assert_eq!(Some((sums[1] - sums[0]).abs()), bound.as_i64());
}
