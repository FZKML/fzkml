//! `fzkml-verify`: offline re-check of fzkml artifacts in a separate process.
//!
//! Only the `receipt` subcommand is implemented here (OS-13 (#201)); other subcommands
//! belong to OS-02 and are added there. The verifier shares the Rust core with the
//! prover: a separate process, not a second implementation.
//!
//! Exit codes: 0 accepted, 3 rejected with a stable code, 2 usage or I/O error.
use fzkml_core::aggregation::{Receipt, TrustAnchors, hex, verify_receipt};
use std::process::ExitCode;

const USAGE: &str = "usage: fzkml-verify receipt <receipt.json> --trust <anchors.json>";
const MAX_INPUT: u64 = 16 * 1024 * 1024;

fn read(path: &str) -> Result<Vec<u8>, String> {
    let meta = std::fs::metadata(path).map_err(|_| format!("cannot read {path}"))?;
    if meta.len() > MAX_INPUT {
        return Err(format!("{path} exceeds {MAX_INPUT} bytes"));
    }
    std::fs::read(path).map_err(|_| format!("cannot read {path}"))
}

fn rejected(code: &str) -> ExitCode {
    println!(
        "{}",
        serde_json::json!({"result": "rejected", "code": code})
    );
    ExitCode::from(3)
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (receipt_path, anchors_path) = match args.as_slice() {
        [command, receipt, flag, anchors] if command == "receipt" && flag == "--trust" => {
            (receipt, anchors)
        }
        _ => {
            eprintln!("{USAGE}");
            return ExitCode::from(2);
        }
    };
    let (receipt, anchors) = match (read(receipt_path), read(anchors_path)) {
        (Ok(r), Ok(a)) => (r, a),
        (Err(e), _) | (_, Err(e)) => {
            eprintln!("{e}");
            return ExitCode::from(2);
        }
    };
    let Ok(anchors) = serde_json::from_slice::<TrustAnchors>(&anchors) else {
        return rejected("trust-anchor-encoding");
    };
    // A receipt missing any field (rule-7 certificate fields included) fails decoding.
    let Ok(receipt) = serde_json::from_slice::<Receipt>(&receipt) else {
        return rejected("receipt-encoding");
    };
    match verify_receipt(&receipt, &anchors) {
        Ok(release_id) => {
            println!(
                "{}",
                serde_json::json!({
                    "result": "accepted",
                    "release_id": hex(&release_id),
                    "model": receipt.released.model,
                    "weighted_sum": receipt.released.weighted_sum,
                    "denominator": receipt.released.denominator,
                    "profile": receipt.certificate.profile,
                    "run_id": hex(&receipt.certificate.run_id),
                })
            );
            ExitCode::SUCCESS
        }
        Err(e) => rejected(e.0),
    }
}
