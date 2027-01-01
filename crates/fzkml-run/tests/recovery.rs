//! Crash matrix for one synthetic round (#46, #49, #259): every critical transition is
//! stopped by a real process exit (code 86) at a named fault point just before or just
//! after its commit, and the round then finishes from what is on disk. Roles, operator
//! commands and the verifier are separate processes; needs `fault-injection`.
#![cfg(feature = "fault-injection")]
use fzkml_core::aggregation::{Id, LedgerRead, LedgerView};
use fzkml_run::demo::Cluster;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(120);

fn bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_fzkml-run"))
}
/// `fzkml-verify` lives in fzkml-core; build it so a stale verifier is never used.
fn verifier() -> PathBuf {
    static BUILT: OnceLock<PathBuf> = OnceLock::new();
    BUILT
        .get_or_init(|| {
            let cargo = std::env::var("CARGO").unwrap_or_else(|_| "cargo".into());
            let mut cmd = Command::new(cargo);
            cmd.args(["build", "-p", "fzkml-core", "--bin", "fzkml-verify"]);
            if bin().components().any(|c| c.as_os_str() == "release") {
                cmd.arg("--release");
            }
            assert!(cmd.status().unwrap().success());
            bin().with_file_name("fzkml-verify")
        })
        .clone()
}

struct Scratch(PathBuf);
impl Scratch {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("fzx-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir_all(&path).unwrap();
        Self(path)
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// One `fzkml-run` command as its own process: (exit code, stdout JSON).
fn cli(command: &str, flags: &[(&str, &Path)], fault: Option<&str>) -> (Option<i32>, Value) {
    let mut cmd = Command::new(bin());
    cmd.arg(command).env_remove("FZKML_FAULT");
    for (flag, value) in flags {
        cmd.arg(flag).arg(value);
    }
    if let Some(point) = fault {
        cmd.env("FZKML_FAULT", point);
    }
    let output = cmd.output().unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(Value::Null);
    (output.status.code(), value)
}
fn done(result: (Option<i32>, Value)) -> Value {
    assert_eq!(result.0, Some(0), "{}", result.1);
    result.1
}
fn refused(result: (Option<i32>, Value), code: &str) {
    assert_eq!(result.0, Some(3), "{code}: {}", result.1);
    assert_eq!(result.1["code"], code);
}
fn crashed(result: (Option<i32>, Value), point: &str) {
    assert_eq!(result.0, Some(86), "{point}: {}", result.1);
}

/// What the ledger durably holds for the cluster's round.
#[derive(Debug, PartialEq)]
struct Durable {
    phase: String,
    permit: Option<Id>,
    /// Exposure rows, one per (observer, kind).
    observations: usize,
    events: BTreeMap<String, usize>,
    releases: Vec<Id>,
}
fn durable(ledger: &Path, context: Id) -> Durable {
    let view = LedgerView::open(ledger).unwrap();
    view.verify_events().unwrap();
    let round = view.round(context).unwrap().unwrap();
    let mut events = BTreeMap::new();
    for event in view.events(Some(context)).unwrap() {
        *events.entry(event.kind).or_default() += 1;
    }
    Durable {
        phase: round.phase,
        permit: round.permit.map(|p| p.release_id),
        observations: view.observations(context).unwrap().len(),
        events,
        releases: view
            .releases()
            .unwrap()
            .iter()
            .map(|r| r.release_id)
            .collect(),
    }
}
fn context_id(c: &Cluster) -> Id {
    c.setup.manifest().unwrap().context.id().unwrap()
}
fn published(c: &Cluster) -> Vec<PathBuf> {
    std::fs::read_dir(&c.publish)
        .map(|entries| entries.flatten().map(|e| e.path()).collect())
        .unwrap_or_default()
}

/// Crash the authority once at `point` with all clients and the coordinator still
/// running, restart it, and let them redeliver on their own.
fn crash_and_finish(point: &'static str) {
    // (phase after the crash, whether the disclosure was already reserved)
    let (phase, reserved) = match point {
        "A0" | "A1" | "Z0" => ("open", false),
        "Z1" | "K0" => ("frozen", false),
        "K1" | "K3" => ("observing", true),
        "K4" | "K5" | "K6" => ("released", true),
        _ => unreachable!("{point}"),
    };
    let scratch = Scratch::new(point);
    let mut c = Cluster::new(&bin(), &scratch.0).unwrap();
    let context = context_id(&c);
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", point)])
        .unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86), "{point}");

    let before = durable(&c.ledger, context);
    assert_eq!(before.phase, phase, "{point}");
    assert_eq!(before.permit.is_some(), reserved, "{point}");
    // Nothing is exposed before the reservation commits, and nothing is unaccounted after.
    assert_eq!(before.observations > 0, reserved, "{point}");
    let accepted = before.events.get("submission-accepted").copied();
    match point {
        "A0" => assert_eq!(accepted, None),
        "A1" => assert_eq!(accepted, Some(1)),
        _ => assert_eq!(accepted, Some(3), "{point}"),
    }
    assert_eq!(before.releases.len(), usize::from(phase == "released"));
    let files = published(&c);
    assert_eq!(files.len(), usize::from(matches!(point, "K5" | "K6")));
    let bytes = files.first().map(|f| std::fs::read(f).unwrap());

    c.spawn("authority", &[], &[]).unwrap();
    for i in 1..=3 {
        let (code, out) = c.wait(&format!("client-{i}"), LIMIT).unwrap();
        assert_eq!(code, Some(0), "{point} client {i}: {out}");
    }
    assert_eq!(c.wait("coordinator", LIMIT).unwrap().0, Some(0), "{point}");
    let released = c.released().unwrap();
    c.kill_all();

    let after = durable(&c.ledger, context);
    let once = [
        ("clean-sum-observed", 1),
        ("disclosure-reserved", 1),
        ("release-published", 1),
        ("round-frozen", 1),
        ("round-opened", 1),
        ("round-released", 1),
        ("run-started", 1),
        ("submission-accepted", 3),
    ];
    let once: BTreeMap<String, usize> = once.map(|(k, n)| (k.to_string(), n)).into();
    assert_eq!(after.events, once, "{point}");
    assert_eq!(after.releases, [released.release_id], "{point}");
    assert_eq!(after.permit, Some(released.release_id), "{point}");
    if reserved {
        assert_eq!(before.permit, after.permit, "{point}");
    }
    assert_eq!((released.weighted_sum, released.model), (36, 9), "{point}");
    let files = published(&c);
    assert_eq!(files.len(), 1, "{point}: {files:?}");
    if let Some(bytes) = bytes {
        assert_eq!(std::fs::read(&files[0]).unwrap(), bytes, "{point}");
    }

    // A fresh verifier process accepts the exported evidence.
    let receipt = scratch.0.join("receipt.json");
    done(cli(
        "export-receipt",
        &[
            ("--setup", &c.setup.0),
            ("--ledger", &c.ledger),
            ("--out", &receipt),
        ],
        None,
    ));
    let output = Command::new(verifier())
        .arg("receipt")
        .arg(&receipt)
        .arg("--trust")
        .arg(c.setup.0.join("anchors.json"))
        .env_clear()
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0), "{point}");
}

macro_rules! authority_crash {
    ($($name:ident: $point:literal,)*) => {$(
        #[test]
        fn $name() {
            crash_and_finish($point);
        }
    )*};
}
authority_crash! {
    crash_before_admission_commit_a0: "A0",
    crash_after_admission_commit_a1: "A1",
    crash_before_freeze_commit_z0: "Z0",
    crash_after_freeze_commit_z1: "Z1",
    crash_before_reservation_commit_k0: "K0",
    crash_after_reservation_commit_k1: "K1",
    crash_before_release_commit_k3: "K3",
    crash_before_publication_k4: "K4",
    crash_after_publication_file_k5: "K5",
    crash_after_publication_mark_k6: "K6",
}

/// `setup`, `start` and `next-round`: a stop leaves nothing that can be mistaken for a
/// finished setup or run, and running the command again completes it.
#[test]
fn interrupted_setup_start_and_next_round_leave_nothing_usable() {
    let scratch = Scratch::new("setup");
    let root = &scratch.0;
    let (setup, ledger) = (root.join("setup"), root.join("ledger.sqlite"));
    let run =
        |setup: &Path, fault| cli("start", &[("--setup", setup), ("--ledger", &ledger)], fault);
    crashed(cli("setup", &[("--setup", &setup)], Some("N1")), "N1");
    refused(run(&setup, None), "setup-read");
    assert!(!ledger.exists());
    // Keys are never overwritten, so the interrupted directory is not reused.
    assert_eq!(cli("setup", &[("--setup", &setup)], None).0, Some(3));

    let mut c = Cluster::new(&bin(), &root.join("c")).unwrap();
    let fresh = root.join("fresh.sqlite");
    let start = |fault| {
        cli(
            "start",
            &[("--setup", &c.setup.0), ("--ledger", &fresh)],
            fault,
        )
    };
    crashed(start(Some("G0")), "G0");
    assert!(LedgerView::open(&fresh).unwrap().runs().unwrap().is_empty());
    assert_eq!(done(start(None))["created"], true);
    assert_eq!(done(start(None))["created"], false);
    // `round-opened` and `run-started`, once.
    assert_eq!(
        LedgerView::open(&fresh)
            .unwrap()
            .events(None)
            .unwrap()
            .len(),
        2
    );

    c.release_round(LIMIT).unwrap();
    c.kill_all();
    let next = |out: &Path, fault| {
        let flags = [
            ("--setup", c.setup.0.as_path()),
            ("--ledger", &c.ledger),
            ("--out", out),
        ];
        cli("next-round", &flags, fault)
    };
    let (partial, second) = (root.join("partial"), root.join("second"));
    crashed(next(&partial, Some("N1")), "N1");
    refused(
        cli(
            "start",
            &[("--setup", &partial), ("--ledger", &c.ledger)],
            None,
        ),
        "setup-read",
    );
    refused(next(&partial, None), "setup-write");
    done(next(&second, None));
    let started = cli(
        "start",
        &[("--setup", &second), ("--ledger", &c.ledger)],
        None,
    );
    assert_eq!(done(started)["created"], true);
    assert_eq!(
        LedgerView::open(&c.ledger).unwrap().runs().unwrap().len(),
        2
    );
}

fn mode(path: &Path) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path).unwrap().permissions().mode() & 0o777
}
/// Ledgers moved aside in `dir`, without their `-wal` and `-shm` files.
fn aside(dir: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = std::fs::read_dir(dir)
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.to_string_lossy().contains(".replaced-"))
        .filter(|p| !p.to_string_lossy().ends_with("-wal"))
        .filter(|p| !p.to_string_lossy().ends_with("-shm"))
        .collect();
    found.sort();
    found
}

/// Backup and restore of a released round, stopped at every step. While the ledger is
/// missing no command may create an empty one: `start` would reopen a round whose sum
/// was already disclosed.
#[test]
fn interrupted_backup_and_restore_keep_the_released_round() {
    let scratch = Scratch::new("restore");
    let root = &scratch.0;
    let mut c = Cluster::new(&bin(), &root.join("c")).unwrap();
    let released = c.release_round(LIMIT).unwrap();
    c.kill_all();
    let context = context_id(&c);
    let (setup, ledger) = (c.setup.0.clone(), c.ledger.clone());
    let dir = ledger.parent().unwrap().to_path_buf();
    let base = [("--setup", setup.as_path()), ("--ledger", ledger.as_path())];
    let with = |extra: &[(&'static str, &Path)]| {
        let mut flags: Vec<(&str, PathBuf)> = vec![];
        for (k, v) in base.iter().chain(extra) {
            flags.push((*k, v.to_path_buf()));
        }
        flags
    };
    let call = |command: &str, extra: &[(&'static str, &Path)], fault| {
        let flags = with(extra);
        let flags: Vec<(&str, &Path)> = flags.iter().map(|(k, v)| (*k, v.as_path())).collect();
        cli(command, &flags, fault)
    };
    let (backup, checkpoint) = (root.join("backup.sqlite"), root.join("checkpoint.json"));
    done(call("checkpoint", &[("--out", &checkpoint)], None));

    let copy = |fault| {
        cli(
            "backup",
            &[("--ledger", &ledger), ("--out", &backup)],
            fault,
        )
    };
    crashed(copy(Some("B1")), "B1");
    assert!(!backup.exists());
    assert_eq!(mode(&root.join("backup.sqlite.partial")), 0o600);
    done(copy(None));
    assert!(!root.join("backup.sqlite.partial").exists());
    assert_eq!(mode(&backup), 0o600);
    refused(copy(None), "backup-exists");

    let before = durable(&ledger, context);
    let restore = |backup: &Path, checkpoint: &Path, fault| {
        call(
            "restore",
            &[("--backup", backup), ("--checkpoint", checkpoint)],
            fault,
        )
    };
    for (i, point) in ["X1", "X2", "X3"].into_iter().enumerate() {
        crashed(restore(&backup, &checkpoint, Some(point)), point);
        if point == "X1" {
            assert_eq!(durable(&ledger, context), before);
        } else {
            assert!(!ledger.exists());
            for command in ["start", "cancel", "rotate-authority"] {
                refused(call(command, &[], None), "setup-read");
            }
            let out = root.join("never.json");
            refused(call("checkpoint", &[("--out", &out)], None), "setup-read");
            assert!(!ledger.exists() && !out.exists());
        }
        done(restore(&backup, &checkpoint, None));
        assert_eq!(durable(&ledger, context), before, "{point}");
        assert_eq!(mode(&ledger), 0o600);
        assert_eq!(aside(&dir).len(), i + 1, "{point}");
        assert!(!dir.join("ledger.sqlite.restoring").exists());
    }
    // Several restores within one second keep every replaced ledger.
    for _ in 0..4 {
        done(restore(&backup, &checkpoint, None));
    }
    let kept = aside(&dir);
    assert_eq!(kept.len(), 7, "{kept:?}");
    for old in &kept {
        assert_eq!(durable(old, context), before);
    }
    // The restored round is still released, under the same ID.
    assert_eq!(done(call("start", &[], None))["created"], false);
    assert_eq!(durable(&ledger, context).releases, [released.release_id]);

    // A damaged backup or checkpoint is refused and the ledger stays.
    let bytes = std::fs::read(&backup).unwrap();
    let cut = root.join("cut.sqlite");
    std::fs::write(&cut, &bytes[..bytes.len() / 2]).unwrap();
    assert_eq!(restore(&cut, &checkpoint, None).0, Some(3));
    let mut signed: Value = serde_json::from_slice(&std::fs::read(&checkpoint).unwrap()).unwrap();
    signed["event_sequence"] = 1.into();
    let edited = root.join("edited.json");
    std::fs::write(&edited, signed.to_string()).unwrap();
    refused(restore(&backup, &edited, None), "checkpoint-signature");
    std::fs::write(&edited, b"{").unwrap();
    refused(restore(&backup, &edited, None), "checkpoint-encoding");
    assert_eq!(aside(&dir), kept);
    assert_eq!(durable(&ledger, context), before);
}

/// The replaced ledger's last commits can be only in its `-wal` file while an authority
/// has it open. `restore` keeps that file with the ledger, also when it is stopped in
/// between and run again, so the moved-aside ledger still shows what was accepted.
#[test]
fn replaced_ledger_keeps_commits_that_are_only_in_its_wal() {
    for fault in [None, Some("X2")] {
        let scratch = Scratch::new(if fault.is_some() { "wal-x2" } else { "wal" });
        let root = &scratch.0;
        let mut c = Cluster::new(&bin(), &root.join("c")).unwrap();
        let context = context_id(&c);
        let (backup, checkpoint) = (root.join("b.sqlite"), root.join("c.json"));
        let base = [
            ("--setup", c.setup.0.clone()),
            ("--ledger", c.ledger.clone()),
        ];
        let base = base.each_ref().map(|(k, v)| (*k, v.as_path()));
        done(cli(
            "checkpoint",
            &[base[0], base[1], ("--out", &checkpoint)],
            None,
        ));
        done(cli("backup", &[base[1], ("--out", &backup)], None));
        c.start_roles(&[1, 2, 3], &[]).unwrap();
        c.client("client-1", 1, &[]).unwrap();
        assert_eq!(c.wait("client-1", LIMIT).unwrap().0, Some(0));
        let accepted = |ledger: &Path| {
            let events = durable(ledger, context).events;
            events.get("submission-accepted").copied()
        };
        assert_eq!(accepted(&c.ledger), Some(1));
        let flags = [
            base[0],
            base[1],
            ("--backup", &backup),
            ("--checkpoint", &checkpoint),
        ];
        if let Some(point) = fault {
            crashed(cli("restore", &flags, fault), point);
        }
        done(cli("restore", &flags, None));
        // SIGKILL: the authority does not get to write its `-wal` back.
        c.kill_all();
        let kept = aside(c.ledger.parent().unwrap());
        assert_eq!(kept.len(), 1, "{kept:?}");
        assert_eq!(accepted(&kept[0]), Some(1), "{fault:?}");
        assert_eq!(accepted(&c.ledger), None);
    }
}
