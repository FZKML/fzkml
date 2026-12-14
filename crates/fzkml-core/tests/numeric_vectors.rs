//! #34 in the Rust core's own test suite: the shared exact vectors
//! (`assets/public/numeric-v1.json`, written by the independent Python `Fraction` oracle
//! in `reference/numeric.py`, which never imports Rust) are decoded and evaluated by
//! `Batch::decode` and `evaluate` directly. The native wheel runs the same file in
//! `tests/test_language.py`; this check needs no wheel. Byte-level entry paths the file
//! does not list (endian order, sign extension, every field out of range) are refused.
use fzkml_core::{Batch, CONTRACT_VERSION, FIXTURE_VERSION, HEADER, INPUT_BYTES, evaluate};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}
fn fixture() -> Value {
    serde_json::from_slice(&std::fs::read(root().join("assets/public/numeric-v1.json")).unwrap())
        .unwrap()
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

#[test]
fn shared_exact_vectors_match_the_independent_oracle() {
    let fixture = fixture();
    assert_eq!(fixture["contract_version"], CONTRACT_VERSION);
    assert_eq!(fixture["fixture_version"], FIXTURE_VERSION);
    let contract = std::fs::read(root().join("specs/numeric-contract-v1.json")).unwrap();
    assert_eq!(
        fixture["contract_sha256"],
        format!("{:x}", Sha256::digest(&contract))
    );
    let valid = fixture["valid"].as_array().unwrap();
    assert_eq!(valid.len(), 261, "5 boundary cases and 256 seeded cases");
    for case in valid {
        let bytes = unhex(case["canonical_hex"].as_str().unwrap());
        let batch = Batch::decode(&bytes).unwrap();
        // Canonical: re-encoding gives the same bytes.
        assert_eq!(batch.encode().unwrap().as_slice(), bytes.as_slice());
        let result = evaluate(&batch).unwrap();
        let expected = &case["expected"];
        assert_eq!(
            result.predictions.to_vec(),
            numbers(&expected["predictions"])
        );
        assert_eq!(result.gradients.to_vec(), numbers(&expected["gradients"]));
        assert_eq!(result.updates.to_vec(), numbers(&expected["updates"]));
        assert_eq!(result.output, expected["output"].as_i64().unwrap());
        // The oracle's numerator and denominator, recomputed from the Rust updates.
        let numerator: i64 = (0..3)
            .map(|i| result.updates[i] * i64::from(batch.counts[i]))
            .sum();
        let denominator: i64 = batch.counts.iter().map(|&c| i64::from(c)).sum();
        assert_eq!(numerator, expected["numerator"].as_i64().unwrap());
        assert_eq!(denominator, expected["denominator"].as_i64().unwrap());
        assert!((-80..=80).contains(&result.output), "output_integer_range");
    }
}

#[test]
fn shared_invalid_vectors_are_refused() {
    let fixture = fixture();
    let invalid = fixture["invalid_hex"].as_array().unwrap();
    assert_eq!(invalid.len(), 11);
    for text in invalid {
        let bytes = unhex(text.as_str().unwrap());
        assert!(Batch::decode(&bytes).is_err(), "{text}");
    }
}

/// Entry paths of #34 criterion 2 that the shared file does not list, built from a
/// valid nonzero batch: big-endian fields, a negative value written as an unsigned
/// count, sign-extended or truncated integers, and each field just outside its range.
#[test]
fn byte_level_entry_paths_are_refused() {
    let batch = Batch {
        w: 1,
        x: [2, -3, 4],
        y: [-5, 6, -7],
        counts: [1, 2, 3],
    };
    let good = batch.encode().unwrap();
    assert_eq!(good.len(), INPUT_BYTES);
    assert_eq!(good[..16], HEADER);
    Batch::decode(&good).unwrap();
    // (offset, width) of every field: w, then (x, y, count) for three clients.
    let mut fields = vec![(16usize, 8usize)];
    for i in 0..3 {
        fields.extend([(24 + 20 * i, 8), (32 + 20 * i, 8), (40 + 20 * i, 4)]);
    }
    for &(offset, width) in &fields {
        // Big-endian: the same value with its bytes reversed.
        let mut swapped = good;
        swapped[offset..offset + width].reverse();
        assert!(Batch::decode(&swapped).is_err(), "big-endian at {offset}");
        // Every byte above the lowest set to 0xff (sign-extension garbage).
        let mut extended = good;
        for byte in &mut extended[offset + 1..offset + width] {
            *byte = 0xff;
        }
        if extended != good {
            assert!(Batch::decode(&extended).is_err(), "extended at {offset}");
        }
    }
    // Header fields: version, client count, scale, each changed.
    for (at, value) in [(8usize, 2u8), (10, 4), (12, 8)] {
        let mut header = good;
        header[at] = value;
        assert!(Batch::decode(&header).is_err(), "header byte {at}");
    }
    // Ranges: inputs in [-32, 32], counts in [1, 4], refused one step outside.
    for (offset, width) in fields {
        for value in if width == 8 { [-33i64, 33] } else { [0, 5] } {
            let mut out = good;
            if width == 8 {
                out[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
            } else {
                out[offset..offset + 4].copy_from_slice(&(value as u32).to_le_bytes());
            }
            assert!(Batch::decode(&out).is_err(), "{value} at {offset}");
        }
    }
    // Lengths 83 and 85, and a negative count written as u32 (two's complement of -1).
    assert!(Batch::decode(&good[..83]).is_err());
    assert!(Batch::decode(&[good.as_slice(), &[0]].concat()).is_err());
    let mut negative = good;
    negative[40..44].copy_from_slice(&(-1i32).to_le_bytes());
    assert!(Batch::decode(&negative).is_err());
}
