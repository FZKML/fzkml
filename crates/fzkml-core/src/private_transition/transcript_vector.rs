//! Cross-language pin (S01-069): the Rust context, commitment and statement
//! encodings reproduce the Python-generated public vector
//! `assets/public/private-transcript-v1.json` byte for byte. This checks encoding
//! agreement only; it says nothing about binding or hiding.
use super::tests::{fixture, opening};
use super::*;

const ASSET: &str = include_str!("../../../../assets/public/private-transcript-v1.json");

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    bytes.iter().fold(String::new(), |mut out, b| {
        let _ = write!(out, "{b:02x}");
        out
    })
}

#[test]
fn rust_encodings_match_python_private_transcript_vector() {
    let asset: serde_json::Value = serde_json::from_str(ASSET).expect("asset json");
    let v = &asset["vector"];
    let text = |key: &str| v[key].as_str().expect(key).to_owned();
    assert_eq!(text("contract_version"), "fzk-private-1.0.0");
    assert_eq!(text("fixture_version"), "private-transcript-v1");
    let openings = &v["public_test_openings"];
    let b = fixture();
    let opened = opening(b);
    assert_eq!(
        openings["model_blinding_byte"].as_u64(),
        Some(u64::from(opened.model_blinding[0]))
    );
    assert_eq!(
        openings["data_blinding_byte"].as_u64(),
        Some(u64::from(opened.data_blinding[0]))
    );
    let witness = evaluate(&b).expect("eval");
    let statement = opened.statement(Context::synthetic([5; 32], b.counts), witness.output);
    let context = statement.context.encode();
    assert_eq!(hex(&context), text("context_hex"));
    assert_eq!(hex(&hash(&context)), text("context_sha256"));
    assert_eq!(hex(&statement.model_commitment), text("model_commitment"));
    assert_eq!(hex(&statement.data_commitment), text("data_commitment"));
    let encoded = statement.encode();
    assert_eq!(hex(&encoded), text("statement_hex"));
    assert_eq!(hex(&hash(&encoded)), text("statement_sha256"));
    assert_eq!(hex(&backend_id()), text("backend_id"));
    assert_eq!(Statement::decode(&encoded).expect("decode"), statement);
}
