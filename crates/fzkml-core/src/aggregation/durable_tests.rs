//! OS-12 (#200) ledger tests: release table, outbox, writer fencing, schema, certificate
//! and races between separate ledger handles. K1–K6 process restarts are in
//! `fzkml-run` (`commit::`), where the release worker lives.
use super::tests::{Directory, Fixture};
use super::*;
use std::sync::{Arc, Barrier};

struct Reserved {
    root: Id,
    accepted: Vec<Contribution>,
    permit: Permit,
    shares: Vec<AggregateShare>,
}
fn reserved(f: &mut Fixture, ledger: &mut Ledger) -> Reserved {
    ledger.begin(&f.context).unwrap();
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
    Reserved {
        root,
        accepted,
        permit,
        shares,
    }
}

#[test]
fn stale_writer_fenced_after_second_open() {
    let f = Fixture::new();
    let directory = Directory::new();
    let mut first = Ledger::open_writer(
        &directory.db(),
        f.authority.clone(),
        f.context.issuer,
        &f.context.parent,
    )
    .unwrap();
    first.begin(&f.context).unwrap();
    let mut second = Ledger::open_writer(
        &directory.db(),
        f.authority.clone(),
        f.context.issuer,
        &f.context.parent,
    )
    .unwrap();
    assert_eq!(second.epoch(), first.epoch() + 1);
    assert_eq!(
        first.revoke([7; 32]),
        Err(crate::ContractError("stale-writer-fenced"))
    );
    assert_eq!(
        first.abort(&f.context, [1; 32]),
        Err(crate::ContractError("stale-writer-fenced"))
    );
    second.revoke([7; 32]).unwrap();
    // Reads stay available to the fenced handle; nothing it attempted was written.
    assert_eq!(first.revoked().unwrap(), vec![[7; 32]]);
    assert_eq!(
        first.round(f.context.id().unwrap()).unwrap().unwrap().phase,
        "open"
    );
}

#[test]
fn unknown_ledger_schema_fails_closed() {
    let f = Fixture::new();
    let directory = Directory::new();
    drop(f.ledger(&directory.db()));
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    connection
        .execute(
            "UPDATE meta SET value=?1 WHERE name='schema'",
            [b"fzkml-ledger-v9".as_slice()],
        )
        .unwrap();
    drop(connection);
    assert_eq!(
        Ledger::open(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &f.context.parent
        )
        .err(),
        Some(crate::ContractError("unknown-ledger-schema"))
    );
    assert_eq!(
        LedgerView::open(&directory.db()).err(),
        Some(crate::ContractError("unknown-ledger-schema"))
    );
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn finish_with_substituted_result_rejected() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let mut substituted = released.clone();
    substituted.model += 1;
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    connection
        .execute(
            "UPDATE rounds SET result=?1 WHERE id=?2",
            rusqlite::params![
                encoded(&substituted).unwrap(),
                f.context.id().unwrap().as_slice()
            ],
        )
        .unwrap();
    drop(connection);
    assert_eq!(
        ledger.finish(&f.context, &r.permit, &r.shares[1..], [3; 32]),
        Err(crate::ContractError("release-decision-substitution"))
    );
    assert_eq!(ledger.releases().unwrap().len(), 1);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn certificate_covers_every_rule7_field() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    let record = ledger.release_for(released.context).unwrap().unwrap();
    let certificate = record.certificate;
    certificate.verify(f.context.authority).unwrap();
    certificate.matches(&f.context, &released).unwrap();
    assert_eq!(certificate.observer_ledger_root.len(), 32);
    let value = serde_json::to_value(&certificate).unwrap();
    let fields: Vec<String> = value.as_object().unwrap().keys().cloned().collect();
    assert_eq!(fields.len(), 23);
    for field in fields.iter().filter(|f| *f != "signature") {
        let mut changed = value.clone();
        let slot = changed.get_mut(field).unwrap();
        *slot = match slot.clone() {
            serde_json::Value::String(s) => serde_json::Value::String(format!("{s}x")),
            serde_json::Value::Number(n) => serde_json::json!(n.as_i64().unwrap() + 1),
            serde_json::Value::Null => serde_json::json!(vec![0u8; 32]),
            serde_json::Value::Array(a) if a.is_empty() => serde_json::json!([vec![0u8; 32]]),
            serde_json::Value::Array(mut a) => {
                let first = a[0].as_u64().unwrap();
                a[0] = serde_json::json!((first + 1) % 256);
                serde_json::Value::Array(a)
            }
            other => panic!("unexpected field shape {other}"),
        };
        let changed: ReleaseCertificate = serde_json::from_value(changed).unwrap();
        assert!(
            changed.verify(f.context.authority).is_err(),
            "field {field} not covered"
        );
    }
    let publication: Publication =
        serde_json::from_slice(&ledger.outbox().unwrap()[0].payload).unwrap();
    assert_eq!(publication.certificate, certificate);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn race_same_permit_two_finishers() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let barrier = Arc::new(Barrier::new(2));
    let joins: Vec<_> = (0..2)
        .map(|i| {
            let (path, context, authority) =
                (directory.db(), f.context.clone(), f.authority.clone());
            let (permit, shares, barrier) = (r.permit.clone(), r.shares.clone(), barrier.clone());
            std::thread::spawn(move || {
                let mut db =
                    Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
                barrier.wait();
                db.finish(&context, &permit, &shares[i..i + 2], [10 + i as u8; 32])
                    .unwrap()
            })
        })
        .collect();
    let results: Vec<_> = joins.into_iter().map(|j| j.join().unwrap()).collect();
    assert_eq!(results[0], results[1]);
    assert_eq!(ledger.release_count().unwrap(), 1);
    assert_eq!(ledger.releases().unwrap().len(), 1);
    assert_eq!(ledger.outbox().unwrap().len(), 1);
    assert_eq!(ledger.head().unwrap(), results[0].child);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn race_two_coordinators_one_fenced() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    drop(ledger);
    let open = || {
        Ledger::open_writer(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &f.context.parent,
        )
        .unwrap()
    };
    let (mut a, mut b) = (open(), open());
    let barrier = Arc::new(Barrier::new(2));
    let run = |mut db: Ledger,
               barrier: Arc<Barrier>,
               context: Context,
               permit: Permit,
               shares: Vec<AggregateShare>| {
        std::thread::spawn(move || {
            barrier.wait();
            db.finish(&context, &permit, &shares, [20; 32])
        })
    };
    let ja = run(
        std::mem::replace(&mut a, open()),
        barrier.clone(),
        f.context.clone(),
        r.permit.clone(),
        r.shares.clone(),
    );
    // `a` was replaced by a third writer; the moved handle is now two epochs stale.
    let jb = run(
        std::mem::replace(&mut b, open()),
        barrier,
        f.context.clone(),
        r.permit.clone(),
        r.shares.clone(),
    );
    let outcomes = [ja.join().unwrap(), jb.join().unwrap()];
    assert!(
        outcomes
            .iter()
            .all(|o| *o == Err(crate::ContractError("stale-writer-fenced")))
    );
    assert_eq!(b.release_count().unwrap(), 0);
    // The current writer commits exactly once.
    let released = b
        .finish(&f.context, &r.permit, &r.shares, [21; 32])
        .unwrap();
    assert_eq!(
        a.finish(&f.context, &r.permit, &r.shares, [22; 32]),
        Err(crate::ContractError("stale-writer-fenced"))
    );
    assert_eq!(b.releases().unwrap().len(), 1);
    assert_eq!(b.releases().unwrap()[0].release_id, released.release_id);
    let _ = r.root;
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn race_two_contexts_same_parent_one_release() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let first = reserved(&mut f, &mut ledger);
    let other_context = {
        let mut c = f.context.clone();
        c.session = [77; 32];
        c
    };
    let original = std::mem::replace(&mut f.context, other_context.clone());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, _) = ledger.freeze(&f.context).unwrap();
    assert_eq!(
        ledger.reserve(&f.context, root, [3; 32]),
        Err(crate::ContractError(
            "parent-already-authorized-other-disclosure"
        ))
    );
    f.context = original;
    ledger
        .finish(&f.context, &first.permit, &first.shares, [4; 32])
        .unwrap();
    assert_eq!(ledger.releases().unwrap().len(), 1);
    assert!(ledger.reserve(&other_context, root, [5; 32]).is_err());
    assert_eq!(ledger.release_count().unwrap(), 1);
    let _ = first.accepted;
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn race_finish_versus_abort() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let barrier = Arc::new(Barrier::new(2));
    let (path, context, authority) = (directory.db(), f.context.clone(), f.authority.clone());
    let (permit, shares, b1) = (r.permit.clone(), r.shares.clone(), barrier.clone());
    let finisher = std::thread::spawn(move || {
        let mut db = Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
        b1.wait();
        db.finish(&context, &permit, &shares, [30; 32]).is_ok()
    });
    let (path, context, authority) = (directory.db(), f.context.clone(), f.authority.clone());
    let aborter = std::thread::spawn(move || {
        let mut db = Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
        barrier.wait();
        db.abort(&context, [31; 32]).is_ok()
    });
    let (finished, aborted) = (finisher.join().unwrap(), aborter.join().unwrap());
    assert!(finished != aborted, "exactly one decision wins");
    let phase = ledger
        .round(f.context.id().unwrap())
        .unwrap()
        .unwrap()
        .phase;
    assert_eq!(phase, if finished { "released" } else { "aborted" });
    assert_eq!(ledger.releases().unwrap().len(), usize::from(finished));
    assert_eq!(ledger.outbox().unwrap().len(), usize::from(finished));
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn events_chain_every_state_change_once() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    ledger
        .finish(&f.context, &r.permit, &r.shares, [3; 32])
        .unwrap();
    let release = ledger.releases().unwrap()[0].release_id;
    assert!(ledger.mark_published(release).unwrap());
    assert!(!ledger.mark_published(release).unwrap());
    let kinds: Vec<_> = ledger
        .events(None)
        .unwrap()
        .into_iter()
        .map(|e| e.kind)
        .collect();
    assert_eq!(
        kinds,
        [
            "round-opened",
            "submission-accepted",
            "submission-accepted",
            "submission-accepted",
            "round-frozen",
            "disclosure-reserved",
            "clean-sum-observed",
            "round-released",
            "release-published"
        ]
    );
    let head = ledger.verify_events().unwrap();
    let view = LedgerView::open(&directory.db()).unwrap();
    assert_eq!(view.verify_events().unwrap(), head);
    let mut events = view.events(None).unwrap();
    events[3].subject[0] ^= 1;
    assert!(verify_event_chain(&events).is_err());
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn migration_from_v1_view_keeps_release_ids_and_certificates() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    let before = ledger.releases().unwrap();
    drop(ledger);
    Ledger::downgrade_to_v1(&directory.db()).unwrap();
    assert_eq!(
        LedgerView::open(&directory.db()).unwrap().schema().unwrap(),
        "fzkml-ledger-v1"
    );
    let ledger = f.ledger(&directory.db());
    assert_eq!(ledger.schema().unwrap(), LEDGER_SCHEMA);
    assert_eq!(ledger.releases().unwrap(), before);
    assert_eq!(ledger.recovered(&f.context).unwrap(), Some(released));
}

/// S6-G1: a round frozen on parent P cannot reserve disclosure once another round has
/// released from P (the head moved): `stale-disclosure-parent`, nothing recorded.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn reserve_after_parent_consumed_is_stale_disclosure_parent() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let first = reserved(&mut f, &mut ledger);
    let other_context = {
        let mut c = f.context.clone();
        c.session = [78; 32];
        c
    };
    let original = std::mem::replace(&mut f.context, other_context.clone());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    // Frozen while the head is still the shared parent.
    let (root, _) = ledger.freeze(&f.context).unwrap();
    f.context = original;
    let released = ledger
        .finish(&f.context, &first.permit, &first.shares, [4; 32])
        .unwrap();
    assert_eq!(ledger.head().unwrap(), released.child);
    let events = ledger.events(None).unwrap();
    assert_eq!(
        ledger.reserve(&other_context, root, [5; 32]),
        Err(crate::ContractError("stale-disclosure-parent"))
    );
    let other = other_context.id().unwrap();
    assert_eq!(ledger.round(other).unwrap().unwrap().phase, "frozen");
    assert_eq!(ledger.observation_for(other).unwrap(), None);
    assert_eq!(ledger.events(None).unwrap(), events);
    assert_eq!(ledger.release_count().unwrap(), 1);
    let _ = first.accepted;
}

/// S6-G1: a reserved round whose parent is no longer the ledger head when it finishes is
/// refused with `stale-release-parent`. The disclosure slot prevents this in normal
/// operation, so the head is moved directly in the file.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn finish_after_head_moved_is_stale_release_parent() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let mut moved = f.context.parent.clone();
    moved.sequence += 1;
    moved.model += 5;
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    assert_eq!(
        connection
            .execute(
                "UPDATE meta SET value=?1 WHERE name='head'",
                [encoded(&moved).unwrap()],
            )
            .unwrap(),
        1
    );
    drop(connection);
    assert_eq!(
        ledger.finish(&f.context, &r.permit, &r.shares, [6; 32]),
        Err(crate::ContractError("stale-release-parent"))
    );
    assert_eq!(
        ledger
            .round(f.context.id().unwrap())
            .unwrap()
            .unwrap()
            .phase,
        "observing"
    );
    assert_eq!(ledger.release_count().unwrap(), 0);
    assert!(ledger.outbox().unwrap().is_empty());
    assert_eq!(ledger.head().unwrap(), moved);
    let _ = (r.root, r.accepted);
}
