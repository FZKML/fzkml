//! Protocol compatibility matrix (`specs/compatibility-matrix-v1.json`,
//! `docs/COMPATIBILITY-MATRIX.md`). Every supported combination accepts genuine frozen
//! evidence; every other one is refused at the stated boundary with the stated code.
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    Context, Contribution, Envelope, KeyRecord, KeyRegistry, KeyStatus, PILOT_A1, Parameters,
    Profile, Receipt, TrustAnchors, Verifier, hex, unhex, verify_chain, verify_envelope,
    verify_receipt,
};
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

const ACCEPT: &str = "accept";
const UNDECODABLE: &str = "receipt-encoding";

fn specs() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../specs")
}
fn read(path: impl AsRef<Path>) -> Vec<u8> {
    std::fs::read(specs().join(path)).unwrap()
}
fn value(path: impl AsRef<Path>) -> Value {
    serde_json::from_slice(&read(path)).unwrap()
}
fn matrix() -> Value {
    value("compatibility-matrix-v1.json")
}
fn rows(matrix: &Value, name: &str) -> Vec<Value> {
    matrix[name].as_array().unwrap().clone()
}
fn outcome<T>(result: Result<T, ContractError>) -> &'static str {
    match result {
        Ok(_) => ACCEPT,
        Err(ContractError(code)) => code,
    }
}
fn bytes(value: &impl serde::Serialize) -> Vec<u8> {
    serde_json::to_vec(value).unwrap()
}

fn receipt_value(epoch: u32, round: usize) -> Value {
    value(format!(
        "vectors/receipts-v2/key-epoch-{epoch}/receipt-{round}.json"
    ))
}
fn anchors_value(epoch: u32) -> Value {
    value(format!(
        "vectors/receipts-v2/key-epoch-{epoch}/anchors.json"
    ))
}
/// What `fzkml-verify receipt` does with one receipt file and trusted anchors.
fn receipt_outcome(receipt: &[u8], anchors: &TrustAnchors) -> &'static str {
    match serde_json::from_slice::<Receipt>(receipt) {
        Ok(receipt) => outcome(verify_receipt(&receipt, anchors)),
        Err(_) => UNDECODABLE,
    }
}

/// A key directory with the frozen v2 keys of epochs 3 and 4 and the v1 key of epoch 1.
struct Keys(PathBuf);
impl Keys {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("fzkml-matrix-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let v1 = read("vectors/historical-v1/keys/verifying-e1-1608fdf7e15b6cc6.key");
        let files = [3, 4]
            .map(|epoch| unhex(receipt_value(epoch, 0)["verifying_key"].as_str().unwrap()).unwrap())
            .into_iter()
            .chain([v1]);
        let mut registry = KeyRegistry::empty();
        for file in files {
            let header = Verifier::from_bytes(&file).unwrap().header;
            let name = format!("verifying-e{}.key", header.key_epoch);
            std::fs::write(dir.join(&name), &file).unwrap();
            registry.keys.push(KeyRecord {
                key_id: hex(&header.key_id),
                parameters_id: hex(&[0; 32]),
                relation_id: hex(&header.relation_id),
                key_epoch: header.key_epoch,
                status: KeyStatus::Active,
                backend: header.backend,
                verifying_key: name,
                proving_key: None,
                setup_record: "not-kept.json".into(),
                setup_record_sha256: hex(&[0; 32]),
            });
        }
        registry.save(&dir).unwrap();
        Self(dir)
    }
    fn id(&self, name: &str) -> String {
        let index = ["epoch-3", "epoch-4", "historical-1"]
            .iter()
            .position(|n| *n == name)
            .unwrap();
        KeyRegistry::load(&self.0).unwrap().keys[index]
            .key_id
            .clone()
    }
}
impl Drop for Keys {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn round_file(context: &Value) -> Value {
    json!({"round_version": 1, "key_epoch": context["key_epoch"], "context": context})
}
fn envelope(context: &Context, contribution: Contribution) -> Value {
    let profile = Profile::pilot_a1().unwrap();
    let envelope = Envelope::new(&profile, context.key_epoch, context, contribution).unwrap();
    serde_json::to_value(envelope).unwrap()
}

/// Applies the row's `set`: `{"id": hex}` is a byte array, `{"copy": pointer}` a value of
/// the same document, `{"context": pointer}` one of the round's context, `{"key": name}`
/// a registered key ID and `{"remove": true}` deletes the field.
fn edited(document: &Value, row: &Value, context: &Value, keys: Option<&Keys>) -> Value {
    fn resolve(v: &Value, document: &Value, context: &Value, keys: Option<&Keys>) -> Value {
        if let Some(id) = v.get("id") {
            return json!(unhex(id.as_str().unwrap()).unwrap());
        }
        let pointer = |name: &str| v.get(name).and_then(Value::as_str);
        if let Some(from) = pointer("copy") {
            return document.pointer(from).unwrap().clone();
        }
        if let Some(from) = pointer("context") {
            return context.pointer(from).unwrap().clone();
        }
        if let Some(name) = pointer("key") {
            return keys.unwrap().id(name).into();
        }
        match v.as_array() {
            Some(items) => items
                .iter()
                .map(|v| resolve(v, document, context, keys))
                .collect(),
            None => v.clone(),
        }
    }
    let mut out = document.clone();
    for (pointer, new) in row["set"].as_object().unwrap() {
        let (parent, field) = pointer.rsplit_once('/').unwrap();
        let removed = new.get("remove").is_some();
        let new = resolve(new, document, context, keys);
        match out.pointer_mut(parent).unwrap() {
            Value::Object(object) if removed => {
                object.remove(field).unwrap();
            }
            Value::Object(object) => {
                object.insert(field.into(), new);
            }
            other => other[field.parse::<usize>().unwrap()] = new,
        }
    }
    assert_ne!(&out, document, "{row}");
    out
}

#[test]
fn every_code_is_registered_and_every_axis_has_both_kinds_of_case() {
    let matrix = matrix();
    let registry = value("rejection-codes-v1.json");
    let registered: BTreeSet<_> = registry["codes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["code"].as_str().unwrap())
        .collect();
    let mut refused = BTreeSet::new();
    let (context, others) = (
        rows(&matrix, "context_rows"),
        ["envelope_rows", "receipt_rows", "anchor_rows"].map(|name| rows(&matrix, name)),
    );
    for row in context.iter().chain(others.iter().flatten()) {
        let codes: Vec<_> = ["context", "profile", "contribution", "receipt", "code"]
            .iter()
            .filter_map(|name| row.get(*name).and_then(Value::as_str))
            .filter(|code| *code != ACCEPT)
            .collect();
        assert!(!codes.is_empty(), "{row}");
        for code in codes {
            assert!(registered.contains(code), "{code}");
        }
        refused.insert(row["axis"].as_str().unwrap());
    }
    let axes = matrix["axes"].as_object().unwrap();
    assert_eq!(
        refused,
        axes.keys().map(String::as_str).collect::<BTreeSet<_>>()
    );
    for (axis, entry) in axes {
        for kind in ["supported", "refused"] {
            assert!(!entry[kind].as_array().unwrap().is_empty(), "{axis} {kind}");
        }
    }
    // The supported values are the ones this build uses.
    let first = |axis: &str| axes[axis]["supported"][0].as_str().unwrap();
    assert_eq!(
        first("relation-id"),
        hex(&Parameters::relation_id().unwrap())
    );
    assert_eq!(first("profile-digest"), hex(&Profile::pinned_digest()));
}

/// Proof-parameter epochs 3 and 4 times two authority keys: each receipt and each of its
/// three contributions verifies, and only under the anchors and key of its own epoch.
#[test]
fn every_supported_combination_accepts_genuine_evidence() {
    let keys = Keys::new("supported");
    let mut accepted = 0;
    for epoch in [3u32, 4] {
        let receipts: [Receipt; 2] =
            [0, 1].map(|round| serde_json::from_value(receipt_value(epoch, round)).unwrap());
        assert_ne!(
            receipts[0].certificate.authority,
            receipts[1].certificate.authority
        );
        for receipt in &receipts {
            for anchors_epoch in [3, 4] {
                let anchors = serde_json::from_value(anchors_value(anchors_epoch)).unwrap();
                let expected = if anchors_epoch == epoch {
                    ACCEPT
                } else {
                    "wrong-verifying-key"
                };
                assert_eq!(outcome(verify_receipt(receipt, &anchors)), expected);
            }
            let round = round_file(&serde_json::to_value(&receipt.context).unwrap());
            for contribution in &receipt.accepted {
                let envelope = envelope(&receipt.context, contribution.clone());
                let result = verify_envelope(
                    PILOT_A1.as_bytes(),
                    &keys.0,
                    &bytes(&round),
                    &bytes(&envelope),
                )
                .unwrap();
                assert_eq!(result.key_epoch, epoch);
                accepted += 1;
            }
        }
        let anchors = serde_json::from_value(anchors_value(epoch)).unwrap();
        verify_chain(&receipts[0], &receipts[1], &anchors).unwrap();
    }
    assert_eq!(accepted, 12);
}

#[test]
fn every_changed_context_is_refused_at_its_boundary() {
    let keys = Keys::new("context");
    let receipt = receipt_value(3, 0);
    let anchors: TrustAnchors = serde_json::from_value(anchors_value(3)).unwrap();
    let genuine: Receipt = serde_json::from_value(receipt.clone()).unwrap();
    let envelope = bytes(&envelope(&genuine.context, genuine.accepted[0].clone()));
    let base = &receipt["context"];
    let profile = Profile::pilot_a1().unwrap();
    let outcomes = |context: &Value| {
        // The round file keeps its own copy of the epoch, as a relabelled context would.
        let mut round = round_file(base);
        round["context"] = context.clone();
        let mut changed = receipt.clone();
        changed["context"] = context.clone();
        json!({
            "context": serde_json::from_value::<Context>(context.clone())
                .ok()
                .map(|context| outcome(context.validate())),
            "profile": outcome(profile.context_from_json(&bytes(context))),
            "contribution":
                outcome(verify_envelope(PILOT_A1.as_bytes(), &keys.0, &bytes(&round), &envelope)),
            "receipt": receipt_outcome(&bytes(&changed), &anchors),
        })
    };
    // Control: the unchanged context passes all four.
    let all =
        json!({"context": ACCEPT, "profile": ACCEPT, "contribution": ACCEPT, "receipt": ACCEPT});
    assert_eq!(outcomes(base), all);
    let mut wrong = Vec::new();
    for row in rows(&matrix(), "context_rows") {
        let found = outcomes(&edited(base, &row, base, None));
        for (boundary, code) in found.as_object().unwrap() {
            if &row[boundary] != code {
                wrong.push(format!("{} {boundary}: {code}", row));
            }
        }
        assert_ne!(row["contribution"], ACCEPT);
        assert_ne!(row["receipt"], ACCEPT);
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

/// Context version, state version, profile, relation and key epoch in every combination
/// of known values: only v2 with an epoch from 3 passes, and the first wrong field in the
/// documented order names the refusal.
#[test]
fn full_product_of_versions_identities_and_epochs_has_one_supported_family() {
    let matrix = matrix();
    let order: Vec<_> = rows(&matrix, "context_order");
    let v1 = &matrix["historical"]["relation-v1"];
    let id =
        |text: &Value| -> [u8; 32] { unhex(text.as_str().unwrap()).unwrap().try_into().unwrap() };
    let base: Context = serde_json::from_value(receipt_value(3, 0)["context"].clone()).unwrap();
    let relations = [base.relation_id, id(&v1["relation_id"]), [0x77; 32]];
    let profiles = [base.profile_digest, id(&v1["profile_sha256"]), [0x77; 32]];
    let (mut accepted, mut cases) = (Vec::new(), 0);
    for version in 0..=4 {
        for state in 0..=4 {
            for profile in profiles {
                for relation in relations {
                    for epoch in (0..=6).chain([u32::MAX]) {
                        let mut context = base.clone();
                        context.version = version;
                        context.parent.version = state;
                        context.profile_digest = profile;
                        context.relation_id = relation;
                        context.key_epoch = epoch;
                        let right = [
                            version == 2,
                            state == 2,
                            profile == profiles[0],
                            relation == relations[0],
                            epoch >= 3,
                        ];
                        let expected = right
                            .iter()
                            .position(|ok| !ok)
                            .map_or(ACCEPT, |i| order[i].as_str().unwrap());
                        assert_eq!(outcome(context.validate()), expected);
                        assert_eq!(outcome(context.id()), expected);
                        if expected == ACCEPT {
                            accepted.push(epoch);
                        }
                        cases += 1;
                    }
                }
            }
        }
    }
    assert_eq!(cases, 5 * 5 * 3 * 3 * 8);
    assert_eq!(accepted, [3, 4, 5, 6, u32::MAX]);
}

/// An epoch above 4 is a valid number but no registered key has it. Every key against
/// every relation and epoch: only the key's own pair resolves.
#[test]
fn a_key_resolves_only_for_its_own_relation_and_epoch() {
    let keys = Keys::new("resolve");
    let mut registry = KeyRegistry::load(&keys.0).unwrap();
    let [v2, v1] = [Parameters::relation_id(), Parameters::relation_v1_id()].map(Result::unwrap);
    let id = |name| -> [u8; 32] { unhex(&keys.id(name)).unwrap().try_into().unwrap() };
    let own = [
        ("epoch-3", v2, 3),
        ("epoch-4", v2, 4),
        ("historical-1", v1, 1),
    ];
    let mut resolved = 0;
    for (name, own_relation, own_epoch) in own {
        for relation in [v2, v1, [0x77; 32]] {
            for epoch in 0..=6 {
                let expected = if (relation, epoch) == (own_relation, own_epoch) {
                    resolved += 1;
                    ACCEPT
                } else {
                    "key-epoch-mismatch"
                };
                assert_eq!(
                    outcome(registry.resolve(&keys.0, id(name), relation, epoch)),
                    expected
                );
            }
        }
    }
    assert_eq!(resolved, 3);
    assert_eq!(
        outcome(registry.resolve(&keys.0, [0x77; 32], v2, 3)),
        "unknown-proof-key"
    );
    registry.revoke(id("epoch-3")).unwrap();
    assert_eq!(
        outcome(registry.resolve(&keys.0, id("epoch-3"), v2, 3)),
        "revoked-proof-key"
    );
    assert_eq!(
        outcome(registry.resolve(&keys.0, id("epoch-4"), v2, 4)),
        ACCEPT
    );
}

#[test]
fn every_changed_envelope_receipt_and_anchor_is_refused() {
    let keys = Keys::new("others");
    let matrix = matrix();
    let receipts = [0, 1].map(|round| receipt_value(3, round));
    let anchors = anchors_value(3);
    let context = &receipts[0]["context"];
    let genuine: Receipt = serde_json::from_value(receipts[0].clone()).unwrap();
    let original = envelope(&genuine.context, genuine.accepted[0].clone());
    let round = bytes(&round_file(context));
    let verify = |envelope: &[u8]| {
        outcome(verify_envelope(
            PILOT_A1.as_bytes(),
            &keys.0,
            &round,
            envelope,
        ))
    };
    assert_eq!(verify(&bytes(&original)), ACCEPT);
    let mut wrong = Vec::new();
    let mut compare = |row: &Value, found: &str| {
        if row["code"] != found {
            wrong.push(format!("{row}: {found}"));
        }
    };
    for row in rows(&matrix, "envelope_rows") {
        compare(
            &row,
            verify(&bytes(&edited(&original, &row, context, Some(&keys)))),
        );
    }
    let trusted: TrustAnchors = serde_json::from_value(anchors.clone()).unwrap();
    let index = |row: &Value| row["receipt"].as_u64().unwrap() as usize;
    for row in rows(&matrix, "receipt_rows") {
        let changed = edited(&receipts[index(&row)], &row, context, None);
        compare(&row, receipt_outcome(&bytes(&changed), &trusted));
    }
    for row in rows(&matrix, "anchor_rows") {
        let changed = serde_json::from_value(edited(&anchors, &row, context, None)).unwrap();
        compare(
            &row,
            receipt_outcome(&bytes(&receipts[index(&row)]), &changed),
        );
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));

    // Encodings that a JSON value cannot express: a repeated field and trailing bytes.
    let text = String::from_utf8(bytes(&original)).unwrap();
    let repeated = text.replacen('{', "{\"envelope_version\":1,", 1);
    assert_eq!(verify(repeated.as_bytes()), "envelope-encoding");
    assert_eq!(
        verify(format!("{text}{{}}").as_bytes()),
        "envelope-trailing-bytes"
    );
    let text = String::from_utf8(bytes(&receipts[0])).unwrap();
    let repeated = text.replacen('{', "{\"version\":\"fzkml-receipt-v1\",", 1);
    for changed in [repeated, format!("{text}{{}}")] {
        assert_eq!(receipt_outcome(changed.as_bytes(), &trusted), UNDECODABLE);
    }
}

/// Genuine relation v1 evidence, accepted by the build at `verifier_commit`
/// (`scripts/check_historical_verifier.py`), is refused by this one as it stands and when
/// it is relabelled as v2.
#[test]
fn genuine_v1_evidence_is_refused_even_when_relabelled() {
    let old = |name: &str| read(format!("vectors/historical-v1/{name}"));
    let parse = |name: &str| value(format!("vectors/historical-v1/{name}"));
    let keys = Keys::new("historical");
    let old_keys = specs().join("vectors/historical-v1/keys");
    let genuine: Receipt = serde_json::from_value(receipt_value(3, 0)).unwrap();
    let (round, envelope_v2) = (
        bytes(&round_file(
            &serde_json::to_value(&genuine.context).unwrap(),
        )),
        envelope(&genuine.context, genuine.accepted[0].clone()),
    );
    // As it stands: with its own profile, and with the v2 profile.
    for profile in [old("profile.json"), PILOT_A1.into()] {
        for (round, keys) in [(old("round.json"), &old_keys), (round.clone(), &keys.0)] {
            assert_eq!(
                outcome(verify_envelope(
                    &profile,
                    keys,
                    &round,
                    &old("envelope.json")
                )),
                "unsupported-profile"
            );
        }
    }
    let anchors: TrustAnchors = serde_json::from_value(parse("receipts/anchors.json")).unwrap();
    for name in ["receipts/receipt-0.json", "receipts/receipt-1.json"] {
        assert_eq!(receipt_outcome(&old(name), &anchors), UNDECODABLE);
    }

    // The v1 proof in a v2 envelope. First only the claims are relabelled, then also the
    // context ID inside the contribution: its signature covers the v1 context.
    let v1 = parse("envelope.json")["contribution"].clone();
    let verify = |envelope: &Value| {
        outcome(verify_envelope(
            PILOT_A1.as_bytes(),
            &keys.0,
            &round,
            &bytes(envelope),
        ))
    };
    let mut relabelled = envelope_v2.clone();
    relabelled["contribution"] = v1.clone();
    assert_eq!(verify(&relabelled), "envelope-context-mismatch");
    relabelled["contribution"]["context"] = envelope_v2["contribution"]["context"].clone();
    assert_eq!(verify(&relabelled), "authentication-failed");

    // The v1 key under a v2 round, by its true name and under a forged v2 header.
    let mut claimed = envelope_v2.clone();
    claimed["proof_key"] = keys.id("historical-1").into();
    assert_eq!(verify(&claimed), "key-epoch-mismatch");
    let file = old("keys/verifying-e1-1608fdf7e15b6cc6.key");
    let key = Verifier::from_bytes(&file).unwrap();
    let v1_relation = Parameters::relation_v1_id().unwrap();
    assert_eq!(key.header.relation_id, v1_relation);
    let mut forged = file.clone();
    let at = file.windows(32).position(|w| w == v1_relation).unwrap();
    forged[at..at + 32].copy_from_slice(&Parameters::relation_id().unwrap());
    forged[at + 32..at + 36].copy_from_slice(&3u32.to_le_bytes());
    let forged = Verifier::from_bytes(&forged).unwrap();
    // Even then the v1 proof does not prove a v2 context: the context is a public input.
    let mut context = genuine.context.clone();
    context.proof_key = forged.key_id();
    let mut contribution: Contribution = serde_json::from_value(v1).unwrap();
    contribution.context = context.id().unwrap();
    assert_eq!(forged.verify(&context, &contribution), Ok(false));
}
