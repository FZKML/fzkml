//! Multi-process synthetic round (OS-13 (#201)). Starts nine processes (authority,
//! coordinator, three recipients, three clients and a separate verifier), completes one
//! pilot-a1 round (36/4 -> 9) with three genuine Groth16 proofs, drops recipient 3 after
//! acknowledgement (threshold 2 of 3), restarts the authority after fault point K4, and
//! has `fzkml-verify receipt` accept the receipt and reject five mutations.
//!
//! With `rounds: 2` (OS-29 (#217)) a fresh authority process on the same ledger reports
//! round 1 released, round 2 runs as a second run whose parent is round 1's released
//! child (40/4 -> 10), round 1 runs again on an independent ledger under the same setup,
//! and `fzkml-verify receipt --chain` accepts the chain and rejects five broken variants.
//!
//! One host, one user, synthetic inputs, operator-run setup. The verifier shares the Rust
//! core with the prover: a separate process, not a second implementation.
use crate::api::{self, Hello, Status};
use crate::canary::{self, CanaryFile, RoundCanary};
use crate::roles::{Setup, next_round_setup, setup};
use crate::{Result, ensure, ops};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    LedgerRead, LedgerView, Receipt, Released, export_receipt, hash, hex, unhex,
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
    /// 1 (default) or 2 connected rounds on one authority ledger (variant A only).
    pub rounds: u32,
    /// Test only (`fault-injection` builds): clients prove per-run canary inputs derived
    /// from the run id (`canary`), the oracle is the plain computation over them, and the
    /// canaries are written to `canary::FILE`. `false` keeps `FIXTURE` and `REFERENCE`.
    pub canary_inputs: bool,
}

pub struct Cluster {
    pub bin: PathBuf,
    pub setup: Setup,
    pub sockets: PathBuf,
    pub ledger: PathBuf,
    pub publish: PathBuf,
    pub children: BTreeMap<String, Child>,
    pub pids: BTreeMap<String, Vec<u32>>,
    started: BTreeMap<u32, Instant>,
    /// Wall seconds from spawn to exit (or kill) per process id.
    pub lifetimes: BTreeMap<u32, f64>,
    /// Start clients with `--canary-input` (per-run canary inputs; test builds only).
    pub canary_inputs: bool,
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
        Self::with_setup(bin, root, Setup(setup_dir))
    }
    /// A cluster with its own ledger, sockets and publish directory under `root` for an
    /// existing operator setup; starts the setup's run on that (new) ledger.
    pub fn with_setup(bin: &Path, root: &Path, setup: Setup) -> Result<Self> {
        private_dir(root)?;
        let sockets = root.join("run");
        private_dir(&sockets)?;
        let authority = root.join("authority");
        private_dir(&authority)?;
        let cluster = Self {
            bin: bin.into(),
            setup,
            sockets,
            ledger: authority.join("ledger.sqlite"),
            publish: root.join("published"),
            children: BTreeMap::new(),
            pids: BTreeMap::new(),
            started: BTreeMap::new(),
            lifetimes: BTreeMap::new(),
            canary_inputs: false,
        };
        cluster.start()?;
        Ok(cluster)
    }
    /// Switch to the next round's setup and sockets directory and start its run on the
    /// same ledger (OS-29 (#217)). Call after `kill_all`: every role process of the
    /// previous round has exited, so the ledger has no other writer.
    pub fn next_round(&mut self, setup: Setup, sockets: PathBuf) -> Result<Status> {
        private_dir(&sockets)?;
        self.setup = setup;
        self.sockets = sockets;
        self.start()
    }
    /// Start every role, run the three fixture clients and release (no dropout, no
    /// fault). Returns the coordinator's released result.
    pub fn release_round(&mut self, limit: Duration) -> Result<Released> {
        self.start_roles(&[1, 2, 3], &[])?;
        for i in 1..=3 {
            self.client(&format!("client-{i}"), i, &[])?;
        }
        for i in 1..=3 {
            let (code, _) = self.wait(&format!("client-{i}"), limit)?;
            ensure(code == Some(0), "client-failed")?;
        }
        std::fs::write(self.sockets.join("release.go"), b"go")
            .map_err(|_| ContractError("setup-write"))?;
        let (code, _) = self.wait("coordinator", limit)?;
        ensure(code == Some(0), "coordinator-failed")?;
        self.released()
    }
    /// The coordinator's released result for this cluster's current round.
    pub fn released(&self) -> Result<Released> {
        serde_json::from_slice(
            &std::fs::read(self.sockets.join("coordinator-result.json"))
                .map_err(|_| ContractError("setup-read"))?,
        )
        .map_err(|_| ContractError("frame-encoding"))
    }
    fn ended(&mut self, pid: u32) {
        if let Some(start) = self.started.remove(&pid) {
            self.lifetimes.insert(pid, start.elapsed().as_secs_f64());
        }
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
        // Files, not pipes: nothing a role prints is dropped, so a leak scan can read it
        // (#52), and a role that prints a lot cannot block on a full pipe.
        let number = self.pids.get(name).map_or(0, Vec::len) + 1;
        cmd.stdout(self.output_file(name, number, "stdout")?)
            .stderr(self.output_file(name, number, "stderr")?);
        let child = cmd.spawn().map_err(|_| ContractError("role-spawn"))?;
        let pid = child.id();
        self.started.insert(pid, Instant::now());
        self.pids.entry(name.into()).or_default().push(pid);
        self.children.insert(name.into(), child);
        Ok(pid)
    }
    /// Where the `number`-th process called `name` prints: `<sockets>/output/`. The
    /// directory is separate from `logs/`, whose lines must pass `ops::check_log_file`.
    fn output_path(&self, name: &str, number: usize, stream: &str) -> PathBuf {
        let name = name.replace('#', "-");
        self.sockets
            .join("output")
            .join(format!("{name}.{number}.{stream}"))
    }
    fn output_file(&self, name: &str, number: usize, stream: &str) -> Result<std::fs::File> {
        use std::os::unix::fs::OpenOptionsExt;
        private_dir(&self.sockets.join("output"))?;
        std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .mode(0o600)
            .open(self.output_path(name, number, stream))
            .map_err(|_| ContractError("setup-write"))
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
                self.ended(child.id());
                let number = self.pids.get(name).map_or(0, Vec::len);
                let out = std::fs::read(self.output_path(name, number, "stdout"))
                    .map_err(|_| ContractError("setup-read"))?;
                return Ok((status.code(), String::from_utf8_lossy(&out).into_owned()));
            }
            if start.elapsed() > limit {
                let _ = child.kill();
                let _ = child.wait();
                self.ended(child.id());
                return Err(ContractError("role-timeout"));
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }
    pub fn kill(&mut self, name: &str) {
        if let Some(mut child) = self.children.remove(name) {
            let _ = child.kill();
            let _ = child.wait();
            self.ended(child.id());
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
        if self.canary_inputs {
            args.push("--canary-input");
        }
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
/// One released round (OS-29 (#217)): identifiers, result, the synthetic reference
/// check and this round's resource figures (its sockets directory and processes).
#[derive(Serialize)]
pub struct RoundReport {
    pub round: u32,
    pub run_id: String,
    pub release_id: String,
    pub certificate_id: String,
    pub predecessor: Option<String>,
    pub parent_model: i64,
    pub weighted_sum: i64,
    pub denominator: u32,
    pub model: i64,
    /// Result equals the synthetic reference for this round (`REFERENCE`), or with
    /// canary inputs the plain computation over them.
    pub oracle_match: bool,
    /// From starting this round's role processes to the coordinator's release.
    pub wall_seconds: f64,
    pub socket_bytes: u64,
    pub per_process: Vec<serde_json::Value>,
}
/// `fzkml-verify receipt --chain` on the genuine pair and on five broken variants.
#[derive(Serialize)]
pub struct ChainReport {
    pub files: [String; 2],
    pub verifier_exit: Option<i32>,
    pub verifier: Option<serde_json::Value>,
    /// Round 1 released again on an independent ledger under the same setup.
    pub other_ledger_release_id: String,
    pub mutations: Vec<Mutation>,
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
    /// Per released round; top-level release fields above describe round 1.
    pub rounds: Vec<RoundReport>,
    /// Fresh authority process on the same ledger between rounds (two rounds only).
    pub between_rounds: Option<serde_json::Value>,
    pub chain: Option<ChainReport>,
    /// With canary inputs: the side file (`canary::FILE`) holding them. The values are
    /// kept out of this report so a scanner may read every file but that one.
    pub client_input_canaries: Option<String>,
    /// Canary inputs per round (in memory only, never serialized).
    #[serde(skip)]
    pub canaries: Vec<RoundCanary>,
}

fn verify_process(
    verifier: &Path,
    receipt: &Path,
    anchors: &Path,
) -> Result<(Option<i32>, String)> {
    verifier_call(verifier, &[receipt], anchors)
}

/// `fzkml-verify receipt [--chain] <receipt>... --trust <anchors>` in a clean environment.
fn verifier_call(
    verifier: &Path,
    receipts: &[&Path],
    anchors: &Path,
) -> Result<(Option<i32>, String)> {
    let mut command = Command::new(verifier);
    command.arg("receipt");
    if receipts.len() > 1 {
        command.arg("--chain");
    }
    let output = command
        .args(receipts)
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

fn rejection_code(out: &str) -> Option<String> {
    serde_json::from_str::<serde_json::Value>(out)
        .ok()
        .and_then(|v| v["code"].as_str().map(String::from))
}

fn write_json<T: Serialize>(path: &Path, value: &T) -> Result<u64> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|_| ContractError("frame-encoding"))?;
    std::fs::write(path, &bytes).map_err(|_| ContractError("setup-write"))?;
    Ok(bytes.len() as u64)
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
            // A well-formed OS-03 key file for the same relation and epoch, other key.
            let other = fzkml_core::aggregation::Parameters::setup()?;
            r.verifying_key = hex(&other.verifying_key_file(
                fzkml_core::aggregation::Parameters::relation_id()?,
                crate::roles::KEY_EPOCH,
            )?);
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

/// Broken chain variants (OS-29 (#217)). `other` is round 1 released on an independent
/// ledger under the same setup; `authority` re-signs receipt 2's certificate so that
/// variant isolates the missing link (a faulty authority, not a forged signature).
const CHAIN_MUTATIONS: [&str; 5] = [
    "round2_with_stale_parent",
    "reordered_receipts",
    "receipt2_without_certificate1",
    "receipt2_linking_other_ledger_certificate",
    "released_model_outside_next_context_range",
];
pub fn mutate_chain(
    first: &Receipt,
    second: &Receipt,
    other: &Receipt,
    authority: &SigningKey,
    name: &str,
) -> Result<(Receipt, Receipt)> {
    let (mut a, mut b) = (first.clone(), second.clone());
    match name {
        // Round 2 claims the state round 1 consumed (the genesis parent).
        "round2_with_stale_parent" => {
            let stale = a.context.parent.clone();
            b.released.parent = stale.id()?;
            b.certificate.parent = stale.id()?;
            b.context.parent = stale;
        }
        "reordered_receipts" => std::mem::swap(&mut a, &mut b),
        "receipt2_without_certificate1" => {
            b.certificate.predecessor = None;
            b.certificate.signature = crate::sign(authority, b.certificate.id()?);
        }
        // Same run, same released child state, another ledger's release certificate.
        "receipt2_linking_other_ledger_certificate" => a = other.clone(),
        // Round 1 released a model the next context refuses (outside +-32).
        "released_model_outside_next_context_range" => {
            a.released.model = 33;
            a.released.child.model = 33;
            b.context.parent = a.released.child.clone();
        }
        _ => return Err(ContractError("unknown-mutation")),
    }
    Ok((a, b))
}

/// Per-process figures from the metrics each role writes under `<sockets>/metrics`, plus
/// the operator-measured wall time of each process.
fn collect_metrics(
    dirs: &[PathBuf],
    lifetimes: &BTreeMap<u32, f64>,
) -> (Vec<serde_json::Value>, u64, BTreeMap<String, f64>) {
    let mut per = Vec::new();
    let mut bytes = 0;
    let mut phases = BTreeMap::new();
    for sockets in dirs {
        let Ok(entries) = std::fs::read_dir(sockets.join("metrics")) else {
            continue;
        };
        // A process killed while rewriting its metrics leaves a `.tmp` beside the `.json`.
        let mut paths: Vec<_> = entries
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .collect();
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
                let wall = value["pid"]
                    .as_u64()
                    .and_then(|pid| lifetimes.get(&(pid as u32)));
                per.push(serde_json::json!({
                    "role": value["role"], "pid": value["pid"],
                    "peak_rss_kb": value["peak_rss_kb"],
                    "socket_bytes_sent": value["socket_bytes_sent"],
                    "socket_bytes_received": value["socket_bytes_received"],
                    "wall_seconds": wall,
                }));
            }
        }
    }
    (per, bytes, phases)
}

const LIMITATIONS: [&str; 6] = [
    "One host, one user, synthetic inputs, operator-run setup; process separation is not operator independence (DEC-6).",
    "Same-host Unix sockets in a 0700 directory; no network confidentiality claim. Packets are sealed with HPKE (OS-28 (#216)), a construction not reviewed by an independent cryptographer (#107); the operator generates every recipient HPKE key and can open every frame.",
    "The verifier shares the Rust core with the prover: a separate process, not a second implementation.",
    "Recipient dropout at threshold only; all three clients are required to freeze, so client dropout is unsupported in this profile.",
    "Profile digest, relation, key epoch and model identifiers are bound by the proved context (Context/State v2, OS-27 (#215)); data-binding digests are synthetic declarations and no independent review exists. The receipt is internal and carries the coordinator view.",
    "One run is not a performance study; no scale statement follows.",
];
const CHAIN_LIMITATION: &str = "Two rounds, one authority, one host, synthetic inputs. A chain shows order under one trusted, non-rollbackable authority, not global consistency or liveness; nothing is claimed beyond two rounds.";

/// Synthetic reference per round: (parent model, weighted sum, denominator, model).
/// Fixture inputs (16, 16), (-8, -16), (24, 8), weights 1, 2, 1, round-to-nearest-even.
pub const REFERENCE: [(i64, i64, u32, i64); 2] = [(8, 36, 4, 9), (9, 40, 4, 10)];

fn check_reference(
    round: usize,
    context_parent: i64,
    released: &Released,
    canary: Option<&RoundCanary>,
) -> Result<bool> {
    let (parent, sum, denominator, model) = match canary {
        Some(c) => (c.parent_model, c.weighted_sum, c.denominator, c.model),
        None => REFERENCE[round],
    };
    let matches = context_parent == parent
        && released.weighted_sum == sum
        && released.denominator == denominator
        && released.model == model;
    ensure(matches, "synthetic-reference-mismatch")?;
    Ok(matches)
}

/// Export the receipt for `released` from `cluster`'s ledger into `dir`.
fn export(cluster: &Cluster, released: &Released, dir: &Path) -> Result<(Receipt, PathBuf, u64)> {
    let view = LedgerView::open(&cluster.ledger)?;
    let receipt = export_receipt(&view, released.context, &cluster.setup.verifier()?)?;
    let path = dir.join(format!("{}.json", hex(&released.release_id)));
    let bytes = write_json(&path, &receipt)?;
    Ok((receipt, path, bytes))
}

fn round_report(
    cluster: &Cluster,
    receipt: &Receipt,
    seconds: f64,
    canary: Option<&RoundCanary>,
) -> Result<RoundReport> {
    let (per_process, socket_bytes, _) =
        collect_metrics(std::slice::from_ref(&cluster.sockets), &cluster.lifetimes);
    let r = &receipt.released;
    let round = receipt.context.round as usize;
    Ok(RoundReport {
        round: receipt.context.round,
        run_id: hex(&receipt.certificate.run_id),
        release_id: hex(&r.release_id),
        certificate_id: hex(&receipt.certificate.id()?),
        predecessor: receipt.certificate.predecessor.as_ref().map(|p| hex(p)),
        parent_model: receipt.context.parent.model,
        weighted_sum: r.weighted_sum,
        denominator: r.denominator,
        model: r.model,
        oracle_match: check_reference(round, receipt.context.parent.model, r, canary)?,
        wall_seconds: seconds,
        socket_bytes,
        per_process,
    })
}

/// Between rounds, round 2, round 1 on an independent ledger, and the chain checks.
fn second_round(
    o: &DemoOptions,
    cluster: &mut Cluster,
    report: &mut DemoReport,
    steps: &mut Vec<String>,
    first: (&Receipt, &Path),
    anchors: &Path,
) -> Result<Vec<PathBuf>> {
    let limit = Duration::from_secs(180);
    let (first, first_path) = first;
    let child = first.released.child.clone();
    // Every round-1 process has exited. A fresh authority process on the same ledger
    // republishes nothing new, reports round 1 released and keeps the head.
    let _ = std::fs::remove_file(crate::transport::socket_path(&cluster.sockets, "authority"));
    let pid = cluster.spawn("authority#between-rounds", &[], &[])?;
    cluster.wait_socket("authority")?;
    let status: Status = serde_json::from_value(cluster.operator("status")?)
        .map_err(|_| ContractError("frame-encoding"))?;
    cluster.kill("authority#between-rounds");
    let head = LedgerView::open(&cluster.ledger)?.current_head()?;
    let release_id = hex(&first.released.release_id);
    ensure(
        head == child
            && status.phase == "released"
            && status.release.as_ref().map(|r| &r.release_id) == Some(&release_id),
        "chain-head-mismatch",
    )?;
    report.between_rounds = Some(serde_json::json!({
        "authority_pid": pid,
        "phase": status.phase,
        "release_id": release_id,
        "outbox": status.outbox,
        "head_model": head.model,
        "head_sequence": head.sequence,
    }));
    steps.push(format!(
        "R2.1 all round-1 processes stopped; fresh authority (pid {pid}) on the same ledger: round 1 {}, head model {} sequence {}",
        status.phase, head.model, head.sequence
    ));
    // Round 2: a second run whose context takes round 1's released child as parent.
    let setup = next_round_setup(
        &cluster.setup,
        &o.output.join("setup-round-2"),
        &child,
        Some(first.released.release_id),
    )?;
    cluster.next_round(setup, o.output.join("run-2"))?;
    if o.canary_inputs {
        report
            .canaries
            .push(RoundCanary::new(&cluster.setup.manifest()?)?);
        write_canaries(o, report)?;
    }
    steps.push("R2.2 operator start of round 2 (new session, parent = round-1 child)".into());
    let begin = Instant::now();
    let released = cluster.release_round(limit)?;
    let seconds = begin.elapsed().as_secs_f64();
    ensure(
        released.parent == first.certificate.child,
        "chain-head-mismatch",
    )?;
    let status = cluster.operator("status")?;
    ensure(status["outbox"] == "published", "chain-head-mismatch")?;
    cluster.kill_all();
    add_packet_canaries(o, cluster, report)?;
    ensure(
        LedgerView::open(&cluster.ledger)?.current_head()? == released.child,
        "chain-head-mismatch",
    )?;
    let (second, second_path, _) = export(cluster, &released, &o.output)?;
    let canary = o.canary_inputs.then(|| &report.canaries[1]);
    let round = round_report(cluster, &second, seconds, canary)?;
    report.rounds.push(round);
    steps.push(format!(
        "R2.3 released {} : {}/{} -> {} from parent {}",
        hex(&released.release_id),
        released.weighted_sum,
        released.denominator,
        released.model,
        child.model
    ));
    let (code, _) = verify_process(&o.verifier, &second_path, anchors)?;
    ensure(code == Some(0), "receipt-rejected")?;
    let (code, out) = verifier_call(&o.verifier, &[first_path, &second_path], anchors)?;
    ensure(code == Some(0), "chain-rejected")?;
    steps.push("R2.4 fzkml-verify receipt --chain accepted (exit 0) in a clean environment".into());
    let mut chain = ChainReport {
        files: [file_name(first_path), file_name(&second_path)],
        verifier_exit: code,
        verifier: serde_json::from_str(&out).ok(),
        other_ledger_release_id: String::new(),
        mutations: vec![],
    };
    // Round 1 again on an independent ledger under the same setup and run.
    let root = o.output.join("other-ledger");
    let mut other = Cluster::with_setup(&o.bin, &root, Setup(o.output.join("setup")))?;
    other.canary_inputs = o.canary_inputs;
    let released_other = other.release_round(limit)?;
    other.kill_all();
    cluster.lifetimes.extend(other.lifetimes.clone());
    for (name, pids) in &other.pids {
        report
            .pids
            .entry(format!("{name}@other-ledger"))
            .or_default()
            .extend(pids);
    }
    let (other_receipt, _, _) = export(&other, &released_other, &root)?;
    chain.other_ledger_release_id = hex(&released_other.release_id);
    steps.push(format!(
        "R2.5 round 1 released again on an independent ledger: {} (same child state, other certificate)",
        chain.other_ledger_release_id
    ));
    let authority = cluster.setup.key("authority")?;
    for name in CHAIN_MUTATIONS {
        let (a, b) = mutate_chain(first, &second, &other_receipt, &authority, name)?;
        let dir = o.output.join("chain-mutations").join(name);
        std::fs::create_dir_all(&dir).map_err(|_| ContractError("setup-write"))?;
        let (pa, pb) = (dir.join("receipt-1.json"), dir.join("receipt-2.json"));
        write_json(&pa, &a)?;
        write_json(&pb, &b)?;
        let (exit, out) = verifier_call(&o.verifier, &[&pa, &pb], anchors)?;
        ensure(exit == Some(3), "mutation-accepted")?;
        chain.mutations.push(Mutation {
            name,
            exit,
            code: rejection_code(&out),
        });
    }
    steps.push("R2.6 five broken chains rejected (exit 3)".into());
    report.chain = Some(chain);
    report.limitations.push(CHAIN_LIMITATION);
    Ok(vec![cluster.sockets.clone(), other.sockets.clone()])
}

/// Write (or rewrite, once a round is added) the canary side file before the round's
/// clients start, so a scanner has it even when the demo stops early.
fn write_canaries(o: &DemoOptions, report: &mut DemoReport) -> Result<()> {
    let file = CanaryFile {
        version: canary::VERSION,
        scope: canary::SCOPE,
        rounds: &report.canaries,
    };
    write_json(&o.output.join(canary::FILE), &file)?;
    report.client_input_canaries = Some(canary::FILE.into());
    Ok(())
}

/// Add the plaintext packet scalars of the round `cluster` just finished to its canaries.
fn add_packet_canaries(o: &DemoOptions, cluster: &Cluster, report: &mut DemoReport) -> Result<()> {
    if let Some(round) = report.canaries.last_mut() {
        round.packets = canary::packets(&cluster.setup, &cluster.sockets)?;
        write_canaries(o, report)?;
    }
    Ok(())
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default()
}

pub fn run_demo(o: &DemoOptions) -> Result<DemoReport> {
    let begin = Instant::now();
    ensure(
        o.rounds == 1 || (o.rounds == 2 && o.variant == Variant::A),
        "unsupported-rounds",
    )?;
    if o.output.exists() {
        ensure(
            std::fs::read_dir(&o.output)
                .map(|mut d| d.next().is_none())
                .unwrap_or(false),
            "output-not-empty",
        )?;
    }
    let mut cluster = Cluster::new(&o.bin, &o.output)?;
    cluster.canary_inputs = o.canary_inputs;
    let mut metric_dirs = vec![cluster.sockets.clone()];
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
        rounds: vec![],
        between_rounds: None,
        chain: None,
        client_input_canaries: None,
        canaries: vec![],
    };
    if o.canary_inputs {
        report.canaries.push(RoundCanary::new(&manifest)?);
        write_canaries(o, &mut report)?;
    }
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
        cluster.kill_all();
        add_packet_canaries(o, &cluster, &mut report)?;
    } else {
        let fault: Vec<(&str, &str)> = o
            .authority_fault
            .as_deref()
            .map(|f| vec![("FZKML_FAULT", f)])
            .unwrap_or_default();
        let round_begin = Instant::now();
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
        let released = cluster.released()?;
        let round_seconds = round_begin.elapsed().as_secs_f64();
        check_reference(
            0,
            manifest.context.parent.model,
            &released,
            report.canaries.first(),
        )?;
        steps.push(format!(
            "7 released {} : {}/{} -> {}",
            hex(&released.release_id),
            released.weighted_sum,
            released.denominator,
            released.model
        ));
        report.release_id = Some(hex(&released.release_id));
        report.model = Some(released.model);
        report.weighted_sum = Some(released.weighted_sum);
        report.denominator = Some(released.denominator);
        report.final_status = cluster.operator("status")?;
        cluster.kill_all();
        add_packet_canaries(o, &cluster, &mut report)?;
        // Receipt export (read-only) and fresh-process verification.
        let (receipt, receipt_path, bytes) = export(&cluster, &released, &o.output)?;
        report.receipt_bytes = Some(bytes);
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
            ensure(exit == Some(3), "mutation-accepted")?;
            report.mutations.push(Mutation {
                name,
                exit,
                code: rejection_code(&out),
            });
        }
        steps.push("9 five receipt mutations rejected (exit 3)".into());
        let round = round_report(&cluster, &receipt, round_seconds, report.canaries.first())?;
        report.rounds.push(round);
        if o.rounds == 2 {
            metric_dirs.extend(second_round(
                o,
                &mut cluster,
                &mut report,
                &mut steps,
                (&receipt, &receipt_path),
                &anchors,
            )?);
        }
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
        let _ = LedgerView::open(&cluster.ledger)?.verify_events()?;
        report.outcome = "released".into();
    }
    cluster.kill_all();
    report.steps = steps;
    for (name, pids) in &cluster.pids {
        report.pids.entry(name.clone()).or_default().extend(pids);
    }
    let mut all: Vec<u32> = report.pids.values().flatten().copied().collect();
    all.sort_unstable();
    all.dedup();
    report.distinct_pids = all.len();
    let (per, bytes, phases) = collect_metrics(&metric_dirs, &cluster.lifetimes);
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
