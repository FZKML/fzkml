//! OS-07 rule D (#195) through the operator CLI: a round that aborts after it reserved a
//! disclosure is skipped, and the next round releases on the skip successor. Every role,
//! operator command and the verifier is its own process; inputs are the synthetic
//! fixture. The abort comes from fault point `K3`, so this needs `fault-injection`.
#![cfg(feature = "fault-injection")]
use fzkml_core::aggregation::{
    LedgerRead, LedgerView, Released, SkipCertificate, export_receipt, hex, skip_successor,
};
use fzkml_run::demo::Cluster;
use fzkml_run::roles::Setup;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(60);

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
        let path = std::env::temp_dir().join(format!("fzs-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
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
fn skip(c: &Cluster, out: &Path, fault: Option<&str>) -> (Option<i32>, Value) {
    let flags: [(&str, &Path); 3] = [
        ("--setup", &c.setup.0),
        ("--ledger", &c.ledger),
        ("--out", out),
    ];
    cli("skip", &flags, fault)
}
fn refused(result: &(Option<i32>, Value), code: &str) {
    assert_eq!(result.0, Some(3), "{code}: {}", result.1);
    assert_eq!(result.1["code"], code);
}
fn status(c: &Cluster) -> Value {
    let (exit, value) = cli(
        "status",
        &[("--setup", &c.setup.0), ("--ledger", &c.ledger)],
        None,
    );
    assert_eq!(exit, Some(0), "{value}");
    value
}
/// The next round's setup from the current setup and the ledger head; `next-round` output.
fn next_round(c: &Cluster, out: &Path) -> Value {
    let flags: [(&str, &Path); 3] = [
        ("--setup", &c.setup.0),
        ("--ledger", &c.ledger),
        ("--out", out),
    ];
    let (exit, value) = cli("next-round", &flags, None);
    assert_eq!(exit, Some(0), "{value}");
    value
}
/// Drive the current round until the authority dies inside the finish transaction, after
/// the reservation and the clean sum were recorded (`K3`), then cancel it on the ledger.
fn abort_after_reservation(c: &mut Cluster) {
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", "K3")]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86));
    c.kill_all();
    refused(
        &skip(c, &c.sockets.join("early.json"), None),
        "no-release-successor-state",
    );
    let (exit, value) = cli(
        "cancel",
        &[("--setup", &c.setup.0), ("--ledger", &c.ledger)],
        None,
    );
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["phase"], "aborted");
    assert_eq!(value["disclosure_class"], "exposed-clean-sum");
}
/// Round 1 released, round 2 aborted after its reservation. Returns round 1's result.
fn released_then_aborted(root: &Path) -> (Cluster, Released) {
    let mut c = Cluster::new(&bin(), root).unwrap();
    let first = c.release_round(LIMIT).unwrap();
    c.kill_all();
    next_round(&c, &root.join("setup-2"));
    c.next_round(Setup(root.join("setup-2")), root.join("run-2"))
        .unwrap();
    abort_after_reservation(&mut c);
    (c, first)
}
fn receipt(c: &Cluster, released: &Released, path: &Path) {
    let view = LedgerView::open(&c.ledger).unwrap();
    let receipt = export_receipt(&view, released.context, &c.setup.verifier().unwrap()).unwrap();
    std::fs::write(path, serde_json::to_vec(&receipt).unwrap()).unwrap();
}
fn verify_chain(args: &[&Path], anchors: &Path) -> (Option<i32>, Value) {
    let mut cmd = Command::new(verifier());
    cmd.args(["receipt", "--chain"]).args(&args[..2]);
    if let Some(skip) = args.get(2) {
        cmd.arg("--skip").arg(skip);
    }
    let output = cmd
        .arg("--trust")
        .arg(anchors)
        .env_clear()
        .output()
        .unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(Value::Null);
    (output.status.code(), value)
}

#[test]
fn skipped_round_continues_and_chain_verifies_across_processes() {
    let scratch = Scratch::new("continue");
    let root = &scratch.0;
    let (mut c, first) = released_then_aborted(root);
    let context = c.setup.manifest().unwrap().context;
    let id = context.id().unwrap();
    let out = root.join("skip.json");
    let snapshot = |ledger: &Path| {
        let view = LedgerView::open(ledger).unwrap();
        (
            view.round(id).unwrap().unwrap().phase,
            view.current_head().unwrap(),
            view.event_head().unwrap(),
            view.skips().unwrap(),
            view.observations(id).unwrap().len(),
        )
    };
    let before = snapshot(&c.ledger);
    assert_eq!((before.0.as_str(), before.3.len()), ("aborted", 0));

    // An existing output is refused before anything commits, and so is a mistyped
    // ledger, which must not be created.
    std::fs::write(&out, b"other").unwrap();
    refused(&skip(&c, &out, None), "setup-write");
    assert_eq!(std::fs::read(&out).unwrap(), b"other");
    std::fs::remove_file(&out).unwrap();
    let typo = root.join("typo.sqlite");
    let flags: [(&str, &Path); 3] = [
        ("--setup", &c.setup.0),
        ("--ledger", &typo),
        ("--out", &out),
    ];
    refused(&cli("skip", &flags, None), "setup-read");
    assert!(!typo.exists());

    // Dying inside the skip transaction rolls all of it back.
    assert_eq!(skip(&c, &out, Some("D1")).0, Some(86));
    assert!(!out.exists());
    assert_eq!(snapshot(&c.ledger), before);

    let (exit, value) = skip(&c, &out, None);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["created"], true);
    assert_eq!(
        (&value["head_sequence"], &value["head_model"]),
        (&2.into(), &9.into())
    );
    let bytes = std::fs::read(&out).unwrap();
    let certificate: SkipCertificate = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(value["skipped_release"], hex(&certificate.release_id));
    let after = snapshot(&c.ledger);
    assert_eq!(after.0, "skipped");
    assert_eq!(after.1, skip_successor(&context.parent).unwrap());
    assert_eq!(after.3, [certificate.clone()]);
    // Every exposure row is kept; the skip adds one.
    assert_eq!(after.4, before.4 + 1);

    // Lost reply, lost or torn file: the stored certificate again, no ledger write.
    for torn in [None, Some(&bytes[..40]), Some(&bytes[..])] {
        match torn {
            None => std::fs::remove_file(&out).unwrap(),
            Some(part) => std::fs::write(&out, part).unwrap(),
        }
        let (exit, value) = skip(&c, &out, None);
        assert_eq!(
            (exit, &value["created"]),
            (Some(0), &false.into()),
            "{value}"
        );
        assert_eq!(std::fs::read(&out).unwrap(), bytes);
    }
    std::fs::write(&out, b"other").unwrap();
    refused(&skip(&c, &out, None), "setup-write");
    std::fs::write(&out, &bytes).unwrap();
    assert_eq!(snapshot(&c.ledger), after);

    // Final for the operator: terminal, exposure class kept, cancel refused.
    let shown = status(&c);
    assert_eq!(shown["phase"], "skipped");
    assert_eq!(
        (&shown["terminal"], &shown["retry_safe"]),
        (&true.into(), &false.into())
    );
    assert!(shown["release"].is_null());
    assert_eq!(shown["disclosure_class"], "exposed-clean-sum");
    assert!(
        shown["next_action"]
            .as_str()
            .unwrap()
            .contains("next-round")
    );
    let flags: [(&str, &Path); 2] = [("--setup", &c.setup.0), ("--ledger", &c.ledger)];
    refused(&cli("cancel", &flags, None), "immutable-abort-decision");

    // The skipped round's packets can still be purged from a recipient store.
    let store = c.sockets.join("recipient-1.sqlite");
    let flags: [(&str, &Path); 3] = [
        ("--setup", &c.setup.0),
        ("--ledger", &c.ledger),
        ("--store", &store),
    ];
    let (exit, value) = cli("recipient-forget", &flags, None);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(
        (&value["phase"], &value["removed"]),
        (&"skipped".into(), &3.into())
    );

    // Round 3 on the successor names the skipped release twice, and releases.
    let value = next_round(&c, &root.join("setup-3"));
    let skipped = hex(&certificate.release_id);
    assert_eq!(value["parent_release"], skipped);
    assert_eq!(value["supersedes"], skipped);
    let setup = Setup(root.join("setup-3"));
    let next = setup.manifest().unwrap().context;
    assert_eq!(next.supersedes, Some(certificate.release_id));
    assert_eq!(next.parent_release, next.supersedes);
    assert_eq!(
        (next.clients, next.weights),
        (context.clients, context.weights)
    );
    c.next_round(setup, root.join("run-3")).unwrap();
    let last = c.release_round(LIMIT).unwrap();
    c.kill_all();
    assert_eq!((first.model, last.model, last.child.sequence), (9, 10, 3));

    // A round after a release names no superseded release.
    assert!(next_round(&c, &root.join("setup-4"))["supersedes"].is_null());

    let (r1, r3) = (root.join("r1.json"), root.join("r3.json"));
    receipt(&c, &first, &r1);
    receipt(&c, &last, &r3);
    let anchors = root.join("setup/anchors.json");
    let (exit, value) = verify_chain(&[&r1, &r3, &out], &anchors);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["accepted"], true);
    assert_eq!(value["skip"]["release_id"], skipped);
    // Without the skip certificate the gap between the receipts is refused.
    let (exit, value) = verify_chain(&[&r1, &r3], &anchors);
    assert_eq!(exit, Some(3), "{value}");
}

/// The verifier checks only release, skip, release. The CLI refuses a skip outside that
/// shape and leaves the ledger as it was: a first round has no release before it, and a
/// second skip in a row has a skip before it.
#[test]
fn skip_the_verifier_could_not_check_is_refused() {
    let refused_unchanged = |c: &Cluster, out: &Path| {
        let head = |c: &Cluster| {
            let view = LedgerView::open(&c.ledger).unwrap();
            (view.current_head().unwrap(), view.event_head().unwrap())
        };
        let before = head(c);
        refused(&skip(c, out, None), "no-release-successor-state");
        assert_eq!(head(c), before);
        assert_eq!(status(c)["phase"], "aborted");
        assert!(!out.exists());
    };
    let scratch = Scratch::new("first");
    let mut c = Cluster::new(&bin(), &scratch.0).unwrap();
    abort_after_reservation(&mut c);
    refused_unchanged(&c, &scratch.0.join("skip.json"));

    let scratch = Scratch::new("second");
    let root = &scratch.0;
    let (mut c, _) = released_then_aborted(root);
    assert_eq!(skip(&c, &root.join("skip.json"), None).0, Some(0));
    next_round(&c, &root.join("setup-3"));
    c.next_round(Setup(root.join("setup-3")), root.join("run-3"))
        .unwrap();
    abort_after_reservation(&mut c);
    refused_unchanged(&c, &root.join("skip-2.json"));
}

/// Who may skip and on which history: a setup without the ledger's authority key, a round
/// this ledger never held and a round that released are refused with the ledger unchanged.
/// Of several skips at once one commits; the verifier refuses an altered or foreign one.
#[test]
fn skip_by_the_wrong_key_lineage_or_twice_at_once_commits_once() {
    let scratch = Scratch::new("authority");
    let root = &scratch.0;
    let (mut c, first) = released_then_aborted(root);
    let state = |c: &Cluster| {
        let view = LedgerView::open(&c.ledger).unwrap();
        let id = c.setup.manifest().unwrap().context.id().unwrap();
        (
            view.current_head().unwrap(),
            view.event_head().unwrap(),
            view.skips().unwrap(),
            view.observations(id).unwrap().len(),
        )
    };
    let before = state(&c);
    let attempt = |setup: &Path, out: &Path| {
        let flags: [(&str, &Path); 3] =
            [("--setup", setup), ("--ledger", &c.ledger), ("--out", out)];
        cli("skip", &flags, None)
    };
    let out = root.join("skip.json");

    // Another role's key, then another ledger's authority key, with all else valid.
    let foreign_root = Scratch::new("authority-foreign");
    let (foreign, _) = released_then_aborted(&foreign_root.0);
    let key = c.setup.0.join("keys/authority.key");
    let own = std::fs::read(&key).unwrap();
    for (other, code) in [
        (c.setup.0.join("keys/client-1.key"), "key-file-mismatch"),
        (
            foreign.setup.0.join("keys/authority.key"),
            "wrong-ledger-authority-or-genesis",
        ),
    ] {
        std::fs::copy(other, &key).unwrap();
        refused(&attempt(&c.setup.0, &out), code);
        assert_eq!(state(&c), before);
        assert!(!out.exists());
    }
    std::fs::write(&key, own).unwrap();

    // Round 1 of this ledger released; a round of another setup is unknown to it.
    refused(
        &attempt(&root.join("setup"), &out),
        "no-release-successor-state",
    );
    refused(&attempt(&foreign.setup.0, &out), "unknown-round");
    assert_eq!(state(&c), before);
    assert!(!out.exists());

    // Four operators at once, each with its own output file.
    let outs: Vec<PathBuf> = (0..4).map(|n| root.join(format!("at-once-{n}"))).collect();
    std::thread::scope(|scope| {
        for out in &outs {
            scope.spawn(|| attempt(&c.setup.0, out));
        }
    });
    let after = state(&c);
    assert_eq!((after.2.len(), after.3), (1, before.3 + 1));
    let (exit, value) = attempt(&c.setup.0, &out);
    assert_eq!(
        (exit, &value["created"]),
        (Some(0), &false.into()),
        "{value}"
    );
    assert_eq!(state(&c), after);
    let bytes = std::fs::read(&out).unwrap();
    for other in outs.iter().filter(|path| path.exists()) {
        assert_eq!(std::fs::read(other).unwrap(), bytes);
    }

    next_round(&c, &root.join("setup-3"));
    c.next_round(Setup(root.join("setup-3")), root.join("run-3"))
        .unwrap();
    let last = c.release_round(LIMIT).unwrap();
    c.kill_all();
    let (r1, r3) = (root.join("r1.json"), root.join("r3.json"));
    receipt(&c, &first, &r1);
    receipt(&c, &last, &r3);
    let anchors = root.join("setup/anchors.json");
    assert_eq!(verify_chain(&[&r1, &r3, &out], &anchors).0, Some(0));
    let mut altered: SkipCertificate = serde_json::from_slice(&bytes).unwrap();
    altered.round += 1;
    let wrong = root.join("altered.json");
    std::fs::write(&wrong, serde_json::to_vec(&altered).unwrap()).unwrap();
    assert_eq!(verify_chain(&[&r1, &r3, &wrong], &anchors).0, Some(3));
    let theirs = foreign_root.0.join("skip.json");
    assert_eq!(skip(&foreign, &theirs, None).0, Some(0));
    assert_eq!(verify_chain(&[&r1, &r3, &theirs], &anchors).0, Some(3));
}

/// `client-forget` (#259) around a skip. A cache can go while the round is aborted or
/// after it was skipped, neither stops the skip or the next round, and the skipped round's
/// setup cannot reach the caches of the round that follows.
#[test]
fn client_forget_works_before_and_after_the_skip() {
    let scratch = Scratch::new("forget");
    let root = &scratch.0;
    let (mut c, _) = released_then_aborted(root);
    let (setup, sockets) = (c.setup.0.clone(), c.sockets.clone());
    let ledger = c.ledger.clone();
    let forget = |sockets: &Path, index: &str| {
        let flags: [(&str, &Path); 4] = [
            ("--setup", &setup),
            ("--ledger", &ledger),
            ("--sockets", sockets),
            ("--index", Path::new(index)),
        ];
        cli("client-forget", &flags, None)
    };
    let files = |sockets: &Path, index: &str| {
        let cache = sockets.join(format!("client-retry/client-{index}"));
        std::fs::read_dir(cache).unwrap().count()
    };
    let forgotten = |index: &str, phase: &str| {
        let kept = files(&sockets, index);
        assert!(kept > 0);
        let (exit, value) = forget(&sockets, index);
        assert_eq!(exit, Some(0), "{value}");
        assert_eq!(value["phase"], phase);
        assert_eq!(value["removed"], kept);
        assert_eq!((&value["left"], files(&sockets, index)), (&0.into(), 0));
    };
    forgotten("1", "aborted");
    let (exit, value) = skip(&c, &root.join("skip.json"), None);
    assert_eq!(exit, Some(0), "{value}");
    forgotten("2", "skipped");
    assert!(
        files(&sockets, "3") > 0,
        "another client's cache was touched"
    );

    next_round(&c, &root.join("setup-3"));
    c.next_round(Setup(root.join("setup-3")), root.join("run-3"))
        .unwrap();
    c.release_round(LIMIT).unwrap();
    c.kill_all();
    let kept = files(&c.sockets, "1");
    refused(&forget(&c.sockets, "1"), "private-file-read");
    assert_eq!(files(&c.sockets, "1"), kept);
}
