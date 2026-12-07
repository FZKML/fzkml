//! OS-07 (#195) rule D: the no-release successor after an aborted disclosure
//! reservation (`specs/privacy/aborted-reservation-v1.md`, S02's Python reference
//! `continuation_v2.py` in PR #258). Every refusal is asserted by registry code.
//! Tests with Groth16 proofs run in release (`scripts/validate-aggregation`).
use super::durable::parse;
use super::tests::{Directory, Fixture};
use super::*;
use ed25519_dalek::SigningKey;
use rand::rngs::OsRng;

fn code<T: std::fmt::Debug>(result: Result<T>) -> &'static str {
    result.expect_err("expected a refusal").0
}

/// One round on `context` up to its reservation: begin, three admissions, freeze, reserve.
fn reserve(f: &mut Fixture, ledger: &mut Ledger, context: &Context, attempt: u8) -> Reserved {
    f.context = context.clone();
    ledger.begin(context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(context).unwrap();
    let permit = ledger.reserve(context, root, [attempt; 32]).unwrap();
    let shares = f
        .recipients
        .iter()
        .map(|r| r.aggregate(context, &permit, &accepted).unwrap())
        .collect();
    Reserved { permit, shares }
}
struct Reserved {
    permit: Permit,
    shares: Vec<AggregateShare>,
}

/// The context of the round after a skip: parent = successor, and the skipped release
/// as both `parent_release` and `supersedes` (rule D, step 2).
fn after_skip(skipped: &Context, skip: &SkipCertificate, session: u8) -> Context {
    let mut next = skipped.clone();
    next.parent = skip_successor(&skipped.parent).unwrap();
    next.round = next.parent.sequence;
    next.session = [session; 32];
    next.parent_release = Some(skip.release_id);
    next.supersedes = Some(skip.release_id);
    next
}

fn kinds(rows: &[Observation]) -> Vec<(String, String)> {
    rows.iter()
        .map(|o| (o.observer.clone(), o.kind.clone()))
        .collect()
}

#[test]
fn skip_successor_is_parent_with_next_sequence() {
    let parent = State::new(8);
    let successor = skip_successor(&parent).unwrap();
    assert_eq!(successor.sequence, parent.sequence + 1);
    let mut back = successor.clone();
    back.sequence = parent.sequence;
    assert_eq!(back, parent, "only the sequence changes");
    assert_ne!(successor.id().unwrap(), parent.id().unwrap());
    let mut last = State::new(8);
    last.sequence = 1000;
    assert_eq!(code(skip_successor(&last)), "unsupported-complete-state");
}

/// Abort before any reservation leaves no disclosure slot: there is nothing to skip and
/// a new session may begin on the same parent. An open round and an unknown context are
/// refused too.
#[test]
fn skip_without_reservation_rejected() {
    let f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    assert_eq!(code(ledger.skip(&f.context, [1; 32])), "unknown-round");
    ledger.begin(&f.context).unwrap();
    assert_eq!(
        code(ledger.skip(&f.context, [1; 32])),
        "no-release-successor-state"
    );
    ledger
        .abort(&f.context, [2; 32], "operator-cancel")
        .unwrap();
    let head = ledger.head().unwrap();
    let events = ledger.events(None).unwrap();
    assert_eq!(
        code(ledger.skip(&f.context, [3; 32])),
        "no-release-successor-state"
    );
    assert_eq!(ledger.head().unwrap(), head);
    assert_eq!(ledger.events(None).unwrap(), events);
    assert!(ledger.skips().unwrap().is_empty());
    let mut fresh = f.context.clone();
    fresh.session = [41; 32];
    ledger.begin(&fresh).unwrap();
    // `supersedes` may only name a reservation that was skipped into this parent.
    let mut naming = f.context.clone();
    naming.session = [42; 32];
    naming.supersedes = Some([7; 32]);
    assert_eq!(code(ledger.begin(&naming)), "supersedes-unknown-release");
}

/// Rule D, steps 1 and 4 on one ledger: the skip moves the head to the successor with a
/// signed certificate; it keeps the slot, permit and every row and adds one public row;
/// the skipped round is final; the old parent is stale.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn skip_after_aborted_reservation_advances_head_and_is_final() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let context = f.context.clone();
    let id = context.id().unwrap();
    let r = reserve(&mut f, &mut ledger, &context, 1);
    // A reserved round that is not aborted cannot be skipped.
    assert_eq!(
        code(ledger.skip(&context, [2; 32])),
        "no-release-successor-state"
    );
    ledger
        .abort(&context, [3; 32], "recipient-timeout")
        .unwrap();
    let before = ledger.observations(id).unwrap();
    let class = ledger.disclosure_class(id).unwrap();
    assert_eq!(class, "possibly-exposed-clean-sum");

    let skip = ledger.skip(&context, [4; 32]).unwrap();
    let successor = skip_successor(&context.parent).unwrap();
    skip.verify(context.authority).unwrap();
    skip.matches(&context, &successor).unwrap();
    assert_eq!(skip.release_id, r.permit.release_id);
    assert_eq!(skip.parent, context.parent.id().unwrap());
    assert_eq!(skip.child, successor.id().unwrap());
    assert_eq!(skip.predecessor, None, "first certificate of this ledger");
    assert_eq!(skip.observation, SKIP_OBSERVATION);
    assert_eq!(ledger.head().unwrap(), successor);
    assert_eq!(ledger.round(id).unwrap().unwrap().phase, "skipped");
    assert_eq!(
        ledger.round(id).unwrap().unwrap().permit,
        Some(r.permit.clone())
    );
    assert_eq!(ledger.skip_for(id).unwrap(), Some(skip.clone()));
    assert_eq!(ledger.release_count().unwrap(), 0);
    let event = ledger.events(None).unwrap().pop().unwrap();
    assert_eq!(
        (event.kind.as_str(), event.context, event.subject),
        ("round-skipped", id, skip.release_id)
    );

    // Step 4: the rows before the skip are unchanged and one public row is added.
    let after = ledger.observations(id).unwrap();
    assert_eq!(&after[..before.len()], &before[..]);
    assert_eq!(after.len(), before.len() + 1);
    let added = after.last().unwrap();
    assert_eq!(
        (
            added.observer.as_str(),
            added.kind.as_str(),
            added.release_id
        ),
        ("public", SKIP_OBSERVATION, skip.release_id)
    );
    assert_eq!(
        observation_class("public", SKIP_OBSERVATION),
        Ok("post-processing")
    );
    assert!(
        kinds(&after).contains(&("authority".into(), "possibly-exposed-clean-sum".into())),
        "the reservation stays counted"
    );
    assert_eq!(ledger.disclosure_class(id).unwrap(), class);

    // The skipped round is final.
    assert_eq!(
        code(ledger.skip(&context, [5; 32])),
        "no-release-successor-state"
    );
    assert_eq!(
        code(ledger.abort(&context, [6; 32], "operator-cancel")),
        "immutable-abort-decision"
    );
    let root = ledger.round(id).unwrap().unwrap().root.unwrap();
    assert_eq!(
        code(ledger.reserve(&context, root, [7; 32])),
        "reserve-round-state"
    );
    assert_eq!(
        code(ledger.finish(&context, &r.permit, &r.shares[..2], [8; 32])),
        "unreserved-or-aborted-observation"
    );
    assert_eq!(ledger.head().unwrap(), successor);
    assert_eq!(ledger.observations(id).unwrap(), after);

    // The old parent is no longer the head, with or without `supersedes`.
    let mut old = context.clone();
    old.session = [50; 32];
    assert_eq!(code(ledger.begin(&old)), "stale-parent");
    old.supersedes = Some(skip.release_id);
    assert_eq!(code(ledger.begin(&old)), "stale-parent");
}

/// Rule D, steps 2 and 3: the round on the successor must name the skipped release as
/// both `parent_release` and `supersedes`; it reserves the successor's own slot and
/// releases. Both reservations stay counted. The release certificate names the skip
/// certificate as predecessor, and the receipts chain across the skip.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn round_after_skip_reserves_successor_slot_and_chains() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(f.context.relation_id, f.context.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: f.context.authority,
        issuer: f.context.issuer,
        proof_key: f.context.proof_key,
        relation_id: f.context.relation_id,
        profile: "unregistered".into(),
        key_epoch: f.context.key_epoch,
        retired_issuers: Vec::new(),
    };

    // Round 0 releases.
    let genesis = f.context.clone();
    let r0 = reserve(&mut f, &mut ledger, &genesis, 1);
    let released0 = ledger
        .finish(&genesis, &r0.permit, &r0.shares[..2], [1; 32])
        .unwrap();
    let receipt0 = export_receipt(&ledger, genesis.id().unwrap(), &verifier).unwrap();

    // Round 1 reserves on the released child, is aborted and skipped.
    let mut skipped = genesis.clone();
    skipped.parent = released0.child.clone();
    skipped.round = skipped.parent.sequence;
    skipped.session = [61; 32];
    skipped.parent_release = Some(released0.release_id);
    reserve(&mut f, &mut ledger, &skipped, 2);
    ledger.abort(&skipped, [2; 32], "operator-cancel").unwrap();
    let skip = ledger.skip(&skipped, [2; 32]).unwrap();
    assert_eq!(skip.predecessor, Some(receipt0.certificate.id().unwrap()));

    // Step 2: `supersedes` is required exactly here, and equal to `parent_release`.
    let next = after_skip(&skipped, &skip, 62);
    let mut missing = next.clone();
    missing.supersedes = None;
    assert_eq!(code(ledger.begin(&missing)), "supersedes-lineage-mismatch");
    let mut unknown = next.clone();
    unknown.supersedes = Some([9; 32]);
    assert_eq!(code(ledger.begin(&unknown)), "supersedes-unknown-release");
    let mut plain = next.clone();
    plain.parent_release = Some(released0.release_id);
    assert_eq!(code(ledger.begin(&plain)), "parent-release-mismatch");
    let mut stray = next.clone();
    stray.parent_release = Some([9; 32]);
    assert_eq!(code(ledger.begin(&stray)), "parent-release-mismatch");

    // Step 3: the successor has its own disclosure slot.
    let r2 = reserve(&mut f, &mut ledger, &next, 3);
    assert_ne!(r2.permit.release_id, skip.release_id);
    let released2 = ledger
        .finish(&next, &r2.permit, &r2.shares[..2], [3; 32])
        .unwrap();
    assert_eq!(released2.parent, skip.child);
    assert_eq!(released2.child.sequence, released0.child.sequence + 2);
    assert_eq!(ledger.release_count().unwrap(), 2);
    let exposed = |context: &Context| {
        kinds(&ledger.observations(context.id().unwrap()).unwrap())
            .contains(&("authority".into(), "possibly-exposed-clean-sum".into()))
    };
    assert!(exposed(&genesis) && exposed(&skipped) && exposed(&next));
    // A released round cannot be skipped.
    assert_eq!(
        code(ledger.skip(&next, [4; 32])),
        "no-release-successor-state"
    );
    // After an ordinary release, naming the skipped reservation is a lineage error.
    let mut later = next.clone();
    later.parent = released2.child.clone();
    later.round = later.parent.sequence;
    later.session = [63; 32];
    later.parent_release = Some(released2.release_id);
    assert_eq!(code(ledger.begin(&later)), "supersedes-lineage-mismatch");
    later.supersedes = None;
    ledger.begin(&later).unwrap();

    // Receipt chain across the skip.
    let receipt2 = export_receipt(&ledger, next.id().unwrap(), &verifier).unwrap();
    assert_eq!(receipt2.certificate.predecessor, Some(skip.id().unwrap()));
    assert_eq!(
        verify_chain_across_skip(&receipt0, &skip, &receipt2, &anchors).unwrap(),
        [released0.release_id, released2.release_id]
    );
    assert_eq!(
        code(verify_chain(&receipt0, &receipt2, &anchors)),
        "receipt-chain-order"
    );
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt2, &skip, &receipt0, &anchors
        )),
        "receipt-chain-order"
    );
    // Altered without a new signature: the signature fails.
    let mut altered = skip.clone();
    altered.predecessor = None;
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0, &altered, &receipt2, &anchors
        )),
        "authentication-failed"
    );
    // Validly re-signed by the authority, each broken link names its rule.
    type Change = fn(&mut SkipCertificate);
    let cases: [(Change, &str); 9] = [
        (|s| s.key_epoch += 1, "skip-certificate-scope"),
        (|s| s.proof_key = [5; 32], "skip-certificate-scope"),
        (|s| s.relation_id = [5; 32], "skip-certificate-scope"),
        (|s| s.predecessor = None, "receipt-chain-predecessor"),
        (|s| s.child = [5; 32], "receipt-chain-parent"),
        (|s| s.parent = [5; 32], "receipt-chain-parent"),
        (
            |s| s.observation = "exposed-clean-sum".into(),
            "skip-certificate-scope",
        ),
        (
            |s| s.version = CERTIFICATE_VERSION.into(),
            "skip-certificate-scope",
        ),
        (|s| s.accepted_root = [5; 32], "skip-certificate-scope"),
    ];
    for (change, expected) in cases {
        let mut broken = skip.clone();
        change(&mut broken);
        let broken = resign(broken, &f.authority);
        assert_eq!(
            code(verify_chain_across_skip(
                &receipt0, &broken, &receipt2, &anchors
            )),
            expected
        );
    }
    let stranger = SigningKey::generate(&mut OsRng);
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0,
            &resign(skip.clone(), &stranger),
            &receipt2,
            &anchors
        )),
        "skip-certificate-scope"
    );
    // The serialized certificate round-trips and refuses unknown fields.
    let bytes = encoded(&skip).unwrap();
    assert_eq!(parse::<SkipCertificate>(&bytes).unwrap(), skip);
    let mut value: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    value["weighted_sum"] = 36.into();
    assert!(serde_json::from_value::<SkipCertificate>(value).is_err());
}

/// Authority rotations around the aborted round: release under K1, rotate to K2,
/// reserve, abort and skip (signed by K2), rotate to K3, release. The skip key is in
/// receipt 2's verified hand-over chain between the two release keys, so the chain
/// verifies; a key outside that span is refused.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn skip_signed_by_rotated_authority_between_releases_chains() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(f.context.relation_id, f.context.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: f.context.authority,
        issuer: f.context.issuer,
        proof_key: f.context.proof_key,
        relation_id: f.context.relation_id,
        profile: "unregistered".into(),
        key_epoch: f.context.key_epoch,
        retired_issuers: Vec::new(),
    };
    let genesis = f.context.clone();
    let r0 = reserve(&mut f, &mut ledger, &genesis, 1);
    let released0 = ledger
        .finish(&genesis, &r0.permit, &r0.shares[..2], [1; 32])
        .unwrap();
    let receipt0 = export_receipt(&ledger, genesis.id().unwrap(), &verifier).unwrap();

    let k2 = SigningKey::generate(&mut OsRng);
    ledger.rotate_authority(&k2).unwrap();
    let mut skipped = genesis.clone();
    skipped.authority = k2.verifying_key().to_bytes();
    skipped.parent = released0.child.clone();
    skipped.round = skipped.parent.sequence;
    skipped.session = [71; 32];
    skipped.parent_release = Some(released0.release_id);
    reserve(&mut f, &mut ledger, &skipped, 2);
    ledger.abort(&skipped, [2; 32], "operator-cancel").unwrap();
    let skip = ledger.skip(&skipped, [2; 32]).unwrap();
    assert_eq!(skip.authority, k2.verifying_key().to_bytes());

    let k3 = SigningKey::generate(&mut OsRng);
    ledger.rotate_authority(&k3).unwrap();
    let mut next = after_skip(&skipped, &skip, 72);
    next.authority = k3.verifying_key().to_bytes();
    let r2 = reserve(&mut f, &mut ledger, &next, 3);
    let released2 = ledger
        .finish(&next, &r2.permit, &r2.shares[..2], [3; 32])
        .unwrap();
    let receipt2 = export_receipt(&ledger, next.id().unwrap(), &verifier).unwrap();
    assert_eq!(receipt2.authority_chain.len(), 2);
    assert_eq!(
        verify_chain_across_skip(&receipt0, &skip, &receipt2, &anchors).unwrap(),
        [released0.release_id, released2.release_id]
    );
    // Certificate 2's rotations must be a run of the chain (keys_between, #300).
    let mut truncated = receipt2.clone();
    truncated.authority_chain.truncate(1);
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0, &skip, &truncated, &anchors
        )),
        "authority-rotation-chain"
    );
    // A skip re-signed by a key outside the chain is refused.
    let stranger = SigningKey::generate(&mut OsRng);
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0,
            &resign(skip.clone(), &stranger),
            &receipt2,
            &anchors
        )),
        "skip-certificate-scope"
    );
    // Order: a key handed over only after release 2 is in the exported chain but not in
    // force between the releases.
    let k4 = SigningKey::generate(&mut OsRng);
    ledger.rotate_authority(&k4).unwrap();
    let receipt2 = export_receipt(&ledger, next.id().unwrap(), &verifier).unwrap();
    assert_eq!(receipt2.authority_chain.len(), 3);
    verify_chain_across_skip(&receipt0, &skip, &receipt2, &anchors).unwrap();
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0,
            &resign(skip.clone(), &k4),
            &receipt2,
            &anchors
        )),
        "skip-certificate-scope"
    );
}

/// Re-sign a skip certificate with `key` (a forgery by that key's holder).
fn resign(mut s: SkipCertificate, key: &SigningKey) -> SkipCertificate {
    s.authority = key.verifying_key().to_bytes();
    s.signature = vec![];
    s.signature = roles::sign(key, s.id().unwrap());
    s
}

/// A rotate-back (K1 -> K2 -> K1) before release 1 puts K1 twice in the chain. Release 1
/// certifies both rotations, so K2 was retired before it: a skip re-signed by K2 is
/// refused although K2 sits between two K1 positions of the chain.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn skip_signed_by_key_retired_before_release_one_rejected() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(f.context.relation_id, f.context.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let anchors = TrustAnchors {
        version: "fzkml-anchors-v1".into(),
        authority: f.context.authority,
        issuer: f.context.issuer,
        proof_key: f.context.proof_key,
        relation_id: f.context.relation_id,
        profile: "unregistered".into(),
        key_epoch: f.context.key_epoch,
        retired_issuers: Vec::new(),
    };
    let k2 = SigningKey::generate(&mut OsRng);
    ledger.rotate_authority(&k2).unwrap();
    ledger.rotate_authority(&f.authority.clone()).unwrap();
    let genesis = f.context.clone();
    let r0 = reserve(&mut f, &mut ledger, &genesis, 1);
    let released0 = ledger
        .finish(&genesis, &r0.permit, &r0.shares[..2], [1; 32])
        .unwrap();
    let receipt0 = export_receipt(&ledger, genesis.id().unwrap(), &verifier).unwrap();
    assert_eq!(receipt0.certificate.rotations.len(), 2);

    let mut skipped = genesis.clone();
    skipped.parent = released0.child.clone();
    skipped.round = skipped.parent.sequence;
    skipped.session = [81; 32];
    skipped.parent_release = Some(released0.release_id);
    reserve(&mut f, &mut ledger, &skipped, 2);
    ledger.abort(&skipped, [2; 32], "operator-cancel").unwrap();
    let skip = ledger.skip(&skipped, [2; 32]).unwrap();
    let next = after_skip(&skipped, &skip, 82);
    let r2 = reserve(&mut f, &mut ledger, &next, 3);
    ledger
        .finish(&next, &r2.permit, &r2.shares[..2], [3; 32])
        .unwrap();
    let receipt2 = export_receipt(&ledger, next.id().unwrap(), &verifier).unwrap();
    assert!(receipt2.certificate.rotations.is_empty());
    verify_chain_across_skip(&receipt0, &skip, &receipt2, &anchors).unwrap();
    assert_eq!(
        code(verify_chain_across_skip(
            &receipt0,
            &resign(skip.clone(), &k2),
            &receipt2,
            &anchors
        )),
        "skip-certificate-scope"
    );
}

/// A restart between abort and skip, and after the skip, loses nothing: the skip
/// succeeds after reopen, and a reopened (or read-only) ledger serves the same head and
/// certificate; a stale writer handle cannot skip.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn restart_between_abort_and_skip_recovers() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let context = f.context.clone();
    let id = context.id().unwrap();
    {
        let mut ledger = f.ledger(&directory.db());
        reserve(&mut f, &mut ledger, &context, 1);
        ledger
            .abort(&context, [2; 32], "authority-shutdown")
            .unwrap();
    }
    let mut stale = f.ledger(&directory.db());
    let mut ledger = Ledger::open_writer(
        &directory.db(),
        f.authority.clone(),
        context.issuer,
        &context.parent,
    )
    .unwrap();
    assert_eq!(code(stale.skip(&context, [3; 32])), "stale-writer-fenced");
    let skip = ledger.skip(&context, [3; 32]).unwrap();
    assert_eq!(skip.writer_epoch, ledger.epoch());
    let head = ledger.head().unwrap();
    let rows = ledger.observations(id).unwrap();
    drop((ledger, stale));
    let view = LedgerView::open(&directory.db()).unwrap();
    assert_eq!(view.current_head().unwrap(), head);
    assert_eq!(view.skips().unwrap(), vec![skip.clone()]);
    drop(view);
    let mut ledger = f.ledger(&directory.db());
    assert_eq!(ledger.head().unwrap(), head);
    assert_eq!(ledger.skip_for(id).unwrap(), Some(skip.clone()));
    assert_eq!(ledger.observations(id).unwrap(), rows);
    assert_eq!(
        code(ledger.skip(&context, [4; 32])),
        "no-release-successor-state"
    );
    ledger.begin(&after_skip(&context, &skip, 70)).unwrap();
}
