//! Admission, roster, share-coverage and encoding-boundary tests (#33, #35, #44, #47, #48).
//! Each refusal is asserted by its registered code (`specs/rejection-codes-v1.json`), so a
//! refusal that moves to another check fails the test. These are conformance tests on
//! synthetic fixtures, not a security proof.
use super::crypto::{scalar_bytes, scalar_decode};
use super::roles::{Packet, accepted_root, sign};
use super::tests::{Directory, Fixture, context_v2};
use super::*;
use ark_ed_on_bn254::Fr as Scalar;
use ark_ff::{BigInteger, Field, PrimeField};
use ed25519_dalek::SigningKey;
use rand::rngs::OsRng;
use std::sync::{Arc, OnceLock};

fn code<T>(result: Result<T>) -> &'static str {
    match result {
        Ok(_) => "OK",
        Err(error) => error.0,
    }
}

/// One Groth16 setup shared by the tests of this module (each test has its own keys,
/// roster and ledger).
fn fixture() -> Fixture {
    static PARAMETERS: OnceLock<Arc<Parameters>> = OnceLock::new();
    Fixture::with(
        PARAMETERS
            .get_or_init(|| Arc::new(Parameters::setup().unwrap()))
            .clone(),
    )
}

/// Recipients with the fixture's keys and no stored payloads (state lost, or never
/// shown the first body).
fn fresh_recipients(f: &Fixture) -> Vec<Recipient> {
    f.recipient_keys
        .iter()
        .enumerate()
        .map(|(i, key)| Recipient::new((i + 1) as u8, key.clone()).unwrap())
        .collect()
}

fn acks_from(
    recipients: &mut [Recipient],
    f: &Fixture,
    c: &Contribution,
    packets: [Packet; 3],
) -> Vec<Availability> {
    packets
        .into_iter()
        .zip(recipients.iter_mut())
        .map(|(packet, r)| r.receive(&f.context, &f.parameters, c, packet).unwrap())
        .collect()
}

/// Admit the three fixture contributions, freeze, reserve and collect three shares.
fn open_round(
    f: &mut Fixture,
    ledger: &mut Ledger,
) -> (Vec<Contribution>, Permit, Vec<AggregateShare>) {
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    let shares = f
        .recipients
        .iter()
        .map(|r| r.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    (accepted, permit, shares)
}

/// Re-sign an aggregate share with `key` over its current fields (`aggregate-share-v1`).
fn resign_share(share: &mut AggregateShare, key: &SigningKey) {
    let body = hash(
        "aggregate-share-v1",
        &(
            share.context,
            share.accepted_root,
            share.release_id,
            share.recipient,
            &share.share,
            &share.blind,
        ),
    )
    .unwrap();
    share.signature = sign(key, body);
}

// ------------------------------------------------------------------ S01-083 (#44)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn recipient_identity_is_bound_to_roster_key_and_index() {
    let mut f = fixture();
    let ctx = f.context.clone();
    let (c0, packets) = f.contribution(0);
    // A recipient at index 1 whose signing key is not the roster's recipient 1.
    let mut impostor = Recipient::new(1, SigningKey::generate(&mut OsRng)).unwrap();
    assert_eq!(
        code(impostor.receive(&ctx, &f.parameters, &c0, packets[0].clone())),
        "private-payload-routing"
    );
    // Recipient 1's roster key, run at index 2 and given recipient 2's packet.
    let mut wrong_index = Recipient::new(2, f.recipient_keys[0].clone()).unwrap();
    assert_eq!(
        code(wrong_index.receive(&ctx, &f.parameters, &c0, packets[1].clone())),
        "private-payload-routing"
    );
    let acks = f.deliver(&c0, packets);
    for ack in &acks {
        ack.verify(&ctx, &c0).unwrap();
    }
    // Recipient 1's acknowledgment relabelled as recipient 2's.
    let mut relabelled = acks[0].clone();
    relabelled.recipient = 2;
    assert_eq!(code(relabelled.verify(&ctx, &c0)), "authentication-failed");
    // The exact acknowledgment body signed by a key outside the roster.
    let mut outsider = acks[0].clone();
    let body = hash(
        "recipient-availability-v1",
        &(outsider.context, outsider.contribution, outsider.recipient),
    )
    .unwrap();
    // Control: the roster key over this body reproduces the real signature.
    assert_eq!(sign(&f.recipient_keys[0], body), acks[0].signature);
    outsider.signature = sign(&SigningKey::generate(&mut OsRng), body);
    assert_eq!(code(outsider.verify(&ctx, &c0)), "authentication-failed");
    for index in [0, 4] {
        let mut scope = acks[0].clone();
        scope.recipient = index;
        assert_eq!(code(scope.verify(&ctx, &c0)), "availability-scope");
    }
    // The ledger takes exactly one acknowledgment per recipient, in roster order.
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&ctx).unwrap();
    let swapped = [acks[1].clone(), acks[0].clone(), acks[2].clone()];
    let duplicated = [acks[0].clone(), acks[0].clone(), acks[2].clone()];
    for set in [&swapped, &duplicated] {
        assert_eq!(
            code(ledger.admit(&ctx, &f.parameters, &c0, set)),
            "availability-duplicate-order"
        );
    }
    assert_eq!(
        code(ledger.admit(&ctx, &f.parameters, &c0, &acks[..2])),
        "payload-availability-incomplete"
    );
    assert_eq!(ledger.accepted_count(&ctx).unwrap(), 0);
    // Positive control: the recipients' own acknowledgments in order admit.
    ledger.admit(&ctx, &f.parameters, &c0, &acks).unwrap();
    assert_eq!(ledger.accepted_count(&ctx).unwrap(), 1);
}

// ------------------------------------------------------------------ S01-084 (#44)

/// Known answers for `specs/vectors/pilot-a1/positive-001`. `tests/test_packet_vectors.py`
/// recomputes the same values from the vector files with an independent Python model.
const VECTOR_CONTRIBUTION_BODY: &str =
    "b4c4886a3e4270b9790521f9fd0ecbceec1ca4a47cc4a749004f14eb25c10d2e";
const VECTOR_NULLIFIER: &str = "6a6962aaf1a6ac6c8d2a71ea4b588a57837712aca2edca6cb7229f868c6f51a2";
const VECTOR_AAD: [&str; 3] = [
    "6af30b529b75e40b291beb43b17cf71faf988a1a1e7bb04c1852a52760f1fb7f",
    "cec0d0208436c5f83be17e56fb62f8633cb3e30c4ac7a557c99790572a3e4024",
    "cd5de2e672cefab6f3fd50b01bfb1d07fcfde22234dbee2676e9dab562e0877d",
];
const VECTOR_AVAILABILITY_R1: &str =
    "a4b5194c9fee67f579c56930319636041a3eb06e25cbc19be0c312fee1fbd018";

#[test]
fn vector_hash_bodies_known_answers() {
    let dir = concat!(env!("CARGO_MANIFEST_DIR"), "/../../specs/vectors/pilot-a1");
    let envelope_bytes = std::fs::read(format!("{dir}/positive-001/envelope.json")).unwrap();
    let round_bytes = std::fs::read(format!("{dir}/round.json")).unwrap();
    let envelope = Envelope::decode(&envelope_bytes).unwrap();
    let round: Round = serde_json::from_slice(&round_bytes).unwrap();
    let c = &envelope.contribution;
    let body = c.body().unwrap();
    assert_eq!(hex(&body), VECTOR_CONTRIBUTION_BODY);
    assert_eq!(hex(&c.nullifier(&round.context).unwrap()), VECTOR_NULLIFIER);
    for (i, expected) in VECTOR_AAD.iter().enumerate() {
        let aad =
            wire::associated_data(c.context, c.credential.serial, body, (i + 1) as u8).unwrap();
        assert_eq!(hex(&aad), *expected, "recipient {}", i + 1);
    }
    // `Availability::body` of recipient 1's acknowledgment of this contribution.
    let ack = hash("recipient-availability-v1", &(c.context, body, 1u8)).unwrap();
    assert_eq!(hex(&ack), VECTOR_AVAILABILITY_R1);
    // The contribution body `fzkml-verify contribution` reports is the pinned one.
    let accepted = verify_envelope(
        include_bytes!("../../../../specs/profiles/pilot-a1.json"),
        std::path::Path::new(&format!("{dir}/keys")),
        &round_bytes,
        &envelope_bytes,
    )
    .unwrap();
    assert_eq!(accepted.contribution_body, VECTOR_CONTRIBUTION_BODY);
}

// -------------------------------------------------------------- S01-087/088 (#47)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn roster_membership_is_required_at_contribute_admit_and_freeze() {
    let mut f = fixture();
    let ctx = f.context.clone();
    // The roster must be in ascending serial order.
    let mut swapped = ctx.clone();
    swapped.clients.swap(0, 1);
    assert_eq!(code(swapped.validate()), "canonical-roster");
    // Contribute: a credential from the round's issuer for a serial not in the roster.
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &f.issuer,
        [9; 32],
        [19; 32],
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    assert_eq!(code(credential.verify(&ctx)), "uninvited-credential");
    let uninvited = Client::new(key, credential).unwrap();
    assert_eq!(
        code(uninvited.contribute(&ctx, &f.parameters, Witness::new(16, 16))),
        "uninvited-credential"
    );
    // A roster serial whose credential another issuer signed.
    let foreign = SigningKey::generate(&mut OsRng);
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &foreign,
        [1; 32],
        [11; 32],
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    assert_eq!(code(credential.verify(&ctx)), "authentication-failed");
    let foreign_client = Client::new(key, credential).unwrap();
    assert_eq!(
        code(foreign_client.contribute(&ctx, &f.parameters, Witness::new(16, 16))),
        "authentication-failed"
    );
    // Admit: a real contribution whose serial is relabelled out of the roster.
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&ctx).unwrap();
    let mut contributions = Vec::new();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        contributions.push((c, acks));
    }
    let (c0, acks0) = &contributions[0];
    let mut relabelled = c0.clone();
    relabelled.credential.serial = [9; 32];
    assert_eq!(
        code(ledger.admit(&ctx, &f.parameters, &relabelled, acks0)),
        "uninvited-credential"
    );
    assert_eq!(ledger.accepted_count(&ctx).unwrap(), 0);
    // Positive control, admitted in reverse roster order: freeze returns roster order.
    for (c, acks) in contributions.iter().rev() {
        ledger.admit(&ctx, &f.parameters, c, acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&ctx).unwrap();
    assert_eq!(
        accepted
            .iter()
            .map(|c| c.credential.serial)
            .collect::<Vec<_>>(),
        ctx.clients.to_vec()
    );
    assert_eq!(accepted_root(&ctx, &accepted).unwrap(), root);
    // Freeze-time set: another order, or a non-roster member, is refused.
    let mut reordered = accepted.clone();
    reordered.swap(1, 2);
    assert_eq!(
        code(accepted_root(&ctx, &reordered)),
        "accepted-set-order-weight-or-duplicate"
    );
    let mut outsider = accepted.clone();
    outsider[2] = relabelled;
    assert_eq!(
        code(accepted_root(&ctx, &outsider)),
        "accepted-set-order-weight-or-duplicate"
    );
}

// ------------------------------------------------------------------ S01-089 (#47)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn conflicting_retry_is_refused_by_code() {
    let mut f = fixture();
    let ctx = f.context.clone();
    let id = ctx.id().unwrap();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&ctx).unwrap();
    let (first, packets) = f.contribution(0);
    let acks = f.deliver(&first, packets);
    ledger.admit(&ctx, &f.parameters, &first, &acks).unwrap();
    // A second body for the same serial: the recipient that holds the first refuses it.
    let (second, packets) = f.contribution(0);
    assert_ne!(second.body().unwrap(), first.body().unwrap());
    assert_eq!(
        code(f.recipients[0].receive(&ctx, &f.parameters, &second, packets[0].clone())),
        "recipient-equivocation"
    );
    // Recipients that lost their state acknowledge it; the ledger still refuses it.
    let mut fresh = fresh_recipients(&f);
    let second_acks = acks_from(&mut fresh, &f, &second, packets);
    let events = ledger.events(None).unwrap();
    assert_eq!(
        code(ledger.admit(&ctx, &f.parameters, &second, &second_acks)),
        "duplicate-submission"
    );
    assert_eq!(ledger.events(None).unwrap(), events);
    // An exact retry of the first body is acknowledged without a second row or event.
    ledger.admit(&ctx, &f.parameters, &first, &acks).unwrap();
    assert_eq!(ledger.events(None).unwrap(), events);
    // Same entity under another roster serial: one contribution per entity.
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &f.issuer,
        [2; 32],
        first.credential.entity,
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    let (same_entity, packets) = Client::new(key, credential)
        .unwrap()
        .contribute(&ctx, &f.parameters, Witness::new(-8, -16))
        .unwrap();
    let entity_acks = acks_from(&mut fresh, &f, &same_entity, packets);
    assert_eq!(
        code(ledger.admit(&ctx, &f.parameters, &same_entity, &entity_acks)),
        "entity-contribution-quota"
    );
    assert_eq!(ledger.events(None).unwrap(), events);
    assert_eq!(ledger.accepted_count(&ctx).unwrap(), 1);
    assert_eq!(ledger.accepted_contributions(id).unwrap(), vec![first]);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn concurrent_conflicting_admissions_accept_one() {
    const TRIALS: usize = 4;
    const THREADS: usize = 9;
    let mut f = fixture();
    let ctx = f.context.clone();
    let id = ctx.id().unwrap();
    // Job 0: body A for serial 1. Job 1: body B for serial 1 (acknowledged by recipients
    // that never saw A). Job 2: the same entity under serial 2.
    let (a, packets) = f.contribution(0);
    let a_acks = f.deliver(&a, packets);
    let mut fresh = fresh_recipients(&f);
    let (b, packets) = f.contribution(0);
    let b_acks = acks_from(&mut fresh, &f, &b, packets);
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &f.issuer,
        [2; 32],
        a.credential.entity,
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    let (e, packets) = Client::new(key, credential)
        .unwrap()
        .contribute(&ctx, &f.parameters, Witness::new(-8, -16))
        .unwrap();
    let e_acks = acks_from(&mut fresh, &f, &e, packets);
    let jobs = [(a, a_acks), (b, b_acks), (e, e_acks)];
    for trial in 0..TRIALS {
        let directory = Directory::new();
        let mut ledger = f.ledger(&directory.db());
        ledger.begin(&ctx).unwrap();
        let barrier = Arc::new(std::sync::Barrier::new(THREADS));
        let handles: Vec<_> = (0..THREADS)
            .map(|i| {
                let (c, acks) = jobs[i % 3].clone();
                let (path, context, parameters, authority, barrier) = (
                    directory.db(),
                    ctx.clone(),
                    f.parameters.clone(),
                    f.authority.clone(),
                    barrier.clone(),
                );
                std::thread::spawn(move || {
                    let mut db =
                        Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
                    barrier.wait();
                    (i % 3, code(db.admit(&context, &parameters, &c, &acks)))
                })
            })
            .collect();
        let outcomes: Vec<_> = handles.into_iter().map(|h| h.join().unwrap()).collect();
        assert_eq!(ledger.accepted_count(&ctx).unwrap(), 1, "trial {trial}");
        let stored = ledger.accepted_contributions(id).unwrap();
        let winner = jobs
            .iter()
            .position(|(c, _)| *c == stored[0])
            .expect("the accepted row is one of the submitted bodies");
        for (job, result) in &outcomes {
            if *job == winner {
                assert_eq!(*result, "OK", "trial {trial}: {outcomes:?}");
            } else {
                assert!(
                    ["duplicate-submission", "entity-contribution-quota"].contains(result),
                    "trial {trial}: {outcomes:?}"
                );
            }
        }
    }
}

// ------------------------------------------------------------------ S01-093 (#48)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn aggregate_share_conserves_the_weighted_accepted_set() {
    let mut f = fixture();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (accepted, permit, shares) = open_round(&mut f, &mut ledger);
    let ctx = &f.context;
    for share in &shares {
        share.verify(ctx, &permit, &accepted).unwrap();
    }
    // Control: re-signing an unchanged share reproduces it (Ed25519 is deterministic).
    let mut same = shares[0].clone();
    resign_share(&mut same, &f.recipient_keys[0]);
    assert_eq!(same, shares[0]);
    // A wrong sum under the recipient's own valid signature.
    let mut wrong = shares[0].clone();
    wrong.share = scalar_bytes(scalar_decode(&wrong.share).unwrap() + Scalar::ONE).unwrap();
    resign_share(&mut wrong, &f.recipient_keys[0]);
    assert_eq!(
        code(wrong.verify(ctx, &permit, &accepted)),
        "aggregate-conservation"
    );
    // The correct sum under a broken signature.
    let mut unsigned = shares[0].clone();
    unsigned.signature[0] ^= 1;
    assert_eq!(
        code(unsigned.verify(ctx, &permit, &accepted)),
        "authentication-failed"
    );
    // The correct share against a set with one weight changed.
    let mut reweighted = accepted.clone();
    reweighted[0].weight += 1;
    assert_eq!(
        code(shares[0].verify(ctx, &permit, &reweighted)),
        "aggregate-conservation"
    );
    // Recipient 1's share claimed as recipient 2's (another evaluation point).
    let mut relabelled = shares[0].clone();
    relabelled.recipient = 2;
    resign_share(&mut relabelled, &f.recipient_keys[1]);
    assert_eq!(
        code(relabelled.verify(ctx, &permit, &accepted)),
        "aggregate-conservation"
    );
    assert_eq!(
        code(ledger.finish(ctx, &permit, &[wrong, shares[1].clone()], [1; 32])),
        "aggregate-conservation"
    );
    let released = ledger.finish(ctx, &permit, &shares[1..], [1; 32]).unwrap();
    assert_eq!(
        (released.weighted_sum, released.denominator, released.model),
        (36, 4, 9)
    );
}

// ------------------------------------------------------------------ S01-094 (#48)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn aggregate_share_covers_every_accepted_payload() {
    let mut f = fixture();
    // Before the round, recipient 1 under a fresh state acknowledges another body for
    // serial 1; the authority admits the fixture body.
    let (other, packets) = f.contribution(0);
    let mut other_holders = fresh_recipients(&f);
    acks_from(&mut other_holders, &f, &other, packets);
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (accepted, permit, shares) = open_round(&mut f, &mut ledger);
    let ctx = f.context.clone();
    assert_ne!(other.body().unwrap(), accepted[0].body().unwrap());
    let lost = Recipient::new(1, f.recipient_keys[0].clone()).unwrap();
    assert_eq!(
        code(lost.aggregate(&ctx, &permit, &accepted)),
        "committed-payload-unavailable"
    );
    let mut omitted = accepted.clone();
    omitted.pop();
    assert_eq!(
        code(f.recipients[0].aggregate(&ctx, &permit, &omitted)),
        "accepted-set-incomplete"
    );
    let mut substituted = accepted.clone();
    substituted[0] = other.clone();
    assert_eq!(
        code(f.recipients[0].aggregate(&ctx, &permit, &substituted)),
        "recipient-accepted-set"
    );
    assert_eq!(
        code(other_holders[0].aggregate(&ctx, &permit, &accepted)),
        "recipient-payload-version"
    );
    assert_eq!(
        code(ledger.finish(&ctx, &permit, &shares[..1], [1; 32])),
        "unsupported-dropout-threshold"
    );
    assert_eq!(
        code(ledger.finish(
            &ctx,
            &permit,
            &[shares[0].clone(), shares[0].clone()],
            [1; 32]
        )),
        "duplicate-recipient"
    );
    // Positive control: two distinct shares release.
    let released = ledger.finish(&ctx, &permit, &shares[1..], [1; 32]).unwrap();
    assert_eq!(
        (released.weighted_sum, released.denominator, released.model),
        (36, 4, 9)
    );
    // The receipt keeps its own codes for the same two failures.
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(ctx.relation_id, ctx.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let receipt = export_receipt(&ledger, ctx.id().unwrap(), &verifier).unwrap();
    let anchors = anchors(&ctx);
    assert_eq!(
        verify_receipt(&receipt, &anchors).unwrap(),
        released.release_id
    );
    let mut one = receipt.clone();
    one.shares.truncate(1);
    assert_eq!(
        code(verify_receipt(&one, &anchors)),
        "threshold-unavailable"
    );
    let mut duplicate = receipt.clone();
    duplicate.shares[1] = duplicate.shares[0].clone();
    assert_eq!(
        code(verify_receipt(&duplicate, &anchors)),
        "duplicate-recipient"
    );
}

fn anchors(context: &Context) -> TrustAnchors {
    TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: context.authority,
        issuer: context.issuer,
        proof_key: context.proof_key,
        relation_id: context.relation_id,
        profile: "unregistered".into(),
        key_epoch: context.key_epoch,
        retired_issuers: Vec::new(),
    }
}

// ------------------------------------------------------------------ S01-029 (#33)

/// Little-endian 256-bit sum; panics on overflow.
fn add_le(a: &[u8], b: &[u8]) -> Vec<u8> {
    let mut carry = 0u16;
    let out = a
        .iter()
        .zip(b)
        .map(|(x, y)| {
            let sum = u16::from(*x) + u16::from(*y) + carry;
            carry = sum >> 8;
            sum as u8
        })
        .collect();
    assert_eq!(carry, 0);
    out
}

/// r (the Baby Jubjub subgroup order), r - 1 and r + 1 as 32 little-endian bytes.
fn modulus_neighbours() -> [Vec<u8>; 3] {
    let r = Scalar::MODULUS.to_bytes_le();
    let r_minus_1 = scalar_bytes(-Scalar::ONE).unwrap();
    let one = scalar_bytes(Scalar::ONE).unwrap();
    assert_eq!(add_le(&r_minus_1, &one), r);
    let r_plus_1 = add_le(&r, &one);
    [r, r_minus_1, r_plus_1]
}

#[test]
fn scalar_modulus_boundary_is_exact_at_decode_and_sealed_packet() {
    let [r, r_minus_1, r_plus_1] = modulus_neighbours();
    assert_eq!(r.len(), 32);
    assert_eq!(scalar_decode(&r_minus_1).unwrap(), -Scalar::ONE);
    assert_eq!(scalar_decode(&[0; 32]).unwrap(), Scalar::from(0u64));
    assert_eq!(code(scalar_decode(&r)), "noncanonical-scalar");
    assert_eq!(code(scalar_decode(&r_plus_1)), "noncanonical-scalar");
    // 7 + r is 7 in the field, but not its canonical encoding.
    let seven = scalar_bytes(Scalar::from(7u64)).unwrap();
    assert_eq!(
        code(scalar_decode(&add_le(&seven, &r))),
        "noncanonical-scalar"
    );
    assert_eq!(code(scalar_decode(&r[..31])), "scalar-length");
    assert_eq!(
        code(scalar_decode(&[r.clone(), vec![0]].concat())),
        "scalar-length"
    );

    // Sealed packet (specs/packet-encoding-v1.json): share at 1..33, blind at 33..65.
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
    let aad = wire::associated_data(
        contribution.context,
        contribution.credential.serial,
        contribution.body().unwrap(),
        1,
    )
    .unwrap();
    let open = |share: &[u8], blind: &[u8]| {
        let mut plaintext = [0u8; PACKET_PLAINTEXT_BYTES];
        plaintext[0] = PACKET_FORMAT;
        plaintext[1..33].copy_from_slice(share);
        plaintext[33..65].copy_from_slice(blind);
        let frame =
            SealedPacket::seal_plaintext(plaintext, 1, &aad, &keys[0].public_key()).unwrap();
        frame.open(&keys[0], &context, &contribution, 1)
    };
    let packet = open(&r_minus_1, &seven).unwrap();
    assert_eq!(
        (packet.share, packet.blind),
        (-Scalar::ONE, Scalar::from(7u64))
    );
    for bad in [&r, &r_plus_1, &add_le(&seven, &r)] {
        assert_eq!(code(open(bad, &seven)), "sealed-packet-scalar-encoding");
        assert_eq!(code(open(&seven, bad)), "sealed-packet-scalar-encoding");
    }
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn aggregate_share_refuses_noncanonical_scalars() {
    let mut f = fixture();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (accepted, permit, shares) = open_round(&mut f, &mut ledger);
    let ctx = &f.context;
    let [r, _, r_plus_1] = modulus_neighbours();
    // The true share plus r: the same field value, a non-canonical encoding, re-signed
    // by the recipient. Silent reduction would accept it.
    let aliased = add_le(&shares[0].share, &r);
    for (share, blind) in [
        (aliased.clone(), shares[0].blind.clone()),
        (shares[0].share.clone(), add_le(&shares[0].blind, &r)),
        (r.clone(), shares[0].blind.clone()),
        (r_plus_1, shares[0].blind.clone()),
    ] {
        let mut bad = shares[0].clone();
        bad.share = share;
        bad.blind = blind;
        resign_share(&mut bad, &f.recipient_keys[0]);
        assert_eq!(
            code(bad.verify(ctx, &permit, &accepted)),
            "noncanonical-scalar"
        );
    }
    shares[0].verify(ctx, &permit, &accepted).unwrap();
}

// ------------------------------------------------------------------ S01-027 (#35)

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn contribution_proof_length_is_exact_on_verify_and_receipt() {
    let mut f = fixture();
    // Client 1 with a key this test holds, so it can re-sign an edited contribution.
    let key = SigningKey::generate(&mut OsRng);
    let credential = Credential::issue(
        &f.issuer,
        [1; 32],
        [11; 32],
        key.verifying_key().to_bytes(),
        0,
        1000,
    )
    .unwrap();
    f.clients[0] = Client::new(key.clone(), credential).unwrap();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (accepted, permit, shares) = open_round(&mut f, &mut ledger);
    let ctx = f.context.clone();
    let released = ledger.finish(&ctx, &permit, &shares[1..], [1; 32]).unwrap();
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(ctx.relation_id, ctx.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let receipt = export_receipt(&ledger, ctx.id().unwrap(), &verifier).unwrap();
    let anchors = anchors(&ctx);
    assert_eq!(
        verify_receipt(&receipt, &anchors).unwrap(),
        released.release_id
    );
    assert!(f.parameters.verify(&ctx, &accepted[0]).unwrap());
    let proof = &accepted[0].proof;
    assert_eq!(proof.len(), 128);
    for edited in [
        [proof.as_slice(), &[0]].concat(),
        proof[..127].to_vec(),
        [proof.as_slice(), proof.as_slice()].concat(),
    ] {
        let mut c = accepted[0].clone();
        c.proof = edited;
        c.signature = sign(&key, c.body().unwrap());
        assert_eq!(code(f.parameters.verify(&ctx, &c)), "proof-length");
        assert_eq!(code(verifier.verify(&ctx, &c)), "proof-length");
        // Admission checks sizes before the proof (`contribution-size`).
        assert_eq!(
            code(verifier.validate_contribution(&ctx, &c)),
            "contribution-size"
        );
        // The receipt re-check reaches the proof after credential, lineage and signature.
        let mut edited_receipt = receipt.clone();
        edited_receipt.accepted[0] = c;
        assert_eq!(
            code(verify_receipt(&edited_receipt, &anchors)),
            "proof-length"
        );
    }
}

// ------------------------------------------------------------------ S01-028 (#35)

#[test]
fn envelope_every_strict_prefix_is_refused() {
    let bytes = include_bytes!("../../../../specs/vectors/pilot-a1/positive-001/envelope.json");
    let full = Envelope::decode(bytes).unwrap();
    let object = bytes.trim_ascii_end();
    assert!(object.len() > 6000 && object.len() < bytes.len());
    // Only trailing JSON whitespace may be dropped.
    for n in object.len()..=bytes.len() {
        assert_eq!(Envelope::decode(&bytes[..n]).unwrap(), full, "prefix {n}");
    }
    for n in 0..object.len() {
        assert_eq!(
            code(Envelope::decode(&bytes[..n])),
            "envelope-encoding",
            "prefix {n}"
        );
    }
}
