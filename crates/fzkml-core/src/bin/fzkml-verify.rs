//! One verifier binary (OS-02). Subcommands `contribution` (OS-02) and `receipt`
//! (OS-13 (#201), checking function `verify_receipt` from S03). No second verifier binary
//! exists. The verifier shares the Rust core with the prover: a separate process, not a
//! second implementation.
//!
//! fzkml-verify contribution --profile <pilot-a1.json> --keys <dir> --round <round.json>
//!                           --envelope <envelope.json>
//! fzkml-verify receipt <receipt.json> --trust <anchors.json>
//! fzkml-verify receipt --chain <receipt-1.json> <receipt-2.json> --trust <anchors.json>
//! fzkml-verify receipt --chain <receipt-1.json> <receipt-2.json> --skip <skip.json>
//!                      --trust <anchors.json>
//!
//! Exit convention (also used by OS-13 and OS-24):
//!   0 accepted, `{"accepted":true,...}` on stdout;
//!   3 rejected, `{"accepted":false,"code":...}` with a code from specs/rejection-codes-v1.json;
//!   2 usage or input/output error, no verdict; any other status is a defect.
use fzkml_core::aggregation::{
    Envelope, Receipt, SkipCertificate, TrustAnchors, hex, verify_chain, verify_chain_across_skip,
    verify_envelope, verify_receipt,
};
use serde_json::json;
use std::path::PathBuf;

const USAGE: &str = "usage: fzkml-verify contribution --profile <file> --keys <dir> --round <file> --envelope <file>\n       fzkml-verify receipt <receipt.json> --trust <anchors.json>\n       fzkml-verify receipt --chain <receipt-1.json> <receipt-2.json> --trust <anchors.json>\n       fzkml-verify receipt --chain <receipt-1.json> <receipt-2.json> --skip <skip.json> --trust <anchors.json>";
const LIMIT: u64 = 1 << 20;

fn usage(reason: &str) -> ! {
    eprintln!("{reason}\n{USAGE}");
    std::process::exit(2);
}

/// Reads one input file. `None` means the file is above `LIMIT`: one byte more than the
/// limit is read, so a longer file is refused as a whole instead of being truncated and
/// parsed without its tail (#191). The caller turns `None` into the verdict that file's
/// decoding gives; an oversized input is a verdict, not I/O.
fn read(path: &str) -> Option<Vec<u8>> {
    use std::io::Read;
    let file = std::fs::File::open(path).unwrap_or_else(|_| usage("input-io"));
    let mut bytes = Vec::new();
    file.take(LIMIT + 1)
        .read_to_end(&mut bytes)
        .unwrap_or_else(|_| usage("input-io"));
    (bytes.len() as u64 <= LIMIT).then_some(bytes)
}

fn rejected(code: &str) -> ! {
    println!("{}", json!({"accepted": false, "code": code}));
    std::process::exit(3);
}

/// `receipt <receipt.json> --trust <anchors.json>` (OS-13 (#201), `specs/run/receipt-v1.json`).
/// A receipt missing any field, certificate fields included, is `receipt-encoding`.
fn receipt(args: &[String]) {
    if args.first().map(String::as_str) == Some("--chain") {
        return chain(&args[1..]);
    }
    let [receipt, flag, anchors] = args else {
        usage("unexpected-argument");
    };
    if flag != "--trust" {
        usage("unexpected-argument");
    }
    let (receipt, anchors) = (read(receipt), read(anchors));
    let Some(Ok(anchors)) = anchors.map(|a| serde_json::from_slice::<TrustAnchors>(&a)) else {
        rejected("trust-anchor-encoding");
    };
    let Some(Ok(receipt)) = receipt.map(|r| serde_json::from_slice::<Receipt>(&r)) else {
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

/// `receipt --chain <receipt-1.json> <receipt-2.json> --trust <anchors.json>` (OS-29
/// (#217)): receipt 2's round follows receipt 1's, its parent is receipt 1's released
/// child, that child is in the next context's range, its certificate names release
/// certificate 1 as predecessor, and both receipts verify in full.
///
/// With `--skip <skip.json>` (OS-07 rule D, #195) the round between the two receipts
/// was aborted after reservation and skipped: the skip certificate is the middle link
/// (`verify_chain_across_skip`). A skip file that does not decode is
/// `skip-certificate-encoding`.
fn chain(args: &[String]) {
    let (first, second, skip, anchors) = match args {
        [first, second, flag, anchors] if flag == "--trust" => (first, second, None, anchors),
        [first, second, skip_flag, skip, flag, anchors]
            if skip_flag == "--skip" && flag == "--trust" =>
        {
            (first, second, Some(skip), anchors)
        }
        _ => usage("unexpected-argument"),
    };
    let skip = skip.map(|path| read(path));
    let (first, second, anchors) = (read(first), read(second), read(anchors));
    let Some(Ok(anchors)) = anchors.map(|a| serde_json::from_slice::<TrustAnchors>(&a)) else {
        rejected("trust-anchor-encoding");
    };
    let decode = |r: Option<Vec<u8>>| r.map(|r| serde_json::from_slice::<Receipt>(&r));
    let (Some(Ok(first)), Some(Ok(second))) = (decode(first), decode(second)) else {
        rejected("receipt-encoding");
    };
    let skip = match skip.map(|bytes| bytes.map(|b| serde_json::from_slice::<SkipCertificate>(&b)))
    {
        None => None,
        Some(Some(Ok(skip))) => Some(skip),
        Some(_) => rejected("skip-certificate-encoding"),
    };
    let verdict = match &skip {
        None => verify_chain(&first, &second, &anchors),
        Some(skip) => verify_chain_across_skip(&first, skip, &second, &anchors),
    };
    match verdict {
        Ok(_) => {
            let link = |r: &Receipt| {
                json!({
                    "release_id": hex(&r.certificate.release_id),
                    "certificate_id": r.certificate.id().map(|id| hex(&id)).unwrap_or_default(),
                    "round": r.context.round,
                    "parent_model": r.context.parent.model,
                    "model": r.released.model,
                    "weighted_sum": r.released.weighted_sum,
                    "denominator": r.released.denominator,
                    "run_id": hex(&r.certificate.run_id),
                })
            };
            let mut verdict = json!({
                "accepted": true,
                "profile": second.certificate.profile,
                "chain": [link(&first), link(&second)],
            });
            if let Some(skip) = &skip {
                verdict["skip"] = json!({
                    "release_id": hex(&skip.release_id),
                    "certificate_id": skip.id().map(|id| hex(&id)).unwrap_or_default(),
                    "round": skip.round,
                    "parent": hex(&skip.parent),
                    "child": hex(&skip.child),
                });
            }
            println!("{verdict}");
        }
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
    // Spec order: the envelope's own checks first, then the profile and the round file.
    let Some(envelope) = envelope else {
        rejected("envelope-oversized");
    };
    let (Some(profile), Some(round)) = (profile, round) else {
        if let Err(error) = Envelope::decode(&envelope) {
            rejected(error.0);
        }
        rejected("unsupported-profile");
    };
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
