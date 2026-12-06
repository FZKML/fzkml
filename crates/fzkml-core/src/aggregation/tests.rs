use super::crypto::{self, commit, decode_point, scalar_decode};
use super::roles::{Packet, accepted_root};
use super::*;
use ark_ed_on_bn254::Fr as Scalar;
use ark_ff::Field;
use ed25519_dalek::SigningKey;
use rand::{RngCore, rngs::OsRng};
use std::{path::PathBuf, sync::Arc, time::Instant};

/// Context/State v2 (OS-27 (#215)): `aggregation::tests::v2::*`.
#[path = "v2_tests.rs"]
mod v2;

pub(super) struct Directory(pub(super) PathBuf);
impl Directory {
    pub(super) fn new() -> Self {
        let mut id = [0u8; 16];
        OsRng.fill_bytes(&mut id);
        let path =
            std::env::temp_dir().join(format!("fzkml-aggregation-{:x}", u128::from_le_bytes(id)));
        std::fs::create_dir(&path).unwrap();
        Self(path)
    }
    pub(super) fn db(&self) -> PathBuf {
        self.0.join("ledger.sqlite")
    }
}
impl Drop for Directory {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Context v2 of the pinned profile at `parent` (sequence 0), session [8; 32], fixture
/// clients and weights, distinct encryption keys, the first v2 key epoch and a far expiry.
pub(super) fn context_v2(
    parent: State,
    recipients: [[u8; 32]; 3],
    issuer: [u8; 32],
    authority: [u8; 32],
    proof_key: Id,
) -> Context {
    Context {
        version: CONTEXT_VERSION,
        profile_digest: Profile::pinned_digest(),
        relation_id: Parameters::relation_id().unwrap(),
        key_epoch: FIRST_V2_KEY_EPOCH,
        session: [8; 32],
        round: parent.sequence,
        parent,
        clients: [[1; 32], [2; 32], [3; 32]],
        weights: [1, 2, 1],
        recipients,
        recipient_encryption_keys: [[21; 32], [22; 32], [23; 32]],
        issuer,
        authority,
        proof_key,
        dimensions: 1,
        encoding: "dense-rne-offset80-v1".into(),
        max_corrupt_recipients: 1,
        max_unavailable_recipients: 1,
        max_contributions_per_entity: 1,
        supersedes: None,
        expires_at: u64::from(u32::MAX),
        parent_release: None,
    }
}

pub(super) struct Fixture {
    pub(super) context: Context,
    pub(super) parameters: Arc<Parameters>,
    pub(super) authority: SigningKey,
    pub(super) issuer: SigningKey,
    pub(super) clients: Vec<Client>,
    pub(super) recipients: Vec<Recipient>,
    pub(super) recipient_keys: Vec<SigningKey>,
}
impl Fixture {
    pub(super) fn new() -> Self {
        Self::with(Arc::new(Parameters::setup().unwrap()))
    }
    pub(super) fn with(parameters: Arc<Parameters>) -> Self {
        let authority = SigningKey::generate(&mut OsRng);
        let issuer = SigningKey::generate(&mut OsRng);
        let recipient_keys: Vec<_> = (0..3).map(|_| SigningKey::generate(&mut OsRng)).collect();
        let recipients: Vec<_> = recipient_keys
            .iter()
            .enumerate()
            .map(|(i, key)| Recipient::new((i + 1) as u8, key.clone()).unwrap())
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
        let context = context_v2(
            State::new(8),
            std::array::from_fn(|i| recipients[i].public_key()),
            issuer.verifying_key().to_bytes(),
            authority.verifying_key().to_bytes(),
            parameters.key_id,
        );
        Self {
            context,
            parameters,
            authority,
            issuer,
            clients,
            recipients,
            recipient_keys,
        }
    }
    pub(super) fn ledger(&self, path: &std::path::Path) -> Ledger {
        Ledger::open(
            path,
            self.authority.clone(),
            self.context.issuer,
            &self.context.parent,
        )
        .unwrap()
    }
    pub(super) fn contribution(&self, index: usize) -> (Contribution, [Packet; 3]) {
        let values = [(16, 16), (-8, -16), (24, 8)];
        self.clients[index]
            .contribute(
                &self.context,
                &self.parameters,
                Witness::new(values[index].0, values[index].1),
            )
            .unwrap()
    }
    pub(super) fn deliver(&mut self, c: &Contribution, packets: [Packet; 3]) -> Vec<Availability> {
        packets
            .into_iter()
            .enumerate()
            .map(|(i, packet)| {
                self.recipients[i]
                    .receive(&self.context, &self.parameters, c, packet)
                    .unwrap()
            })
            .collect()
    }
}

#[test]
fn actual_proof_bound_three_client_aggregate_and_adversaries() {
    let start = Instant::now();
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (c0, mut packets) = f.contribution(0);
    assert!(f.parameters.verify(&f.context, &c0).unwrap());
    // D.2: keep a valid proof but replace the exact delivered share.
    packets[0].share += Scalar::ONE;
    let [bad, _, _] = packets;
    assert!(
        f.recipients[0]
            .receive(&f.context, &f.parameters, &c0, bad)
            .is_err()
    );
    let (c0, packets) = f.contribution(0);
    let acks = f.deliver(&c0, packets);
    let (equivocated, packets) = f.contribution(0);
    let [packet, _, _] = packets;
    assert!(
        f.recipients[0]
            .receive(&f.context, &f.parameters, &equivocated, packet)
            .is_err()
    );
    let mut substituted = c0.clone();
    substituted.output = c0.data.clone();
    assert!(!f.parameters.verify(&f.context, &substituted).unwrap());
    let mut wrong = f.context.clone();
    wrong.session = [9; 32];
    assert!(f.parameters.verify(&wrong, &c0).is_err());
    wrong = f.context.clone();
    wrong.parent.model = 7;
    assert!(f.parameters.verify(&wrong, &c0).is_err());
    wrong = f.context.clone();
    wrong.encoding = "low-rank-norm-only".into();
    assert!(wrong.validate().is_err());
    wrong = f.context.clone();
    wrong.parent.optimizer = "momentum".into();
    wrong.parent.momentum = Some(vec![1]);
    assert!(wrong.validate().is_err());
    wrong = f.context.clone();
    wrong.parent.value_kind = "delta".into();
    assert!(wrong.validate().is_err());
    wrong = f.context.clone();
    wrong.max_corrupt_recipients = 2;
    assert!(wrong.validate().is_err());
    assert!(
        ledger
            .admit(&f.context, &f.parameters, &c0, &acks[..2])
            .is_err()
    );
    ledger.admit(&f.context, &f.parameters, &c0, &acks).unwrap();
    // Exact redelivery is acknowledged without a second row (OS-12 (#200)).
    ledger.admit(&f.context, &f.parameters, &c0, &acks).unwrap();
    assert_eq!(ledger.accepted_count(&f.context).unwrap(), 1);
    assert!(ledger.freeze(&f.context).is_err());
    for i in 1..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    assert!(ledger.observation(&f.context).unwrap().is_none());
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    assert_eq!(
        ledger.observation(&f.context).unwrap().unwrap().kind,
        "possibly-exposed-clean-sum"
    );
    let shares: Vec<_> = f
        .recipients
        .iter()
        .map(|node| node.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    // One missing/malicious recipient is tolerable; two are not.
    assert!(
        ledger
            .finish(&f.context, &permit, &shares[..1], [1; 32])
            .is_err()
    );
    let mut tampered = shares[0].clone();
    tampered.share[0] ^= 1;
    assert!(tampered.verify(&f.context, &permit, &accepted).is_err());
    let mut unauthorized = permit.clone();
    unauthorized.signature[0] ^= 1;
    assert!(
        f.recipients[0]
            .aggregate(&f.context, &unauthorized, &accepted)
            .is_err()
    );
    let mut omitted = accepted.clone();
    omitted.pop();
    assert!(
        f.recipients[0]
            .aggregate(&f.context, &permit, &omitted)
            .is_err()
    );
    let mut duplicated = accepted.clone();
    duplicated[1] = duplicated[0].clone();
    assert!(accepted_root(&f.context, &duplicated).is_err());
    let mut weights = accepted.clone();
    weights[0].weight += 1;
    assert!(accepted_root(&f.context, &weights).is_err());
    assert!(
        ledger
            .finish(
                &f.context,
                &permit,
                &[shares[0].clone(), shares[0].clone()],
                [1; 32]
            )
            .is_err()
    );
    let result = ledger
        .finish(&f.context, &permit, &shares[1..], [1; 32])
        .unwrap();
    assert_eq!(
        (result.weighted_sum, result.denominator, result.model),
        (36, 4, 9)
    );
    assert_eq!(result.child.sequence, 1);
    assert_eq!(
        ledger
            .finish(&f.context, &permit, &shares[..2], [2; 32])
            .unwrap(),
        result
    );
    assert_eq!(ledger.release_count().unwrap(), 1);
    assert!(ledger.abort(&f.context, [3; 32]).is_err());
    drop(ledger);
    let recovered = f.ledger(&directory.db());
    assert_eq!(recovered.recovered(&f.context).unwrap(), Some(result));
    assert_eq!(recovered.release_count().unwrap(), 1);
    drop(recovered);
    let mut recovered = f.ledger(&directory.db());
    assert!(recovered.begin(&f.context).is_err());
    let mut replay = f.context.clone();
    replay.round = 1;
    replay.parent.sequence = 1;
    assert!(recovered.admit(&replay, &f.parameters, &c0, &acks).is_err());
    assert_eq!(
        recovered.observation(&f.context).unwrap().unwrap().kind,
        "exposed-clean-sum"
    );
    eprintln!(
        "protected fixture elapsed seconds {:.3}",
        start.elapsed().as_secs_f64()
    );
}

#[test]
fn concurrent_admission_and_abort_accounting() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (c, packets) = f.contribution(0);
    let acks = f.deliver(&c, packets);
    let mut revoked_credential = c.credential.clone();
    revoked_credential.signature[0] ^= 1;
    assert!(revoked_credential.verify(&f.context).is_err());
    let expired = Credential::issue(
        &f.issuer,
        c.credential.serial,
        c.credential.entity,
        c.credential.public_key,
        1,
        2,
    )
    .unwrap();
    assert!(expired.verify(&f.context).is_err());
    let joins: Vec<_> = (0..4)
        .map(|_| {
            let path = directory.db();
            let context = f.context.clone();
            let parameters = f.parameters.clone();
            let authority = f.authority.clone();
            let c = c.clone();
            let acks = acks.clone();
            std::thread::spawn(move || {
                let mut db =
                    Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
                db.admit(&context, &parameters, &c, &acks).is_ok()
            })
        })
        .collect();
    // Idempotent admission (OS-12 (#200)): every exact retry is acknowledged, one row.
    assert_eq!(
        joins
            .into_iter()
            .filter_map(|join| join.join().ok())
            .filter(|x| *x)
            .count(),
        4
    );
    assert_eq!(ledger.accepted_count(&f.context).unwrap(), 1);
    ledger.abort(&f.context, [4; 32]).unwrap();
    assert!(ledger.observation(&f.context).unwrap().is_none());
    // Same session/round cannot be reinterpreted with changed weight/roster metadata.
    let mut different = f.context.clone();
    different.weights = [1, 1, 1];
    assert!(ledger.begin(&different).is_err());
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    for i in 1..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [5; 32]).unwrap();
    let shares: Vec<_> = f
        .recipients
        .iter()
        .take(2)
        .map(|node| node.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    assert_eq!(
        ledger
            .observe_sum(&f.context, &permit, &shares, [5; 32])
            .unwrap()
            .0,
        36
    );
    ledger.abort(&f.context, [5; 32]).unwrap();
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    assert_eq!(
        ledger.observation(&f.context).unwrap().unwrap().release_id,
        permit.release_id
    );
    assert_eq!(
        ledger.observation(&f.context).unwrap().unwrap().kind,
        "exposed-clean-sum"
    );
    assert!(ledger.reserve(&f.context, root, [6; 32]).is_err());
    assert_eq!(ledger.release_count().unwrap(), 0);
}

#[test]
fn signed_invalid_aggregate_opening_and_dropout() {
    let parameters = Arc::new(Parameters::setup().unwrap());
    for missing in [false, true] {
        let mut fixture = Fixture::with(Arc::clone(&parameters));
        let directory = Directory::new();
        let mut ledger = fixture.ledger(&directory.db());
        let context = fixture.context.clone();
        ledger.begin(&context).unwrap();
        for i in 0..context.clients.len() {
            let (contribution, packets) = fixture.contribution(i);
            let acknowledgments = fixture.deliver(&contribution, packets);
            ledger
                .admit(&context, &parameters, &contribution, &acknowledgments)
                .unwrap();
        }
        let (root, accepted) = ledger.freeze(&context).unwrap();
        let permit = ledger.reserve(&context, root, [1; 32]).unwrap();
        let report = |i: usize| {
            fixture.recipients[i]
                .aggregate(&context, &permit, &accepted)
                .unwrap()
        };
        let mut invalid = report(0);
        let incorrect = scalar_decode(&invalid.share).unwrap() + Scalar::ONE;
        invalid.share = crypto::scalar_bytes(incorrect).unwrap();
        invalid.signature = roles::sign(&fixture.recipient_keys[0], invalid.body().unwrap());
        roles::verify_signature(
            context.recipients[0],
            invalid.body().unwrap(),
            &invalid.signature,
        )
        .unwrap();
        assert_eq!(
            invalid.verify(&context, &permit, &accepted).unwrap_err().0,
            "aggregate-conservation"
        );
        let mut received = vec![invalid, report(1)];
        if !missing {
            received.push(report(2));
        }
        assert_eq!(
            ledger
                .finish(&context, &permit, &received, [2; 32])
                .unwrap_err()
                .0,
            "aggregate-conservation"
        );
        let valid: Vec<_> = received
            .into_iter()
            .filter(|share| share.verify(&context, &permit, &accepted).is_ok())
            .collect();
        assert_eq!(valid.len(), if missing { 1 } else { 2 });
        assert_eq!(
            ledger
                .finish(
                    &context,
                    &permit,
                    &[valid[0].clone(), valid[0].clone()],
                    [2; 32]
                )
                .unwrap_err()
                .0,
            "duplicate-recipient"
        );
        if missing {
            assert_eq!(
                ledger
                    .finish(&context, &permit, &valid, [3; 32])
                    .unwrap_err()
                    .0,
                "unsupported-dropout-threshold"
            );
            ledger.abort(&context, [4; 32]).unwrap();
            assert_eq!(ledger.release_count().unwrap(), 0);
            assert!(ledger.recovered(&context).unwrap().is_none());
        } else {
            let released = ledger.finish(&context, &permit, &valid, [3; 32]).unwrap();
            assert_eq!(
                (released.weighted_sum, released.denominator, released.model),
                (36, 4, 9)
            );
            assert_eq!(ledger.release_count().unwrap(), 1);
        }

        let mut extra_collusion = context.clone();
        extra_collusion.max_corrupt_recipients = 2;
        assert_eq!(
            extra_collusion.validate().unwrap_err().0,
            "unsupported-aggregation-model"
        );
        let mut extra_dropout = context;
        extra_dropout.max_unavailable_recipients = 2;
        assert_eq!(
            extra_dropout.validate().unwrap_err().0,
            "unsupported-aggregation-model"
        );
    }
}

#[test]
fn verified_equal_norm_updates_have_opposite_held_out_utility() {
    let mut fixture = Fixture::new();
    fixture.context.parent = State::new(0);
    let context = &fixture.context;
    let run = |label: i64, expected: i64| {
        let (contribution, packets) = fixture.clients[0]
            .contribute(context, &fixture.parameters, Witness::new(16, label))
            .unwrap();
        roles::validate_contribution(context, &fixture.parameters, &contribution).unwrap();
        assert!(fixture.parameters.verify(context, &contribution).unwrap());

        // The synthetic test holds both shares. The coordinate-zero value is
        // the offset-80 encoding of the private output of the proved step.
        let output = packets[0].share + packets[0].share - packets[1].share;
        assert_eq!(output, Scalar::from((expected + 80) as u64));
        assert_eq!(local_update(0, 16, label).unwrap(), expected);
        contribution
    };
    let benign = run(16, 4);
    let harmful = run(-16, -4);

    // Fixed held-out point (x=32, y=16), model prediction 2*w, squared
    // encoded error. Both updates have squared norm 16 at parent w=0.
    let held_out_loss = |model: i64| (2 * model - 16).pow(2);
    assert_eq!(
        (held_out_loss(4), held_out_loss(0), held_out_loss(-4)),
        (64, 256, 576)
    );
    let mut wrong_computation = benign;
    wrong_computation.output = harmful.output;
    assert!(
        !fixture
            .parameters
            .verify(context, &wrong_computation)
            .unwrap()
    );
}

#[test]
fn vss_threshold_privacy_and_malformed_boundaries() {
    // Independent small algebra oracle: one share admits every possible secret;
    // two shares reconstruct it. This is not a proof of the full composition.
    for value in 0..160u64 {
        let s = Scalar::from(19u64);
        let a = s - Scalar::from(value);
        assert_eq!(Scalar::from(value) + a, s);
    }
    let value = Scalar::from(90u64);
    let a = Scalar::from(7u64);
    let blind = Scalar::from(11u64);
    let b = Scalar::from(13u64);
    let c0 = commit(value, blind);
    let c1 = commit(a, b);
    for j in 1..=3u64 {
        let x = Scalar::from(j);
        assert_eq!(commit(value + x * a, blind + x * b), c0 + c1 * x);
    }
    assert!(decode_point(&[255; 32]).is_err());
    assert!(scalar_decode(&[255; 32]).is_err());
    assert!(local_update(33, 0, 0).is_err());
    let mut state = State::new(8);
    let old = state.id().unwrap();
    state.preprocessing = [9; 32];
    assert_ne!(old, state.id().unwrap());
    state.error_feedback = Some(vec![1]);
    assert!(state.id().is_err());
}

#[derive(serde::Serialize, serde::Deserialize)]
struct CrashInput {
    authority: [u8; 32],
    context: Context,
    root: Id,
    permit: Option<Permit>,
    shares: Vec<AggregateShare>,
}
fn private_input(path: &std::path::Path, input: &CrashInput) {
    use std::io::Write;
    let mut options = std::fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(path).unwrap();
    file.write_all(&encoded(input).unwrap()).unwrap();
    file.sync_all().unwrap();
}

// Subprocess entry point: ordinary test discovery performs no protocol operation.
#[test]
fn crash_worker() {
    let Ok(path) = std::env::var("FZKML_PRIVATE_CRASH_INPUT") else {
        return;
    };
    let input: CrashInput = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    let db = PathBuf::from(path).parent().unwrap().join("ledger.sqlite");
    let mut ledger = Ledger::open(
        &db,
        SigningKey::from_bytes(&input.authority),
        input.context.issuer,
        &input.context.parent,
    )
    .unwrap();
    if let Some(permit) = input.permit {
        ledger
            .finish(&input.context, &permit, &input.shares, [21; 32])
            .unwrap();
        std::process::exit(78); // outbox committed, delivery acknowledgment lost
    }
    ledger
        .reserve(&input.context, input.root, [20; 32])
        .unwrap();
    std::process::exit(77); // reservation committed, computation/delivery may not occur
}

#[test]
fn actual_process_crash_reservation_and_lost_delivery_recovery() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    drop(ledger);
    let input = directory.0.join("reserve-private.json");
    private_input(
        &input,
        &CrashInput {
            authority: f.authority.to_bytes(),
            context: f.context.clone(),
            root,
            permit: None,
            shares: vec![],
        },
    );
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "aggregation::tests::crash_worker", "--nocapture"])
        .env("FZKML_PRIVATE_CRASH_INPUT", &input)
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(77));
    let mut ledger = f.ledger(&directory.db());
    assert_eq!(
        ledger.observation(&f.context).unwrap().unwrap().kind,
        "possibly-exposed-clean-sum"
    );
    let permit = ledger.reserve(&f.context, root, [21; 32]).unwrap();
    let shares: Vec<_> = f
        .recipients
        .iter()
        .take(2)
        .map(|node| node.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    drop(ledger);
    let input = directory.0.join("finish-private.json");
    private_input(
        &input,
        &CrashInput {
            authority: f.authority.to_bytes(),
            context: f.context.clone(),
            root,
            permit: Some(permit.clone()),
            shares: shares.clone(),
        },
    );
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "aggregation::tests::crash_worker", "--nocapture"])
        .env("FZKML_PRIVATE_CRASH_INPUT", &input)
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(78));
    let mut ledger = f.ledger(&directory.db());
    let recovered = ledger.recovered(&f.context).unwrap().unwrap();
    assert_eq!(recovered.model, 9);
    assert_eq!(ledger.release_count().unwrap(), 1);
    assert_eq!(
        ledger
            .finish(&f.context, &permit, &shares, [22; 32])
            .unwrap(),
        recovered
    );
    assert_eq!(ledger.release_count().unwrap(), 1);
}

#[test]
fn issuer_entity_quota_revocation_and_unavailable_storage() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (c0, packets) = f.contribution(0);
    let acks = f.deliver(&c0, packets);
    ledger.admit(&f.context, &f.parameters, &c0, &acks).unwrap();
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &f.issuer,
        [2; 32],
        c0.credential.entity,
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    let second = Client::new(key, credential).unwrap();
    let (c1, packets) = second
        .contribute(&f.context, &f.parameters, Witness::new(-8, -16))
        .unwrap();
    let acks = f.deliver(&c1, packets);
    assert!(ledger.admit(&f.context, &f.parameters, &c1, &acks).is_err());
    let (c2, packets) = f.contribution(2);
    let acks = f.deliver(&c2, packets);
    ledger.revoke(c2.credential.serial).unwrap();
    assert!(ledger.admit(&f.context, &f.parameters, &c2, &acks).is_err());
    let missing = Recipient::new(1, SigningKey::generate(&mut OsRng)).unwrap();
    let fake = Permit {
        context: f.context.id().unwrap(),
        accepted_root: [0; 32],
        release_id: [0; 32],
        signature: vec![0; 64],
    };
    assert!(missing.aggregate(&f.context, &fake, &[c0, c1, c2]).is_err());
}

#[test]
fn conflicting_disclosures_and_lost_recipient_storage() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [30; 32]).unwrap();
    let missing = Recipient::new(1, f.recipient_keys[0].clone()).unwrap();
    assert!(missing.aggregate(&f.context, &permit, &accepted).is_err());
    let old = f.context.clone();
    ledger.abort(&old, [30; 32]).unwrap();
    f.context.session = [99; 32];
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, _) = ledger.freeze(&f.context).unwrap();
    assert!(ledger.reserve(&f.context, root, [31; 32]).is_err());
    assert_eq!(
        ledger.observation(&old).unwrap().unwrap().kind,
        "possibly-exposed-clean-sum"
    );
    assert_eq!(ledger.release_count().unwrap(), 0);
}

// OS-01 pilot-a1 profile gate. Each negative asserts `unsupported-profile` by value and
// that the shared parameters never started a proof.
fn profile_error<T: std::fmt::Debug>(result: Result<T>) {
    assert_eq!(result.unwrap_err(), ContractError("unsupported-profile"));
}
fn profile_fixture() -> Fixture {
    let f = Fixture::new();
    assert_eq!(f.parameters.proofs_attempted(), 0);
    f
}
fn reject_before_proof(f: &Fixture, context: &Context) {
    profile_error(Profile::pilot_a1().unwrap().check(context));
    profile_error(
        f.clients[0]
            .contribute(context, &f.parameters, Witness::new(16, 16))
            .map(|_| ()),
    );
    assert_eq!(
        f.parameters.proofs_attempted(),
        0,
        "no proof may be attempted"
    );
}

#[test]
fn profile_accepts_demo_context() {
    let f = profile_fixture();
    let profile = Profile::pilot_a1().unwrap();
    assert_eq!(profile.digest, Profile::pinned_digest());
    assert_eq!(profile.relation_id, Parameters::relation_id().unwrap());
    profile.check(&f.context).unwrap();
    let json = serde_json::to_vec(&f.context).unwrap();
    assert_eq!(profile.context_from_json(&json).unwrap(), f.context);
    for client in &f.clients {
        profile
            .check_credential(&f.context, &client.credential)
            .unwrap();
    }
    f.contribution(0);
    assert_eq!(f.parameters.proofs_attempted(), 1);
}

#[test]
fn profile_rejects_four_clients() {
    let f = profile_fixture();
    let profile = Profile::pilot_a1().unwrap();
    let mut value = serde_json::to_value(&f.context).unwrap();
    value["clients"]
        .as_array_mut()
        .unwrap()
        .push(serde_json::to_value([4u8; 32]).unwrap());
    value["weights"]
        .as_array_mut()
        .unwrap()
        .push(serde_json::json!(1));
    profile_error(profile.context_from_json(&serde_json::to_vec(&value).unwrap()));
    assert_eq!(f.parameters.proofs_attempted(), 0);
}

#[test]
fn profile_rejects_two_features() {
    let f = profile_fixture();
    let mut context = f.context.clone();
    context.dimensions = 2;
    reject_before_proof(&f, &context);
    let mut value = serde_json::to_value(&f.context).unwrap();
    value["dimensions"] = serde_json::json!(2);
    profile_error(
        Profile::pilot_a1()
            .unwrap()
            .context_from_json(&serde_json::to_vec(&value).unwrap()),
    );
}

#[test]
fn profile_rejects_floor_rounding_label() {
    let f = profile_fixture();
    let mut context = f.context.clone();
    context.encoding = "dense-floor-offset80-v1".into();
    reject_before_proof(&f, &context);
    let mut context = f.context.clone();
    context.parent.optimizer = "sgd-floor-v1".into();
    reject_before_proof(&f, &context);
}

#[test]
fn profile_rejects_recipient_key_equal_to_issuer_or_authority_key() {
    let f = profile_fixture();
    for case in 0..4 {
        let mut context = f.context.clone();
        match case {
            0 => context.recipients[1] = context.issuer,
            1 => context.recipients[2] = context.authority,
            2 => context.issuer = context.authority,
            _ => context.recipients[0] = context.recipients[1],
        }
        reject_before_proof(&f, &context);
    }
}

#[test]
fn contribution_rejects_client_key_equal_to_recipient_key() {
    let f = profile_fixture();
    // A recipient key used as a client key: credential-time check, before proving.
    let key = f.recipient_keys[0].clone();
    let credential = Credential::issue(
        &f.issuer,
        [1; 32],
        [11; 32],
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    let client = Client::new(key, credential.clone()).unwrap();
    profile_error(
        Profile::pilot_a1()
            .unwrap()
            .check_credential(&f.context, &credential),
    );
    profile_error(
        client
            .contribute(&f.context, &f.parameters, Witness::new(16, 16))
            .map(|_| ()),
    );
    assert_eq!(f.parameters.proofs_attempted(), 0);
    // The verifier side applies the same check to an otherwise valid contribution.
    let (mut c, _) = f.contribution(0);
    c.credential = credential;
    profile_error(roles::validate_contribution(&f.context, &f.parameters, &c));
}

#[test]
fn profile_rejects_unknown_profile_digest() {
    profile_error(Profile::load(b"{}"));
    let mut changed = PILOT_A1.replace("\"release_threshold\": 2", "\"release_threshold\": 3");
    assert_ne!(changed, PILOT_A1);
    profile_error(Profile::load(changed.as_bytes()));
    changed = format!("{PILOT_A1} ");
    profile_error(Profile::load(changed.as_bytes()));
    Profile::load(PILOT_A1.as_bytes()).unwrap();
}

// OS-03 persisted parameters and key registry.
fn relation() -> Id {
    Parameters::relation_id().unwrap()
}
fn key_error<T>(result: Result<T>, code: &'static str) {
    match result {
        Ok(_) => panic!("expected {code}"),
        Err(error) => assert_eq!(error, ContractError(code)),
    }
}
fn keys_worker(step: &str, dir: &std::path::Path) -> Option<i32> {
    std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "aggregation::tests::keys_worker_entry",
            "--nocapture",
        ])
        .env("FZKML_KEYS_WORKER", step)
        .env("FZKML_KEYS_DIR", dir)
        .status()
        .unwrap()
        .code()
}

// Subprocess entry point: ordinary test discovery performs no key operation.
#[test]
fn keys_worker_entry() {
    let (Ok(step), Ok(dir)) = (
        std::env::var("FZKML_KEYS_WORKER"),
        std::env::var("FZKML_KEYS_DIR"),
    ) else {
        return;
    };
    let dir = PathBuf::from(dir);
    if step == "setup" {
        setup_epoch(
            &dir,
            Profile::pinned_digest(),
            relation(),
            FIRST_V2_KEY_EPOCH,
        )
        .unwrap();
        std::process::exit(80);
    }
    let registry = KeyRegistry::load(&dir).unwrap();
    let record = &registry.keys[0];
    let (parameters, header) =
        Parameters::load(&dir.join(record.proving_key.as_ref().unwrap())).unwrap();
    assert_eq!(hex(&header.key_id), record.key_id);
    let f = Fixture::with(Arc::new(parameters));
    let (c, _) = f.contribution(0);
    std::fs::write(dir.join("context.json"), encoded(&f.context).unwrap()).unwrap();
    std::fs::write(dir.join("contribution.json"), encoded(&c).unwrap()).unwrap();
    std::process::exit(81);
}

#[test]
fn parameters_roundtrip_same_key_id() {
    let directory = Directory::new();
    let record = setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH,
    )
    .unwrap();
    let (loaded, header) =
        Parameters::load(&directory.0.join(record.proving_key.as_ref().unwrap())).unwrap();
    assert_eq!(hex(&loaded.key_id), record.key_id);
    assert_eq!(hex(&loaded.parameters_id), record.parameters_id);
    assert_eq!(
        (header.kind, header.key_epoch, header.relation_id.as_slice()),
        (KeyKind::Proving, FIRST_V2_KEY_EPOCH, relation().as_slice())
    );
    let verifier = Verifier::load(&directory.0.join(&record.verifying_key)).unwrap();
    assert_eq!(verifier.key_id(), loaded.key_id);
    // The same key ID survives a second write/load cycle.
    let again = Directory::new();
    let files = loaded
        .write(&again.0, relation(), FIRST_V2_KEY_EPOCH)
        .unwrap();
    let (reloaded, _) = Parameters::load(&again.0.join(files.proving)).unwrap();
    assert_eq!(reloaded.key_id, loaded.key_id);
    assert_eq!(reloaded.parameters_id, loaded.parameters_id);
}

#[test]
fn second_process_verifies_first_process_proof() {
    let directory = Directory::new();
    // Process 1 generates and exits; process 2 reloads, proves and exits.
    assert_eq!(keys_worker("setup", &directory.0), Some(80));
    assert_eq!(keys_worker("prove", &directory.0), Some(81));
    let registry = KeyRegistry::load(&directory.0).unwrap();
    let context: Context =
        serde_json::from_slice(&std::fs::read(directory.0.join("context.json")).unwrap()).unwrap();
    let c: Contribution =
        serde_json::from_slice(&std::fs::read(directory.0.join("contribution.json")).unwrap())
            .unwrap();
    let verifier = registry
        .resolve(
            &directory.0,
            context.proof_key,
            relation(),
            FIRST_V2_KEY_EPOCH,
        )
        .unwrap();
    verifier.validate_contribution(&context, &c).unwrap();
    let mut forged = c.clone();
    forged.output = c.data.clone();
    assert!(verifier.validate_contribution(&context, &forged).is_err());
    // Rotation: a round opened under the next epoch rejects the earlier key.
    let second = setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH + 1,
    )
    .unwrap();
    let registry = KeyRegistry::load(&directory.0).unwrap();
    key_error(
        registry.resolve(
            &directory.0,
            context.proof_key,
            relation(),
            FIRST_V2_KEY_EPOCH + 1,
        ),
        "key-epoch-mismatch",
    );
    registry
        .resolve(
            &directory.0,
            profile::hex_id(&second.key_id).unwrap(),
            relation(),
            FIRST_V2_KEY_EPOCH + 1,
        )
        .unwrap();
}

#[test]
fn registry_rejects_unknown_key() {
    let directory = Directory::new();
    setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH,
    )
    .unwrap();
    let registry = KeyRegistry::load(&directory.0).unwrap();
    key_error(
        registry.resolve(&directory.0, [7; 32], relation(), FIRST_V2_KEY_EPOCH),
        "unknown-proof-key",
    );
    // A second active key for the same relation and epoch is refused.
    key_error(
        setup_epoch(
            &directory.0,
            Profile::pinned_digest(),
            relation(),
            FIRST_V2_KEY_EPOCH,
        ),
        "key-registry-duplicate",
    );
}

#[test]
fn registry_rejects_revoked_key() {
    let directory = Directory::new();
    let record = setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH,
    )
    .unwrap();
    let key = profile::hex_id(&record.key_id).unwrap();
    let mut registry = KeyRegistry::load(&directory.0).unwrap();
    registry
        .resolve(&directory.0, key, relation(), FIRST_V2_KEY_EPOCH)
        .unwrap();
    registry.revoke(key).unwrap();
    registry.save(&directory.0).unwrap();
    let registry = KeyRegistry::load(&directory.0).unwrap();
    key_error(
        registry.resolve(&directory.0, key, relation(), FIRST_V2_KEY_EPOCH),
        "revoked-proof-key",
    );
}

#[test]
fn registry_rejects_epoch_relation_mismatch() {
    let directory = Directory::new();
    let record = setup_epoch(&directory.0, Profile::pinned_digest(), relation(), 3).unwrap();
    let key = profile::hex_id(&record.key_id).unwrap();
    let registry = KeyRegistry::load(&directory.0).unwrap();
    key_error(
        registry.resolve(&directory.0, key, relation(), 2),
        "key-epoch-mismatch",
    );
    key_error(
        registry.resolve(&directory.0, key, [9; 32], 3),
        "key-epoch-mismatch",
    );
    // A registry entry that disagrees with the file header is also a mismatch.
    let mut edited = registry.clone();
    edited.keys[0].key_epoch = 4;
    key_error(
        edited.resolve(&directory.0, key, relation(), 4),
        "key-epoch-mismatch",
    );
}

#[test]
fn load_rejects_truncated_or_noncanonical_file() {
    let directory = Directory::new();
    let record = setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH,
    )
    .unwrap();
    let path = directory.0.join(&record.verifying_key);
    let good = std::fs::read(&path).unwrap();
    let (header, body) = KeyHeader::decode(&good).unwrap();
    let body = body.to_vec();
    let cases: Vec<(Vec<u8>, &str)> = vec![
        (good[..good.len() - 1].to_vec(), "key-file-encoding"),
        (good[..20].to_vec(), "key-file-encoding"),
        ([good.as_slice(), &[0]].concat(), "key-file-encoding"),
        (
            [b"XZKMLKEY".as_slice(), &good[8..]].concat(),
            "key-file-header",
        ),
        (
            KeyHeader {
                backend: "groth16-bn254-arkworks-0.6".into(),
                ..header.clone()
            }
            .encode(&body)
            .unwrap(),
            "key-file-header",
        ),
        (
            KeyHeader {
                key_id: [5; 32],
                ..header.clone()
            }
            .encode(&body)
            .unwrap(),
            "key-file-digest",
        ),
        // Infinity and negative flags together on the first point: not an encoding.
        (
            {
                let mut changed = body.clone();
                changed[31] |= 0xc0;
                header.encode(&changed).unwrap()
            },
            "key-file-encoding",
        ),
        // Flipping the sign flag yields another valid key: caught by the key ID.
        (
            {
                let mut changed = body.clone();
                changed[31] ^= 0x80;
                header.encode(&changed).unwrap()
            },
            "key-file-digest",
        ),
    ];
    for (bytes, code) in cases {
        std::fs::write(&path, &bytes).unwrap();
        key_error(Verifier::load(&path), code);
    }
    std::fs::write(&path, &good).unwrap();
    Verifier::load(&path).unwrap();
}

#[cfg(unix)]
#[test]
fn load_rejects_world_readable_proving_key() {
    use std::os::unix::fs::PermissionsExt;
    let directory = Directory::new();
    let record = setup_epoch(
        &directory.0,
        Profile::pinned_digest(),
        relation(),
        FIRST_V2_KEY_EPOCH,
    )
    .unwrap();
    let path = directory.0.join(record.proving_key.as_ref().unwrap());
    assert_eq!(
        std::fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    Parameters::load(&path).unwrap();
    for mode in [0o644, 0o640, 0o604] {
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
        key_error(Parameters::load(&path), "key-file-permissions");
    }
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
    let link = directory.0.join("link.key");
    std::os::unix::fs::symlink(&path, &link).unwrap();
    key_error(Parameters::load(&link), "key-file-permissions");
}

// ---------------------------------------------------------------- OS-28 (#216) sealed packets

/// A valid context, a contribution body and the packet for recipient 1, without a proof:
/// sealing and opening only hash the context and the contribution.
struct Sealed {
    context: Context,
    contribution: Contribution,
    packet: Packet,
    keys: [RecipientEncryptionKey; 3],
}
impl Sealed {
    fn new() -> Self {
        let keys: [RecipientEncryptionKey; 3] =
            std::array::from_fn(|_| RecipientEncryptionKey::generate());
        let mut context = context_v2(
            State::new(8),
            [[21; 32], [22; 32], [23; 32]],
            [24; 32],
            [25; 32],
            [26; 32],
        );
        context.recipient_encryption_keys = std::array::from_fn(|i| keys[i].public_key());
        let contribution = Contribution {
            context: context.id().unwrap(),
            credential: Credential {
                serial: [1; 32],
                entity: [11; 32],
                public_key: [31; 32],
                first_round: 0,
                last_round: 1000,
                signature: vec![0; 64],
            },
            weight: 1,
            output: vec![1; 32],
            coefficient: vec![2; 32],
            data: vec![3; 32],
            child_state: [4; 32],
            proof: vec![5; 128],
            signature: vec![6; 64],
        };
        let packet = Sealed::packet(&context, &contribution, 1);
        Self {
            context,
            contribution,
            packet,
            keys,
        }
    }
    fn packet(context: &Context, c: &Contribution, recipient: u8) -> Packet {
        Packet {
            context: context.id().unwrap(),
            serial: c.credential.serial,
            body: c.body().unwrap(),
            recipient,
            share: Scalar::from(1234567u64 + recipient as u64),
            blind: -Scalar::from(7654321u64),
        }
    }
    fn seal(&self) -> SealedPacket {
        SealedPacket::seal(&self.packet, &self.keys[0].public_key()).unwrap()
    }
    fn open(&self, frame: &SealedPacket) -> std::result::Result<Packet, ContractError> {
        frame.open(&self.keys[0], &self.context, &self.contribution, 1)
    }
}
fn sealed_error<T>(result: std::result::Result<T, ContractError>, code: &str) {
    assert_eq!(result.err().map(|e| e.0), Some(code));
}

#[test]
fn sealed_packet_opens_for_addressed_recipient() {
    let s = Sealed::new();
    for index in 1..=3u8 {
        let packet = Sealed::packet(&s.context, &s.contribution, index);
        let key = &s.keys[index as usize - 1];
        let frame = SealedPacket::seal(&packet, &key.public_key()).unwrap();
        assert_eq!(frame.as_bytes().len(), PACKET_FRAME_BYTES);
        assert_eq!(PACKET_FRAME_BYTES, 115);
        assert_eq!(frame.recipient(), index);
        // The wire bytes parse back to the same frame and open to the same packet.
        let parsed = SealedPacket::from_bytes(frame.as_bytes().to_vec()).unwrap();
        let opened = parsed
            .open(key, &s.context, &s.contribution, index)
            .unwrap();
        assert_eq!(
            (opened.context, opened.serial, opened.body, opened.recipient),
            (packet.context, packet.serial, packet.body, index)
        );
        assert!(opened.share == packet.share && opened.blind == packet.blind);
        // No scalar in the clear: neither encoding appears in the frame.
        for scalar in [packet.share, packet.blind] {
            let encoded = crypto::scalar_bytes(scalar).unwrap();
            assert!(
                !frame
                    .as_bytes()
                    .windows(32)
                    .any(|w| w == encoded.as_slice())
            );
        }
    }
    // Fresh encapsulation per seal: two seals of one packet differ, both open.
    let (a, b) = (s.seal(), s.seal());
    assert_ne!(a.as_bytes(), b.as_bytes());
    s.open(&a).unwrap();
    s.open(&b).unwrap();
    // Debug shows only length and recipient index.
    assert_eq!(
        format!("{a:?}"),
        "SealedPacket { bytes: 115, recipient: 1 }"
    );
    // The secret key round-trips through its key-file bytes.
    let again = RecipientEncryptionKey::from_bytes(&s.keys[0].to_bytes()).unwrap();
    assert_eq!(again.public_key(), s.keys[0].public_key());
    a.open(&again, &s.context, &s.contribution, 1).unwrap();
}

#[test]
fn sealed_packet_wrong_recipient_key_fails() {
    let s = Sealed::new();
    let frame = s.seal();
    // Another recipient's key, or a fresh key, at the addressed index.
    for key in [&s.keys[1], &s.keys[2], &RecipientEncryptionKey::generate()] {
        sealed_error(
            frame.open(key, &s.context, &s.contribution, 1),
            "sealed-packet-authentication",
        );
    }
    // Recipient 2 with its own key and index: the header names recipient 1.
    sealed_error(
        frame.open(&s.keys[1], &s.context, &s.contribution, 2),
        "sealed-packet-recipient",
    );
    // Header rewritten to name recipient 2: recipient 2 cannot open a frame sealed to 1.
    let mut bytes = frame.as_bytes().to_vec();
    bytes[1] = 2;
    let moved = SealedPacket::from_bytes(bytes).unwrap();
    sealed_error(
        moved.open(&s.keys[1], &s.context, &s.contribution, 2),
        "sealed-packet-authentication",
    );
    // Header index outside 1..=3 never parses; index 0 is refused at open.
    for index in [0u8, 4, 255] {
        let mut bytes = frame.as_bytes().to_vec();
        bytes[1] = index;
        sealed_error(SealedPacket::from_bytes(bytes), "sealed-packet-recipient");
    }
    sealed_error(
        frame.open(&s.keys[0], &s.context, &s.contribution, 0),
        "sealed-packet-recipient",
    );
    // Sealing to a low-order (all-zero) X25519 key is refused.
    sealed_error(
        SealedPacket::seal(&s.packet, &[0; 32]),
        "sealed-packet-recipient",
    );
}

#[test]
fn sealed_packet_tampered_ciphertext_rejected() {
    let s = Sealed::new();
    let frame = s.seal();
    // Every byte of the encapsulated key, ciphertext and tag is authenticated.
    for at in 2..PACKET_FRAME_BYTES {
        let mut bytes = frame.as_bytes().to_vec();
        bytes[at] ^= 0x01;
        let tampered = SealedPacket::from_bytes(bytes).unwrap();
        sealed_error(s.open(&tampered), "sealed-packet-authentication");
    }
    // A malformed plaintext that does authenticate (sealed by a misbehaving client):
    // wrong inner format byte, non-canonical scalars.
    let aad = wire::associated_data(
        s.packet.context,
        s.packet.serial,
        s.packet.body,
        s.packet.recipient,
    )
    .unwrap();
    let key = s.keys[0].public_key();
    let mut plaintext = [0u8; PACKET_PLAINTEXT_BYTES];
    plaintext[0] = 2;
    let frame = SealedPacket::seal_plaintext(plaintext, 1, &aad, &key).unwrap();
    sealed_error(s.open(&frame), "sealed-packet-format");
    for range in [1..33, 33..65] {
        let mut plaintext = [0u8; PACKET_PLAINTEXT_BYTES];
        plaintext[0] = PACKET_FORMAT;
        plaintext[range].fill(0xff);
        let frame = SealedPacket::seal_plaintext(plaintext, 1, &aad, &key).unwrap();
        sealed_error(s.open(&frame), "sealed-packet-scalar-encoding");
    }
}

#[test]
fn sealed_packet_rebound_to_other_context_rejected() {
    let s = Sealed::new();
    let frame = s.seal();
    // Another context (another session).
    let mut other = s.context.clone();
    other.session = [9; 32];
    sealed_error(
        frame.open(&s.keys[0], &other, &s.contribution, 1),
        "sealed-packet-authentication",
    );
    // Another client serial (the same body fields otherwise).
    let mut client = s.contribution.clone();
    client.credential.serial = [2; 32];
    sealed_error(
        frame.open(&s.keys[0], &s.context, &client, 1),
        "sealed-packet-authentication",
    );
    // Another contribution body from the same client (a second proof).
    let mut body = s.contribution.clone();
    body.output = vec![9; 32];
    sealed_error(
        frame.open(&s.keys[0], &s.context, &body, 1),
        "sealed-packet-authentication",
    );
    // Another recipient index with the addressed key and a rewritten header.
    for index in [2u8, 3] {
        let mut bytes = frame.as_bytes().to_vec();
        bytes[1] = index;
        let moved = SealedPacket::from_bytes(bytes).unwrap();
        sealed_error(
            moved.open(&s.keys[0], &s.context, &s.contribution, index),
            "sealed-packet-authentication",
        );
    }
    // A packet sealed under another context opens only under that context.
    let foreign = Sealed::packet(&other, &s.contribution, 1);
    let frame = SealedPacket::seal(&foreign, &s.keys[0].public_key()).unwrap();
    sealed_error(s.open(&frame), "sealed-packet-authentication");
    frame.open(&s.keys[0], &other, &s.contribution, 1).unwrap();
}

#[test]
fn sealed_packet_oversized_rejected() {
    let s = Sealed::new();
    let good = s.seal().as_bytes().to_vec();
    let mut over = good.clone();
    over.resize(PACKET_FRAME_LIMIT + 1, 0);
    let mut wrong_format = good.clone();
    wrong_format[0] = 2;
    let mut longer = good.clone();
    longer.push(0);
    let cases: [(Vec<u8>, &str); 7] = [
        (over, "sealed-packet-size"),
        (vec![PACKET_FORMAT; 1 << 16], "sealed-packet-size"),
        (
            good[..PACKET_FRAME_BYTES - 1].to_vec(),
            "sealed-packet-size",
        ),
        (good[..2].to_vec(), "sealed-packet-size"),
        (longer, "sealed-packet-size"),
        (vec![], "sealed-packet-format"),
        (wrong_format, "sealed-packet-format"),
    ];
    for (bytes, code) in cases {
        sealed_error(SealedPacket::from_bytes(bytes), code);
    }
    SealedPacket::from_bytes(good).unwrap();
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn redelivered_sealed_packet_acknowledged_once_after_recipient_restart() {
    let f = Fixture::new();
    let directory = Directory::new();
    let store = directory.0.join("recipient-1.sqlite");
    let secret = RecipientEncryptionKey::generate().to_bytes();
    let open = || {
        DurableRecipient::open(
            &store,
            1,
            f.recipient_keys[0].clone(),
            RecipientEncryptionKey::from_bytes(&secret).unwrap(),
            &f.parameters,
        )
        .unwrap()
    };
    let (c, packets) = f.contribution(0);
    let mut durable = open();
    let frame = SealedPacket::seal(&packets[0], &durable.encryption_public_key()).unwrap();
    let first = durable
        .receive(&f.context, &f.parameters, &c, &frame, 1)
        .unwrap();
    drop(durable); // recipient restart after acknowledging
    let mut durable = open();
    let id = f.context.id().unwrap();
    assert_eq!(durable.stored(id).unwrap(), 1);
    // The client retries with the same sealed frame: the same ack, stored once.
    let again = durable
        .receive(&f.context, &f.parameters, &c, &frame, 1)
        .unwrap();
    assert_eq!(again, first);
    assert_eq!(durable.stored(id).unwrap(), 1);
    // A frame addressed to another recipient is refused before anything is stored.
    let other = SealedPacket::seal(&packets[1], &durable.encryption_public_key()).unwrap();
    assert_eq!(
        durable
            .receive(&f.context, &f.parameters, &c, &other, 1)
            .err(),
        Some(ContractError("sealed-packet-recipient"))
    );
    assert_eq!(durable.stored(id).unwrap(), 1);
}
