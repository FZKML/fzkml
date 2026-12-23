//! The checked-in pilot-a1 vectors through the portable interface, from memory only.
//! `fzkml-core/tests/verify_cli.rs` checks the same vectors through the binary.
use fzkml_verifier::{
    ContractError, KeyBytes, KeySource, MAX_ENVELOPE_BYTES, PILOT_A1, Result, verify_envelope,
};
use serde_json::Value;
use std::cell::RefCell;
use std::path::{Path, PathBuf};

fn vectors() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../specs/vectors/pilot-a1")
}
fn read(name: &str) -> Vec<u8> {
    std::fs::read(vectors().join(name)).unwrap()
}
const KEY_FILES: [&str; 2] = [
    "verifying-e3-e187f719f7f2592a.key",
    "verifying-e4-8f5125b6aac38462.key",
];
fn with_keys<T>(use_keys: impl FnOnce(&KeyBytes) -> T) -> T {
    let registry = read("keys/registry.json");
    let bytes = KEY_FILES.map(|name| read(&format!("keys/{name}")));
    let files = [
        (KEY_FILES[0], bytes[0].as_slice()),
        (KEY_FILES[1], bytes[1].as_slice()),
    ];
    use_keys(&KeyBytes {
        registry: &registry,
        files: &files,
    })
}
fn code(envelope: &[u8]) -> &'static str {
    let round = read("round.json");
    match with_keys(|keys| verify_envelope(PILOT_A1.as_bytes(), keys, &round, envelope)) {
        Ok(_) => "accepted",
        Err(ContractError(code)) => code,
    }
}

#[test]
fn every_manifest_vector_gives_its_exact_verdict() {
    let manifest: Value = serde_json::from_slice(&read("manifest.json")).unwrap();
    let cases = manifest["vectors"].as_array().unwrap();
    assert_eq!(cases.len(), 8);
    for case in cases {
        let name = case["name"].as_str().unwrap();
        let envelope = if name.starts_with("oversized") {
            let mut bytes = read("positive-001/envelope.json");
            bytes.resize(MAX_ENVELOPE_BYTES + 1, b' ');
            bytes
        } else {
            read(&format!("{name}/envelope.json"))
        };
        assert_eq!(code(&envelope), case["expected_code"], "{name}");
    }
}

#[test]
fn an_envelope_of_exactly_the_bound_is_accepted() {
    let mut bytes = read("positive-001/envelope.json");
    bytes.resize(MAX_ENVELOPE_BYTES, b' ');
    assert_eq!(code(&bytes), "accepted");
}

/// Records what the verifier asks for, in order.
struct Recorded<'a>(&'a KeyBytes<'a>, RefCell<Vec<String>>);
impl KeySource for Recorded<'_> {
    fn registry(&self) -> Result<Vec<u8>> {
        self.1.borrow_mut().push("registry".into());
        self.0.registry()
    }
    fn key_file(&self, name: &str) -> Result<Vec<u8>> {
        self.1.borrow_mut().push(name.into());
        self.0.key_file(name)
    }
}

#[test]
fn keys_are_requested_only_where_the_rejection_order_reaches_them() {
    let round = read("round.json");
    with_keys(|keys| {
        for (name, asked) in [
            ("trailing-bytes-001", vec![]),
            ("unknown-version-001", vec![]),
            ("wrong-profile-001", vec![]),
            ("wrong-key-002", vec!["registry"]),
            ("wrong-parent-001", vec!["registry", KEY_FILES[0]]),
            ("positive-001", vec!["registry", KEY_FILES[0]]),
        ] {
            let source = Recorded(keys, RefCell::default());
            let envelope = read(&format!("{name}/envelope.json"));
            let _ = verify_envelope(PILOT_A1.as_bytes(), &source, &round, &envelope);
            assert_eq!(*source.1.borrow(), asked, "{name}");
        }
    });
}

#[test]
fn a_key_that_cannot_be_supplied_is_an_input_error() {
    let (registry, round) = (read("keys/registry.json"), read("round.json"));
    let keys = KeyBytes {
        registry: &registry,
        files: &[],
    };
    let envelope = read("positive-001/envelope.json");
    assert_eq!(
        verify_envelope(PILOT_A1.as_bytes(), &keys, &round, &envelope),
        Err(ContractError("key-file-io"))
    );
}
