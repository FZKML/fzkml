//! OS-02 cross-process checks of `fzkml-verify contribution` against the checked-in
//! pilot-a1 vectors (`specs/vectors/pilot-a1`). Proofs are randomized, so vectors are
//! regenerated only on purpose:
//! `FZKML_WRITE_VECTORS=1 cargo test --release --locked -p fzkml-core --test verify_cli
//!  -- --ignored generate_pilot_a1_vectors`.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, Envelope, FIRST_V2_KEY_EPOCH, KeyRegistry,
    PILOT_A1, Parameters, Profile, RecipientEncryptionKey, State, Witness, hex, setup_epoch,
};
use rand::rngs::OsRng;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::process::Command;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}
fn vectors() -> PathBuf {
    root().join("specs/vectors/pilot-a1")
}
fn manifest() -> Value {
    serde_json::from_slice(&std::fs::read(vectors().join("manifest.json")).unwrap()).unwrap()
}
fn verify(envelope: &Path) -> (Option<i32>, Vec<u8>) {
    verify_round(&vectors().join("round.json"), envelope)
}
fn verify_round(round: &Path, envelope: &Path) -> (Option<i32>, Vec<u8>) {
    let out = Command::new(env!("CARGO_BIN_EXE_fzkml-verify"))
        .arg("contribution")
        .arg("--profile")
        .arg(root().join("specs/profiles/pilot-a1.json"))
        .arg("--keys")
        .arg(vectors().join("keys"))
        .arg("--round")
        .arg(round)
        .arg("--envelope")
        .arg(envelope)
        .output()
        .unwrap();
    (out.status.code(), out.stdout)
}
fn rejected(name: &str) -> String {
    let (code, stdout) = verify(&vectors().join(name).join("envelope.json"));
    assert_eq!(
        code,
        Some(3),
        "{name}: {}",
        String::from_utf8_lossy(&stdout)
    );
    let value: Value = serde_json::from_slice(&stdout).unwrap();
    assert_eq!(value["accepted"], false);
    value["code"].as_str().unwrap().to_owned()
}
fn expected(name: &str) -> String {
    manifest()["vectors"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["name"] == name)
        .unwrap()["expected_code"]
        .as_str()
        .unwrap()
        .to_owned()
}
fn registered(code: &str) -> bool {
    let registry: Value = serde_json::from_slice(
        &std::fs::read(root().join("specs/rejection-codes-v1.json")).unwrap(),
    )
    .unwrap();
    registry["codes"]
        .as_array()
        .unwrap()
        .iter()
        .any(|c| c["code"] == code)
}
fn check_negative(name: &str, code: &str) {
    assert_eq!(expected(name), code);
    assert!(registered(code), "{code} is not in the registry");
    assert_eq!(rejected(name), code);
}

#[test]
fn envelope_positive_001_verifies_in_fresh_process() {
    let path = vectors().join("positive-001/envelope.json");
    let (code, first) = verify(&path);
    assert_eq!(code, Some(0), "{}", String::from_utf8_lossy(&first));
    let value: Value = serde_json::from_slice(&first).unwrap();
    assert_eq!(value["accepted"], true);
    // Restart: the verifier holds no state; a second run gives identical bytes.
    let (code, second) = verify(&path);
    assert_eq!((code, &second), (Some(0), &first));
}

#[test]
fn envelope_wrong_key_returns_wrong_key_code() {
    check_negative("wrong-key-001", "key-epoch-mismatch");
    check_negative("wrong-key-002", "unknown-proof-key");
}

#[test]
fn envelope_wrong_parent_returns_stale_parent() {
    check_negative("wrong-parent-001", "stale-parent");
}

#[test]
fn envelope_wrong_profile_returns_unsupported_profile() {
    check_negative("wrong-profile-001", "unsupported-profile");
}

#[test]
fn envelope_unknown_version_rejected() {
    check_negative("unknown-version-001", "envelope-version");
}

#[test]
fn envelope_trailing_bytes_rejected() {
    check_negative("trailing-bytes-001", "envelope-trailing-bytes");
}

#[test]
fn envelope_oversized_rejected() {
    // Synthesized: 65,537 bytes of a valid envelope padded with JSON whitespace.
    let directory = tempdir();
    let mut bytes = std::fs::read(vectors().join("positive-001/envelope.json")).unwrap();
    bytes.resize(65_537, b' ');
    let path = directory.join("oversized.json");
    std::fs::write(&path, &bytes).unwrap();
    let (code, stdout) = verify(&path);
    assert_eq!(code, Some(3));
    let value: Value = serde_json::from_slice(&stdout).unwrap();
    assert_eq!(value["code"], "envelope-oversized");
    bytes.truncate(65_536);
    std::fs::write(&path, &bytes).unwrap();
    assert_eq!(verify(&path).0, Some(0), "65,536 bytes is within the bound");
    std::fs::remove_dir_all(directory).unwrap();
}

/// An edit of the positive envelope's parsed form, its name and the expected code.
type Edit = (&'static str, Box<dyn FnOnce(&mut Value)>, &'static str);

/// Runs the verifier on synthesized envelope bytes; returns the exit code and the code.
fn verdict(directory: &Path, name: &str, bytes: &[u8]) -> (Option<i32>, String) {
    let path = directory.join(format!("{name}.json"));
    std::fs::write(&path, bytes).unwrap();
    let (code, stdout) = verify(&path);
    let value: Value = serde_json::from_slice(&stdout)
        .unwrap_or_else(|_| panic!("{name}: {}", String::from_utf8_lossy(&stdout)));
    (
        code,
        value["code"].as_str().unwrap_or("accepted").to_owned(),
    )
}

/// The positive envelope with `edit` applied to its parsed form, re-encoded compactly.
fn edited(edit: impl FnOnce(&mut Value)) -> Vec<u8> {
    let mut value: Value = serde_json::from_slice(
        &std::fs::read(vectors().join("positive-001/envelope.json")).unwrap(),
    )
    .unwrap();
    edit(&mut value);
    serde_json::to_vec(&value).unwrap()
}

/// The positive envelope's compact text with `field` written a second time, before
/// (`first`) or after the original, carrying `json`.
fn repeated(path: &[&str], field: &str, json: &str, first: bool) -> Vec<u8> {
    repeat_key(
        String::from_utf8(edited(|_| {})).unwrap(),
        path,
        field,
        json,
        first,
    )
}

/// Compact JSON `text` with `field` written a second time in the object along `path`.
fn repeat_key(mut text: String, path: &[&str], field: &str, json: &str, first: bool) -> Vec<u8> {
    // Locate the object that holds `field`: the n-th '{' along `path`.
    let mut at = 0;
    for key in path {
        at += text[at..].find(&format!("\"{key}\":{{")).unwrap() + key.len() + 3;
    }
    let object_start = if path.is_empty() { 0 } else { at - 1 };
    let entry = format!("\"{field}\":{json}");
    if first {
        text.insert_str(object_start + 1, &format!("{entry},"));
    } else {
        // Before the matching closing brace of that object.
        let (mut depth, mut close) = (0i32, None);
        for (i, ch) in text[object_start..].char_indices() {
            match ch {
                '{' => depth += 1,
                '}' => {
                    depth -= 1;
                    if depth == 0 {
                        close = Some(object_start + i);
                        break;
                    }
                }
                _ => {}
            }
        }
        text.insert_str(close.unwrap(), &format!(",{entry}"));
    }
    text.into_bytes()
}

/// #35 criterion 1 applied to the envelope (OS-02 boundary): malformed, truncated,
/// noncanonical and repeated-key envelopes are refused by the separate verifier process
/// with exit 3 and a registered code, before any key lookup. A repeated key is refused
/// whichever copy holds the valid value, so no JSON parser can read a different envelope
/// from the same bytes.
#[test]
fn envelope_malformed_or_noncanonical_rejected() {
    let directory = tempdir();
    let positive = std::fs::read(vectors().join("positive-001/envelope.json")).unwrap();
    let compact = edited(|_| {});
    assert_eq!(verdict(&directory, "compact", &compact).1, "accepted");
    let mut cases: Vec<(&str, Vec<u8>, &str)> = vec![
        ("empty", Vec::new(), "envelope-encoding"),
        (
            "truncated",
            positive[..positive.len() / 2].to_vec(),
            "envelope-encoding",
        ),
        (
            "array",
            [b"[", &compact[..], b"]"].concat(),
            "envelope-encoding",
        ),
        (
            "bom",
            [&b"\xef\xbb\xbf"[..], &compact[..]].concat(),
            "envelope-encoding",
        ),
        (
            "non-utf8",
            String::from_utf8(compact.clone())
                .unwrap()
                .replacen("\"parent\"", "\"par\u{1}ent\"", 1)
                .into_bytes(),
            "envelope-encoding",
        ),
    ];
    let field_cases: Vec<Edit> = vec![
        (
            "missing-field",
            Box::new(|e| {
                e.as_object_mut().unwrap().remove("context_id");
            }),
            "envelope-encoding",
        ),
        (
            "unknown-field",
            Box::new(|e| e["note"] = "x".into()),
            "envelope-encoding",
        ),
        (
            "unknown-nested-field",
            Box::new(|e| e["contribution"]["note"] = "x".into()),
            "envelope-encoding",
        ),
        (
            "mistyped-epoch",
            Box::new(|e| e["key_epoch"] = "3".into()),
            "envelope-encoding",
        ),
        (
            "negative-epoch",
            Box::new(|e| e["key_epoch"] = (-3).into()),
            "envelope-encoding",
        ),
        (
            "float-version",
            Box::new(|e| e["envelope_version"] = 1.5.into()),
            "envelope-version",
        ),
        (
            "uppercase-proof-key",
            Box::new(|e| e["proof_key"] = e["proof_key"].as_str().unwrap().to_uppercase().into()),
            "envelope-encoding",
        ),
        (
            "uppercase-parent",
            Box::new(|e| e["parent"] = e["parent"].as_str().unwrap().to_uppercase().into()),
            "envelope-encoding",
        ),
        (
            "uppercase-context-id",
            Box::new(|e| e["context_id"] = e["context_id"].as_str().unwrap().to_uppercase().into()),
            "envelope-encoding",
        ),
        (
            "short-proof-key",
            Box::new(|e| e["proof_key"] = e["proof_key"].as_str().unwrap()[2..].into()),
            "envelope-encoding",
        ),
        (
            "proof-byte-256",
            Box::new(|e| e["contribution"]["proof"][0] = 256.into()),
            "envelope-encoding",
        ),
        (
            "proof-byte-negative",
            Box::new(|e| e["contribution"]["proof"][0] = (-1).into()),
            "envelope-encoding",
        ),
        (
            "proof-127-bytes",
            Box::new(|e| {
                e["contribution"]["proof"].as_array_mut().unwrap().pop();
            }),
            "contribution-size",
        ),
        (
            "proof-129-bytes",
            Box::new(|e| {
                e["contribution"]["proof"]
                    .as_array_mut()
                    .unwrap()
                    .push(0.into())
            }),
            "contribution-size",
        ),
    ];
    for (name, edit, code) in field_cases {
        cases.push((name, edited(edit), code));
    }
    // Repeated keys, valid copy last and first, at the top level and in nested objects.
    for first in [false, true] {
        cases.push((
            "repeated-epoch",
            repeated(&[], "key_epoch", "4", first),
            "envelope-encoding",
        ));
        cases.push((
            "repeated-version",
            repeated(&[], "envelope_version", "1", first),
            "envelope-encoding",
        ));
        cases.push((
            "repeated-weight",
            repeated(&["contribution"], "weight", "2", first),
            "envelope-encoding",
        ));
        cases.push((
            "repeated-first-round",
            repeated(&["contribution", "credential"], "first_round", "0", first),
            "envelope-encoding",
        ));
    }
    for (name, bytes, code) in cases {
        let (exit, got) = verdict(&directory, name, &bytes);
        assert_eq!((exit, got.as_str()), (Some(3), code), "{name}");
        assert!(registered(code), "{code}");
    }
    std::fs::remove_dir_all(directory).unwrap();
}

/// A well-formed envelope whose signed contribution was altered after signing is refused
/// by the contribution checks; none of these reaches acceptance.
#[test]
fn envelope_tampered_contribution_rejected() {
    let directory = tempdir();
    let cases: Vec<Edit> = vec![
        (
            "proof-bit-0",
            Box::new(|e| {
                e["contribution"]["proof"][0] =
                    (e["contribution"]["proof"][0].as_u64().unwrap() ^ 1).into()
            }),
            "authentication-failed",
        ),
        (
            "proof-bit-127",
            Box::new(|e| {
                e["contribution"]["proof"][127] =
                    (e["contribution"]["proof"][127].as_u64().unwrap() ^ 1).into()
            }),
            "authentication-failed",
        ),
        (
            "proof-zero",
            Box::new(|e| e["contribution"]["proof"] = Value::Array(vec![Value::from(0); 128])),
            "authentication-failed",
        ),
        (
            "signature-bit",
            Box::new(|e| {
                e["contribution"]["signature"][0] =
                    (e["contribution"]["signature"][0].as_u64().unwrap() ^ 1).into()
            }),
            "authentication-failed",
        ),
        (
            "data-bit",
            Box::new(|e| {
                e["contribution"]["data"][0] =
                    (e["contribution"]["data"][0].as_u64().unwrap() ^ 1).into()
            }),
            "authentication-failed",
        ),
        (
            "weight",
            Box::new(|e| e["contribution"]["weight"] = 2.into()),
            "contribution-lineage-weight",
        ),
    ];
    for (name, edit, code) in cases {
        let (exit, got) = verdict(&directory, name, &edited(edit));
        assert_eq!((exit, got.as_str()), (Some(3), code), "{name}");
        assert!(registered(code), "{code}");
    }
    std::fs::remove_dir_all(directory).unwrap();
}

/// OS-27 (#215): a round file in the Context/State v1 layout (what the superseded
/// vectors used) is refused by the v2 verifier in a fresh process, before any key lookup.
#[test]
fn envelope_v1_round_rejected_by_v2_verifier() {
    let directory = tempdir();
    let mut round: Value =
        serde_json::from_slice(&std::fs::read(vectors().join("round.json")).unwrap()).unwrap();
    assert_eq!(round["key_epoch"], FIRST_V2_KEY_EPOCH);
    let context = round["context"].as_object_mut().unwrap();
    for field in [
        "profile_digest",
        "relation_id",
        "key_epoch",
        "recipient_encryption_keys",
        "supersedes",
        "expires_at",
        "parent_release",
    ] {
        assert!(context.remove(field).is_some(), "{field}");
    }
    context.insert("version".into(), 1.into());
    round["key_epoch"] = 1.into();
    let path = directory.join("round-v1.json");
    std::fs::write(&path, serde_json::to_vec(&round).unwrap()).unwrap();
    let (code, stdout) = verify_round(&path, &vectors().join("positive-001/envelope.json"));
    assert_eq!(code, Some(3), "{}", String::from_utf8_lossy(&stdout));
    let value: Value = serde_json::from_slice(&stdout).unwrap();
    assert_eq!(value["code"], "unsupported-profile");
    std::fs::remove_dir_all(directory).unwrap();
}

/// A named edit of a round file's parent state and the code it must produce.
type RoundEdit = (&'static str, fn(&mut Value), &'static str);

/// OS-33 (#220), #45 consumer check at the verifier: a trusted round file whose parent
/// state names another model ID, model version, optimizer or initialization digest than
/// the registered row is refused in a fresh process before the envelope is compared.
#[test]
fn envelope_round_with_unregistered_model_identifiers_rejected() {
    let directory = tempdir();
    let round: Value =
        serde_json::from_slice(&std::fs::read(vectors().join("round.json")).unwrap()).unwrap();
    let edits: [RoundEdit; 4] = [
        (
            "model-id",
            |p| p["model_id"] = "pilot-a1-other".into(),
            "unregistered-model",
        ),
        (
            "model-version",
            |p| p["model_version"] = "2".into(),
            "unregistered-model",
        ),
        (
            "optimizer",
            |p| p["optimizer"] = "adam-v1".into(),
            "unsupported-profile",
        ),
        (
            "initialization",
            |p| p["initialization"][0] = (p["initialization"][0].as_u64().unwrap() ^ 1).into(),
            "initialization-digest-mismatch",
        ),
    ];
    for (name, edit, expected) in edits {
        let mut edited = round.clone();
        edit(&mut edited["context"]["parent"]);
        let path = directory.join(format!("round-{name}.json"));
        std::fs::write(&path, serde_json::to_vec(&edited).unwrap()).unwrap();
        let (code, stdout) = verify_round(&path, &vectors().join("positive-001/envelope.json"));
        assert_eq!(
            code,
            Some(3),
            "{name}: {}",
            String::from_utf8_lossy(&stdout)
        );
        let value: Value = serde_json::from_slice(&stdout).unwrap();
        assert_eq!(value["code"], expected, "{name}");
        assert!(registered(expected));
    }
    std::fs::remove_dir_all(directory).unwrap();
}

#[test]
fn verifier_exit_codes_are_0_3_2() {
    assert_eq!(
        verify(&vectors().join("positive-001/envelope.json")).0,
        Some(0)
    );
    assert_eq!(
        verify(&vectors().join("wrong-parent-001/envelope.json")).0,
        Some(3)
    );
    assert_eq!(verify(&vectors().join("missing/envelope.json")).0, Some(2));
    let bin = env!("CARGO_BIN_EXE_fzkml-verify");
    for args in [
        &[][..],
        &["receipt"][..],
        &["contribution", "--profile"][..],
    ] {
        let out = Command::new(bin).args(args).output().unwrap();
        assert_eq!(out.status.code(), Some(2), "{args:?}");
        assert!(out.stdout.is_empty(), "usage errors give no verdict");
    }
}

#[test]
fn vector_manifest_digests_match_files() {
    let manifest = manifest();
    assert_eq!(manifest["profile_sha256"], hex(&Profile::pinned_digest()));
    for file in manifest["files"].as_array().unwrap() {
        let bytes = std::fs::read(vectors().join(file["path"].as_str().unwrap())).unwrap();
        assert_eq!(file["sha256"], hex(&Sha256::digest(&bytes)), "{file}");
    }
    let registry = KeyRegistry::load(&vectors().join("keys")).unwrap();
    assert!(registry.keys.iter().all(|k| k.proving_key.is_none()));
}

/// The checked-in round file, parsed, with `edit` applied, written compactly to `name`.
fn round_file(directory: &Path, name: &str, edit: impl FnOnce(&mut Value)) -> PathBuf {
    let mut round: Value =
        serde_json::from_slice(&std::fs::read(vectors().join("round.json")).unwrap()).unwrap();
    edit(&mut round);
    let path = directory.join(name);
    std::fs::write(&path, serde_json::to_vec(&round).unwrap()).unwrap();
    path
}

/// Runs the verifier on a round file and an envelope file; returns exit and code.
fn round_verdict(round: &Path, envelope: &Path) -> (Option<i32>, String) {
    let (code, stdout) = verify_round(round, envelope);
    let value: Value = serde_json::from_slice(&stdout)
        .unwrap_or_else(|_| panic!("{round:?}: {}", String::from_utf8_lossy(&stdout)));
    (
        code,
        value["code"].as_str().unwrap_or("accepted").to_owned(),
    )
}

/// #191 (S01-002): the trusted round file is decoded as strictly as the envelope. A
/// repeated key is refused whichever copy holds the checked-in value, so a parser that
/// keeps the first copy cannot read a different round from the same bytes.
#[test]
fn envelope_round_with_repeated_key_rejected() {
    let directory = tempdir();
    let positive = vectors().join("positive-001/envelope.json");
    let compact = round_file(&directory, "compact.json", |_| {});
    assert_eq!(
        round_verdict(&compact, &positive),
        (Some(0), "accepted".into())
    );
    let text = String::from_utf8(std::fs::read(&compact).unwrap()).unwrap();
    for (path, field, json) in [
        (&[][..], "round_version", "1"),
        (&[][..], "key_epoch", "4"),
        (&["context"][..], "round", "7"),
        (&["context", "parent"][..], "model", "9"),
        (&["context", "parent"][..], "model_id", "\"other\""),
    ] {
        for first in [true, false] {
            let path_name = format!("{}-{field}-{first}.json", path.join("-"));
            let round = directory.join(&path_name);
            std::fs::write(&round, repeat_key(text.clone(), path, field, json, first)).unwrap();
            assert_eq!(
                round_verdict(&round, &positive),
                (Some(3), "unsupported-profile".into()),
                "{path_name}"
            );
        }
    }
    std::fs::remove_dir_all(directory).unwrap();
}

/// #191 (S01-003): every input is read whole up to 1 MiB and refused above it, never
/// truncated. Bytes past the read limit used to be dropped unparsed, so a round file with
/// a non-JSON tail after 1 MiB was accepted. Each oversized input gives the verdict its
/// decoding gives (exit 3), not an I/O error.
#[test]
fn verifier_input_over_read_limit_is_not_truncated() {
    const LIMIT: usize = 1 << 20;
    let directory = tempdir();
    let positive = vectors().join("positive-001/envelope.json");
    let mut round = std::fs::read(round_file(&directory, "round.json", |_| {})).unwrap();
    round.resize(LIMIT, b' ');
    let path = directory.join("round-limit.json");
    std::fs::write(&path, &round).unwrap();
    assert_eq!(
        round_verdict(&path, &positive),
        (Some(0), "accepted".into()),
        "1 MiB of round file, trailing whitespace included, is within the limit"
    );
    for tail in [&b" "[..], b"GARBAGE-AFTER-1MiB"] {
        let mut bytes = round.clone();
        bytes.extend_from_slice(tail);
        std::fs::write(&path, &bytes).unwrap();
        assert_eq!(
            round_verdict(&path, &positive),
            (Some(3), "unsupported-profile".into()),
            "{}",
            String::from_utf8_lossy(tail)
        );
    }
    // The envelope's own bound comes first, also when the round file is oversized.
    let mut envelope = std::fs::read(&positive).unwrap();
    envelope.resize(LIMIT + 1, b' ');
    let big_envelope = directory.join("envelope-big.json");
    std::fs::write(&big_envelope, &envelope).unwrap();
    assert_eq!(
        round_verdict(&path, &big_envelope),
        (Some(3), "envelope-oversized".into())
    );
    // A malformed envelope is reported before an oversized round file (spec order).
    let malformed = directory.join("envelope-malformed.json");
    std::fs::write(&malformed, b"[]").unwrap();
    assert_eq!(
        round_verdict(&path, &malformed),
        (Some(3), "envelope-encoding".into())
    );
    // Receipts and trust anchors: above the limit is the encoding verdict, exit 3.
    let bin = env!("CARGO_BIN_EXE_fzkml-verify");
    let big = directory.join("big.json");
    std::fs::write(&big, vec![b' '; LIMIT + 1]).unwrap();
    for (args, code) in [
        (
            vec!["receipt", "BIG", "--trust", "BIG"],
            "trust-anchor-encoding",
        ),
        (
            vec!["receipt", "--chain", "BIG", "BIG", "--trust", "BIG"],
            "trust-anchor-encoding",
        ),
    ] {
        let args: Vec<&str> = args
            .iter()
            .map(|a| {
                if *a == "BIG" {
                    big.to_str().unwrap()
                } else {
                    a
                }
            })
            .collect();
        let out = Command::new(bin).args(&args).output().unwrap();
        assert_eq!(out.status.code(), Some(3), "{args:?}");
        let value: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(value["code"], code, "{args:?}");
    }
    std::fs::remove_dir_all(directory).unwrap();
}

/// #191 (S01-004): `envelope_version` must be the number 1, and the trusted round file's
/// `round_version` must be the number 1; a missing or mistyped version is refused with the
/// version's own code, never read as 1.
#[test]
fn envelope_and_round_version_missing_or_mistyped_rejected() {
    let directory = tempdir();
    let edits: Vec<Edit> = vec![
        (
            "missing",
            Box::new(|v| drop(v.as_object_mut().unwrap().remove("envelope_version"))),
            "envelope-version",
        ),
        (
            "string",
            Box::new(|v| v["envelope_version"] = "1".into()),
            "envelope-version",
        ),
        (
            "null",
            Box::new(|v| v["envelope_version"] = Value::Null),
            "envelope-version",
        ),
        (
            "zero",
            Box::new(|v| v["envelope_version"] = 0.into()),
            "envelope-version",
        ),
    ];
    for (name, edit, code) in edits {
        assert_eq!(
            verdict(&directory, name, &edited(edit)),
            (Some(3), code.into()),
            "{name}"
        );
        assert!(registered(code));
    }
    let positive = vectors().join("positive-001/envelope.json");
    let round_edits: Vec<Edit> = vec![
        (
            "round-missing",
            Box::new(|v| drop(v.as_object_mut().unwrap().remove("round_version"))),
            "unsupported-profile",
        ),
        (
            "round-string",
            Box::new(|v| v["round_version"] = "1".into()),
            "unsupported-profile",
        ),
        (
            "round-two",
            Box::new(|v| v["round_version"] = 2.into()),
            "unsupported-profile",
        ),
    ];
    for (name, edit, code) in round_edits {
        let round = round_file(&directory, &format!("{name}.json"), edit);
        assert_eq!(
            round_verdict(&round, &positive),
            (Some(3), code.into()),
            "{name}"
        );
    }
    std::fs::remove_dir_all(directory).unwrap();
}

/// #192 (S01-012): a relation mismatch is refused in a fresh process wherever it sits.
/// In the envelope wrapper it is a profile mismatch (`unsupported-profile`); in the
/// trusted round's context it is `relation-mismatch` from the profile check.
#[test]
fn envelope_wrong_relation_rejected() {
    const V1_RELATION: &str = "94ef9d86671a50935b00a9d0462aa4d26e8a3f4de13fa1cf0e30bc83acb2afc6";
    let directory = tempdir();
    let envelope = edited(|v| v["relation_id"] = V1_RELATION.into());
    assert_eq!(
        verdict(&directory, "envelope-relation", &envelope),
        (Some(3), "unsupported-profile".into())
    );
    let v1: Vec<Value> = (0..32)
        .map(|i| {
            u8::from_str_radix(&V1_RELATION[2 * i..2 * i + 2], 16)
                .unwrap()
                .into()
        })
        .collect();
    let round = round_file(&directory, "round-relation.json", |v| {
        v["context"]["relation_id"] = Value::Array(v1)
    });
    assert_eq!(
        round_verdict(&round, &vectors().join("positive-001/envelope.json")),
        (Some(3), "relation-mismatch".into())
    );
    assert!(registered("relation-mismatch") && registered("unsupported-profile"));
    std::fs::remove_dir_all(directory).unwrap();
}

/// #192 (S01-013): the trusted round file's epoch must be the one its v2 context binds
/// (`unsupported-profile`), and an envelope claiming another epoch than the round's is
/// `key-epoch-mismatch`, before any key lookup.
#[test]
fn envelope_round_epoch_disagreement_rejected() {
    let directory = tempdir();
    let positive = vectors().join("positive-001/envelope.json");
    let round = round_file(&directory, "round-context-e4.json", |v| {
        v["context"]["key_epoch"] = 4.into()
    });
    assert_eq!(
        round_verdict(&round, &positive),
        (Some(3), "unsupported-profile".into())
    );
    let envelope = edited(|v| v["key_epoch"] = 4.into());
    assert_eq!(
        verdict(&directory, "envelope-e4", &envelope),
        (Some(3), "key-epoch-mismatch".into())
    );
    std::fs::remove_dir_all(directory).unwrap();
}

/// #190 (S01-014): a profile mismatch is refused before the key registry is read. With a
/// malformed `registry.json`, the wrong-profile vector still gets `unsupported-profile`
/// and the positive vector gets `key-registry-encoding`, so the registry is read only after
/// the profile and round checks.
#[test]
fn envelope_profile_refused_before_registry_read() {
    let directory = tempdir();
    let keys = directory.join("keys");
    std::fs::create_dir(&keys).unwrap();
    std::fs::write(keys.join("registry.json"), b"{not json").unwrap();
    let run = |envelope: &str| {
        let out = Command::new(env!("CARGO_BIN_EXE_fzkml-verify"))
            .arg("contribution")
            .arg("--profile")
            .arg(root().join("specs/profiles/pilot-a1.json"))
            .arg("--keys")
            .arg(&keys)
            .arg("--round")
            .arg(vectors().join("round.json"))
            .arg("--envelope")
            .arg(vectors().join(envelope).join("envelope.json"))
            .output()
            .unwrap();
        let value: Value = serde_json::from_slice(&out.stdout).unwrap();
        (
            out.status.code(),
            value["code"].as_str().unwrap().to_owned(),
        )
    };
    assert_eq!(
        run("wrong-profile-001"),
        (Some(3), "unsupported-profile".into())
    );
    assert_eq!(
        run("positive-001"),
        (Some(3), "key-registry-encoding".into())
    );
    std::fs::remove_dir_all(directory).unwrap();
}

fn tempdir() -> PathBuf {
    let mut id = [0u8; 16];
    rand::RngCore::fill_bytes(&mut OsRng, &mut id);
    let path = std::env::temp_dir().join(format!("fzkml-vectors-{}", hex(&id)));
    std::fs::create_dir(&path).unwrap();
    path
}

struct Roles {
    issuer: SigningKey,
    authority: [u8; 32],
    recipients: [[u8; 32]; 3],
    encryption: [[u8; 32]; 3],
    clients: Vec<Client>,
}
fn roles() -> Roles {
    let issuer = SigningKey::generate(&mut OsRng);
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
    Roles {
        authority: SigningKey::generate(&mut OsRng).verifying_key().to_bytes(),
        recipients: std::array::from_fn(|_| {
            SigningKey::generate(&mut OsRng).verifying_key().to_bytes()
        }),
        encryption: std::array::from_fn(|_| RecipientEncryptionKey::generate().public_key()),
        issuer,
        clients,
    }
}
fn context(roles: &Roles, parent: i64, proof_key: [u8; 32], key_epoch: u32) -> Context {
    Context {
        version: CONTEXT_VERSION,
        profile_digest: Profile::pinned_digest(),
        relation_id: Parameters::relation_id().unwrap(),
        key_epoch,
        session: [8; 32],
        round: 0,
        parent: State::new(parent),
        clients: [[1; 32], [2; 32], [3; 32]],
        weights: [1, 2, 1],
        recipients: roles.recipients,
        recipient_encryption_keys: roles.encryption,
        issuer: roles.issuer.verifying_key().to_bytes(),
        authority: roles.authority,
        proof_key,
        dimensions: 1,
        encoding: "dense-rne-offset80-v1".into(),
        max_corrupt_recipients: 1,
        max_unavailable_recipients: 1,
        max_contributions_per_entity: 1,
        supersedes: None,
        // Fixed so the published vectors stay verifiable (no wall-clock expiry here).
        expires_at: u64::from(u32::MAX),
        parent_release: None,
    }
}
fn write_json(path: &Path, value: &impl serde::Serialize) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    let mut text = serde_json::to_vec_pretty(value).unwrap();
    text.push(b'\n');
    std::fs::write(path, text).unwrap();
}

/// Writes `specs/vectors/pilot-a1`. Ignored: run only to regenerate on purpose.
#[test]
#[ignore]
fn generate_pilot_a1_vectors() {
    if std::env::var("FZKML_WRITE_VECTORS").as_deref() != Ok("1") {
        return;
    }
    let out = vectors();
    let _ = std::fs::remove_dir_all(&out);
    let keys = out.join("keys");
    let profile = Profile::pilot_a1().unwrap();
    let relation = profile.relation_id;
    // Epoch 3 (the first v2 epoch) is the round's key; epoch 4 exists but belongs to a
    // later round. Epochs 1 and 2 were relation v1 and are not in this registry.
    let (epoch, later) = (FIRST_V2_KEY_EPOCH, FIRST_V2_KEY_EPOCH + 1);
    let private = tempdir();
    let first = setup_epoch(&private, profile.digest, relation, epoch).unwrap();
    let second = setup_epoch(&private, profile.digest, relation, later).unwrap();
    let k1 = Parameters::load(&private.join(first.proving_key.as_ref().unwrap()))
        .unwrap()
        .0;
    let k2 = Parameters::load(&private.join(second.proving_key.as_ref().unwrap()))
        .unwrap()
        .0;
    let k3 = Parameters::setup().unwrap(); // never registered
    // Publish a verifier-only copy: no proving keys leave the private directory.
    std::fs::create_dir_all(&keys).unwrap();
    let mut registry = KeyRegistry::load(&private).unwrap();
    for record in &mut registry.keys {
        for name in [&record.verifying_key, &record.setup_record] {
            std::fs::copy(private.join(name), keys.join(name)).unwrap();
        }
        record.proving_key = None;
    }
    registry.save(&keys).unwrap();
    std::fs::remove_dir_all(&private).unwrap();

    let roles = roles();
    let round_context = context(&roles, 8, k1.key_id, epoch);
    write_json(
        &out.join("round.json"),
        &serde_json::json!({"round_version": 1, "key_epoch": epoch, "context": round_context}),
    );
    let envelope = |context: &Context, parameters: &Parameters| {
        let (c, _) = roles.clients[0]
            .contribute(context, parameters, Witness::new(16, 16))
            .unwrap();
        Envelope::new(&profile, context.key_epoch, context, c).unwrap()
    };
    let positive = envelope(&round_context, &k1);
    let mut cases: Vec<(&str, Value, &str, &str)> = vec![(
        "positive-001",
        serde_json::to_value(&positive).unwrap(),
        "accepted",
        "Client 1 of the round, proved with the round's epoch-3 key.",
    )];
    let mut wrong_key =
        serde_json::to_value(envelope(&context(&roles, 8, k2.key_id, later), &k2)).unwrap();
    wrong_key["key_epoch"] = epoch.into();
    cases.push((
        "wrong-key-001",
        wrong_key,
        "key-epoch-mismatch",
        "Proved with the registered epoch-4 key (for a context naming epoch 4) and relabelled epoch 3, the round's epoch.",
    ));
    cases.push((
        "wrong-key-002",
        serde_json::to_value(envelope(&context(&roles, 8, k3.key_id, epoch), &k3)).unwrap(),
        "unknown-proof-key",
        "Proved with a key that is not in the registry.",
    ));
    cases.push((
        "wrong-parent-001",
        serde_json::to_value(envelope(&context(&roles, 9, k1.key_id, epoch), &k1)).unwrap(),
        "stale-parent",
        "Valid proof under the round's key for parent model 9; the round's parent is model 8.",
    ));
    let mut wrong_profile = serde_json::to_value(&positive).unwrap();
    wrong_profile["profile_id"] = "m0-two-feature-v0.1".into();
    cases.push((
        "wrong-profile-001",
        wrong_profile,
        "unsupported-profile",
        "The positive envelope relabelled with the M0 registry profile.",
    ));
    let mut version = serde_json::to_value(&positive).unwrap();
    version["envelope_version"] = 2.into();
    cases.push((
        "unknown-version-001",
        version,
        "envelope-version",
        "The positive envelope with envelope_version 2.",
    ));
    let mut files = Vec::new();
    let mut listed = Vec::new();
    for (name, value, code, note) in &cases {
        let path = out.join(name).join("envelope.json");
        write_json(&path, value);
        listed.push(serde_json::json!({"name": name, "expected_exit": if *code == "accepted" {0} else {3}, "expected_code": code, "note": note}));
    }
    let mut trailing = std::fs::read(out.join("positive-001/envelope.json")).unwrap();
    trailing.extend_from_slice(b"{}\n");
    std::fs::create_dir_all(out.join("trailing-bytes-001")).unwrap();
    std::fs::write(out.join("trailing-bytes-001/envelope.json"), trailing).unwrap();
    listed.push(serde_json::json!({"name": "trailing-bytes-001", "expected_exit": 3, "expected_code": "envelope-trailing-bytes", "note": "The positive envelope followed by a second JSON value."}));
    listed.push(serde_json::json!({"name": "oversized (synthesized by the test)", "expected_exit": 3, "expected_code": "envelope-oversized", "note": "The positive envelope padded with whitespace to 65,537 bytes; not checked in."}));
    let mut paths: Vec<String> = Vec::new();
    for entry in walk(&out) {
        paths.push(
            entry
                .strip_prefix(&out)
                .unwrap()
                .to_string_lossy()
                .into_owned(),
        );
    }
    paths.sort();
    for path in paths {
        let bytes = std::fs::read(out.join(&path)).unwrap();
        files.push(serde_json::json!({"path": path, "sha256": hex(&Sha256::digest(&bytes))}));
    }
    write_json(
        &out.join("manifest.json"),
        &serde_json::json!({
            "schema_version": "1.0.0",
            "vector_set": "pilot-a1-contribution-envelope-v1",
            "status": "synthetic research vectors; randomized proofs, regenerated only on purpose",
            "profile_sha256": hex(&Sha256::digest(PILOT_A1.as_bytes())),
            "relation_id": hex(&relation),
            "envelope_contract": "specs/contribution-envelope-v1.json",
            "rejection_codes": "specs/rejection-codes-v1.json",
            "generator": "FZKML_WRITE_VECTORS=1 cargo test --release --locked -p fzkml-core --test verify_cli -- --ignored generate_pilot_a1_vectors",
            "check": "cargo test --release --locked -p fzkml-core --test verify_cli",
            "frozen_on": "Context v2 and State v2 (specs/aggregation-v2.json, key epochs 3 and 4); replaces the v1 set (key epochs 1 and 2), which remains verifiable only with the v1 build",
            "inputs": "Original synthetic fixture: client 1 of three, x=16, y=16, registered model pilot-a1-scalar version 1 at parent model 8, weights [1,2,1]; public keys only, no signing or proving key is checked in.",
            "vectors": listed,
            "files": files,
            "limitations": [
                "Verifying an envelope says nothing about data truth, share delivery, aggregate conservation or release.",
                "Profile digest, relation ID, key_epoch, model ID/version and initialization digest are bound by the proved context (v2); the data-binding digests are declared synthetic stand-ins, not measured data.",
                "Local research setup: the party that generated the keys could forge proofs."
            ]
        }),
    );
}

fn walk(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for entry in std::fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            out.extend(walk(&path));
        } else if path.file_name().unwrap() != "manifest.json" {
            out.push(path);
        }
    }
    out
}
