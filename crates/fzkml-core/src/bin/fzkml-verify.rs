//! One verifier binary (OS-02). Subcommands `contribution` (OS-02) and `receipt`
//! (OS-13 (#201), checking function `verify_receipt` from S03). No second verifier binary
//! exists. The verifier shares the Rust core with the prover: a separate process, not a
//! second implementation.
//!
//! fzkml-verify contribution --profile <pilot-a1.json> --keys <dir> --round <round.json>
//!                           --envelope <envelope.json>
//! fzkml-verify receipt <receipt.json> --trust <anchors.json>
//!
//! Exit convention (also used by OS-13 and OS-24):
//!   0 accepted, `{"accepted":true,...}` on stdout;
//!   3 rejected, `{"accepted":false,"code":...}` with a code from specs/rejection-codes-v1.json;
//!   2 usage or input/output error, no verdict; any other status is a defect.
use fzkml_core::aggregation::{Receipt, TrustAnchors, hex, verify_envelope, verify_receipt};
use serde_json::json;
use std::path::PathBuf;

const USAGE: &str = "usage: fzkml-verify contribution --profile <file> --keys <dir> --round <file> --envelope <file>\n       fzkml-verify receipt <receipt.json> --trust <anchors.json>";
const LIMIT: u64 = 1 << 20;

fn usage(reason: &str) -> ! {
    eprintln!("{reason}\n{USAGE}");
    std::process::exit(2);
}

fn read(path: &str) -> Vec<u8> {
    use std::io::Read;
    let file = std::fs::File::open(path).unwrap_or_else(|_| usage("input-io"));
    let mut bytes = Vec::new();
    // Reads at most 1 MiB; anything above the envelope bound is a verdict, not I/O.
    file.take(LIMIT)
        .read_to_end(&mut bytes)
        .unwrap_or_else(|_| usage("input-io"));
    bytes
}

fn rejected(code: &str) -> ! {
    println!("{}", json!({"accepted": false, "code": code}));
    std::process::exit(3);
}

/// `receipt <receipt.json> --trust <anchors.json>` (OS-13 (#201), `specs/run/receipt-v1.json`).
/// A receipt missing any field, certificate fields included, is `receipt-encoding`.
fn receipt(args: &[String]) {
    let [receipt, flag, anchors] = args else {
        usage("unexpected-argument");
    };
    if flag != "--trust" {
        usage("unexpected-argument");
    }
    let (receipt, anchors) = (read(receipt), read(anchors));
    let Ok(anchors) = serde_json::from_slice::<TrustAnchors>(&anchors) else {
        rejected("trust-anchor-encoding");
    };
    let Ok(receipt) = serde_json::from_slice::<Receipt>(&receipt) else {
        rejected("receipt-encoding");
    };
    match verify_receipt(&receipt, &anchors) {
        Ok(release_id) => println!(
            "{}",
            json!({
                "accepted": true,
                "release_id": hex(&release_id),
                "model": receipt.released.model,
                "weighted_sum": receipt.released.weighted_sum,
                "denominator": receipt.released.denominator,
                "profile": receipt.certificate.profile,
                "run_id": hex(&receipt.certificate.run_id),
            })
        ),
        Err(error) => rejected(error.0),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("contribution") => {}
        Some("receipt") => return receipt(&args[1..]),
        _ => usage("unknown-subcommand"),
    }
    let mut options = std::collections::BTreeMap::new();
    let mut rest = args[1..].iter();
    while let Some(name) = rest.next() {
        let key = match name.as_str() {
            "--profile" | "--keys" | "--round" | "--envelope" => name.clone(),
            _ => usage("unexpected-argument"),
        };
        let value = rest.next().unwrap_or_else(|| usage("missing-value"));
        if options.insert(key, value.clone()).is_some() {
            usage("repeated-option");
        }
    }
    let get = |name: &str| {
        options
            .get(name)
            .cloned()
            .unwrap_or_else(|| usage("missing-option"))
    };
    let keys = PathBuf::from(get("--keys"));
    if !keys.join("registry.json").is_file() {
        usage("keys-io");
    }
    let (profile, round, envelope) = (
        read(&get("--profile")),
        read(&get("--round")),
        read(&get("--envelope")),
    );
    match verify_envelope(&profile, &keys, &round, &envelope) {
        Ok(accepted) => match serde_json::to_string(&accepted) {
            Ok(text) => println!("{text}"),
            Err(_) => std::process::exit(1),
        },
        Err(error) if error.0 == "key-file-io" => usage("key-file-io"),
        Err(error) => {
            println!("{}", json!({"accepted": false, "code": error.0}));
            std::process::exit(3);
        }
    }
}
