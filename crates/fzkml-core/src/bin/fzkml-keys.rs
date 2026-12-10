//! Research key management for the pilot-a1 relation (OS-03).
//!
//! fzkml-keys setup --profile <pilot-a1.json> --epoch <n> --out <dir>
//! fzkml-keys show <dir>
//! fzkml-keys revoke <dir> --key-id <hex>
//!
//! Exit 0 success (JSON on stdout); 3 rejected with a registered code; 2 usage or I/O.
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    FIRST_V2_KEY_EPOCH, KeyRegistry, Profile, Verifier, hex, setup_epoch,
};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

enum Failure {
    Usage(&'static str),
    Rejected(ContractError),
}
impl From<ContractError> for Failure {
    fn from(error: ContractError) -> Self {
        if error.0 == "key-file-io" {
            Self::Usage("key-file-io")
        } else {
            Self::Rejected(error)
        }
    }
}

fn option(args: &[String], name: &str) -> Result<String, Failure> {
    let mut found = None;
    let mut i = 0;
    while i < args.len() {
        if args[i] == name {
            let value = args.get(i + 1).ok_or(Failure::Usage("missing-value"))?;
            if found.replace(value.clone()).is_some() {
                return Err(Failure::Usage("repeated-option"));
            }
            i += 2;
        } else {
            i += 1;
        }
    }
    found.ok_or(Failure::Usage("missing-option"))
}
fn parse_id(text: &str) -> Result<[u8; 32], Failure> {
    if text.len() != 64 || !text.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Failure::Usage("key-id-format"));
    }
    let mut out = [0u8; 32];
    for (i, byte) in out.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[2 * i..2 * i + 2], 16)
            .map_err(|_| Failure::Usage("key-id-format"))?;
    }
    Ok(out)
}

fn show(dir: &Path) -> Result<serde_json::Value, Failure> {
    let registry = KeyRegistry::load(dir)?;
    let mut keys = Vec::new();
    for record in &registry.keys {
        let verifier = Verifier::load(&dir.join(&record.verifying_key))?;
        // The same row-to-file checks as resolution, then the setup record (audit only).
        record.check_file(&verifier)?;
        let bytes = std::fs::read(dir.join(&record.setup_record))
            .map_err(|_| Failure::Usage("key-file-io"))?;
        if hex(&Sha256::digest(&bytes)) != record.setup_record_sha256 {
            return Err(Failure::Rejected(ContractError("key-file-digest")));
        }
        keys.push(json!({
            "key_id": record.key_id,
            "verifying_key_sha256": hex(&verifier.key_id()),
            "relation_id": record.relation_id,
            "key_epoch": record.key_epoch,
            "status": record.status,
            "backend": record.backend,
            "parameters_id": record.parameters_id,
        }));
    }
    Ok(json!({"keys": keys}))
}

fn run(args: &[String]) -> Result<serde_json::Value, Failure> {
    match args.first().map(String::as_str) {
        Some("setup") => {
            let profile_bytes = std::fs::read(option(args, "--profile")?)
                .map_err(|_| Failure::Usage("profile-io"))?;
            let profile = Profile::load(&profile_bytes)?;
            let epoch: u32 = option(args, "--epoch")?
                .parse()
                .map_err(|_| Failure::Usage("epoch-format"))?;
            // Epochs 1 and 2 belonged to relation v1 (OS-27, DEC-7); v2 keys start at 3.
            if epoch < FIRST_V2_KEY_EPOCH {
                return Err(ContractError("key-epoch-mismatch").into());
            }
            let out = PathBuf::from(option(args, "--out")?);
            let record = setup_epoch(&out, profile.digest, profile.relation_id, epoch)?;
            Ok(json!({
                "key_id": record.key_id,
                "parameters_id": record.parameters_id,
                "relation_id": record.relation_id,
                "key_epoch": record.key_epoch,
                "profile_sha256": hex(&profile.digest),
            }))
        }
        Some("show") if args.len() == 2 => show(Path::new(&args[1])),
        Some("revoke") if args.len() == 4 => {
            let dir = PathBuf::from(&args[1]);
            let key = parse_id(&option(args, "--key-id")?)?;
            let mut registry = KeyRegistry::load(&dir)?;
            registry.revoke(key)?;
            registry.save(&dir)?;
            Ok(json!({"revoked": hex(&key)}))
        }
        _ => Err(Failure::Usage("usage")),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(value) => println!("{value}"),
        Err(Failure::Usage(reason)) => {
            eprintln!(
                "{reason}\nusage: fzkml-keys setup --profile <file> --epoch <n> --out <dir> | show <dir> | revoke <dir> --key-id <hex>"
            );
            std::process::exit(2);
        }
        Err(Failure::Rejected(error)) => {
            println!("{}", json!({"ok": false, "code": error.0}));
            std::process::exit(3);
        }
    }
}
