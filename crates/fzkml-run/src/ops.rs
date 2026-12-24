//! Pilot operations (OS-15 (#203)): backup, restore with release reconciliation,
//! rollback detection against an authority-signed checkpoint kept outside the ledger,
//! structured logs with a field allowlist, and local counters. No hosted dashboard,
//! remote metrics or disaster-recovery guarantee. The checkpoint holder is the
//! operator until DEC-5 names one; an attacker holding both the ledger and the
//! checkpoint defeats rollback detection.
use crate::{Result, ensure, hash, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{DurableRecipient, Id, Ledger, LedgerRead, LedgerView, hex};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

pub const CHECKPOINT_VERSION: &str = "fzkml-checkpoint-v1";

/// Authority-signed head checkpoint `(writer_epoch, head_id, last_release_id, event_head)`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Checkpoint {
    pub version: String,
    pub authority: [u8; 32],
    pub writer_epoch: u64,
    pub head_id: Id,
    pub last_release_id: Option<Id>,
    pub release_ids: Vec<Id>,
    pub event_sequence: u64,
    pub event_head: Id,
    pub signature: Vec<u8>,
}
impl Checkpoint {
    fn body(&self) -> Result<Id> {
        let mut unsigned = self.clone();
        unsigned.signature = vec![];
        hash("ledger-checkpoint-v1", &unsigned)
    }
    pub fn create(ledger: &Ledger, authority: &SigningKey) -> Result<Self> {
        ensure(
            ledger.authority_key() == authority.verifying_key().to_bytes(),
            "checkpoint-signature",
        )?;
        let events = ledger.events(None)?;
        let releases = ledger.releases()?;
        let mut checkpoint = Self {
            version: CHECKPOINT_VERSION.into(),
            authority: ledger.authority_key(),
            writer_epoch: ledger.writer_epoch()?,
            head_id: ledger.current_head()?.id()?,
            last_release_id: releases.last().map(|r| r.release_id),
            release_ids: releases.iter().map(|r| r.release_id).collect(),
            event_sequence: events.last().map(|e| e.sequence).unwrap_or(0),
            event_head: ledger.verify_events()?,
            signature: vec![],
        };
        checkpoint.signature = sign(authority, checkpoint.body()?);
        Ok(checkpoint)
    }
    pub fn verify(&self, authority: [u8; 32]) -> Result<()> {
        ensure(
            self.version == CHECKPOINT_VERSION && self.authority == authority,
            "checkpoint-signature",
        )?;
        verify(authority, self.body()?, &self.signature)
            .map_err(|_| ContractError("checkpoint-signature"))
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        crate::commit::write_atomic(
            path,
            &serde_json::to_vec_pretty(self).map_err(|_| ContractError("checkpoint-encoding"))?,
        )
    }
    pub fn load(path: &Path) -> Result<Self> {
        serde_json::from_slice(&std::fs::read(path).map_err(|_| ContractError("checkpoint-read"))?)
            .map_err(|_| ContractError("checkpoint-encoding"))
    }
}

/// Reconciliation of a ledger against the latest checkpoint.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Reconciliation {
    pub checkpoint_release_ids: Vec<String>,
    pub ledger_release_ids: Vec<String>,
    pub checkpoint_event_sequence: u64,
    pub ledger_event_sequence: u64,
    pub newer_than_checkpoint: bool,
}

/// Refuse a ledger that predates the checkpoint or lacks a release it names.
pub fn reconcile(ledger: &impl LedgerRead, checkpoint: &Checkpoint) -> Result<Reconciliation> {
    let events = ledger.events(None)?;
    let head = ledger.verify_events()?;
    let sequence = events.last().map(|e| e.sequence).unwrap_or(0);
    ensure(sequence >= checkpoint.event_sequence, "stale-ledger")?;
    // Same history: the event at the checkpoint's sequence carries its hash.
    if checkpoint.event_sequence > 0 {
        let at = &events[checkpoint.event_sequence as usize - 1];
        ensure(at.hash == checkpoint.event_head, "stale-ledger")?;
    } else {
        let _ = head;
    }
    let releases: Vec<Id> = ledger.releases()?.iter().map(|r| r.release_id).collect();
    for id in &checkpoint.release_ids {
        ensure(releases.contains(id), "missing-release")?;
    }
    ensure(
        ledger.writer_epoch()? >= checkpoint.writer_epoch,
        "stale-ledger",
    )?;
    Ok(Reconciliation {
        checkpoint_release_ids: checkpoint.release_ids.iter().map(|r| hex(r)).collect(),
        ledger_release_ids: releases.iter().map(|r| hex(r)).collect(),
        checkpoint_event_sequence: checkpoint.event_sequence,
        ledger_event_sequence: sequence,
        newer_than_checkpoint: sequence > checkpoint.event_sequence,
    })
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BackupReport {
    pub backup: String,
    pub bytes: u64,
    pub event_sequence: u64,
    pub release_ids: Vec<String>,
}
pub fn backup(ledger: &Path, destination: &Path) -> Result<BackupReport> {
    let view = LedgerView::open(ledger)?;
    view.backup_to(destination)?;
    let copy = LedgerView::open(destination)?;
    Ok(BackupReport {
        backup: destination.display().to_string(),
        bytes: std::fs::metadata(destination).map(|m| m.len()).unwrap_or(0),
        event_sequence: copy.events(None)?.last().map(|e| e.sequence).unwrap_or(0),
        release_ids: copy
            .releases()?
            .iter()
            .map(|r| hex(&r.release_id))
            .collect(),
    })
}

/// Restore `backup` to `ledger` after reconciling it with the signed checkpoint. An
/// existing ledger file is moved aside, never deleted.
pub fn restore(
    backup: &Path,
    ledger: &Path,
    checkpoint: &Checkpoint,
    authority: [u8; 32],
) -> Result<Reconciliation> {
    checkpoint.verify(authority)?;
    let report = reconcile(&LedgerView::open(backup)?, checkpoint)?;
    if ledger.exists() {
        let aside = ledger.with_extension(format!("replaced-{}", crate::keys::now()));
        std::fs::rename(ledger, aside).map_err(|_| ContractError("restore-write"))?;
        for suffix in ["-wal", "-shm"] {
            let mut side = ledger.as_os_str().to_owned();
            side.push(suffix);
            let _ = std::fs::remove_file(PathBuf::from(side));
        }
    }
    let view = LedgerView::open(backup)?;
    view.backup_to(ledger)?;
    Ok(report)
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ForgetReport {
    pub round: String,
    pub phase: String,
    pub removed: usize,
}
/// Forget one round in one durable recipient store (#196, #259): only once the authority
/// ledger, opened read-only, shows the round `released` or `aborted` (both terminal; no
/// later share request is legitimate). The ledger and its exposure history are not
/// touched. The store is purged of the deleted bytes (`DurableRecipient::forget_stored`);
/// a store a live recipient holds is refused. Rerunning on a forgotten round is safe.
pub fn forget_recipient(ledger: &Path, store: &Path, round: Id) -> Result<ForgetReport> {
    let record = LedgerView::open(ledger)?
        .round(round)?
        .ok_or(ContractError("recipient-forget-unknown-round"))?;
    let phase = record.phase;
    ensure(
        phase == "released" || phase == "aborted",
        "recipient-forget-not-terminal",
    )?;
    let removed = DurableRecipient::forget_stored(store, &record.context)?;
    Ok(ForgetReport {
        round: hex(&round),
        phase,
        removed,
    })
}

/// What `restore_fencing` did to the ledger it replaced.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct FencedRestore {
    #[serde(flatten)]
    pub reconciliation: Reconciliation,
    /// The replaced ledger was opened once as the exclusive writer before it was moved
    /// aside, so an authority still running on it is refused (`stale-writer-fenced`) on
    /// its next write instead of writing, unseen, to the moved-aside file.
    pub previous_writer_fenced: bool,
    /// Why fencing was not possible (the replaced ledger could not be opened as this
    /// authority's writer, e.g. corrupt); `None` when fenced or when there was no ledger.
    pub fence_refused: Option<String>,
}

/// Operator restore (`fzkml-run restore`): verify and reconcile first (a refused restore
/// leaves a running authority untouched), then fence any writer of the current ledger by
/// opening it as the exclusive writer, then `restore`. Fencing needs the current
/// authority's signing key, issuer and genesis, as `fzkml-run authority` does.
pub fn restore_fencing(
    backup: &Path,
    ledger: &Path,
    checkpoint: &Checkpoint,
    authority: &SigningKey,
    issuer: [u8; 32],
    genesis: &fzkml_core::aggregation::State,
) -> Result<FencedRestore> {
    let public = authority.verifying_key().to_bytes();
    checkpoint.verify(public)?;
    reconcile(&LedgerView::open(backup)?, checkpoint)?;
    let (mut fenced, mut refused) = (false, None);
    if ledger.exists() {
        match Ledger::open_writer(ledger, authority.clone(), issuer, genesis) {
            Ok(writer) => {
                drop(writer);
                fenced = true;
            }
            Err(ContractError(code)) => refused = Some(code.to_string()),
        }
    }
    Ok(FencedRestore {
        reconciliation: restore(backup, ledger, checkpoint, public)?,
        previous_writer_fenced: fenced,
        fence_refused: refused,
    })
}

/// Open the writer only if the ledger is not older than the checkpoint.
pub fn open_checked(
    path: &Path,
    authority: SigningKey,
    issuer: [u8; 32],
    genesis: &fzkml_core::aggregation::State,
    checkpoint: Option<&Checkpoint>,
) -> Result<Ledger> {
    if let Some(checkpoint) = checkpoint {
        checkpoint.verify(authority.verifying_key().to_bytes())?;
        reconcile(&LedgerView::open(path)?, checkpoint)?;
    }
    Ledger::open_writer(path, authority, issuer, genesis)
}

// ---------------------------------------------------------------- logs and counters

/// Fields a log line may carry. Anything else (a share, a packet, a witness, a key)
/// fails `check_log_line`.
pub const LOG_FIELDS: [&str; 9] = [
    "ts",
    "role",
    "pid",
    "event",
    "code",
    "phase",
    "release_id",
    "seconds",
    "bytes",
];

struct Logger {
    role: &'static str,
    dir: PathBuf,
    counters: BTreeMap<String, u64>,
    phases: BTreeMap<String, f64>,
}
static LOGGER: OnceLock<Mutex<Logger>> = OnceLock::new();

pub fn init(role: &'static str, dir: &Path) {
    let _ = std::fs::create_dir_all(dir.join("logs"));
    let _ = std::fs::create_dir_all(dir.join("metrics"));
    let _ = LOGGER.set(Mutex::new(Logger {
        role,
        dir: dir.to_path_buf(),
        counters: BTreeMap::new(),
        phases: BTreeMap::new(),
    }));
}
pub fn current_role() -> &'static str {
    LOGGER
        .get()
        .and_then(|l| l.lock().ok().map(|l| l.role))
        .unwrap_or("none")
}
fn timestamp() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

/// Append one allowlisted JSON line to `<dir>/logs/<role>.log` and count the code.
pub fn log(role: &str, event: &str, code: Option<&str>, release_id: Option<Id>) {
    let Some(logger) = LOGGER.get() else { return };
    let Ok(mut logger) = logger.lock() else {
        return;
    };
    let mut line = serde_json::Map::new();
    line.insert("ts".into(), serde_json::json!(timestamp()));
    line.insert("role".into(), serde_json::json!(role));
    line.insert("pid".into(), serde_json::json!(std::process::id()));
    line.insert("event".into(), serde_json::json!(event));
    if let Some(code) = code {
        line.insert("code".into(), serde_json::json!(code));
        *logger.counters.entry(code.to_string()).or_default() += 1;
    }
    if let Some(id) = release_id {
        line.insert("release_id".into(), serde_json::json!(hex(&id)));
    }
    *logger.counters.entry(format!("event:{event}")).or_default() += 1;
    let path = logger.dir.join("logs").join(format!("{}.log", logger.role));
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
    {
        let _ = writeln!(file, "{}", serde_json::Value::Object(line));
    }
}
/// Record a phase latency (seconds) in the local counters file.
pub fn phase(name: &str, seconds: f64) {
    if let Some(Ok(mut logger)) = LOGGER.get().map(|l| l.lock()) {
        *logger.phases.entry(name.into()).or_default() += seconds;
    }
    log(current_role(), &format!("phase-{name}"), None, None);
}
fn peak_rss_kb() -> u64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find(|l| l.starts_with("VmHWM:"))
                .and_then(|l| l.split_whitespace().nth(1).and_then(|v| v.parse().ok()))
        })
        .unwrap_or(0)
}
/// User plus system CPU of every thread of this process, in the kernel's 10 ms ticks.
fn cpu_seconds() -> Option<f64> {
    let stat = std::fs::read_to_string("/proc/self/stat").ok()?;
    // The command name can hold spaces, so count fields after its closing bracket.
    let mut fields = stat.rsplit_once(')')?.1.split_whitespace().skip(11);
    let user: f64 = fields.next()?.parse().ok()?;
    let system: f64 = fields.next()?.parse().ok()?;
    Some((user + system) / 100.0)
}
/// Write `<dir>/metrics/<role>-<pid>.json`: CPU, peak RSS, socket bytes, counters, phases.
pub fn record_metrics() {
    let Some(Ok(logger)) = LOGGER.get().map(|l| l.lock()) else {
        return;
    };
    let pid = std::process::id();
    let value = serde_json::json!({
        "role": logger.role,
        "pid": pid,
        "cpu_seconds": cpu_seconds(),
        "peak_rss_kb": peak_rss_kb(),
        "socket_bytes_sent": crate::transport::BYTES_SENT.load(std::sync::atomic::Ordering::Relaxed),
        "socket_bytes_received": crate::transport::BYTES_RECEIVED.load(std::sync::atomic::Ordering::Relaxed),
        "counters": logger.counters,
        "phase_seconds": logger.phases,
    });
    let path = logger
        .dir
        .join("metrics")
        .join(format!("{}-{pid}.json", logger.role));
    let tmp = path.with_extension("tmp");
    if std::fs::write(&tmp, value.to_string()).is_ok() {
        let _ = std::fs::rename(tmp, path);
    }
}

/// Check one log line against the allowlist.
pub fn check_log_line(line: &str) -> Result<()> {
    let value: serde_json::Value =
        serde_json::from_str(line).map_err(|_| ContractError("forbidden-log-field"))?;
    let object = value
        .as_object()
        .ok_or(ContractError("forbidden-log-field"))?;
    ensure(
        object.keys().all(|k| LOG_FIELDS.contains(&k.as_str())),
        "forbidden-log-field",
    )
}
pub fn check_log_file(path: &Path) -> Result<usize> {
    let text = std::fs::read_to_string(path).map_err(|_| ContractError("log-read"))?;
    let mut lines = 0;
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        check_log_line(line)?;
        lines += 1;
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::Kit;

    fn started(kit: &Kit) -> Ledger {
        let mut ledger = kit.writer();
        let hello =
            crate::api::Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        crate::api::start(&mut ledger, &kit.manifest, &hello).unwrap();
        ledger
    }

    #[test]
    fn recipient_forget_only_for_terminal_round() {
        let kit = Kit::new();
        let mut ledger = started(&kit);
        let id = kit.context.id().unwrap();
        let store = kit.dir().join("recipient-1.sqlite");
        drop(
            DurableRecipient::open(
                &store,
                1,
                kit.recipient_keys[0].clone(),
                crate::testkit::encryption_key(1),
                &kit.parameters,
            )
            .unwrap(),
        );
        let code = |round: Id| forget_recipient(&kit.ledger_path(), &store, round).err();
        assert_eq!(
            code([7; 32]),
            Some(ContractError("recipient-forget-unknown-round"))
        );
        assert_eq!(
            code(id),
            Some(ContractError("recipient-forget-not-terminal"))
        );
        let hello =
            crate::api::Hello::new(&kit.manifest, "operator", "cancel", &kit.operator).unwrap();
        crate::api::cancel(&mut ledger, &hello).unwrap();
        let report = forget_recipient(&kit.ledger_path(), &store, id).unwrap();
        assert_eq!((report.phase.as_str(), report.removed), ("aborted", 0));
        // The ledger keeps the aborted round and its events.
        assert_eq!(ledger.round(id).unwrap().unwrap().phase, "aborted");
    }

    #[test]
    fn restore_same_generation_resumes() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        let released = kit.finish_registered(&mut ledger);
        crate::commit::publish_pending(&mut ledger, &kit.dir().join("pub")).unwrap();
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        let backup_path = kit.dir().join("backup.sqlite");
        let report = backup(&kit.ledger_path(), &backup_path).unwrap();
        assert_eq!(report.release_ids, vec![hex(&released.release_id)]);
        drop(ledger);
        let target = kit.dir().join("restored.sqlite");
        let reconciliation =
            restore(&backup_path, &target, &checkpoint, kit.first_authority()).unwrap();
        assert_eq!(
            reconciliation.ledger_release_ids,
            reconciliation.checkpoint_release_ids
        );
        let mut ledger = open_checked(
            &target,
            kit.authority.clone(),
            kit.context.issuer,
            &kit.context.parent,
            Some(&checkpoint),
        )
        .unwrap();
        assert_eq!(ledger.current_head().unwrap(), released.child);
        assert!(
            crate::commit::publish_pending(&mut ledger, &kit.dir().join("pub"))
                .unwrap()
                .is_empty()
        );
        println!("{}", serde_json::to_string(&reconciliation).unwrap());
    }

    #[test]
    fn migration_v1_to_v2_and_back_preserves_release_ids() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        let released = kit.finish_registered(&mut ledger);
        let before = ledger.releases().unwrap();
        let head = ledger.verify_events().unwrap();
        drop(ledger);
        // Rehearse on a copy, as the runbook prescribes.
        let copy = kit.dir().join("rehearsal.sqlite");
        backup(&kit.ledger_path(), &copy).unwrap();
        Ledger::downgrade_to_v1(&copy).unwrap();
        assert_eq!(
            LedgerView::open(&copy).unwrap().schema().unwrap(),
            "fzkml-ledger-v1"
        );
        let migrated = Ledger::open_writer(
            &copy,
            kit.authority.clone(),
            kit.context.issuer,
            &kit.context.parent,
        )
        .unwrap();
        assert_eq!(
            migrated.schema().unwrap(),
            fzkml_core::aggregation::LEDGER_SCHEMA
        );
        assert_eq!(migrated.releases().unwrap(), before);
        assert_eq!(
            migrated.releases().unwrap()[0].release_id,
            released.release_id
        );
        assert_eq!(migrated.verify_events().unwrap(), head);
    }

    #[test]
    fn restore_older_than_checkpoint_refused_stale_ledger() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        let old = kit.dir().join("old.sqlite");
        backup(&kit.ledger_path(), &old).unwrap();
        kit.finish_registered(&mut ledger);
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        drop(ledger);
        let target = kit.dir().join("restored.sqlite");
        assert_eq!(
            restore(&old, &target, &checkpoint, kit.first_authority()).err(),
            Some(ContractError("stale-ledger"))
        );
        assert!(!target.exists());
        // The live ledger replaced by the old copy is refused at writer open as well.
        std::fs::copy(&old, &target).unwrap();
        assert_eq!(
            open_checked(
                &target,
                kit.authority.clone(),
                kit.context.issuer,
                &kit.context.parent,
                Some(&checkpoint)
            )
            .err(),
            Some(ContractError("stale-ledger"))
        );
    }

    #[test]
    fn restore_with_missing_release_refused() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        kit.finish_registered(&mut ledger);
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        drop(ledger);
        let copy = kit.dir().join("tampered.sqlite");
        backup(&kit.ledger_path(), &copy).unwrap();
        let c = rusqlite::Connection::open(&copy).unwrap();
        c.execute_batch("PRAGMA foreign_keys=OFF; DELETE FROM outbox; DELETE FROM releases;")
            .unwrap();
        drop(c);
        assert_eq!(
            restore(
                &copy,
                &kit.dir().join("r.sqlite"),
                &checkpoint,
                kit.first_authority()
            )
            .err(),
            Some(ContractError("missing-release"))
        );
    }

    #[test]
    fn log_line_with_forbidden_field_fails_test() {
        let kit = Kit::new();
        init("authority", &kit.dir());
        log("authority", "round-released", None, Some([3; 32]));
        record_metrics();
        let metrics = kit
            .dir()
            .join(format!("metrics/authority-{}.json", std::process::id()));
        let metrics: serde_json::Value =
            serde_json::from_slice(&std::fs::read(metrics).unwrap()).unwrap();
        assert!(metrics["cpu_seconds"].as_f64().is_some_and(|s| s >= 0.0));
        let path = kit.dir().join("logs/authority.log");
        assert_eq!(check_log_file(&path).unwrap(), 1);
        let mut file = std::fs::OpenOptions::new()
            .append(true)
            .open(&path)
            .unwrap();
        writeln!(
            file,
            "{{\"ts\":1,\"role\":\"recipient-1\",\"share\":\"00ff\"}}"
        )
        .unwrap();
        assert_eq!(
            check_log_file(&path).err(),
            Some(ContractError("forbidden-log-field"))
        );
    }

    #[test]
    fn backup_taken_between_commit_and_publication_republishes_same_release_id() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        let released = kit.finish_registered(&mut ledger);
        assert_eq!(ledger.outbox().unwrap()[0].state, "pending");
        let backup_path = kit.dir().join("mid.sqlite");
        backup(&kit.ledger_path(), &backup_path).unwrap();
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        // Publication proceeds on the live ledger, which is then lost.
        crate::commit::publish_pending(&mut ledger, &kit.dir().join("pub-live")).unwrap();
        drop(ledger);
        let target = kit.dir().join("restored.sqlite");
        restore(&backup_path, &target, &checkpoint, kit.first_authority()).unwrap();
        let mut ledger = open_checked(
            &target,
            kit.authority.clone(),
            kit.context.issuer,
            &kit.context.parent,
            Some(&checkpoint),
        )
        .unwrap();
        let published =
            crate::commit::publish_pending(&mut ledger, &kit.dir().join("pub-restored")).unwrap();
        assert_eq!(published, vec![released.release_id]);
        assert_eq!(
            std::fs::read(crate::commit::publication_path(
                &kit.dir().join("pub-live"),
                released.release_id
            ))
            .unwrap(),
            std::fs::read(crate::commit::publication_path(
                &kit.dir().join("pub-restored"),
                released.release_id
            ))
            .unwrap()
        );
    }

    fn sequence(view: &impl LedgerRead) -> u64 {
        view.events(None).unwrap().last().unwrap().sequence
    }
    fn open_writer(kit: &Kit, path: &Path) -> Ledger {
        Ledger::open_writer(
            path,
            kit.authority.clone(),
            kit.context.issuer,
            &kit.context.parent,
        )
        .unwrap()
    }
    fn checked(kit: &Kit, path: &Path, checkpoint: &Checkpoint) -> Option<ContractError> {
        open_checked(
            path,
            kit.authority.clone(),
            kit.context.issuer,
            &kit.context.parent,
            Some(checkpoint),
        )
        .err()
    }

    /// S5-G2 (a): a copy that forked from the checkpointed history is refused even when
    /// its event sequence equals or exceeds the checkpoint's (same epoch or higher, no
    /// releases named, so only the history check can refuse it).
    #[test]
    fn restore_divergent_history_at_same_or_higher_sequence_refused() {
        let kit = Kit::new();
        let mut ledger = started(&kit);
        let fork = kit.dir().join("fork.sqlite");
        backup(&kit.ledger_path(), &fork).unwrap();
        ledger.revoke([40; 32]).unwrap();
        ledger.revoke([41; 32]).unwrap();
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        assert!(checkpoint.release_ids.is_empty());
        drop(ledger);
        reconcile(&LedgerView::open(&kit.ledger_path()).unwrap(), &checkpoint).unwrap();
        let mut other = open_writer(&kit, &fork);
        other.revoke([50; 32]).unwrap();
        other.revoke([51; 32]).unwrap();
        assert_eq!(sequence(&other), checkpoint.event_sequence);
        assert!(other.writer_epoch().unwrap() >= checkpoint.writer_epoch);
        assert_ne!(other.verify_events().unwrap(), checkpoint.event_head);
        drop(other);
        let target = kit.dir().join("restored.sqlite");
        assert_eq!(
            restore(&fork, &target, &checkpoint, kit.first_authority()).err(),
            Some(ContractError("stale-ledger"))
        );
        assert!(!target.exists());
        let mut other = open_writer(&kit, &fork);
        other.revoke([52; 32]).unwrap();
        assert_eq!(sequence(&other), checkpoint.event_sequence + 1);
        drop(other);
        assert_eq!(
            restore(&fork, &target, &checkpoint, kit.first_authority()).err(),
            Some(ContractError("stale-ledger"))
        );
        assert!(!target.exists());
        assert_eq!(
            checked(&kit, &fork, &checkpoint),
            Some(ContractError("stale-ledger"))
        );
    }

    /// S5-G2 (b): a backup with the checkpoint's exact events but an older writer epoch
    /// (writers opened since the backup) is refused: `stale-ledger`.
    #[test]
    fn restore_writer_epoch_rollback_refused() {
        let kit = Kit::new();
        let ledger = started(&kit);
        let old = kit.dir().join("old.sqlite");
        backup(&kit.ledger_path(), &old).unwrap();
        drop(ledger);
        drop(kit.writer());
        let ledger = kit.writer();
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        drop(ledger);
        let view = LedgerView::open(&old).unwrap();
        assert_eq!(sequence(&view), checkpoint.event_sequence);
        assert_eq!(view.verify_events().unwrap(), checkpoint.event_head);
        assert_eq!(view.writer_epoch().unwrap() + 2, checkpoint.writer_epoch);
        drop(view);
        let target = kit.dir().join("restored.sqlite");
        assert_eq!(
            restore(&old, &target, &checkpoint, kit.first_authority()).err(),
            Some(ContractError("stale-ledger"))
        );
        assert!(!target.exists());
        assert_eq!(
            checked(&kit, &old, &checkpoint),
            Some(ContractError("stale-ledger"))
        );
        // A backup of the current epoch restores.
        let current = kit.dir().join("current.sqlite");
        backup(&kit.ledger_path(), &current).unwrap();
        restore(&current, &target, &checkpoint, kit.first_authority()).unwrap();
    }

    /// S5-G2 (c): a checkpoint with a flipped signature byte, an altered field, a foreign
    /// authority or a foreign signer is refused with `checkpoint-signature`, and nothing
    /// is restored.
    #[test]
    fn restore_tampered_or_foreign_checkpoint_refused() {
        let mut kit = Kit::new();
        let mut ledger = started(&kit);
        let old = kit.dir().join("old.sqlite");
        backup(&kit.ledger_path(), &old).unwrap();
        kit.finish_registered(&mut ledger);
        let checkpoint = Checkpoint::create(&ledger, &kit.authority).unwrap();
        let foreign = SigningKey::generate(&mut rand::rngs::OsRng);
        assert_eq!(
            Checkpoint::create(&ledger, &foreign).err(),
            Some(ContractError("checkpoint-signature"))
        );
        drop(ledger);
        let current = kit.dir().join("current.sqlite");
        backup(&kit.ledger_path(), &current).unwrap();
        let target = kit.dir().join("restored.sqlite");
        let refused = |c: &Checkpoint, backup: &Path| {
            let result = restore(backup, &target, c, kit.first_authority()).err();
            assert!(!target.exists());
            assert_eq!(checked(&kit, &kit.ledger_path(), c), result);
            result
        };
        let mut flipped = checkpoint.clone();
        flipped.signature[0] ^= 1;
        assert_eq!(
            refused(&flipped, &current),
            Some(ContractError("checkpoint-signature"))
        );
        // Lowering the sequence so an old backup would pass breaks the signature.
        let mut lowered = checkpoint.clone();
        lowered.event_sequence = 1;
        lowered.release_ids.clear();
        assert_eq!(
            refused(&lowered, &old),
            Some(ContractError("checkpoint-signature"))
        );
        // Signed by another key while naming this authority.
        let mut resigned = checkpoint.clone();
        resigned.signature = sign(&foreign, resigned.body().unwrap());
        assert_eq!(
            refused(&resigned, &current),
            Some(ContractError("checkpoint-signature"))
        );
        // A valid checkpoint of another authority's ledger.
        let other = Kit::new();
        let other_ledger = started(&other);
        let theirs = Checkpoint::create(&other_ledger, &other.authority).unwrap();
        theirs.verify(other.first_authority()).unwrap();
        assert_eq!(
            refused(&theirs, &current),
            Some(ContractError("checkpoint-signature"))
        );
        // The genuine checkpoint restores the current backup.
        restore(&current, &target, &checkpoint, kit.first_authority()).unwrap();
    }
}
