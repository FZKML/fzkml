//! Multi-process synthetic round (OS-13 (#201)). Starts nine processes (authority,
//! coordinator, three recipients, three clients and a separate verifier), completes one
//! pilot-a1 round (36/4 -> 9) with three genuine Groth16 proofs, drops recipient 3 after
//! acknowledgement (threshold 2 of 3), restarts the authority after fault point K4, and
//! has `fzkml-verify receipt` accept the receipt and reject five mutations.
//!
//! One host, one user, synthetic inputs, operator-run setup. The verifier shares the Rust
//! core with the prover: a separate process, not a second implementation.
use crate::api::{self, Hello, Status};
use crate::roles::{Setup, setup};
use crate::{Result, ensure, ops};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    LedgerRead, LedgerView, Receipt, VerifyingParameters, export_receipt, hash, hex, unhex,
};
use serde::Serialize;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Variant {
    /// Recipient 3 dropped after acknowledgement; authority restart at K4; release.
    A,
    /// Recipient 3 lost before acknowledging; the operator aborts without disclosure.
    B,
}

pub struct DemoOptions {
    pub bin: PathBuf,
    pub verifier: PathBuf,
    pub output: PathBuf,
    pub variant: Variant,
    pub with_backup_restore: bool,
    /// Restart the authority at this fault point (the binary must be built with
    /// `--features fault-injection`); `None` runs without a crash.
    pub authority_fault: Option<String>,
}

pub struct Cluster {
    pub bin: PathBuf,
    pub setup: Setup,
    pub sockets: PathBuf,
    pub ledger: PathBuf,
    pub publish: PathBuf,
    pub children: BTreeMap<String, Child>,
    pub pids: BTreeMap<String, Vec<u32>>,
}
fn private_dir(path: &Path) -> Result<()> {
    std::fs::create_dir_all(path).map_err(|_| ContractError("setup-write"))?;
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700))
        .map_err(|_| ContractError("setup-write"))
}
impl Cluster {
    /// Create setup and directories and start the run (operator `start`).
    pub fn new(bin: &Path, root: &Path) -> Result<Self> {
        private_dir(root)?;
        let setup_dir = root.join("setup");
        private_dir(&setup_dir)?;
        setup(&setup_dir, 3600, crate::keys::now().saturating_sub(60))?;
        let sockets = root.join("run");
        private_dir(&sockets)?;
        let authority = root.join("authority");
        private_dir(&authority)?;
        let cluster = Self {
            bin: bin.into(),
            setup: Setup(setup_dir),
            sockets,
            ledger: authority.join("ledger.sqlite"),
            publish: root.join("published"),
            children: BTreeMap::new(),
            pids: BTreeMap::new(),
        };
        cluster.start()?;
        Ok(cluster)
    }
    pub fn start(&self) -> Result<Status> {
        let manifest = self.setup.manifest()?;
        let mut ledger = fzkml_core::aggregation::Ledger::open_writer(
            &self.ledger,
            self.setup.key("authority")?,
            manifest.context.issuer,
            &self.setup.genesis()?,
        )?;
        let operator = self.setup.key("operator")?;
        api::start(
            &mut ledger,
            &manifest,
            &Hello::new(&manifest, "operator", "start", &operator)?,
        )?;
        api::status(
            &ledger,
            &Hello::new(&manifest, "operator", "status", &operator)?,
            None,
        )
    }
    fn common(&self, cmd: &mut Command) {
        cmd.arg("--sockets")
            .arg(&self.sockets)
            .arg("--setup")
            .arg(&self.setup.0)
            .stdin(Stdio::null());
    }
    pub fn spawn(&mut self, name: &str, args: &[&str], env: &[(&str, &str)]) -> Result<u32> {
        // "client-2#refused" and "authority#restarted" name a second process of a role.
        let role = name.split('#').next().unwrap_or(name);
        let mut cmd = Command::new(&self.bin);
        let subcommand = if role.starts_with("recipient") {
            "recipient"
        } else if role.starts_with("client") {
            "client"
        } else {
            role
        };
        cmd.arg(subcommand);
        self.common(&mut cmd);
        cmd.args(args);
        if subcommand == "authority" {
            cmd.arg("--ledger")
                .arg(&self.ledger)
                .arg("--publish")
                .arg(&self.publish);
        }
        cmd.env_remove("FZKML_FAULT");
        for (k, v) in env {
            cmd.env(k, v);
        }
        cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
        let child = cmd.spawn().map_err(|_| ContractError("role-spawn"))?;
        let pid = child.id();
        self.pids.entry(name.into()).or_default().push(pid);
        self.children.insert(name.into(), child);
        Ok(pid)
    }
    /// Wait until `role` has bound its socket. Startup loads the Groth16 parameters,
    /// which takes far longer in a debug build on a loaded host, so the bound is
    /// generous (10 minutes); a role process that has already exited fails at once.
    pub fn wait_socket(&mut self, role: &str) -> Result<()> {
        let path = crate::transport::socket_path(&self.sockets, role);
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(600) {
            if path.exists() {
                return Ok(());
            }
            let mut running = false;
            for (name, child) in self.children.iter_mut() {
                if name.split('#').next() == Some(role) {
                    running |= matches!(child.try_wait(), Ok(None));
                }
            }
            if !running {
                return Err(ContractError("role-unavailable"));
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        Err(ContractError("role-timeout"))
    }
    /// Wait for a child to exit (bounded) and return (exit code, stdout).
    pub fn wait(&mut self, name: &str, limit: Duration) -> Result<(Option<i32>, String)> {
        let mut child = self
            .children
            .remove(name)
            .ok_or(ContractError("role-unavailable"))?;
        let start = Instant::now();
        loop {
            if let Ok(Some(status)) = child.try_wait() {
                let mut out = String::new();
                if let Some(mut stdout) = child.stdout.take() {
                    use std::io::Read;
                    let _ = stdout.read_to_string(&mut out);
                }
                return Ok((status.code(), out));
            }
            if start.elapsed() > limit {
                let _ = child.kill();
                let _ = child.wait();
                return Err(ContractError("role-timeout"));
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }
    pub fn kill(&mut self, name: &str) {
        if let Some(mut child) = self.children.remove(name) {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    pub fn kill_all(&mut self) {
        let names: Vec<_> = self.children.keys().cloned().collect();
        for name in names {
            self.kill(&name);
        }
    }
    pub fn operator(&self, operation: &str) -> Result<serde_json::Value> {
        crate::roles::operator_request(&self.sockets, &self.setup, operation)
    }
    pub fn start_roles(&mut self, recipients: &[u8], authority_env: &[(&str, &str)]) -> Result<()> {
        self.spawn("authority", &[], authority_env)?;
        self.wait_socket("authority")?;
        for i in recipients {
            let index = i.to_string();
            self.spawn(
                &format!("recipient-{i}"),
                &["--index", &index, "--durable"],
                &[],
            )?;
            self.wait_socket(&format!("recipient-{i}"))?;
        }
        self.spawn("coordinator", &["--wait-trigger"], &[])?;
        self.wait_socket("coordinator")
    }
    pub fn client(&mut self, name: &str, index: usize, extra: &[&str]) -> Result<u32> {
        let index = index.to_string();
        let mut args = vec!["--index", index.as_str()];
        args.extend_from_slice(extra);
        self.spawn(name, &args, &[])
    }
}

impl Drop for Cluster {
    fn drop(&mut self) {
        self.kill_all();
    }
}

#[derive(Serialize)]
pub struct Mutation {
    pub name: &'static str,
    pub exit: Option<i32>,
    pub code: Option<String>,
}
#[derive(Serialize)]
pub struct DemoReport {
    pub version: &'static str,
    pub variant: String,
    pub run_id: String,
    pub outcome: String,
    pub release_id: Option<String>,
    pub model: Option<i64>,
    pub weighted_sum: Option<i64>,
    pub denominator: Option<u32>,
    pub pids: BTreeMap<String, Vec<u32>>,
    pub distinct_pids: usize,
    pub steps: Vec<String>,
    pub refused_client_status: Option<serde_json::Value>,
    pub authority_fault_exit: Option<i32>,
    pub verifier: Option<serde_json::Value>,
    pub verifier_exit: Option<i32>,
    pub mutations: Vec<Mutation>,
    pub final_status: serde_json::Value,
    pub wall_seconds: f64,
    pub per_process: Vec<serde_json::Value>,
    pub socket_bytes: u64,
    pub receipt_bytes: Option<u64>,
    pub phase_seconds: BTreeMap<String, f64>,
    pub backup_restore: Option<serde_json::Value>,
    pub limitations: Vec<&'static str>,
}

fn verify_process(
    verifier: &Path,
    receipt: &Path,
    anchors: &Path,
) -> Result<(Option<i32>, String)> {
    let output = Command::new(verifier)
        .arg("receipt")
        .arg(receipt)
        .arg("--trust")
        .arg(anchors)
        .env_clear()
        .output()
        .map_err(|_| ContractError("verifier-spawn"))?;
    Ok((
        output.status.code(),
        String::from_utf8_lossy(&output.stdout).trim().to_string(),
    ))
}

fn mutate(receipt: &Receipt, name: &str) -> Result<Receipt> {
    let mut r = receipt.clone();
    match name {
        "changed_model" => r.released.model += 1,
        "removed_contribution" => {
            r.accepted.pop();
        }
        "swapped_share" => {
            ensure(r.shares.len() >= 2, "threshold-unavailable")?;
            let first = r.shares[0].share.clone();
            r.shares[0].share = r.shares[1].share.clone();
            r.shares[1].share = first;
        }
        "wrong_verifying_key" => {
            let other = fzkml_core::aggregation::Parameters::setup()?;
            r.verifying_key = hex(&other.verifying()?.to_bytes()?);
        }
        "foreign_permit" => {
            let foreign = SigningKey::generate(&mut rand::rngs::OsRng);
            let body = hash(
                "release-permit-v1",
                &(
                    r.permit.context,
                    r.permit.accepted_root,
                    r.permit.release_id,
                ),
            )?;
            r.permit.signature = crate::sign(&foreign, body);
        }
        _ => return Err(ContractError("unknown-mutation")),
    }
    Ok(r)
}

fn collect_metrics(sockets: &Path) -> (Vec<serde_json::Value>, u64, BTreeMap<String, f64>) {
    let mut per = Vec::new();
    let mut bytes = 0;
    let mut phases = BTreeMap::new();
    if let Ok(entries) = std::fs::read_dir(sockets.join("metrics")) {
        let mut paths: Vec<_> = entries.flatten().map(|e| e.path()).collect();
        paths.sort();
        for path in paths {
            if let Ok(value) = std::fs::read(&path)
                .ok()
                .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
                .ok_or(())
            {
                bytes += value["socket_bytes_sent"].as_u64().unwrap_or(0);
                if let Some(map) = value["phase_seconds"].as_object() {
                    for (k, v) in map {
                        *phases
                            .entry(format!("{}:{k}", value["role"].as_str().unwrap_or("?")))
                            .or_insert(0.0) += v.as_f64().unwrap_or(0.0);
                    }
                }
                per.push(serde_json::json!({
                    "role": value["role"], "pid": value["pid"],
                    "peak_rss_kb": value["peak_rss_kb"],
                    "socket_bytes_sent": value["socket_bytes_sent"],
                    "socket_bytes_received": value["socket_bytes_received"],
                }));
            }
        }
    }
    (per, bytes, phases)
}

const LIMITATIONS: [&str; 6] = [
    "One host, one user, synthetic inputs, operator-run setup; process separation is not operator independence (DEC-6).",
    "Same-host Unix sockets in a 0700 directory; no network confidentiality. The packet frame is the unencrypted OS-28 (#216) stand-in.",
    "The verifier shares the Rust core with the prover: a separate process, not a second implementation.",
    "Recipient dropout at threshold only; all three clients are required to freeze, so client dropout is unsupported in this profile.",
    "Profile, relation and key epoch are bound by the signed manifest, not by the proof, until OS-27 (#215). The receipt is internal and carries the coordinator view.",
    "One run is not a performance study; no scale statement follows.",
];

pub fn run_demo(o: &DemoOptions) -> Result<DemoReport> {
    let begin = Instant::now();
    if o.output.exists() {
        ensure(
            std::fs::read_dir(&o.output)
                .map(|mut d| d.next().is_none())
                .unwrap_or(false),
            "output-not-empty",
        )?;
    }
    let mut cluster = Cluster::new(&o.bin, &o.output)?;
    let manifest = cluster.setup.manifest()?;
    let run_id = hex(&manifest.run_id()?);
    let mut steps = vec![format!("1 setup and operator start: run {run_id}")];
    let mut report = DemoReport {
        version: "fzkml-demo-report-v1",
        variant: format!("{:?}", o.variant),
        run_id,
        outcome: String::new(),
        release_id: None,
        model: None,
        weighted_sum: None,
        denominator: None,
        pids: BTreeMap::new(),
        distinct_pids: 0,
        steps: vec![],
        refused_client_status: None,
        authority_fault_exit: None,
        verifier: None,
        verifier_exit: None,
        mutations: vec![],
        final_status: serde_json::Value::Null,
        wall_seconds: 0.0,
        per_process: vec![],
        socket_bytes: 0,
        receipt_bytes: None,
        phase_seconds: BTreeMap::new(),
        backup_restore: None,
        limitations: LIMITATIONS.to_vec(),
    };
    let limit = Duration::from_secs(180);
    if o.variant == Variant::B {
        cluster.start_roles(&[1, 2], &[])?;
        steps.push("2 authority, recipients 1-2 and coordinator started; recipient 3 lost before any acknowledgement".into());
        for i in 1..=3 {
            cluster.client(&format!("client-{i}"), i, &[])?;
        }
        for i in 1..=3 {
            let (code, out) = cluster.wait(&format!("client-{i}"), limit)?;
            steps.push(format!("3 client-{i} exit {code:?}: {}", out.trim()));
        }
        let cancelled = cluster.operator("cancel")?;
        steps.push("4 operator cancel: round aborted before any disclosure".into());
        report.final_status = cancelled;
        let status: Status = serde_json::from_value(report.final_status.clone())
            .map_err(|_| ContractError("frame-encoding"))?;
        ensure(
            status.phase == "aborted"
                && status.disclosure_class == "none"
                && status.release.is_none(),
            "variant-b-disclosed",
        )?;
        report.outcome = "aborted-without-disclosure".into();
    } else {
        let fault: Vec<(&str, &str)> = o
            .authority_fault
            .as_deref()
            .map(|f| vec![("FZKML_FAULT", f)])
            .unwrap_or_default();
        cluster.start_roles(&[1, 2, 3], &fault)?;
        steps.push(format!(
            "2 authority (fault {:?}), recipients 1-3 (durable stores) and coordinator started",
            o.authority_fault
        ));
        // A client with an expired enrollment is refused at hello and visible in status.
        let issuer = cluster.setup.key("issuer")?;
        let client2 = cluster.setup.credential(2)?;
        let expired = crate::keys::Enrollment::issue(
            &issuer,
            "client",
            client2.public_key,
            manifest.session,
            crate::keys::now() - 7200,
            60,
        )?;
        let expired_path = o.output.join("run/expired-enrollment.json");
        std::fs::write(
            &expired_path,
            serde_json::to_vec(&expired).map_err(|_| ContractError("frame-encoding"))?,
        )
        .map_err(|_| ContractError("setup-write"))?;
        let path = expired_path.to_string_lossy().to_string();
        cluster.client("client-2#refused", 2, &["--enrollment", &path])?;
        let (code, out) = cluster.wait("client-2#refused", limit)?;
        steps.push(format!(
            "3 client-2 with an expired enrollment: exit {code:?} {}",
            out.trim()
        ));
        let refused = cluster.operator("status")?;
        let status: Status =
            serde_json::from_value(refused.clone()).map_err(|_| ContractError("frame-encoding"))?;
        ensure(
            status.submissions[1].state == "rejected"
                && status.submissions[1].code.as_deref() == Some("enrollment-expired"),
            "refused-client-not-visible",
        )?;
        report.refused_client_status = Some(refused);
        for i in 1..=3 {
            cluster.client(&format!("client-{i}"), i, &[])?;
        }
        for i in 1..=3 {
            let (code, out) = cluster.wait(&format!("client-{i}"), limit)?;
            ensure(code == Some(0), "client-failed")?;
            steps.push(format!("4 client-{i} accepted: {}", out.trim()));
        }
        cluster.kill("recipient-3");
        steps.push(
            "5 recipient-3 killed after acknowledging every packet (dropout at threshold)".into(),
        );
        std::fs::write(cluster.sockets.join("release.go"), b"go")
            .map_err(|_| ContractError("setup-write"))?;
        if o.authority_fault.is_some() {
            let (code, _) = cluster.wait("authority", limit)?;
            report.authority_fault_exit = code;
            steps.push(format!(
                "6 authority exited at {:?} with {code:?}; restarted",
                o.authority_fault
            ));
            cluster.spawn("authority#restarted", &[], &[])?;
        }
        let (code, _) = cluster.wait("coordinator", limit)?;
        ensure(code == Some(0), "coordinator-failed")?;
        let released: fzkml_core::aggregation::Released = serde_json::from_slice(
            &std::fs::read(cluster.sockets.join("coordinator-result.json"))
                .map_err(|_| ContractError("setup-read"))?,
        )
        .map_err(|_| ContractError("frame-encoding"))?;
        ensure(
            released.model == 9 && released.weighted_sum == 36 && released.denominator == 4,
            "synthetic-reference-mismatch",
        )?;
        steps.push(format!(
            "7 released {} : 36/4 -> 9",
            hex(&released.release_id)
        ));
        report.release_id = Some(hex(&released.release_id));
        report.model = Some(released.model);
        report.weighted_sum = Some(released.weighted_sum);
        report.denominator = Some(released.denominator);
        report.final_status = cluster.operator("status")?;
        cluster.kill_all();
        // Receipt export (read-only) and fresh-process verification.
        let view = LedgerView::open(&cluster.ledger)?;
        let verifying = VerifyingParameters::from_bytes(
            &std::fs::read(cluster.setup.0.join("verifying-key.bin"))
                .map_err(|_| ContractError("setup-read"))?,
        )?;
        let receipt = export_receipt(&view, released.context, &verifying)?;
        let receipt_path = o.output.join(format!("{}.json", hex(&released.release_id)));
        let bytes =
            serde_json::to_vec_pretty(&receipt).map_err(|_| ContractError("frame-encoding"))?;
        std::fs::write(&receipt_path, &bytes).map_err(|_| ContractError("setup-write"))?;
        report.receipt_bytes = Some(bytes.len() as u64);
        let anchors = o.output.join("anchors.json");
        std::fs::copy(cluster.setup.0.join("anchors.json"), &anchors)
            .map_err(|_| ContractError("setup-write"))?;
        let (code, out) = verify_process(&o.verifier, &receipt_path, &anchors)?;
        report.verifier_exit = code;
        report.verifier = serde_json::from_str(&out).ok();
        ensure(code == Some(0), "receipt-rejected")?;
        steps.push("8 fzkml-verify receipt accepted (exit 0) in a clean environment".into());
        let dir = o.output.join("mutations");
        std::fs::create_dir_all(&dir).map_err(|_| ContractError("setup-write"))?;
        for name in [
            "changed_model",
            "removed_contribution",
            "swapped_share",
            "wrong_verifying_key",
            "foreign_permit",
        ] {
            let path = dir.join(format!("{name}.json"));
            std::fs::write(
                &path,
                serde_json::to_vec(&mutate(&receipt, name)?)
                    .map_err(|_| ContractError("frame-encoding"))?,
            )
            .map_err(|_| ContractError("setup-write"))?;
            let (exit, out) = verify_process(&o.verifier, &path, &anchors)?;
            let code = serde_json::from_str::<serde_json::Value>(&out)
                .ok()
                .and_then(|v| v["code"].as_str().map(String::from));
            ensure(exit == Some(3), "mutation-accepted")?;
            report.mutations.push(Mutation { name, exit, code });
        }
        steps.push("9 five receipt mutations rejected (exit 3)".into());
        if o.with_backup_restore {
            let backup_path = o.output.join("authority/backup.sqlite");
            let ledger = fzkml_core::aggregation::Ledger::open_writer(
                &cluster.ledger,
                cluster.setup.key("authority")?,
                manifest.context.issuer,
                &cluster.setup.genesis()?,
            )?;
            let checkpoint = ops::Checkpoint::create(&ledger, &cluster.setup.key("authority")?)?;
            drop(ledger);
            // Checkpoint first, then the backup: the backup is never older than it.
            let backup = ops::backup(&cluster.ledger, &backup_path)?;
            let checkpoint_path = o.output.join("checkpoint.json");
            checkpoint.save(&checkpoint_path)?;
            let restored = o.output.join("authority/restored.sqlite");
            let start = Instant::now();
            let reconciliation = ops::restore(
                &backup_path,
                &restored,
                &checkpoint,
                manifest.context.authority,
            )?;
            let seconds = start.elapsed().as_secs_f64();
            report.backup_restore = Some(serde_json::json!({
                "backup_bytes": backup.bytes,
                "restore_seconds": seconds,
                "reconciliation": reconciliation,
            }));
            steps.push("10 backup, checkpoint and restore reconciled: same release ids".into());
        }
        let _ = view.verify_events()?;
        report.outcome = "released".into();
    }
    cluster.kill_all();
    report.steps = steps;
    report.pids = cluster.pids.clone();
    let mut all: Vec<u32> = report.pids.values().flatten().copied().collect();
    all.sort_unstable();
    all.dedup();
    report.distinct_pids = all.len();
    let (per, bytes, phases) = collect_metrics(&cluster.sockets);
    report.per_process = per;
    report.socket_bytes = bytes;
    report.phase_seconds = phases;
    report.wall_seconds = begin.elapsed().as_secs_f64();
    let text = serde_json::to_vec_pretty(&report).map_err(|_| ContractError("frame-encoding"))?;
    std::fs::write(o.output.join("demo-report.json"), text)
        .map_err(|_| ContractError("setup-write"))?;
    let _ = unhex;
    Ok(report)
}
