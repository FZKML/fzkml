//! `fzkml-run`: research-only operator CLI and role processes for pilot-a1.
//!
//! Exit codes: 0 success, 3 refused with a stable code (JSON `{"code": ...}` on stdout),
//! 2 usage error.
use fzkml_core::ContractError;
use fzkml_core::aggregation::{Ledger, LedgerView, export_receipt, hex};
use fzkml_run::api::{self, Hello};
use fzkml_run::demo::{DemoOptions, Variant, run_demo};
use fzkml_run::roles::{self, Setup};
use fzkml_run::{Result, inspect, keys, ops};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::process::ExitCode;

const USAGE: &str = "usage: fzkml-run <command> [options]

operator setup and keys
  setup --setup DIR [--validity SECONDS]
  keygen --role ROLE --out FILE
  enroll --setup DIR --index N --out FILE [--validity SECONDS] [--not-before UNIX]
  revoke --setup DIR --ledger FILE --index N
  export-revocations --setup DIR --ledger FILE --out FILE
  rotate-authority --setup DIR --ledger FILE
  next-round --setup DIR --ledger FILE --out DIR
  skip --setup DIR --ledger FILE --out FILE

run API (ledger directly, or a running authority with --sockets)
  start   --setup DIR --ledger FILE
  status  --setup DIR (--ledger FILE | --sockets DIR) [--human] [--all]
  events  --setup DIR --ledger FILE [--human]
  cancel  --setup DIR (--ledger FILE | --sockets DIR)
  resume  --setup DIR (--ledger FILE --publish DIR | --sockets DIR)

role processes
  authority   --sockets DIR --setup DIR --ledger FILE --publish DIR [--checkpoint FILE]
  coordinator --sockets DIR --setup DIR [--wait-trigger]
  recipient   --sockets DIR --setup DIR --index N [--durable]
  client      --sockets DIR --setup DIR --index N [--enrollment FILE] [--canary-input]

operations
  backup  --ledger FILE --out FILE
  checkpoint --setup DIR --ledger FILE --out FILE
  restore --setup DIR --backup FILE --ledger FILE --checkpoint FILE
  export-receipt --setup DIR --ledger FILE --out FILE
  recipient-forget --ledger FILE --store FILE (--setup DIR | --round HEX)
  client-forget --setup DIR --ledger FILE --sockets DIR --index N
  accounting-rows --setup DIR --ledger FILE
  accounting-ack --setup DIR --ledger FILE --policy FILE --policy-sha256 HEX
                 --replay FILE --replay-sha256 HEX
  accounting-attest --ledger FILE --receipt FILE --anchors FILE --policy FILE
                    --policy-sha256 HEX --replay FILE --replay-sha256 HEX
                    --accountant-key FILE --accountant-public-key HEX
  check-logs --sockets DIR
  demo --out DIR [--variant a|b] [--rounds 1|2] [--fault K4] [--with-backup-restore]
       [--verifier PATH] [--canary-inputs]

--canary-input and --canary-inputs (per-run client inputs as leak canaries, test only)
need a build with the fault-injection feature.
";

struct Args {
    flags: BTreeMap<String, Option<String>>,
}
impl Args {
    fn parse(rest: &[String]) -> std::result::Result<Self, String> {
        let mut flags = BTreeMap::new();
        let mut i = 0;
        while i < rest.len() {
            let name = rest[i]
                .strip_prefix("--")
                .ok_or_else(|| format!("unexpected argument {}", rest[i]))?;
            let value = rest.get(i + 1).filter(|v| !v.starts_with("--")).cloned();
            if value.is_some() {
                i += 1;
            }
            flags.insert(name.to_string(), value);
            i += 1;
        }
        Ok(Self { flags })
    }
    fn get(&self, name: &str) -> std::result::Result<String, String> {
        self.flags
            .get(name)
            .cloned()
            .flatten()
            .ok_or_else(|| format!("missing --{name}"))
    }
    fn path(&self, name: &str) -> std::result::Result<PathBuf, String> {
        self.get(name).map(PathBuf::from)
    }
    fn opt(&self, name: &str) -> Option<String> {
        self.flags.get(name).cloned().flatten()
    }
    fn has(&self, name: &str) -> bool {
        self.flags.contains_key(name)
    }
    fn number<T: std::str::FromStr>(&self, name: &str) -> std::result::Result<T, String> {
        self.get(name)?
            .parse()
            .map_err(|_| format!("--{name} must be a number"))
    }
}

enum Failure {
    Usage(String),
    Refused(ContractError),
    /// Refused, with the outcome already printed.
    Reported,
}
impl From<ContractError> for Failure {
    fn from(e: ContractError) -> Self {
        Self::Refused(e)
    }
}
impl From<String> for Failure {
    fn from(e: String) -> Self {
        Self::Usage(e)
    }
}

fn print_json<T: serde::Serialize>(value: &T) -> Result<()> {
    println!(
        "{}",
        serde_json::to_string_pretty(value).map_err(|_| ContractError("frame-encoding"))?
    );
    Ok(())
}
/// Open `ledger` as its writer. Only `start` may `create` it: any other command on a
/// mistyped path would report success on a new, empty ledger.
fn writer(setup: &Setup, ledger: &std::path::Path, create: bool) -> Result<Ledger> {
    ops::ledger_present(ledger, create)?;
    let manifest = setup.manifest()?;
    Ledger::open_writer(
        ledger,
        setup.key("authority")?,
        manifest.context.issuer,
        &setup.genesis()?,
    )
}
fn hello(setup: &Setup, operation: &str) -> Result<Hello> {
    Hello::new(
        &setup.manifest()?,
        "operator",
        operation,
        &setup.key("operator")?,
    )
}
fn write_json<T: serde::Serialize>(path: &std::path::Path, value: &T) -> Result<()> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|_| ContractError("frame-encoding"))?;
    std::fs::write(path, bytes).map_err(|_| ContractError("setup-write"))
}

/// The canary-input switches exist only in `fault-injection` (test) builds.
fn canary_flag(a: &Args, name: &str) -> std::result::Result<(), Failure> {
    if a.has(name) && !cfg!(feature = "fault-injection") {
        return Err(Failure::Usage(format!(
            "--{name} needs a build with the fault-injection feature"
        )));
    }
    Ok(())
}

fn trusted_replay(a: &Args) -> std::result::Result<fzkml_run::accounting::TrustedReplay, Failure> {
    Ok(fzkml_run::accounting::ReplayArtifact::checked(
        &keys::read_private(&a.path("replay")?)?,
        fzkml_run::hex_id(&a.get("replay-sha256")?)?,
        &roles::read_file(&a.path("policy")?)?,
        fzkml_run::hex_id(&a.get("policy-sha256")?)?,
    )?)
}

fn run(command: &str, a: &Args) -> std::result::Result<(), Failure> {
    let setup = || a.path("setup").map(Setup);
    match command {
        "setup" => {
            let dir = a.path("setup")?;
            let validity = a
                .opt("validity")
                .map_or(Ok(3600), |_| a.number("validity"))?;
            print_json(&roles::setup(
                &dir,
                validity,
                keys::now().saturating_sub(60),
            )?)?;
        }
        "keygen" => {
            let (_, file) = keys::generate(&a.get("role")?, None, 1)?;
            file.save(&a.path("out")?)?;
            print_json(&serde_json::json!({
                "role": file.role, "key_id": file.header.key_id, "public_key": file.public_key,
            }))?;
        }
        "enroll" => {
            let s = setup()?;
            let index: usize = a.number("index")?;
            let manifest = s.manifest()?;
            let credential = s.credential(index)?;
            let validity = a
                .opt("validity")
                .map_or(Ok(3600), |_| a.number("validity"))?;
            let not_before = a
                .opt("not-before")
                .map_or(Ok(keys::now().saturating_sub(60)), |_| {
                    a.number("not-before")
                })?;
            let enrollment = keys::Enrollment::issue(
                &s.key("issuer")?,
                "client",
                credential.public_key,
                manifest.session,
                not_before,
                validity,
            )?;
            write_json(&a.path("out")?, &enrollment)?;
        }
        "revoke" => {
            let s = setup()?;
            let index: usize = a.number("index")?;
            let serial = s.credential(index)?.serial;
            writer(&s, &a.path("ledger")?, false)?.revoke(serial)?;
            print_json(&serde_json::json!({"revoked": hex(&serial)}))?;
        }
        "export-revocations" => {
            let s = setup()?;
            let ledger = writer(&s, &a.path("ledger")?, false)?;
            let list = keys::RevocationList::export(&ledger, &s.key("authority")?)?;
            write_json(&a.path("out")?, &list)?;
        }
        "rotate-authority" => {
            print_json(&roles::rotate_authority(&setup()?, &a.path("ledger")?)?)?;
        }
        "next-round" => {
            print_json(&roles::next_round(
                &setup()?,
                &a.path("ledger")?,
                &a.path("out")?,
            )?)?;
        }
        "skip" => {
            print_json(&roles::skip_round(
                &setup()?,
                &a.path("ledger")?,
                &a.path("out")?,
            )?)?;
        }
        "start" => {
            let s = setup()?;
            let mut ledger = writer(&s, &a.path("ledger")?, true)?;
            let (run_id, created) = api::start(&mut ledger, &s.manifest()?, &hello(&s, "start")?)?;
            print_json(&serde_json::json!({"run_id": hex(&run_id), "created": created}))?;
        }
        "status" | "cancel" | "resume" => {
            let s = setup()?;
            let status = if let Some(sockets) = a.opt("sockets") {
                let value = roles::operator_request(&PathBuf::from(sockets), &s, command)?;
                serde_json::from_value(value).map_err(|_| ContractError("frame-encoding"))?
            } else if command == "status" {
                let ledger = a.path("ledger")?;
                if a.has("all") {
                    let all = inspect::all(&ledger)?;
                    if a.has("human") {
                        for s in &all {
                            println!("{}", inspect::human_status(s));
                        }
                    } else {
                        print_json(&all)?;
                    }
                    return Ok(());
                }
                let run_id = s.manifest()?.run_id()?;
                inspect::operator_status(&ledger, run_id, &s.key("operator")?)?
            } else {
                let mut ledger = writer(&s, &a.path("ledger")?, false)?;
                if command == "cancel" {
                    api::cancel(&mut ledger, &hello(&s, "cancel")?)?
                } else {
                    api::resume(&mut ledger, &hello(&s, "resume")?, &a.path("publish")?)?
                }
            };
            if a.has("human") {
                print!("{}", inspect::human_status(&status));
            } else {
                print_json(&status)?;
            }
        }
        "events" => {
            let s = setup()?;
            let run_id = s.manifest()?.run_id()?;
            let events = inspect::operator_events(&a.path("ledger")?, run_id, &s.key("operator")?)?;
            if a.has("human") {
                print!("{}", inspect::human_events(&events));
            } else {
                print_json(&events)?;
            }
        }
        "accounting-rows" | "accounting-ack" => {
            let setup = setup()?;
            let path = a.path("ledger")?;
            let view = LedgerView::open(&path)?;
            let context = fzkml_run::accounting::context_for_operator(
                &view,
                setup.manifest()?.run_id()?,
                &setup.key("operator")?,
            )?;
            let snapshot = fzkml_run::accounting::state(&view, context)?;
            if command == "accounting-rows" {
                print_json(&snapshot)?;
            } else {
                let replay = trusted_replay(a)?;
                replay.check_coverage(&snapshot, context)?;
                drop(view);
                let mut ledger = writer(&setup, &path, false)?;
                print_json(&fzkml_run::accounting::acknowledge(
                    &mut ledger,
                    context,
                    &replay,
                )?)?;
            }
        }
        "accounting-attest" => {
            let path = a.path("ledger")?;
            let view = LedgerView::open(&path)?;
            let directory = path
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(std::path::Path::new("."));
            let replay = trusted_replay(a)?;
            let key = fzkml_run::accounting::signer(
                &a.path("accountant-key")?,
                fzkml_run::hex_id(&a.get("accountant-public-key")?)?,
            )?;
            let anchors = serde_json::from_slice(&roles::read_file(&a.path("anchors")?)?)
                .map_err(|_| ContractError("receipt-encoding"))?;
            let file = fzkml_run::accounting::attest(
                &view,
                &keys::read_private(&a.path("receipt")?)?,
                &anchors,
                replay.terminal()?,
                &key,
                directory,
            )?;
            print_json(&serde_json::json!({"attestation": file}))?;
        }
        "authority" => roles::run_authority(roles::AuthorityOptions {
            sockets: a.path("sockets")?,
            setup: setup()?,
            ledger: a.path("ledger")?,
            publish: a.path("publish")?,
            checkpoint: a.opt("checkpoint").map(PathBuf::from),
        })?,
        "coordinator" => roles::run_coordinator(roles::CoordinatorOptions {
            sockets: a.path("sockets")?,
            setup: setup()?,
            wait_trigger: a.has("wait-trigger"),
        })?,
        "recipient" => roles::run_recipient(roles::RecipientOptions {
            sockets: a.path("sockets")?,
            setup: setup()?,
            index: a.number("index")?,
            durable: a.has("durable"),
        })?,
        "client" => {
            canary_flag(a, "canary-input")?;
            let outcome = roles::run_client(roles::ClientOptions {
                sockets: a.path("sockets")?,
                setup: setup()?,
                index: a.number("index")?,
                enrollment: a.opt("enrollment").map(PathBuf::from),
                canary_input: a.has("canary-input"),
            })?;
            println!(
                "{}",
                serde_json::to_string(&outcome).map_err(|_| ContractError("frame-encoding"))?
            );
            if outcome.code.is_some() {
                return Err(Failure::Reported);
            }
        }
        "backup" => print_json(&ops::backup(&a.path("ledger")?, &a.path("out")?)?)?,
        "checkpoint" => {
            let s = setup()?;
            let ledger = writer(&s, &a.path("ledger")?, false)?;
            let checkpoint = ops::Checkpoint::create(&ledger, &s.key("authority")?)?;
            checkpoint.save(&a.path("out")?)?;
            print_json(&checkpoint)?;
        }
        "restore" => {
            let s = setup()?;
            let checkpoint = ops::Checkpoint::load(&a.path("checkpoint")?)?;
            print_json(&ops::restore_fencing(
                &a.path("backup")?,
                &a.path("ledger")?,
                &checkpoint,
                &s.key("authority")?,
                s.manifest()?.context.issuer,
                &s.genesis()?,
            )?)?;
        }
        "export-receipt" => {
            let s = setup()?;
            let view = LedgerView::open(&a.path("ledger")?)?;
            let receipt = export_receipt(&view, s.manifest()?.context.id()?, &s.verifier()?)?;
            write_json(&a.path("out")?, &receipt)?;
            print_json(&serde_json::json!({"release_id": hex(&receipt.released.release_id)}))?;
        }
        "recipient-forget" => {
            let round = match a.opt("round") {
                Some(text) => fzkml_run::hex_id(&text)?,
                None => setup()?.manifest()?.context.id()?,
            };
            print_json(&ops::forget_recipient(
                &a.path("ledger")?,
                &a.path("store")?,
                round,
            )?)?;
        }
        "client-forget" => {
            print_json(&fzkml_run::forget_client(
                &setup()?,
                &a.path("ledger")?,
                &a.path("sockets")?,
                a.number("index")?,
            )?)?;
        }
        "check-logs" => {
            let dir = a.path("sockets")?.join("logs");
            let mut lines = 0;
            let entries = std::fs::read_dir(&dir).map_err(|_| ContractError("setup-read"))?;
            for entry in entries.flatten() {
                lines += ops::check_log_file(&entry.path())?;
            }
            print_json(&serde_json::json!({"checked_lines": lines}))?;
        }
        "demo" => {
            canary_flag(a, "canary-inputs")?;
            let bin = std::env::current_exe().map_err(|_| ContractError("setup-read"))?;
            let verifier = match a.opt("verifier") {
                Some(p) => PathBuf::from(p),
                None => bin.with_file_name("fzkml-verify"),
            };
            let variant = match a.opt("variant").as_deref() {
                None | Some("a") | Some("A") => Variant::A,
                Some("b") | Some("B") => Variant::B,
                Some(other) => return Err(Failure::Usage(format!("unknown variant {other}"))),
            };
            let rounds: u32 = a.opt("rounds").map_or(Ok(1), |_| a.number("rounds"))?;
            if !(rounds == 1 || (rounds == 2 && variant == Variant::A)) {
                return Err(Failure::Usage(
                    "--rounds is 1, or 2 with variant a (OS-29: no claim beyond two rounds)".into(),
                ));
            }
            let report = run_demo(&DemoOptions {
                bin,
                verifier,
                output: a.path("out")?,
                variant,
                with_backup_restore: a.has("with-backup-restore"),
                authority_fault: a.opt("fault"),
                rounds,
                canary_inputs: a.has("canary-inputs"),
            })?;
            for step in &report.steps {
                println!("{step}");
            }
            println!("outcome {} (report: demo-report.json)", report.outcome);
        }
        _ => return Err(Failure::Usage(format!("unknown command {command}"))),
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    let Some(command) = args.get(1) else {
        eprint!("{USAGE}");
        return ExitCode::from(2);
    };
    if command == "--help" || command == "help" {
        print!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    let result = Args::parse(&args[2..])
        .map_err(Failure::Usage)
        .and_then(|a| run(command, &a));
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(Failure::Usage(message)) => {
            eprintln!("{message}\n\n{USAGE}");
            ExitCode::from(2)
        }
        Err(Failure::Reported) => ExitCode::from(3),
        Err(Failure::Refused(e)) => {
            println!(
                "{}",
                serde_json::json!({"code": e.0, "explanation": api::explain(e.0)})
            );
            ExitCode::from(3)
        }
    }
}
