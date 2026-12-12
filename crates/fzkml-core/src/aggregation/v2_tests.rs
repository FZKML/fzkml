//! Context/State v2 (OS-27 (#215), DEC-7) and the in-proof half of OS-33 (#220): the
//! tests the design note `docs/OS-27-CONTEXT-STATE-V2.md` lists, plus registry-bound
//! model identifiers rejected by the relation itself, not only by the run manifest.
use super::*;

fn code<T>(result: Result<T>) -> &'static str {
    match result {
        Ok(_) => panic!("expected a rejection"),
        Err(error) => error.0,
    }
}

/// Fixture whose proving key is registered in `dir` for `relation` at `epoch`.
fn registered_fixture(dir: &std::path::Path, relation: Id, epoch: u32) -> (Fixture, KeyRecord) {
    let record = setup_epoch(dir, Profile::pinned_digest(), relation, epoch).unwrap();
    let (parameters, header) =
        Parameters::load(&dir.join(record.proving_key.as_ref().unwrap())).unwrap();
    assert_eq!(
        (header.relation_id.as_slice(), header.key_epoch),
        (relation.as_slice(), epoch)
    );
    (Fixture::with(Arc::new(parameters)), record)
}

/// The same context in the v1 field layout (`specs/aggregation-v1.json`).
fn v1_shape(context: &Context) -> serde_json::Value {
    let mut value = serde_json::to_value(context).unwrap();
    let object = value.as_object_mut().unwrap();
    for field in [
        "profile_digest",
        "relation_id",
        "key_epoch",
        "recipient_encryption_keys",
        "supersedes",
        "expires_at",
        "parent_release",
    ] {
        object.remove(field);
    }
    object.insert("version".into(), 1.into());
    let parent = object["parent"].as_object_mut().unwrap();
    for field in ["model_id", "model_version", "snapshot"] {
        parent.remove(field);
    }
    parent.insert("version".into(), 1.into());
    parent.insert(
        "preprocessing".into(),
        serde_json::to_value([1u8; 32]).unwrap(),
    );
    parent.insert(
        "initialization".into(),
        serde_json::to_value([2u8; 32]).unwrap(),
    );
    parent.insert("policy".into(), serde_json::to_value([3u8; 32]).unwrap());
    value
}

#[test]
fn context_v2_id_roundtrip() {
    let f = Fixture::new();
    let context = &f.context;
    let id = context.id().unwrap();
    let text = serde_json::to_vec(context).unwrap();
    let decoded: Context = serde_json::from_slice(&text).unwrap();
    assert_eq!(&decoded, context);
    assert_eq!(decoded.id().unwrap(), id);
    assert_eq!(id, hash("aggregation-context-v2", context).unwrap());
    assert_eq!(
        context.parent.id().unwrap(),
        hash("complete-state-v2", &context.parent).unwrap()
    );
    // The note's fields are in the proved context, with the registered model.
    assert_eq!((context.version, context.parent.version), (2, 2));
    assert_eq!(context.profile_digest, Profile::pinned_digest());
    assert_eq!(context.relation_id, Parameters::relation_id().unwrap());
    assert_eq!(context.key_epoch, FIRST_V2_KEY_EPOCH);
    let model = context.parent.registered_model().unwrap();
    assert_eq!(
        (model.model_id.as_str(), model.version.as_str()),
        ("pilot-a1-scalar", "1")
    );
    assert_eq!(context.parent.initialization, model.initialization);
    assert_eq!(
        context.parent.policy,
        pilot_consent_policy_digest().unwrap()
    );
    // Optional lineage fields must be present in the encoding (null, not absent).
    let mut value = serde_json::to_value(context).unwrap();
    value.as_object_mut().unwrap().remove("supersedes");
    assert!(serde_json::from_value::<Context>(value).is_err());
    // The relation identifier is the v2 domain over the v2 file; v1 is unchanged.
    assert_eq!(
        Parameters::relation_id().unwrap(),
        hash(
            "protected-relation-v2",
            &include_str!("../../../../specs/aggregation-v2.json")
        )
        .unwrap()
    );
    assert_ne!(
        Parameters::relation_id().unwrap(),
        Parameters::relation_v1_id().unwrap()
    );
    assert_eq!(
        hex(&Parameters::relation_v1_id().unwrap()),
        "94ef9d86671a50935b00a9d0462aa4d26e8a3f4de13fa1cf0e30bc83acb2afc6"
    );
    println!("relation_id {}", hex(&Parameters::relation_id().unwrap()));
}

#[test]
fn v2_round_proves_and_verifies_under_new_key_epoch() {
    let keys = Directory::new();
    let (mut f, record) = registered_fixture(&keys.0, Parameters::relation_id().unwrap(), 3);
    assert_eq!(f.context.key_epoch, 3);
    let registry = KeyRegistry::load(&keys.0).unwrap();
    let verifier = registry
        .resolve(&keys.0, f.context.proof_key, f.context.relation_id, 3)
        .unwrap();
    assert_eq!(hex(&verifier.key_id()), record.key_id);
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        verifier.validate_contribution(&f.context, &c).unwrap();
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    let shares: Vec<_> = f
        .recipients
        .iter()
        .map(|r| r.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    let released = ledger
        .finish(&f.context, &permit, &shares[..2], [1; 32])
        .unwrap();
    assert_eq!((released.weighted_sum, released.model), (36, 9));
    // The child keeps the registered model identifiers and data binding.
    let mut expected = f.context.parent.clone();
    expected.sequence = 1;
    expected.model = 9;
    assert_eq!(released.child, expected);
    let certificate = ledger.release_for(released.context).unwrap().unwrap();
    assert_eq!(
        (
            certificate.certificate.relation_id,
            certificate.certificate.key_epoch
        ),
        (f.context.relation_id, 3)
    );
}

#[test]
fn v1_context_rejected_by_v2_verifier() {
    let f = Fixture::new();
    let profile = Profile::pilot_a1().unwrap();
    let v1 = v1_shape(&f.context);
    // A v1 round context does not decode as v2 and is outside the v2 profile.
    assert!(serde_json::from_value::<Context>(v1.clone()).is_err());
    assert_eq!(
        code(profile.context_from_json(&serde_json::to_vec(&v1).unwrap())),
        "unsupported-profile"
    );
    // A v2-shaped context or state claiming version 1 is refused by the relation.
    let mut context = f.context.clone();
    context.version = 1;
    assert_eq!(code(context.id()), "unsupported-aggregation-model");
    let mut context = f.context.clone();
    context.parent.version = 1;
    assert_eq!(code(context.id()), "unsupported-complete-state");
    // The envelope verifier refuses a v1 round file before any key lookup.
    let keys = Directory::new();
    let (g, _) = registered_fixture(&keys.0, Parameters::relation_id().unwrap(), 3);
    let (c, _) = g.contribution(0);
    let envelope = Envelope::new(&profile, 3, &g.context, c).unwrap();
    let round = |context: serde_json::Value| {
        serde_json::to_vec(
            &serde_json::json!({"round_version": 1, "key_epoch": 3, "context": context}),
        )
        .unwrap()
    };
    let envelope = serde_json::to_vec(&envelope).unwrap();
    let verify = |round: &[u8]| verify_envelope(PILOT_A1.as_bytes(), &keys.0, round, &envelope);
    verify(&round(serde_json::to_value(&g.context).unwrap())).unwrap();
    assert_eq!(
        code(verify(&round(v1_shape(&g.context)))),
        "unsupported-profile"
    );
}

#[test]
fn v1_proof_rejected_under_v2_key_epoch() {
    let keys = Directory::new();
    let v1 = Parameters::relation_v1_id().unwrap();
    let v2 = Parameters::relation_id().unwrap();
    // A key generated and registered for relation v1 at epoch 1 (as the OS-02 vectors).
    let (old, old_record) = registered_fixture(&keys.0, v1, 1);
    let (new, new_record) = registered_fixture(&keys.0, v2, 3);
    let registry = KeyRegistry::load(&keys.0).unwrap();
    let old_key = profile::hex_id(&old_record.key_id).unwrap();
    let new_key = profile::hex_id(&new_record.key_id).unwrap();
    // The resolver refuses a v1 key for a v2 context and the reverse.
    assert_eq!(
        code(registry.resolve(&keys.0, old_key, v2, 3)),
        "key-epoch-mismatch"
    );
    assert_eq!(
        code(registry.resolve(&keys.0, new_key, v1, 1)),
        "key-epoch-mismatch"
    );
    // The v1-registered key's verifier refuses a v2 context even for a genuine proof.
    let old_verifier = Verifier::load(&keys.0.join(&old_record.verifying_key)).unwrap();
    let (c, _) = old.contribution(0);
    assert_eq!(
        code(old_verifier.validate_contribution(&old.context, &c)),
        "key-epoch-mismatch"
    );
    // A v2 context cannot name a v1 epoch at all.
    let mut context = new.context.clone();
    for epoch in [1, 2] {
        context.key_epoch = epoch;
        assert_eq!(code(context.id()), "key-epoch-mismatch");
    }
    // The proof made under the old key does not verify under the v2 key.
    let new_verifier = registry.resolve(&keys.0, new_key, v2, 3).unwrap();
    let mut moved = c.clone();
    moved.context = new.context.id().unwrap();
    assert!(
        new_verifier
            .validate_contribution(&new.context, &moved)
            .is_err()
    );
}

#[test]
fn changed_profile_digest_changes_context_id() {
    let f = Fixture::new();
    let mut changed = f.context.clone();
    changed.profile_digest[0] ^= 1;
    assert_ne!(
        hash("aggregation-context-v2", &changed).unwrap(),
        f.context.id().unwrap()
    );
    assert_eq!(code(changed.id()), "unsupported-profile");
    let mut changed = f.context.clone();
    changed.relation_id = Parameters::relation_v1_id().unwrap();
    assert_eq!(code(changed.id()), "relation-mismatch");
    assert_eq!(
        code(
            Profile::pilot_a1()
                .unwrap()
                .context_from_json(&serde_json::to_vec(&changed).unwrap())
        ),
        "relation-mismatch"
    );
}

/// OS-01 (#190) with OS-27 (#215): `Profile::check` alone refuses a context bound to
/// another profile, relation or key epoch, or one `Context::validate` refuses, so callers
/// verify through the production profile gate (#243) keep every v2 binding.
#[test]
fn profile_check_binds_v2_profile_relation_and_key_epoch() {
    let f = Fixture::new();
    let profile = Profile::pilot_a1().unwrap();
    profile.check(&f.context).unwrap();
    type Change = fn(&mut Context);
    let cases: [(Change, &str); 6] = [
        (|c| c.profile_digest[0] ^= 1, "unsupported-profile"),
        (|c| c.relation_id[0] ^= 1, "relation-mismatch"),
        (
            |c| c.relation_id = Parameters::relation_v1_id().unwrap(),
            "relation-mismatch",
        ),
        (
            |c| c.key_epoch = FIRST_V2_KEY_EPOCH - 1,
            "key-epoch-mismatch",
        ),
        (|c| c.expires_at = 0, "unsupported-aggregation-model"),
        (
            |c| c.parent_release = Some([9; 32]),
            "parent-release-mismatch",
        ),
    ];
    for (change, expected) in cases {
        let mut changed = f.context.clone();
        change(&mut changed);
        assert_eq!(code(profile.check(&changed)), expected);
        let credential = &f.clients[0].credential;
        assert_eq!(
            code(profile.check_credential(&changed, credential)),
            expected
        );
    }
    assert_eq!(f.parameters.proofs_attempted(), 0);
}

#[test]
fn changed_data_binding_rejects_old_proof() {
    let f = Fixture::new();
    let (c, _) = f.contribution(0);
    assert!(f.parameters.verify(&f.context, &c).unwrap());
    let changes: [fn(&mut State); 3] = [
        |s| s.policy[0] ^= 1,
        |s| s.preprocessing[0] ^= 1,
        |s| s.snapshot[0] ^= 1,
    ];
    for change in changes {
        let mut context = f.context.clone();
        change(&mut context.parent);
        let id = context.id().unwrap();
        assert_ne!(id, f.context.id().unwrap());
        // The old contribution names the old context ...
        assert_eq!(code(f.parameters.verify(&context, &c)), "proof-context");
        // ... and relabelling it does not make the old proof verify.
        let mut moved = c.clone();
        moved.context = id;
        assert!(!f.parameters.verify(&context, &moved).unwrap());
    }
}

#[test]
fn initialization_digest_mismatch_rejected_by_relation() {
    let f = Fixture::new();
    let mut context = f.context.clone();
    context.parent.initialization[0] ^= 1;
    assert_eq!(code(context.id()), "initialization-digest-mismatch");
    assert_eq!(
        code(f.clients[0].contribute(&context, &f.parameters, Witness::new(16, 16))),
        "initialization-digest-mismatch"
    );
    // A genuine contribution checked against the tampered context is refused too.
    let (c, _) = f.contribution(0);
    assert_eq!(
        code(roles::validate_contribution(&context, &f.parameters, &c)),
        "initialization-digest-mismatch"
    );
    assert_eq!(f.parameters.proofs_attempted(), 1);
}

#[test]
fn unregistered_model_version_rejected_by_relation() {
    let f = Fixture::new();
    let (c, _) = f.contribution(0);
    let changes: [fn(&mut State); 3] = [
        |s| s.model_version = "2".into(),
        |s| s.model_id = "pilot-a1-other".into(),
        |s| s.optimizer = "adam-v1".into(),
    ];
    for change in changes {
        let mut context = f.context.clone();
        change(&mut context.parent);
        let expected = if context.parent.optimizer == "adam-v1" {
            "unsupported-complete-state"
        } else {
            "unregistered-model"
        };
        assert_eq!(code(context.id()), expected);
        assert_eq!(
            code(roles::validate_contribution(&context, &f.parameters, &c)),
            expected
        );
        let directory = Directory::new();
        let ledger = Ledger::open(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &context.parent,
        );
        assert_eq!(code(ledger), expected);
    }
    assert_eq!(
        code(State::registered(
            "pilot-a1-scalar",
            "2",
            8,
            [0; 32],
            [0; 32],
            [0; 32]
        )),
        "unregistered-model"
    );
}

#[test]
fn supersedes_unknown_release_rejected() {
    let mut f = Fixture::new();
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    let mut unknown = f.context.clone();
    unknown.supersedes = Some([5; 32]);
    assert_eq!(code(ledger.begin(&unknown)), "supersedes-unknown-release");
    assert!(ledger.events(None).unwrap().is_empty());
    // An aborted reservation of this ledger can be named; a released or open one cannot.
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.contribution(i);
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, _) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    let mut continuing = f.context.clone();
    continuing.session = [9; 32];
    continuing.supersedes = Some(permit.release_id);
    assert_eq!(
        code(ledger.begin(&continuing)),
        "supersedes-unknown-release"
    );
    ledger
        .abort(&f.context, [2; 32], "operator-cancel")
        .unwrap();
    let original = f.context.id().unwrap();
    let observations = ledger.observations(original).unwrap();
    let events = ledger.events(None).unwrap();
    let head = ledger.head().unwrap();
    // A plain new context fails at the consumed slot. One naming the aborted release
    // fails earlier, at lineage: under OS-07 rule D `supersedes` is set only for the
    // round after a skip (`continuation_tests`), whose parent is the skip successor.
    for (supersedes, expected) in [
        (None, "parent-already-authorized-other-disclosure"),
        (Some(permit.release_id), "supersedes-lineage-mismatch"),
    ] {
        continuing.supersedes = supersedes;
        let context = continuing.id().unwrap();
        assert_eq!(code(ledger.begin(&continuing)), expected);
        let binding = ReleaseBinding {
            profile: "pilot-a1".into(),
            relation_id: continuing.relation_id,
            key_epoch: continuing.key_epoch,
            run_id: context,
        };
        assert_eq!(
            code(ledger.register_run(b"validated candidate", &binding, &continuing)),
            expected
        );
        assert!(ledger.run(binding.run_id).unwrap().is_none());
        assert!(ledger.round(context).unwrap().is_none());
        assert!(ledger.observations(context).unwrap().is_empty());
    }
    drop(ledger);
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    assert_eq!(ledger.head().unwrap(), head);
    assert_eq!(ledger.events(None).unwrap(), events);
    assert_eq!(ledger.observations(original).unwrap(), observations);
    assert_eq!(
        ledger.disclosure_class(original).unwrap(),
        "possibly-exposed-clean-sum"
    );
}

#[test]
fn released_model_outside_next_parent_range_follows_v2_rule() {
    // Option A: the parent may sit at the edge (32); a child at 34 is never released.
    let mut state = State::new(8);
    for (model, valid) in [
        (32, true),
        (-32, true),
        (33, false),
        (-33, false),
        (80, false),
    ] {
        state.model = model;
        assert_eq!(state.validate().is_ok(), valid, "model {model}");
    }
    assert_eq!(local_update(32, 8, 32).unwrap(), 34);
    let mut f = Fixture::new();
    f.context.parent = State::new(32);
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    for i in 0..3 {
        let (c, packets) = f.clients[i]
            .contribute(&f.context, &f.parameters, Witness::new(8, 32))
            .unwrap();
        let acks = f.deliver(&c, packets);
        ledger.admit(&f.context, &f.parameters, &c, &acks).unwrap();
    }
    let (root, accepted) = ledger.freeze(&f.context).unwrap();
    let permit = ledger.reserve(&f.context, root, [1; 32]).unwrap();
    let shares: Vec<_> = f
        .recipients
        .iter()
        .map(|r| r.aggregate(&f.context, &permit, &accepted).unwrap())
        .collect();
    assert_eq!(
        code(ledger.finish(&f.context, &permit, &shares, [1; 32])),
        "released-model-outside-parent-range"
    );
    let id = f.context.id().unwrap();
    assert_eq!(ledger.round(id).unwrap().unwrap().phase, "aborted");
    assert_eq!(ledger.head().unwrap(), f.context.parent);
    assert_eq!(ledger.release_count().unwrap(), 0);
    assert!(ledger.releases().unwrap().is_empty());
    // The reconstruction was observed: the exposure stays recorded after the abort.
    assert_eq!(
        ledger.disclosure_class(f.context.id().unwrap()).unwrap(),
        "exposed-clean-sum"
    );
    // The reason depends on the clean sum: the one public abort row is private-reason,
    // explicitly unprotected, never post-processing.
    let rows = ledger.observations(id).unwrap();
    let public: Vec<_> = rows
        .iter()
        .filter(|o| o.observer == "public" && o.kind.starts_with("abort-"))
        .collect();
    assert_eq!(public.len(), 1);
    assert_eq!(public[0].kind, "abort-private-reason");
    assert_eq!(
        public[0].value,
        "{\"reason\":\"released-model-outside-parent-range\"}"
    );
    assert_eq!(
        observation_class(&public[0].observer, &public[0].kind).unwrap(),
        "explicitly-unprotected"
    );
    assert_eq!(rows.last().unwrap(), public[0]);
    // The decision is final, also after reopen.
    assert_eq!(
        code(ledger.finish(&f.context, &permit, &shares, [2; 32])),
        "unreserved-or-aborted-observation"
    );
    drop(ledger);
    let ledger = f.ledger(&directory.db());
    assert_eq!(ledger.round(id).unwrap().unwrap().phase, "aborted");
    assert_eq!(
        ledger.events(Some(id)).unwrap().last().unwrap().kind,
        "round-aborted"
    );
}

#[test]
fn v1_ledger_refuses_v2_context_after_reopen() {
    let f = Fixture::new();
    let directory = Directory::new();
    drop(f.ledger(&directory.db()));
    // What v1 code wrote: no relation row and a v1 head state.
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    connection
        .execute("DELETE FROM meta WHERE name='relation'", [])
        .unwrap();
    let head = serde_json::to_vec(&v1_shape(&f.context)["parent"]).unwrap();
    connection
        .execute("UPDATE meta SET value=?1 WHERE name='head'", [head])
        .unwrap();
    drop(connection);
    let before = std::fs::read(directory.db()).unwrap();
    for _ in 0..2 {
        let opened = Ledger::open(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &f.context.parent,
        );
        assert_eq!(code(opened), "ledger-relation-mismatch");
        let writer = Ledger::open_writer(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &f.context.parent,
        );
        assert_eq!(code(writer), "ledger-relation-mismatch");
        assert_eq!(
            code(LedgerView::open(&directory.db())),
            "ledger-relation-mismatch"
        );
    }
    let connection = rusqlite::Connection::open(directory.db()).unwrap();
    let relation: Option<Vec<u8>> = connection
        .query_row("SELECT value FROM meta WHERE name='relation'", [], |r| {
            r.get(0)
        })
        .ok();
    assert_eq!(relation, None, "the refused open wrote nothing");
    drop(connection);
    assert_eq!(std::fs::read(directory.db()).unwrap().len(), before.len());
    // A v2 ledger records its relation and reopens.
    let other = Directory::new();
    drop(f.ledger(&other.db()));
    let mut reopened = f.ledger(&other.db());
    reopened.begin(&f.context).unwrap();
}

#[test]
fn expired_context_refused_at_admission() {
    let mut f = Fixture::new();
    f.context.expires_at = 1;
    let directory = Directory::new();
    let mut ledger = f.ledger(&directory.db());
    ledger.begin(&f.context).unwrap();
    let (c, packets) = f.contribution(0);
    let acks = f.deliver(&c, packets);
    assert_eq!(
        code(ledger.admit(&f.context, &f.parameters, &c, &acks)),
        "round-expired"
    );
    let mut zero = f.context.clone();
    zero.expires_at = 0;
    assert_eq!(code(zero.id()), "unsupported-aggregation-model");
}

#[test]
fn recipient_encryption_keys_bound_and_certified() {
    let f = Fixture::new();
    let mut context = f.context.clone();
    context.recipient_encryption_keys =
        std::array::from_fn(|_| RecipientEncryptionKey::generate().public_key());
    let certificates: [Vec<u8>; 3] = std::array::from_fn(|i| {
        certify_encryption_key(
            &f.recipient_keys[i],
            context.session,
            (i + 1) as u8,
            context.recipient_encryption_keys[i],
        )
        .unwrap()
    });
    verify_encryption_keys(&context, &certificates).unwrap();
    let mut swapped = context.clone();
    swapped.recipient_encryption_keys.swap(0, 1);
    assert_eq!(
        code(verify_encryption_keys(&swapped, &certificates)),
        "recipient-encryption-key-uncertified"
    );
    assert_ne!(swapped.id().unwrap(), context.id().unwrap());
    let mut duplicate = context.clone();
    duplicate.recipient_encryption_keys[2] = duplicate.recipient_encryption_keys[0];
    assert_eq!(code(duplicate.id()), "recipient-identity-duplicates");
}

/// OS-05 (#193) right-hand column: the data binding is part of the genesis state, so a
/// ledger reopened with another consent-policy, preprocessing or snapshot digest fails.
#[test]
fn reopen_with_different_data_binding_fails_wrong_ledger_authority_or_genesis() {
    let f = Fixture::new();
    let directory = Directory::new();
    drop(f.ledger(&directory.db()));
    let changes: [fn(&mut State); 3] = [
        |s| s.policy[0] ^= 1,
        |s| s.preprocessing[0] ^= 1,
        |s| s.snapshot[0] ^= 1,
    ];
    for change in changes {
        let mut genesis = f.context.parent.clone();
        change(&mut genesis);
        let opened = Ledger::open(
            &directory.db(),
            f.authority.clone(),
            f.context.issuer,
            &genesis,
        );
        assert_eq!(code(opened), "wrong-ledger-authority-or-genesis");
    }
    drop(f.ledger(&directory.db()));
}
