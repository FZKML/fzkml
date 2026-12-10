//! Header-tag refusal (#27) and the supplementary oracle-generated edge vectors
//! (`assets/public/numeric-v1-edges.json`, written by `scripts/generate_numeric_edge_vectors.py`
//! from the Python `Fraction` oracle, which never imports Rust) run against `Batch::decode`
//! and `evaluate` directly. `numeric-v1.json` is checked separately and is not read here.
use fzkml_core::{Batch, CONTRACT_VERSION, ContractError, evaluate};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}
fn unhex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).unwrap())
        .collect()
}
fn numbers(value: &Value) -> Vec<i64> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_i64().unwrap())
        .collect()
}

/// Any 8-byte tag other than `FZKNUM01` is refused with the combined header code, even
/// when every other field is valid; there is no fallback to another contract version.
#[test]
fn other_header_tags_are_refused() {
    let good = Batch {
        w: 1,
        x: [2, -3, 4],
        y: [-5, 6, -7],
        counts: [1, 2, 3],
    }
    .encode()
    .unwrap();
    Batch::decode(&good).unwrap();
    for tag in [b"FZKNUM02", b"FZKNUM00", b"fzknum01"] {
        let mut bytes = good;
        bytes[..8].copy_from_slice(tag);
        assert_eq!(
            Batch::decode(&bytes).unwrap_err(),
            ContractError("canonical-length-or-header"),
            "{}",
            String::from_utf8_lossy(tag)
        );
    }
}

#[test]
fn edge_vectors_match_the_independent_oracle() {
    let fixture: Value = serde_json::from_slice(
        &std::fs::read(root().join("assets/public/numeric-v1-edges.json")).unwrap(),
    )
    .unwrap();
    assert_eq!(fixture["contract_version"], CONTRACT_VERSION);
    assert_eq!(fixture["fixture_version"], "numeric-v1-edges");
    let contract = std::fs::read(root().join("specs/numeric-contract-v1.json")).unwrap();
    assert_eq!(
        fixture["contract_sha256"],
        format!("{:x}", Sha256::digest(&contract))
    );
    let valid = fixture["valid"].as_array().unwrap();
    assert_eq!(valid.len(), 7);
    for case in valid {
        let bytes = unhex(case["canonical_hex"].as_str().unwrap());
        let batch = Batch::decode(&bytes).unwrap();
        assert_eq!(batch.encode().unwrap().as_slice(), bytes.as_slice());
        let result = evaluate(&batch).unwrap();
        let expected = &case["expected"];
        assert_eq!(result.gradients.to_vec(), numbers(&expected["gradients"]));
        assert_eq!(
            result.updates.to_vec(),
            numbers(&expected["updates"]),
            "{}",
            case["case"]
        );
        assert_eq!(
            result.output,
            expected["output"].as_i64().unwrap(),
            "{}",
            case["case"]
        );
    }
    let invalid = fixture["invalid"].as_array().unwrap();
    assert_eq!(invalid.len(), 20);
    for case in invalid {
        let bytes = unhex(case["hex"].as_str().unwrap());
        // The core reports which field failed; the oracle's coarser code is recorded in
        // the fixture and is not expected to be equal (see the contract's code table).
        let code = match case["class"].as_str().unwrap() {
            "count" => "count-range",
            "header" | "length" => "canonical-length-or-header",
            other => panic!("unknown class {other}"),
        };
        assert_eq!(
            Batch::decode(&bytes).unwrap_err(),
            ContractError(code),
            "{}",
            case["case"]
        );
    }
}
