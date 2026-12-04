//! One verifier binary (OS-02). Subcommand `contribution` here; `receipt` is added by
//! OS-13 with a checking function supplied by S03. No second verifier binary exists.
//!
//! fzkml-verify contribution --profile <pilot-a1.json> --keys <dir> --round <round.json>
//!                           --envelope <envelope.json>
//!
//! Exit convention (also used by OS-13 and OS-24):
//!   0 accepted, `{"accepted":true,...}` on stdout;
//!   3 rejected, `{"accepted":false,"code":...}` with a code from specs/rejection-codes-v1.json;
//!   2 usage or input/output error, no verdict; any other status is a defect.
use fzkml_core::aggregation::verify_envelope;
use serde_json::json;
use std::path::PathBuf;

const USAGE: &str = "usage: fzkml-verify contribution --profile <file> --keys <dir> --round <file> --envelope <file>";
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

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) != Some("contribution") {
        usage("unknown-subcommand");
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
