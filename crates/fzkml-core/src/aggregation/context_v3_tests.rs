//! Candidate Context/State v3 (`context_v3`, not activated) against the independent Python
//! vector, with substitution, replay and cross-version negatives (#193, #45).
use super::binding_v3::{FixedDataBinding, RosterMember, RoundScope, SnapshotDeclaration};
use super::context_v3::*;
use super::crypto::statement_probe::{prove, verifies};
use super::tests::{Directory, context_v2};
use super::*;
use serde_json::Value;

const VECTOR: &str =
    include_str!("../../../../tests/vectors/synthetic/context-state-v3-candidate.json");

fn vector() -> Value {
    serde_json::from_str(VECTOR).unwrap()
}
fn id(value: &Value) -> Id {
    unhex(value.as_str().unwrap()).unwrap().try_into().unwrap()
}
fn profile() -> Id {
    id(&vector()["profile_digest"])
}
fn context(name: &str) -> ContextV3 {
    let vector = vector();
    let row = vector["contexts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["name"] == name)
        .unwrap();
    serde_json::from_value(row["context"].clone()).unwrap()
}
fn genesis_binding() -> FixedDataBinding {
    let vector = vector();
    FixedDataBinding::admit(
        vector["schema_json"].as_str().unwrap().as_bytes(),
        vector["dag_json"].as_str().unwrap().as_bytes(),
        context("genesis").parent.policy,
    )
    .unwrap()
}
/// The vector's authenticated declarations for the round of `name`.
fn declarations(name: &str) -> [SnapshotDeclaration; 3] {
    let vector = vector();
    let rows = vector["contexts"].as_array().unwrap();
    let row = rows.iter().find(|row| row["name"] == name).unwrap();
    let context = context(name);
    std::array::from_fn(|i| SnapshotDeclaration {
        scope: RoundScope {
            issuer: context.issuer,
            session: context.session,
            round: context.round,
        },
        slot: (i + 1) as u8,
        member: RosterMember {
            serial: context.clients[i],
            weight: context.weights[i],
        },
        commitment: id(&row["commitments"][i]),
    })
}
/// Decode like a verifier would, then compute the identity.
fn decoded_id(value: &Value) -> std::result::Result<Id, String> {
    let context: ContextV3 =
        serde_json::from_value(value.clone()).map_err(|error| error.to_string())?;
    context.id(profile()).map_err(|error| error.0.to_string())
}

#[test]
fn v3_identities_match_the_independent_python_vector() {
    let vector = vector();
    assert_eq!(candidate_relation_id().unwrap(), id(&vector["relation_id"]));
    let binding = genesis_binding();
    let fixed = &vector["fixed"];
    assert_eq!(binding.schema, id(&fixed["schema"]));
    assert_eq!(binding.preprocessing, id(&fixed["preprocessing"]));
    assert_eq!(binding.policy, id(&fixed["policy"]));
    for row in vector["contexts"].as_array().unwrap() {
        let context: ContextV3 = serde_json::from_value(row["context"].clone()).unwrap();
        let bytes: Id = Sha256::digest(encoded(&context).unwrap()).into();
        assert_eq!(bytes, id(&row["json_sha256"]));
        assert_eq!(context.parent.id().unwrap(), id(&row["parent_state_id"]));
        assert_eq!(context.id(profile()).unwrap(), id(&row["context_id"]));
        let name = row["name"].as_str().unwrap();
        context
            .verify_data_binding(&binding, &declarations(name), &[])
            .unwrap();
    }
    assert_eq!(
        context("genesis").child(9).unwrap(),
        context("second").parent
    );
    assert_eq!(
        context("second").child(10).unwrap(),
        context("correcting").parent
    );
}

/// S02's golden file (`python/fzkml_math/state_v3.py`): same state bytes and IDs, and same
/// context bytes once the S01 field `corrects` is taken out.
#[test]
fn v3_types_match_the_s02_golden_vectors() {
    let file: Value = serde_json::from_str(include_str!(
        "../../../../tests/vectors/synthetic/data-binding-v3-candidate.json"
    ))
    .unwrap();
    let states: Vec<StateV3> = file["states"]
        .as_array()
        .unwrap()
        .iter()
        .map(|row| {
            let text = row["encoded"].as_str().unwrap();
            let state: StateV3 = serde_json::from_str(text).unwrap();
            assert_eq!(encoded(&state).unwrap(), text.as_bytes());
            assert_eq!(state.id().unwrap(), id(&row["id"]));
            state
        })
        .collect();
    let [genesis, released, skipped] = states.as_slice() else {
        panic!("three states");
    };
    let mismatch = Err(ContractError("data-binding-mismatch"));
    genesis
        .check_child(released, Some(released.snapshot))
        .unwrap();
    genesis.check_child(skipped, None).unwrap();
    assert_eq!((skipped.sequence, skipped.snapshot), (1, NO_SNAPSHOT));
    // Each child under the other rule, or under another root, is refused.
    assert_eq!(genesis.check_child(released, None), mismatch);
    assert_eq!(
        genesis.check_child(skipped, Some(released.snapshot)),
        mismatch
    );
    assert_eq!(genesis.check_child(released, Some([9; 32])), mismatch);
    assert_eq!(
        genesis.check_child(released, Some(NO_SNAPSHOT)),
        Err(ContractError("data-binding-missing"))
    );
    for row in file["contexts"].as_array().unwrap() {
        let text = row["encoded"].as_str().unwrap();
        let end = text.rfind(",\"expires_at\"").unwrap();
        let ours = format!("{},\"corrects\":null{}", &text[..end], &text[end..]);
        let context: ContextV3 = serde_json::from_str(&ours).unwrap();
        assert_eq!(encoded(&context).unwrap(), ours.as_bytes());
        let mut hash = Sha256::new();
        hash.update(b"aggregation-context-v3\0");
        hash.update(text);
        assert_eq!(Id::from(hash.finalize()), id(&row["id"]));
    }
}

/// The two published names of one schema stay in step only for canonical bytes.
#[test]
fn v3_schema_or_dag_that_is_not_canonical_json_is_refused() {
    let vector = vector();
    let text = |name: &str| vector[name].as_str().unwrap().to_string();
    let (schema, dag) = (text("schema_json"), text("dag_json"));
    let admit = |schema: &str, dag: &str| {
        FixedDataBinding::admit(schema.as_bytes(), dag.as_bytes(), [1; 32]).map(|_| ())
    };
    admit(&schema, &dag).unwrap();
    let repeated = schema.replacen('{', "{\"version\":\"raw-row-1\",", 1);
    let reordered = "{\"b\":1,\"a\":2}";
    let escaped = schema.replacen("cm", "\\u0063m", 1);
    let foreign = schema.replacen("cm", "\u{e9}", 1);
    for changed in [
        format!("{schema} "),
        schema.replacen(':', ": ", 1),
        schema[1..].to_string(),
        repeated,
        reordered.into(),
        escaped,
        foreign,
    ] {
        assert_ne!(changed, schema);
        let refused = Err(ContractError("data-binding-encoding"));
        assert_eq!(admit(&changed, &dag), refused, "{changed}");
        assert_eq!(admit(&schema, &changed), refused, "{changed}");
    }
}

#[test]
fn v3_every_substituted_field_changes_the_identity_or_is_refused() {
    let vector = vector();
    let base = serde_json::to_value(context("correcting")).unwrap();
    let mut seen = vec![decoded_id(&base).unwrap()];
    let mut fields = std::collections::BTreeSet::new();
    for row in vector["substitutions"].as_array().unwrap() {
        let path = row["path"].as_str().unwrap();
        fields.insert(path);
        let mut changed = base.clone();
        let target = changed
            .pointer_mut(&format!("/{}", path.replace('.', "/")))
            .unwrap();
        assert_ne!(*target, row["value"], "{path}");
        *target = row["value"].clone();
        match (decoded_id(&changed), row.get("code")) {
            (Ok(actual), None) => {
                assert_eq!(actual, id(&row["id"]), "{path}");
                assert!(!seen.contains(&actual), "{path}");
                // The circuit takes the first 31 bytes; they must differ too.
                assert!(seen.iter().all(|other| other[..31] != actual[..31]));
                seen.push(actual);
            }
            (Err(code), Some(expected)) => assert_eq!(code, expected.as_str().unwrap(), "{path}"),
            (actual, expected) => panic!("{path}: {actual:?}, expected {expected:?}"),
        }
    }
    // Every field of both structures is substituted (`parent` through its own fields).
    let mut all: std::collections::BTreeSet<String> = base
        .as_object()
        .unwrap()
        .keys()
        .filter(|key| *key != "parent")
        .cloned()
        .collect();
    let parent = base["parent"].as_object().unwrap();
    all.extend(parent.keys().map(|key| format!("parent.{key}")));
    assert_eq!(all, fields.into_iter().map(String::from).collect());
}

#[test]
fn v3_data_binding_refuses_changed_genesis_and_replayed_declarations() {
    let mismatch = Err(ContractError("data-binding-mismatch"));
    let (binding, second) = (genesis_binding(), context("second"));
    let current = declarations("second");
    for changed in [
        FixedDataBinding {
            schema: [9; 32],
            ..binding
        },
        FixedDataBinding {
            preprocessing: [9; 32],
            ..binding
        },
        FixedDataBinding {
            policy: [9; 32],
            ..binding
        },
    ] {
        assert_eq!(
            second.verify_data_binding(&changed, &current, &[]),
            mismatch
        );
    }
    // Declarations of the previous round, as signed and with the scope rewritten.
    let mut replayed = declarations("genesis");
    assert_eq!(
        second.verify_data_binding(&binding, &replayed, &[]),
        mismatch
    );
    for declaration in &mut replayed {
        declaration.scope = current[0].scope;
    }
    assert_eq!(
        second.verify_data_binding(&binding, &replayed, &[]),
        mismatch
    );
    // One stale commitment is enough.
    let mut stale = current;
    stale[2].commitment = replayed[2].commitment;
    assert_eq!(second.verify_data_binding(&binding, &stale, &[]), mismatch);
    assert_eq!(
        second.verify_data_binding(&binding, &current[..2], &[]),
        Err(ContractError("data-binding-roster-encoding"))
    );
    assert_eq!(
        second.verify_data_binding(&binding, &current, &[current[1].commitment]),
        Err(ContractError("unsalted-partition-digest"))
    );
}

#[test]
fn v3_correction_is_a_successor_and_never_a_rollback() {
    let lineage = Err(ContractError("supersedes-lineage-mismatch"));
    let correcting = context("correcting");
    // It corrects round 0 but continues from the head: the sequence still advances.
    assert_eq!(correcting.corrects, context("second").parent_release);
    assert_eq!(correcting.child(8).unwrap().sequence, 3);
    // Released, skipped, then correcting: the ledger requires `supersedes` after a skip, and
    // the retry still names the released round. One ID cannot be both.
    let retry = context("correcting-after-skip");
    assert_eq!(
        retry.parent,
        context("second").parent.skipped_child().unwrap()
    );
    assert_eq!(retry.supersedes, retry.parent_release);
    assert_eq!(retry.corrects, context("second").parent_release);
    let mut same = retry.clone();
    same.corrects = same.supersedes;
    assert_eq!(same.validate(profile()), lineage);
    let mut genesis = context("genesis");
    genesis.corrects = Some([31; 32]);
    assert_eq!(genesis.validate(profile()), lineage);
}

#[test]
fn v3_and_v2_objects_are_refused_across_versions() {
    let state = State::new(8);
    let v2 = context_v2(
        state,
        [[11; 32], [12; 32], [13; 32]],
        [14; 32],
        [15; 32],
        [16; 32],
    );
    let v3 = context("genesis");
    let (v2_json, v3_json) = (
        serde_json::to_value(&v2).unwrap(),
        serde_json::to_value(&v3).unwrap(),
    );
    for version in [2, 3] {
        let (mut old, mut new) = (v2_json.clone(), v3_json.clone());
        for value in [&mut old, &mut new] {
            value["version"] = version.into();
            value["parent"]["version"] = version.into();
        }
        assert!(serde_json::from_value::<ContextV3>(old.clone()).is_err());
        assert!(serde_json::from_value::<StateV3>(old["parent"].clone()).is_err());
        assert!(serde_json::from_value::<Context>(new.clone()).is_err());
        assert!(serde_json::from_value::<State>(new["parent"].clone()).is_err());
        assert_eq!(
            Profile::pilot_a1()
                .unwrap()
                .context_from_json(&serde_json::to_vec(&new).unwrap()),
            Err(ContractError("unsupported-profile"))
        );
    }
    // The pinned pilot profile names relation v2, so it is never a v3 profile.
    let mut pinned = v3;
    pinned.profile_digest = Profile::pinned_digest();
    assert_eq!(
        pinned.id(Profile::pinned_digest()),
        Err(ContractError("unsupported-profile"))
    );
}

#[test]
fn v3_keys_and_proofs_do_not_cross_versions_rounds_or_fields() {
    let temp = Directory::new();
    let dir = temp.0.as_path();
    let (relation_v2, relation_v3) = (
        Parameters::relation_id().unwrap(),
        candidate_relation_id().unwrap(),
    );
    // Research keys in a temporary directory; nothing is registered in the repository.
    let old = setup_epoch(dir, Profile::pinned_digest(), relation_v2, 3).unwrap();
    let new = setup_epoch(dir, profile(), relation_v3, FIRST_V3_KEY_EPOCH).unwrap();
    let key = |record: &KeyRecord| -> Id { id(&Value::from(record.key_id.clone())) };
    let registry = KeyRegistry::load(dir).unwrap();
    let resolve = |key, relation, epoch| registry.resolve(dir, key, relation, epoch).map(|_| ());
    resolve(key(&old), relation_v2, 3).unwrap();
    resolve(key(&new), relation_v3, 5).unwrap();
    for (key, relation, epoch) in [
        (key(&old), relation_v3, 5),
        (key(&old), relation_v3, 3),
        (key(&old), relation_v2, 5),
        (key(&new), relation_v2, 3),
        (key(&new), relation_v2, 5),
        (key(&new), relation_v3, 3),
    ] {
        assert_eq!(
            resolve(key, relation, epoch),
            Err(ContractError("key-epoch-mismatch"))
        );
    }

    let load = |record: &KeyRecord| {
        Parameters::load(&dir.join(record.proving_key.as_ref().unwrap()))
            .unwrap()
            .0
    };
    let (parameters_v2, parameters_v3) = (load(&old), load(&new));
    let mut context = context("correcting");
    context.proof_key = key(&new);
    let w = context.parent.model;
    let statement = context.id(profile()).unwrap();
    let witness = Witness::new(16, 16);
    let proof = prove(&parameters_v3, statement, w, &witness);
    assert!(verifies(&parameters_v3, statement, w, &proof));
    assert!(!verifies(&parameters_v2, statement, w, &proof));

    // Data identities, lineage, correction and replay in another round or session.
    type Change = fn(&mut ContextV3);
    let changes: [(&str, Change); 9] = [
        ("schema", |c| c.parent.schema = [9; 32]),
        ("preprocessing", |c| c.parent.preprocessing = [9; 32]),
        ("policy", |c| c.parent.policy = [9; 32]),
        ("snapshot lineage", |c| c.parent.snapshot = [9; 32]),
        ("client snapshot root", |c| c.client_snapshot_root = [9; 32]),
        ("corrects", |c| c.corrects = None),
        ("session", |c| c.session = [9; 32]),
        ("next round", |c| {
            c.round += 1;
            c.parent.sequence += 1;
        }),
        ("key epoch", |c| c.key_epoch += 1),
    ];
    for (name, change) in changes {
        let mut changed = context.clone();
        change(&mut changed);
        let changed = changed.id(profile()).unwrap();
        assert!(!verifies(&parameters_v3, changed, w, &proof), "{name}");
    }

    // The same round data under v2 has another identity, and proofs do not carry over.
    let mut parent = State::new(w);
    parent.sequence = context.round;
    let mut v2 = context_v2(
        parent,
        context.recipients,
        context.issuer,
        context.authority,
        parameters_v3.key_id,
    );
    v2.session = context.session;
    v2.parent_release = context.parent_release;
    let v2_statement = v2.id().unwrap();
    assert!(!verifies(&parameters_v3, v2_statement, w, &proof));
    let v2_proof = prove(&parameters_v3, v2_statement, w, &witness);
    assert!(verifies(&parameters_v3, v2_statement, w, &v2_proof));
    assert!(!verifies(&parameters_v3, statement, w, &v2_proof));

    // A v3 key file never serves a v2 context.
    let file = Verifier::load(&dir.join(&new.verifying_key)).unwrap();
    let real = parameters_v3.prove(&v2, &witness).unwrap();
    let contribution = Contribution {
        context: v2_statement,
        credential: Credential {
            serial: context.clients[0],
            entity: [0; 32],
            public_key: [0; 32],
            first_round: 0,
            last_round: 0,
            signature: Vec::new(),
        },
        weight: 1,
        output: real.output,
        coefficient: Vec::new(),
        data: real.data,
        child_state: [0; 32],
        proof: real.proof,
        signature: Vec::new(),
    };
    assert!(parameters_v3.verify(&v2, &contribution).unwrap());
    assert_eq!(
        file.verify(&v2, &contribution),
        Err(ContractError("key-epoch-mismatch"))
    );
}
