//! OS-12 (#200) ledger tests: release table, outbox, writer fencing, schema, certificate
//! and races between separate ledger handles. K1–K6 process restarts are in
//! `fzkml-run` (`commit::`), where the release worker lives.
use super::tests::{Directory, Fixture};
use super::*;
use ed25519_dalek::SigningKey;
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
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn verified_admission_rechecks_durable_state_after_worker_returns() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut old_writer = f.ledger(&directory.db());
    old_writer.begin(&f.context).unwrap();
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(f.context.relation_id, f.context.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let mut jobs = Vec::new();
    for i in 0..2 {
        let (contribution, packets) = f.contribution(i);
        let acks = f.deliver(&contribution, packets);
        jobs.push(
            VerifiedAdmission::verify(&verifier, f.context.clone(), contribution, acks).unwrap(),
        );
    }
    let mut ledger = Ledger::open_writer(
        &directory.db(),
        f.authority.clone(),
        f.context.issuer,
        &f.context.parent,
    )
    .unwrap();
    assert_eq!(
        code(old_writer.commit_verified_admission(&jobs[0])),
        "stale-writer-fenced"
    );
    ledger.commit_verified_admission(&jobs[0]).unwrap();
    ledger.commit_verified_admission(&jobs[0]).unwrap();
    ledger
        .abort(&f.context, [1; 32], "operator-cancel")
        .unwrap();
    assert_eq!(
        code(ledger.commit_verified_admission(&jobs[1])),
        "closed-or-stale-admission"
    );
    assert_eq!(ledger.accepted_count(&f.context).unwrap(), 1);
    let events = ledger.events(Some(f.context.id().unwrap())).unwrap();
    assert_eq!(
        events
            .iter()
            .filter(|row| row.kind == "submission-accepted")
            .count(),
        1
    );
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
        first.abort(&f.context, [1; 32], "operator-cancel"),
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
    assert_eq!(publication, Publication::of(&released).unwrap());
}

/// Public-surface check (DEC-9): the published bytes carry no weighted sum, denominator,
/// share, envelope or certificate, under any spelling of the key or as a bare value.
fn assert_public_bytes(bytes: &[u8], released: &Released) {
    let text = std::str::from_utf8(bytes).unwrap();
    for word in [
        "weighted_sum",
        "denominator",
        "share",
        "envelope",
        "certificate",
        "signature",
        "witness",
    ] {
        assert!(!text.contains(word), "{word} in {text}");
    }
    let value: serde_json::Value = serde_json::from_slice(bytes).unwrap();
    let keys: std::collections::BTreeSet<_> = value.as_object().unwrap().keys().cloned().collect();
    assert_eq!(
        keys,
        ["model", "model_id", "release_id", "roots", "version"]
            .map(String::from)
            .into()
    );
    let roots: std::collections::BTreeSet<_> = value["roots"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    assert_eq!(
        roots,
        ["accepted_root", "child_state", "context", "parent_state"]
            .map(String::from)
            .into()
    );
    assert_eq!(value["model"], serde_json::json!(released.model));
    assert_eq!(
        value["release_id"],
        serde_json::json!(hex(&released.release_id))
    );
    // No number in the file equals the weighted sum or the denominator (the fixture's 36
    // and 4 differ from its model 9).
    let numbers: Vec<i64> = value
        .as_object()
        .unwrap()
        .values()
        .filter_map(|v| v.as_i64())
        .collect();
    assert_eq!(numbers, vec![released.model]);
    assert_ne!(released.weighted_sum, released.model);
    assert_ne!(i64::from(released.denominator), released.model);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn outbox_payload_omits_weighted_sum() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    let payload = ledger.outbox().unwrap()[0].payload.clone();
    assert_public_bytes(&payload, &released);
    assert_eq!(Publication::public_bytes(&payload).unwrap(), payload);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn legacy_outbox_payload_projected_without_weighted_sum() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    let certificate = ledger
        .release_for(released.context)
        .unwrap()
        .unwrap()
        .certificate;
    // The pre-DEC-9 outbox payload: certificate and released result, both with the sum.
    let legacy = encoded(&serde_json::json!({
        "certificate": certificate,
        "released": released,
    }))
    .unwrap();
    assert!(
        std::str::from_utf8(&legacy)
            .unwrap()
            .contains("weighted_sum")
    );
    let projected = Publication::public_bytes(&legacy).unwrap();
    assert_public_bytes(&projected, &released);
    assert_eq!(projected, ledger.outbox().unwrap()[0].payload);
    // Anything else is refused, not passed through.
    assert_eq!(
        Publication::public_bytes(br#"{"released":1}"#),
        Err(crate::ContractError("ledger-record-encoding"))
    );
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
    let other_context = {
        let mut c = f.context.clone();
        c.session = [77; 32];
        c
    };
    // These rounds were already registered before either reserved the shared parent.
    ledger.begin(&other_context).unwrap();
    let first = reserved(&mut f, &mut ledger);
    let original = std::mem::replace(&mut f.context, other_context.clone());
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
        db.abort(&context, [31; 32], "operator-cancel").is_ok()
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

/// #296: a v3 ledger (no `skips` table) is upgraded to v4 on writable open, in the open
/// transaction, without rewriting a row; the view reads it before and after. A binary
/// that only knows v3 refuses the result, as it refuses any schema it does not know.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn v3_ledger_is_upgraded_to_v4_without_rewriting_rows() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    ledger
        .finish(&f.context, &r.permit, &r.shares, [2; 32])
        .unwrap();
    let round = ledger.round(f.context.id().unwrap()).unwrap();
    let releases = ledger.releases().unwrap();
    let head = ledger.current_head().unwrap();
    let events = ledger.verify_events().unwrap();
    drop(ledger);
    // The file a v3 binary leaves: same tables without `skips`, schema row v3.
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    connection
        .execute_batch(
            "DROP TABLE skips; UPDATE meta SET value=CAST('fzkml-ledger-v3' AS BLOB) WHERE name='schema';",
        )
        .unwrap();
    drop(connection);
    let view = LedgerView::open(&directory.db()).unwrap();
    assert_eq!(view.schema().unwrap(), "fzkml-ledger-v3");
    assert_eq!(view.skips().unwrap(), vec![]);
    drop(view);

    let ledger = f.ledger(&directory.db());
    assert_eq!(LEDGER_SCHEMA, "fzkml-ledger-v4");
    assert_eq!(ledger.schema().unwrap(), LEDGER_SCHEMA);
    assert_eq!(ledger.round(f.context.id().unwrap()).unwrap(), round);
    assert_eq!(ledger.releases().unwrap(), releases);
    assert_eq!(ledger.current_head().unwrap(), head);
    assert_eq!(ledger.verify_events().unwrap(), events);
    assert_eq!(ledger.skips().unwrap(), vec![]);
    drop(ledger);
    let view = LedgerView::open(&directory.db()).unwrap();
    assert_eq!(view.schema().unwrap(), LEDGER_SCHEMA);
    // The schema check a v3 binary runs (`schema == "fzkml-ledger-v3"`) now fails.
    assert_ne!(view.schema().unwrap(), "fzkml-ledger-v3");
}

// OS-06 (#194) release identity: per-observer observation rows
// (`specs/privacy/release-identity-v1.md`, change request to S03). Codes by value.

fn code<T>(result: Result<T>) -> &'static str {
    match result {
        Ok(_) => panic!("expected a refusal"),
        Err(e) => e.0,
    }
}
fn keys(rows: &[Observation]) -> Vec<(String, String)> {
    rows.iter()
        .map(|o| (o.observer.clone(), o.kind.clone()))
        .collect()
}
fn pairs(list: &[(&str, &str)]) -> Vec<(String, String)> {
    list.iter()
        .map(|(o, k)| (o.to_string(), k.to_string()))
        .collect()
}
fn raw(directory: &Directory) -> rusqlite::Connection {
    rusqlite::Connection::open(directory.db()).unwrap()
}
/// A deterministic fixture digest of the replayed rows
/// (status excluded, as the replay reads rows before marking them).
fn replay_root(rows: &[Observation]) -> Id {
    let replayed: Vec<_> = rows
        .iter()
        .map(|o| (&o.observer, &o.kind, o.release_id, o.ordinal, &o.value))
        .collect();
    hash("test-accountant-replay", &replayed).unwrap()
}

#[test]
fn release_id_known_answer() {
    let context: Id = std::array::from_fn(|i| i as u8);
    let release = hash("one-release-v1", &(context, [200u8; 32])).unwrap();
    assert_eq!(
        hex(&release),
        "ac73f53513b39785e5f28a8ec1d3266ad253220539d2dae01da531ac7c7aac26"
    );
}

#[test]
fn every_written_pair_is_classified_and_unlisted_pair_refused() {
    let mut written = RESERVATION_ROWS.to_vec();
    written.extend([
        ("authority", "exposed-clean-sum"),
        ("coordinator", "exposed-clean-sum"),
        ("authority", "released-child-state"),
        ("coordinator", "released-child-state"),
        ("public", "released-child-state"),
        ("public", "abort-public-reason"),
        ("public", "abort-private-reason"),
    ]);
    for (observer, kind) in written {
        assert!(OBSERVERS.contains(&observer));
        observation_class(observer, kind).unwrap();
    }
    assert_eq!(
        code(observation_class("recipient-1", "exposed-clean-sum")),
        "unclassified-observation"
    );
    assert_eq!(
        code(observation_class("operator", "status-release-view")),
        "unclassified-observation"
    );
}

#[test]
fn superseded_single_row_observation_ledger_refused() {
    let f = Fixture::new();
    // A v2 ledger: schema row v2 and the single-row observation table.
    let directory = Directory::new();
    drop(f.ledger(&directory.db()));
    let c = raw(&directory);
    c.execute_batch(
        "DROP TABLE observations; CREATE TABLE observations (round BLOB PRIMARY KEY, value BLOB NOT NULL);",
    )
    .unwrap();
    c.execute(
        "UPDATE meta SET value=?1 WHERE name='schema'",
        [b"fzkml-ledger-v2".as_slice()],
    )
    .unwrap();
    drop(c);
    let open = || {
        Ledger::open(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &f.context.parent,
        )
    };
    assert_eq!(code(open()), "superseded-ledger-schema");
    assert_eq!(
        code(LedgerView::open(&directory.db())),
        "superseded-ledger-schema"
    );
    // A pre-OS-12 v1 file (no schema row) with the single-row table is not migrated.
    raw(&directory)
        .execute("DELETE FROM meta WHERE name='schema'", [])
        .unwrap();
    assert_eq!(code(open()), "superseded-ledger-schema");
    assert_eq!(
        code(LedgerView::open(&directory.db())),
        "superseded-ledger-schema"
    );
    // Nothing was written by the refused opens.
    assert!(
        raw(&directory)
            .query_row("SELECT value FROM meta WHERE name='schema'", [], |r| r
                .get::<_, Vec<u8>>(0))
            .is_err()
    );
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn success_round_records_all_declared_observers() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    assert_eq!(
        keys(&ledger.observations(id).unwrap()),
        pairs(&RESERVATION_ROWS)
    );
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let rows = ledger.observations(id).unwrap();
    let mut expected = RESERVATION_ROWS.to_vec();
    expected.extend([
        ("authority", "exposed-clean-sum"),
        ("coordinator", "exposed-clean-sum"),
        ("authority", "released-child-state"),
        ("coordinator", "released-child-state"),
        ("public", "released-child-state"),
    ]);
    assert_eq!(keys(&rows), pairs(&expected));
    assert_eq!(rows.len(), 14);
    assert_eq!(
        rows.iter().map(|o| o.ordinal).collect::<Vec<_>>(),
        (0..14).collect::<Vec<u64>>()
    );
    let observers: std::collections::BTreeSet<_> =
        rows.iter().map(|o| o.observer.as_str()).collect();
    assert_eq!(observers, OBSERVERS.into_iter().collect());
    for o in &rows {
        assert_eq!(o.release_id, released.release_id);
        assert_eq!(o.status, "recorded");
        observation_class(&o.observer, &o.kind).unwrap();
    }
    assert_eq!(
        rows[0].value,
        format!("{{\"accepted_root\":\"{}\"}}", hex(&r.root))
    );
    assert_eq!(
        rows[9].value,
        format!("{{\"sum\":{}}}", released.weighted_sum)
    );
    assert_eq!(
        rows[13].value,
        format!("{{\"child\":\"{}\"}}", hex(&released.child.id().unwrap()))
    );
    assert_eq!(ledger.disclosure_class(id).unwrap(), "exposed-clean-sum");
    // Marking stores the root; the receipt and certificate are unchanged (S01 handoff).
    let certificates = ledger.releases().unwrap();
    assert_eq!(ledger.accountant_root(id).unwrap(), None);
    let root = replay_root(&rows);
    ledger.mark_accounted(id, root, 14).unwrap();
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(root));
    assert!(
        ledger
            .observations(id)
            .unwrap()
            .iter()
            .all(|o| o.status == "accounted")
    );
    assert_eq!(ledger.releases().unwrap(), certificates);
    let view = LedgerView::open(&directory.db()).unwrap();
    assert_eq!(view.accountant_root(id).unwrap(), Some(root));
    assert_eq!(view.observations(id).unwrap().len(), 14);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn redelivery_adds_no_new_accounted_event() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let replayed = ledger.observations(id).unwrap();
    let root = replay_root(&replayed);
    ledger.mark_accounted(id, root, 14).unwrap();
    let rows = ledger.observations(id).unwrap();
    let events = ledger.events(None).unwrap();
    // Redelivery: same permit, same child, other share subset and new attempts.
    assert_eq!(
        ledger.reserve(&f.context, r.root, [3; 32]).unwrap(),
        r.permit
    );
    ledger
        .observe_sum(&f.context, &r.permit, &r.shares[1..], [4; 32])
        .unwrap();
    assert_eq!(
        ledger
            .finish(&f.context, &r.permit, &r.shares[1..], [4; 32])
            .unwrap(),
        released
    );
    assert_eq!(ledger.observations(id).unwrap(), rows);
    assert_eq!(ledger.events(None).unwrap(), events);
    assert_eq!(ledger.release_count().unwrap(), 1);
    let redelivered: bool = raw(&directory)
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM attempts WHERE round=?1 AND attempt=?2 AND outcome='redelivered')",
            rusqlite::params![id.as_slice(), [4u8; 32].as_slice()],
            |row| row.get(0),
        )
        .unwrap();
    assert!(redelivered);
    // The bridge replaying the same rows marks the same root; nothing changes.
    ledger.mark_accounted(id, root, 14).unwrap();
    assert_eq!(ledger.observations(id).unwrap(), rows);
    assert_eq!(
        code(ledger.mark_accounted(id, [8; 32], 14)),
        "accountant-root-conflict"
    );
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(root));
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn second_release_id_for_same_parent_rejected() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let mut other_context = f.context.clone();
    other_context.session = [99; 32];
    ledger.begin(&other_context).unwrap();
    let r = reserved(&mut f, &mut ledger);
    let first = f.context.id().unwrap();
    f.context = other_context;
    let other = f.context.id().unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (other_root, _) = ledger.freeze(&f.context).unwrap();
    // Ledger side: one disclosure slot per parent; the refused reserve writes no row.
    assert_eq!(
        code(ledger.reserve(&f.context, other_root, [5; 32])),
        "parent-already-authorized-other-disclosure"
    );
    assert!(ledger.observations(other).unwrap().is_empty());
    assert!(
        ledger
            .observations(first)
            .unwrap()
            .iter()
            .all(|o| o.release_id == r.permit.release_id)
    );
    // Bridge side: a forged row naming a second release ID for the same parent blocks
    // accounting of the first round.
    let forged = hash("one-release-v1", &(other, other_root)).unwrap();
    raw(&directory)
        .execute(
            "INSERT INTO observations(round,observer,kind,release,ordinal,value) VALUES (?1,'coordinator','possibly-exposed-clean-sum',?2,99,'{}')",
            rusqlite::params![other.as_slice(), forged.as_slice()],
        )
        .unwrap();
    assert_eq!(
        code(ledger.mark_accounted(first, [7; 32], 9)),
        "release-identity-conflict"
    );
    assert_eq!(ledger.accountant_root(first).unwrap(), None);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn explicitly_unprotected_row_blocks_accounted_release() {
    // The `unprotected-observation` refusal itself is the #57 accountant's (Python
    // bridge); Rust has no accountant and no DP mechanism for pilot-a1. This test checks
    // the ledger input that makes the bridge refuse: after a release the authority,
    // coordinator and public journals each hold an explicitly unprotected row, the
    // recipients hold none, and no row claiming an accounted release can be written.
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    let unprotected = |rows: &[Observation]| -> std::collections::BTreeSet<String> {
        rows.iter()
            .filter(|o| {
                observation_class(&o.observer, &o.kind).unwrap() == "explicitly-unprotected"
            })
            .map(|o| o.observer.clone())
            .collect()
    };
    let reserved_rows = ledger.observations(id).unwrap();
    assert_eq!(
        unprotected(&reserved_rows),
        ["authority", "coordinator"].map(String::from).into()
    );
    ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let rows = ledger.observations(id).unwrap();
    assert_eq!(
        unprotected(&rows),
        ["authority", "coordinator", "public"]
            .map(String::from)
            .into()
    );
    let c = raw(&directory);
    assert_eq!(
        code(durable::record_observation(
            &c,
            id,
            r.permit.release_id,
            "coordinator",
            "accounted-release",
            &serde_json::json!({}),
        )),
        "unclassified-observation"
    );
    assert_eq!(ledger.observations(id).unwrap(), rows);
    assert_eq!(
        ledger.releases().unwrap()[0].certificate.observation,
        "exposed-clean-sum"
    );
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn release_id_independent_of_attempt_and_output() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    let expected = hash("one-release-v1", &(id, r.root)).unwrap();
    assert_eq!(r.permit.release_id, expected);
    let again = ledger.reserve(&f.context, r.root, [10; 32]).unwrap();
    assert_eq!(again.release_id, expected);
    ledger
        .observe_sum(&f.context, &r.permit, &r.shares[1..], [11; 32])
        .unwrap();
    let released = ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [12; 32])
        .unwrap();
    assert_eq!(released.release_id, expected);
    let subset = [r.shares[0].clone(), r.shares[2].clone()];
    assert_eq!(
        ledger
            .finish(&f.context, &r.permit, &subset, [13; 32])
            .unwrap()
            .release_id,
        expected
    );
    assert!(
        ledger
            .observations(id)
            .unwrap()
            .iter()
            .all(|o| o.release_id == expected)
    );
    assert_ne!(
        expected,
        hash("one-release-v1", &(id, [201u8; 32])).unwrap()
    );
    assert_ne!(
        expected,
        hash("one-release-v1", &([2u8; 32], r.root)).unwrap()
    );
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn crash_after_reserve_keeps_possibly_exposed_for_every_observer() {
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
    let id = f.context.id().unwrap();
    // A failure inside the reservation transaction, after the slot and the first rows.
    raw(&directory)
        .execute_batch(
            "CREATE TRIGGER fail_reserve BEFORE INSERT ON observations WHEN NEW.observer='recipient-3' BEGIN SELECT RAISE(ABORT,'injected'); END;",
        )
        .unwrap();
    assert_eq!(
        code(ledger.reserve(&f.context, root, [1; 32])),
        "durable-ledger-operation"
    );
    drop(ledger);
    let c = raw(&directory);
    let count = |sql: &str| -> i64 { c.query_row(sql, [], |row| row.get(0)).unwrap() };
    assert_eq!(count("SELECT count(*) FROM observations"), 0);
    assert_eq!(count("SELECT count(*) FROM disclosure_slots"), 0);
    assert_eq!(count("SELECT count(*) FROM attempts"), 0);
    c.execute_batch("DROP TRIGGER fail_reserve;").unwrap();
    drop(c);
    let mut ledger = f.ledger(&directory.db());
    assert_eq!(ledger.round(id).unwrap().unwrap().phase, "frozen");
    assert_eq!(ledger.disclosure_class(id).unwrap(), "none");
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    // Crash after the reservation committed: every declared observer keeps its row.
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    let rows = ledger.observations(id).unwrap();
    assert_eq!(keys(&rows), pairs(&RESERVATION_ROWS));
    let observers: std::collections::BTreeSet<_> =
        rows.iter().map(|o| o.observer.as_str()).collect();
    assert_eq!(observers, OBSERVERS.into_iter().collect());
    assert_eq!(
        ledger.disclosure_class(id).unwrap(),
        "possibly-exposed-clean-sum"
    );
    // Abort with a public reason: rows are kept and one public abort row is added.
    ledger
        .abort(&f.context, [2; 32], "recipient-timeout")
        .unwrap();
    let events = ledger.events(Some(id)).unwrap();
    // A repeated abort, even with a private reason, adds an attempt row only: no second
    // public abort row and no second `round-aborted` event.
    ledger
        .abort(&f.context, [3; 32], "released-model-outside-parent-range")
        .unwrap();
    assert_eq!(ledger.events(Some(id)).unwrap(), events);
    assert_eq!(
        events.iter().filter(|e| e.kind == "round-aborted").count(),
        1
    );
    let outcome: String = raw(&directory)
        .query_row(
            "SELECT outcome FROM attempts WHERE round=?1 AND attempt=?2",
            rusqlite::params![id.as_slice(), [3u8; 32].as_slice()],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(outcome, "aborted");
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    let after = ledger.observations(id).unwrap();
    assert_eq!(after[..rows.len()], rows[..]);
    assert_eq!(
        keys(&after[rows.len()..]),
        pairs(&[("public", "abort-public-reason")])
    );
    assert_eq!(
        after[rows.len()].value,
        "{\"reason\":\"recipient-timeout\"}"
    );
    assert!(after.iter().all(|o| o.release_id == permit.release_id));
    let shares: Vec<_> = f
        .recipients
        .iter()
        .map(|node| node.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    assert_eq!(
        code(ledger.finish(&f.context, &permit, &shares, [4; 32])),
        "unreserved-or-aborted-observation"
    );
    assert_eq!(ledger.observations(id).unwrap(), after);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn crash_between_ledger_commit_and_accountant_append_recovers_same_root() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let committed = ledger.observations(id).unwrap();
    let verifier = Verifier::from_bytes(
        &f.parameters
            .verifying_key_file(f.context.relation_id, f.context.key_epoch)
            .unwrap(),
    )
    .unwrap();
    let receipt_bytes =
        |ledger: &Ledger| encoded(&export_receipt(ledger, id, &verifier).unwrap()).unwrap();
    let original_receipt = receipt_bytes(&ledger);
    assert_eq!(ledger.accountant_root(id).unwrap(), None);
    let expected = replay_root(&committed);
    // Crash 1: the release committed, no accountant append yet (a copy of that state).
    let copy = directory.0.join("crash-1.sqlite");
    ledger.backup_to(&copy).unwrap();
    // Crash 2: accountants appended, the ledger mark not yet written.
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    let rows = ledger.observations(id).unwrap();
    assert_eq!(rows, committed);
    assert!(rows.iter().all(|o| o.status == "recorded"));
    assert_eq!(replay_root(&rows), expected);
    ledger.mark_accounted(id, expected, 14).unwrap();
    // Crash 3: after the mark, the bridge runs again and marks the same root.
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    ledger.mark_accounted(id, expected, 14).unwrap();
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(expected));
    assert_eq!(receipt_bytes(&ledger), original_receipt);
    ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [3; 32])
        .unwrap();
    assert_eq!(receipt_bytes(&ledger), original_receipt);
    assert_eq!(ledger.observations(id).unwrap().len(), 14);

    // Detached attestation, with a test-only accountant key and policy.
    // The existing replay_root helper supplies a test root, not the S02 root codec.
    let replay = FinalAccountingReplay {
        context_id: id,
        release_id: r.permit.release_id,
        observer_policy_sha256: Sha256::digest(b"synthetic observer policy").into(),
        row_count: committed.len().try_into().unwrap(),
        accountant_root: expected,
    };
    let body = AccountingAttestationBody {
        accountant_root: hex(&expected),
        context_id: hex(&id),
        observer_policy_sha256: hex(&replay.observer_policy_sha256),
        receipt_sha256: hex(&Sha256::digest(&original_receipt)),
        release_id: hex(&r.permit.release_id),
        row_count: replay.row_count,
        version: ACCOUNTING_ATTESTATION_VERSION.into(),
    };
    // S02's independent synthetic six-journal signing vector. Its receipt bytes
    // are only a digest input here; the signed ledger receipt is verified below.
    let s02_body = AccountingAttestationBody {
        accountant_root: "340314a40e210f927a78e4e9dee6e25fb2a7860eb3485b68a6609d3ffb44ebea".into(),
        context_id: hex(&[1; 32]),
        observer_policy_sha256: "a1bc5a401dd46f4d2bd4b42523945c36cd0a40bc68a231f49efd04ffdd01fc44"
            .into(),
        receipt_sha256: "52b6f09905c604e19f96c5dc1cfe8b348ecdcec7982f01ac38ddc0d57cbcacaa".into(),
        release_id: "3a02b1eac2d08dad423219f9ac4c15e79bc362ff14084eb50c6963b31ddbee55".into(),
        row_count: 14,
        version: ACCOUNTING_ATTESTATION_VERSION.into(),
    };
    assert_eq!(
        hex(&s02_body.signing_digest().unwrap()),
        "bdc64b998aa94f41fefb8e26c188865cfe94d83cce6df4686c25b441e83d380d"
    );
    let accountant = SigningKey::from_bytes(&[17; 32]);
    let public_key = accountant.verifying_key().to_bytes();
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
    let sign_body = |body: AccountingAttestationBody, key: &SigningKey| {
        let signature = hex(&roles::sign(key, body.signing_digest().unwrap()));
        encoded(&AccountingAttestation { body, signature }).unwrap()
    };
    let attestation = sign_body(body.clone(), &accountant);
    let verify = |receipt: &[u8], sidecar: &[u8], replay: &FinalAccountingReplay| {
        verify_accounting_attestation(receipt, &anchors, sidecar, public_key, replay)
    };
    assert_eq!(
        verify(&original_receipt, &attestation, &replay).unwrap(),
        r.permit.release_id
    );
    assert_eq!(receipt_bytes(&ledger), original_receipt);

    let mut other_bytes = original_receipt.clone();
    other_bytes.push(b'\n');
    assert_eq!(
        code(verify(&other_bytes, &attestation, &replay)),
        "accounting-attestation-receipt"
    );

    let mut other_policy = body.clone();
    other_policy.observer_policy_sha256 = hex(&[1; 32]);
    assert_eq!(
        code(verify(
            &original_receipt,
            &sign_body(other_policy, &accountant),
            &replay
        )),
        "accounting-attestation-policy"
    );

    let mut prefix = body.clone();
    prefix.row_count = 9;
    let prefix_attestation = sign_body(prefix, &accountant);
    assert_eq!(
        code(verify(&original_receipt, &prefix_attestation, &replay)),
        "accounting-attestation-final-replay"
    );
    let mut provisional_replay = replay.clone();
    provisional_replay.row_count = 9;
    assert_eq!(
        code(verify(
            &original_receipt,
            &prefix_attestation,
            &provisional_replay
        )),
        "accounting-attestation-final-replay"
    );
    let mut wrong_root = body.clone();
    wrong_root.accountant_root = hex(&[1; 32]);
    assert_eq!(
        code(verify(
            &original_receipt,
            &sign_body(wrong_root, &accountant),
            &replay
        )),
        "accounting-attestation-final-replay"
    );
    let wrong_signer = SigningKey::from_bytes(&[18; 32]);
    assert_eq!(
        code(verify(
            &original_receipt,
            &sign_body(body, &wrong_signer),
            &replay
        )),
        "authentication-failed"
    );
    // Recovery from crash 1 reaches the same root.
    let mut recovered = f.ledger(&copy);
    let rows = recovered.observations(id).unwrap();
    assert_eq!(rows, committed);
    assert_eq!(replay_root(&rows), expected);
    recovered.mark_accounted(id, expected, 14).unwrap();
    assert_eq!(recovered.accountant_root(id).unwrap(), Some(expected));
    assert_eq!(receipt_bytes(&recovered), original_receipt);
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn mark_accounted_covers_only_replayed_rows() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    // The bridge reads the 9 reservation rows; the release then commits 5 more rows
    // before the bridge marks its root.
    let first = ledger.observations(id).unwrap();
    assert_eq!(first.len(), 9);
    let first_root = replay_root(&first);
    ledger
        .finish(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    assert_eq!(
        code(ledger.mark_accounted(id, first_root, 0)),
        "missing-observation"
    );
    assert_eq!(
        code(ledger.mark_accounted(id, first_root, 15)),
        "accountant-replay-rows"
    );
    ledger.mark_accounted(id, first_root, 9).unwrap();
    let rows = ledger.observations(id).unwrap();
    assert_eq!(rows.len(), 14);
    assert!(rows[..9].iter().all(|o| o.status == "accounted"));
    assert!(rows[9..].iter().all(|o| o.status == "recorded"));
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(first_root));
    // The later replay covers every row and replaces the root.
    let full_root = replay_root(&rows);
    ledger.mark_accounted(id, full_root, 14).unwrap();
    assert!(
        ledger
            .observations(id)
            .unwrap()
            .iter()
            .all(|o| o.status == "accounted")
    );
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(full_root));
    // A stale or shorter replay cannot replace it; the same root is idempotent.
    assert_eq!(
        code(ledger.mark_accounted(id, first_root, 9)),
        "accountant-root-conflict"
    );
    assert_eq!(
        code(ledger.mark_accounted(id, [8; 32], 14)),
        "accountant-root-conflict"
    );
    ledger.mark_accounted(id, full_root, 14).unwrap();
    assert_eq!(ledger.accountant_root(id).unwrap(), Some(full_root));
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn abort_in_observe_sum_gap_adds_no_exposure_row() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    let rows = ledger.observations(id).unwrap();
    // A second process aborts after observe_sum read `observing` and before it writes.
    let (path, context, authority) = (directory.db(), f.context.clone(), f.authority.clone());
    durable::OBSERVE_SUM_GAP.with(|hook| {
        *hook.borrow_mut() = Some(Box::new(move || {
            let mut other =
                Ledger::open(&path, authority, context.issuer, &context.parent).unwrap();
            other.abort(&context, [31; 32], "operator-cancel").unwrap();
        }));
    });
    assert_eq!(
        code(ledger.observe_sum(&f.context, &r.permit, &r.shares, [30; 32])),
        "unreserved-or-aborted-observation"
    );
    assert!(durable::OBSERVE_SUM_GAP.with(|hook| hook.borrow().is_none()));
    let after = ledger.observations(id).unwrap();
    assert_eq!(after[..rows.len()], rows[..]);
    assert_eq!(
        keys(&after[rows.len()..]),
        pairs(&[("public", "abort-public-reason")])
    );
    assert_eq!(
        ledger.disclosure_class(id).unwrap(),
        "possibly-exposed-clean-sum"
    );
    assert!(
        ledger
            .events(Some(id))
            .unwrap()
            .iter()
            .all(|e| e.kind != "clean-sum-observed")
    );
    assert_eq!(ledger.round(id).unwrap().unwrap().phase, "aborted");
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn observed_sum_stays_accounted_when_aborted_and_reopened() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let r = reserved(&mut f, &mut ledger);
    let context = f.context.id().unwrap();

    ledger
        .observe_sum(&f.context, &r.permit, &r.shares[..2], [2; 32])
        .unwrap();
    let exposed = ledger.observations(context).unwrap();
    assert_eq!(exposed.len(), 11);
    assert_eq!(
        keys(&exposed[9..]),
        pairs(&[
            ("authority", "exposed-clean-sum"),
            ("coordinator", "exposed-clean-sum"),
        ])
    );
    let prefix_root = replay_root(&exposed);
    ledger.mark_accounted(context, prefix_root, 11).unwrap();
    let accounted = ledger.observations(context).unwrap();
    ledger
        .abort(&f.context, [3; 32], "operator-cancel")
        .unwrap();
    drop(ledger);

    let mut reopened = f.ledger(&directory.db());
    assert_eq!(reopened.round(context).unwrap().unwrap().phase, "aborted");
    assert_eq!(
        reopened.disclosure_class(context).unwrap(),
        "exposed-clean-sum"
    );
    assert_eq!(
        reopened.accountant_root(context).unwrap(),
        Some(prefix_root)
    );
    let observations = reopened.observations(context).unwrap();
    assert_eq!(&observations[..accounted.len()], accounted.as_slice());
    assert!(accounted.iter().all(|row| row.status == "accounted"));
    assert_eq!(
        keys(&observations[accounted.len()..]),
        pairs(&[("public", "abort-public-reason")])
    );
    assert_eq!(observations[11].status, "recorded");
    assert_eq!(
        code(reopened.finish(&f.context, &r.permit, &r.shares[..2], [4; 32])),
        "unreserved-or-aborted-observation"
    );
    assert_eq!(reopened.observations(context).unwrap(), observations);
    assert!(reopened.release_for(context).unwrap().is_none());
    assert!(reopened.outbox().unwrap().is_empty());
    assert_eq!(reopened.current_head().unwrap(), f.context.parent);
    reopened.verify_events().unwrap();
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn abort_reason_outside_public_list_is_private_reason() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    reserved(&mut f, &mut ledger);
    let id = f.context.id().unwrap();
    let rows = ledger.observations(id).unwrap();
    ledger
        .abort(&f.context, [2; 32], "aggregate-range-overflow")
        .unwrap();
    let after = ledger.observations(id).unwrap();
    assert_eq!(
        keys(&after[rows.len()..]),
        pairs(&[("public", "abort-private-reason")])
    );
    assert_eq!(
        observation_class("public", &after[rows.len()].kind).unwrap(),
        "explicitly-unprotected"
    );
    assert_eq!(
        after[rows.len()].value,
        "{\"reason\":\"aggregate-range-overflow\"}"
    );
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
    let other_context = {
        let mut c = f.context.clone();
        c.session = [78; 32];
        c
    };
    ledger.begin(&other_context).unwrap();
    let first = reserved(&mut f, &mut ledger);
    let original = std::mem::replace(&mut f.context, other_context.clone());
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
    assert!(ledger.observations(other).unwrap().is_empty());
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

/// CI-17 (#112) illegal phase: each phase-guarded ledger call made in the wrong
/// phase is refused with its named code and appends no event; the phase is unchanged.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn illegal_phase_calls_refused_with_named_codes_and_no_event() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let id = f.context.id().unwrap();
    let count = |l: &Ledger| l.events(Some(id)).unwrap().len();
    let phase = |l: &Ledger| l.round(id).unwrap().unwrap().phase;
    ledger.begin(&f.context).unwrap();
    let n = count(&ledger);
    // Observed on main: the open round has a NULL root, so the typed read fails first.
    assert_eq!(
        code(ledger.reserve(&f.context, [9; 32], [1; 32])),
        "durable-ledger-operation"
    );
    assert_eq!((count(&ledger), phase(&ledger).as_str()), (n, "open"));
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let n = count(&ledger);
    assert_eq!(code(ledger.freeze(&f.context)), "round-already-frozen");
    assert_eq!(
        code(ledger.reserve(&f.context, [9; 32], [1; 32])),
        "reserve-round-state"
    );
    assert_eq!((count(&ledger), phase(&ledger).as_str()), (n, "frozen"));
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    let shares: Vec<AggregateShare> = f
        .recipients
        .iter()
        .map(|r| r.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    ledger
        .abort(&f.context, [2; 32], "operator-cancel")
        .unwrap();
    let n = count(&ledger);
    assert_eq!(
        code(ledger.finish(&f.context, &permit, &shares, [3; 32])),
        "unreserved-or-aborted-observation"
    );
    assert_eq!(
        code(ledger.reserve(&f.context, root, [4; 32])),
        "reserve-round-state"
    );
    assert_eq!(code(ledger.freeze(&f.context)), "round-already-frozen");
    assert_eq!((count(&ledger), phase(&ledger).as_str()), (n, "aborted"));
    assert!(ledger.releases().unwrap().is_empty());
}

// #46 (S03-074): the reconstructed aggregate must decode inside the declared range
// without field wrap. Proof-bound shares never produce an out-of-range sum, so this
// pins the arithmetic boundary directly. Says nothing about output privacy (S02).
#[test]
fn decode_sum_rejects_out_of_range_and_wrapped_aggregate() {
    use super::durable::decode_sum;
    use ark_ed_on_bn254::Fr as Scalar;
    let context = super::tests::context_v2(State::new(8), [[0; 32]; 3], [0; 32], [0; 32], [0; 32]);
    // Weights [1, 2, 1]: denominator 4; each weighted value is offset by 80.
    assert_eq!(context.weights, [1, 2, 1]);
    assert_eq!(
        decode_sum(&context, Scalar::from(640u64)).unwrap(),
        (320, 4, 80)
    );
    assert_eq!(
        decode_sum(&context, Scalar::from(0u64)).unwrap(),
        (-320, 4, -80)
    );
    assert_eq!(
        code(decode_sum(&context, Scalar::from(641u64))),
        "aggregate-range-overflow"
    );
    // A sum that wrapped below zero in the field is refused, not read as a large value.
    assert_eq!(
        code(decode_sum(&context, -Scalar::from(1u64))),
        "aggregate-range-overflow"
    );
}

// #54: the sensitivity bound describes this decoding. `c1,c2,c3,E,S,D,model\n` for every
// weight vector and every accepted E must have the digest in the sensitivity record.
#[test]
fn decode_sum_table_is_the_one_the_sensitivity_bound_uses() {
    use super::durable::decode_sum;
    use ark_ed_on_bn254::Fr as Scalar;
    use sha2::{Digest, Sha256};
    use std::fmt::Write;
    let record: serde_json::Value = serde_json::from_str(include_str!(
        "../../../../specs/privacy/sensitivity-pilot-a1-v1.json"
    ))
    .unwrap();
    let mut context =
        super::tests::context_v2(State::new(8), [[0; 32]; 3], [0; 32], [0; 32], [0; 32]);
    let mut table = String::new();
    for index in 0..64u32 {
        let weights = [index / 16 + 1, index / 4 % 4 + 1, index % 4 + 1];
        context.weights = weights;
        let limit = 160 * u64::from(weights.iter().sum::<u32>());
        for encoded in 0..=limit {
            let (sum, denominator, model) = decode_sum(&context, Scalar::from(encoded)).unwrap();
            let [a, b, c] = weights;
            writeln!(table, "{a},{b},{c},{encoded},{sum},{denominator},{model}").unwrap();
        }
        assert_eq!(
            code(decode_sum(&context, Scalar::from(limit + 1))),
            "aggregate-range-overflow"
        );
    }
    assert_eq!(
        Some(hex(&Sha256::digest(&table)).as_str()),
        record["released_function"]["decode_table_sha256"].as_str()
    );
}

// #54: any two or all three recipient shares of the same updates decode to the same sum.
#[test]
fn every_share_subset_decodes_to_the_weighted_sum_of_the_updates() {
    use super::durable::decode_sum;
    use super::roles::reconstruct;
    use ark_ed_on_bn254::Fr as Scalar;
    use ark_ff::UniformRand;
    let mut context =
        super::tests::context_v2(State::new(8), [[0; 32]; 3], [0; 32], [0; 32], [0; 32]);
    let values = [-80i64, -34, -1, 0, 17, 80];
    for index in 0..64u32 {
        context.weights = [index / 16 + 1, index / 4 % 4 + 1, index % 4 + 1];
        for case in 0..values.len().pow(3) {
            let updates = [values[case / 36], values[case / 6 % 6], values[case % 6]];
            let mut shares = [Scalar::from(0u64); 3];
            let mut expected = 0;
            for (update, weight) in updates.into_iter().zip(context.weights) {
                let slope = Scalar::rand(&mut rand::rngs::OsRng);
                let secret = Scalar::from((update + 80) as u64);
                expected += i64::from(weight) * update;
                for (i, share) in shares.iter_mut().enumerate() {
                    *share += Scalar::from(weight) * (secret + slope * Scalar::from(i as u64 + 1));
                }
            }
            let shares: Vec<_> = (1u8..=3)
                .zip(shares)
                .map(|(recipient, share)| AggregateShare {
                    context: [0; 32],
                    accepted_root: [0; 32],
                    release_id: [0; 32],
                    recipient,
                    share: super::crypto::scalar_bytes(share).unwrap(),
                    blind: vec![],
                    signature: vec![],
                })
                .collect();
            let denominator = context.weights.iter().sum::<u32>();
            let model = crate::round_even(expected.into(), denominator.into()).unwrap();
            for subset in [&[0, 1][..], &[0, 2], &[1, 2], &[0, 1, 2]] {
                let subset: Vec<_> = subset.iter().map(|i| shares[*i].clone()).collect();
                assert_eq!(
                    decode_sum(&context, reconstruct(&subset).unwrap()).unwrap(),
                    (expected, denominator, model as i64)
                );
            }
        }
    }
}
