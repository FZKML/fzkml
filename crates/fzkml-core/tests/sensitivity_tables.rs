//! FZK-R026 (#54): the integer functions that the pilot-a1 sensitivity bound describes.
//!
//! The bound in `specs/privacy/sensitivity-pilot-a1-v1.json` is derived from a Python model
//! and names the digests of its full tables. These tests recompute the same tables from the
//! Rust functions, so a change of either function fails here until the bound is derived
//! again. A new digest alone is not a fix: the bound would then describe the old function.
use fzkml_core::{aggregation::local_update, round_even};
use sha2::{Digest, Sha256};
use std::fmt::Write;

/// A string field of `released_function` in the sensitivity record.
fn recorded(field: &str) -> String {
    let record: serde_json::Value = serde_json::from_str(include_str!(
        "../../../specs/privacy/sensitivity-pilot-a1-v1.json"
    ))
    .unwrap();
    record["released_function"][field]
        .as_str()
        .unwrap_or_else(|| panic!("missing {field}"))
        .to_owned()
}
fn digest(table: &str) -> String {
    let mut out = String::new();
    for byte in Sha256::digest(table) {
        write!(out, "{byte:02x}").unwrap();
    }
    out
}

/// `w,x,y,u\n` for every w, x, y in [-32, 32], in that loop order.
#[test]
fn local_update_table_is_the_one_the_sensitivity_bound_uses() {
    let mut table = String::new();
    for w in -32..=32 {
        for x in -32..=32 {
            for y in -32..=32 {
                let u = local_update(w, x, y).unwrap();
                writeln!(table, "{w},{x},{y},{u}").unwrap();
            }
        }
    }
    assert_eq!(table.lines().count(), 65 * 65 * 65);
    assert_eq!(digest(&table), recorded("local_update_table_sha256"));
}

/// `n,d,q\n` for every d in [1, 16] and n in [-80 d, 80 d], which covers every sum a round decodes.
#[test]
fn round_even_table_is_the_one_the_sensitivity_bound_uses() {
    let mut table = String::new();
    for d in 1..=16 {
        for n in -80 * d..=80 * d {
            let q = round_even(n, d).unwrap();
            writeln!(table, "{n},{d},{q}").unwrap();
        }
    }
    assert_eq!(digest(&table), recorded("round_even_table_sha256"));
}

/// The bound assumes records and parents in [-32, 32]; anything else is refused.
#[test]
fn inputs_outside_the_bound_are_refused() {
    for outside in [-33, 33, i64::MIN, i64::MAX] {
        for (w, x, y) in [(outside, 0, 0), (0, outside, 0), (0, 0, outside)] {
            assert_eq!(
                local_update(w, x, y).unwrap_err().to_string(),
                "local-input-range"
            );
        }
    }
}
