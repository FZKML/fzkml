//! One connected synthetic history through the operator CLI (#46, #51, #195, #217, #346):
//! release, authority rotation, release, aborted reservation, skip, rotation, release,
//! with a stop inside each operator step and a restore in between. Every role, operator
//! command and verifier call is its own process; needs `fault-injection`.
#![cfg(feature = "fault-injection")]
use fzkml_core::aggregation::{Id, LedgerRead, LedgerView, Receipt, Released, hex};
use fzkml_run::demo::Cluster;
use fzkml_run::roles::Setup;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(120);

fn bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_fzkml-run"))
}
/// `fzkml-verify` lives in fzkml-core; build it so a stale verifier is never used.
fn build_verifier() -> PathBuf {
    let cargo = std::env::var("CARGO").unwrap_or_else(|_| "cargo".into());
    let mut cmd = Command::new(cargo);
    cmd.args(["build", "-p", "fzkml-core", "--bin", "fzkml-verify"]);
    if bin().components().any(|c| c.as_os_str() == "release") {
        cmd.arg("--release");
    }
    assert!(cmd.status().unwrap().success());
    bin().with_file_name("fzkml-verify")
}

struct Scratch(PathBuf);
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

type Outcome = (Option<i32>, Value);
fn outcome(cmd: &mut Command) -> Outcome {
    let output = cmd.output().unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(Value::Null);
    (output.status.code(), value)
}
fn done(result: Outcome) -> Value {
    assert_eq!(result.0, Some(0), "{}", result.1);
    result.1
}
fn refused(result: Outcome, code: &str) {
    assert_eq!(result.0, Some(3), "{code}: {}", result.1);
    assert_eq!(result.1["code"], code);
}
/// `fzkml-run <command> --setup .. --ledger ..` as its own process.
fn cli(command: &str, setup: &Path, ledger: &Path, more: &[(&str, &Path)], fault: &str) -> Outcome {
    let mut cmd = Command::new(bin());
    cmd.arg(command).arg("--setup").arg(setup);
    cmd.arg("--ledger").arg(ledger);
    for (flag, value) in more {
        cmd.arg(flag).arg(value);
    }
    cmd.env_remove("FZKML_FAULT");
    if !fault.is_empty() {
        cmd.env("FZKML_FAULT", fault);
    }
    outcome(&mut cmd)
}

/// The history under test: one ledger, and the setup of the current round.
struct History {
    c: Cluster,
    root: PathBuf,
    verifier: PathBuf,
    anchors: PathBuf,
}
impl History {
    fn run(&self, command: &str, more: &[(&str, &Path)], fault: &str) -> Outcome {
        cli(command, &self.c.setup.0, &self.c.ledger, more, fault)
    }
    /// Stop `command` at `fault`, then run it again to completion.
    fn interrupted(&self, command: &str, more: &[(&str, &Path)], fault: &str) -> Value {
        assert_eq!(self.run(command, more, fault).0, Some(86), "{fault}");
        done(self.run(command, more, ""))
    }
    fn next_round(&mut self, n: usize) -> Value {
        let setup = self.root.join(format!("setup-{n}"));
        let value = done(self.run("next-round", &[("--out", &setup)], ""));
        self.c
            .next_round(Setup(setup), self.root.join(format!("run-{n}")))
            .unwrap();
        value
    }
    fn release(&mut self, n: usize) -> (Released, PathBuf) {
        let released = self.c.release_round(LIMIT).unwrap();
        self.c.kill_all();
        let path = self.root.join(format!("receipt-{n}.json"));
        done(self.run("export-receipt", &[("--out", &path)], ""));
        (released, path)
    }
    fn verify(&self, receipts: &[&Path], skip: Option<&Path>) -> Outcome {
        let mut cmd = Command::new(&self.verifier);
        cmd.arg("receipt");
        if receipts.len() > 1 {
            cmd.arg("--chain");
        }
        cmd.args(receipts);
        if let Some(skip) = skip {
            cmd.arg("--skip").arg(skip);
        }
        outcome(cmd.arg("--trust").arg(&self.anchors).env_clear())
    }
    fn view(&self) -> LedgerView {
        LedgerView::open(&self.c.ledger).unwrap()
    }
    /// `receipt` with one edit, written next to it.
    fn edited(&self, receipt: &Path, name: &str, edit: impl FnOnce(&mut Receipt)) -> PathBuf {
        let mut value: Receipt = serde_json::from_slice(&std::fs::read(receipt).unwrap()).unwrap();
        edit(&mut value);
        let path = self.root.join(format!("{name}.json"));
        std::fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
        path
    }
}

#[test]
fn connected_history_survives_a_stop_in_every_operator_step() {
    let scratch = Scratch(std::env::temp_dir().join(format!("fzl-{}", std::process::id())));
    let root = scratch.0.clone();
    let _ = std::fs::remove_dir_all(&root);
    let mut h = History {
        c: Cluster::new(&bin(), &root).unwrap(),
        verifier: build_verifier(),
        anchors: root.join("setup/anchors.json"),
        root: root.clone(),
    };

    // Round 1 releases. Its checkpoint and backup become the stale ones later.
    let (first, r1) = h.release(1);
    let (old_checkpoint, old_backup) = (root.join("c1.json"), root.join("b1.sqlite"));
    done(h.run("checkpoint", &[("--out", &old_checkpoint)], ""));
    done(h.run("backup", &[("--out", &old_backup)], ""));

    // Rotation, stopped after the ledger commit; the re-run installs the same key once.
    let record = h.interrupted("rotate-authority", &[], "R2");
    assert_eq!(record["sequence"], 1);
    assert_eq!(h.view().rotations().unwrap().len(), 1);
    // The retired key opens nothing: neither this ledger nor its checkpoints.
    let retired = root.join("setup-retired");
    copy_dir(&h.c.setup.0, &retired);
    std::fs::rename(
        retired.join("keys/authority.retired-1.key"),
        retired.join("keys/authority.key"),
    )
    .unwrap();
    let never = root.join("never");
    let retired_run = |command: &str| cli(command, &retired, &h.c.ledger, &[("--out", &never)], "");
    for command in ["checkpoint", "next-round"] {
        refused(retired_run(command), "wrong-ledger-authority-or-genesis");
        assert!(!never.exists());
    }

    // Round 2 releases under the new key.
    let value = h.next_round(2);
    assert_eq!(value["parent_release"], hex(&first.release_id));
    let superseded: Vec<_> = std::fs::read_dir(h.c.setup.0.join("keys"))
        .unwrap()
        .flatten()
        .map(|e| e.file_name().into_string().unwrap())
        .filter(|n| n.starts_with("authority.") && n != "authority.key")
        .collect();
    assert!(superseded.is_empty(), "{superseded:?}");
    let (second, r2) = h.release(2);
    assert_eq!((first.model, second.model), (9, 10));

    // Restore from an authorized checkpoint, stopped while no ledger is in place. The
    // checkpoint of round 1 has a retired signer, and its backup lacks round 2.
    let (checkpoint, backup) = (root.join("c2.json"), root.join("b2.sqlite"));
    done(h.run("checkpoint", &[("--out", &checkpoint)], ""));
    done(h.run("backup", &[("--out", &backup)], ""));
    let events = |h: &History| h.view().event_head().unwrap();
    let before = events(&h);
    fn with<'a>(b: &'a Path, c: &'a Path) -> [(&'a str, &'a Path); 2] {
        [("--backup", b), ("--checkpoint", c)]
    }
    refused(
        h.run("restore", &with(&old_backup, &old_checkpoint), ""),
        "checkpoint-signature",
    );
    refused(
        h.run("restore", &with(&old_backup, &checkpoint), ""),
        "stale-ledger",
    );
    assert_eq!(events(&h), before);
    h.interrupted("restore", &with(&backup, &checkpoint), "X2");
    assert_eq!(events(&h), before);

    // Round 3 reserves, the clean sum is recorded, the authority dies before the release
    // commits, and the operator cancels. The skip is stopped inside its transaction.
    h.next_round(3);
    h.c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", "K3")])
        .unwrap();
    for i in 1..=3 {
        h.c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    std::fs::write(h.c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(h.c.wait("authority", LIMIT).unwrap().0, Some(86));
    h.c.kill_all();
    assert_eq!(done(h.run("cancel", &[], ""))["phase"], "aborted");
    let aborted: Id = h.c.setup.manifest().unwrap().context.id().unwrap();
    let skip = root.join("skip.json");
    let value = h.interrupted("skip", &[("--out", &skip)], "D1");
    assert_eq!(value["created"], true);

    // A second rotation after the skip, then the last release on the skip successor.
    let record = h.interrupted("rotate-authority", &[], "R3");
    assert_eq!(record["sequence"], 2);
    let value = h.next_round(4);
    assert_eq!(value["supersedes"], value["parent_release"]);
    let (last, r4) = h.release(4);
    assert_eq!((last.model, last.child.sequence), (11, 4));

    // Exactly three releases and publications; the skipped round released nothing and
    // keeps its exposure rows.
    let view = h.view();
    let ids: Vec<Id> = view
        .releases()
        .unwrap()
        .iter()
        .map(|r| r.release_id)
        .collect();
    assert_eq!(ids, [first.release_id, second.release_id, last.release_id]);
    assert_eq!(std::fs::read_dir(&h.c.publish).unwrap().count(), 3);
    assert_eq!(view.disclosure_class(aborted).unwrap(), "exposed-clean-sum");
    assert!(view.release_for(aborted).unwrap().is_none());
    drop(view);

    // Fresh verifier processes accept every link against the first round's anchors, also
    // the receipt exported before both rotations.
    for receipt in [&r1, &r2, &r4] {
        assert_eq!(done(h.verify(&[receipt], None))["accepted"], true);
    }
    done(h.verify(&[&r1, &r2], None));
    done(h.verify(&[&r2, &r4], Some(&skip)));

    // And refuse every broken one.
    let chain = |a: &Path, b: &Path| h.verify(&[a, b], None);
    let across = |a: &Path, b: &Path| h.verify(&[a, b], Some(&skip));
    refused(chain(&r2, &r4), "receipt-chain-order"); // the skip is not shown
    refused(across(&r1, &r2), "receipt-chain-order"); // a skip that is not there
    refused(chain(&r1, &r1), "receipt-chain-order"); // the same release twice
    refused(chain(&r2, &r1), "receipt-chain-order");
    let parent = h.edited(&r2, "broken-parent", |r| r.context.parent.model += 1);
    refused(chain(&r1, &parent), "receipt-chain-parent");
    let lost = h.edited(&r2, "missing-handover", |r| r.authority_chain.clear());
    refused(chain(&r1, &lost), "authority-rotation-chain");
    refused(h.verify(&[&lost], None), "untrusted-round-authority");
    let model = h.edited(&r2, "modified", |r| r.released.model += 1);
    refused(h.verify(&[&model], None), "release-certificate-mismatch");
    let release = h.edited(&r2, "duplicated", |r| {
        r.released.release_id = first.release_id;
    });
    refused(h.verify(&[&release], None), "release-certificate-mismatch");
    let key = |path: &Path| {
        let setup = Setup(path.into());
        setup.key("authority").unwrap()
    };
    let old = key(&retired);
    let forged = h.edited(&r2, "wrong-authority", |r| {
        use ed25519_dalek::Signer;
        use fzkml_core::aggregation::hash;
        let certificate = &mut r.certificate;
        certificate.authority = old.verifying_key().to_bytes();
        certificate.signature = vec![];
        let body = hash("release-certificate-v1", &*certificate).unwrap();
        certificate.signature = old.sign(&body).to_bytes().to_vec();
    });
    refused(chain(&r1, &forged), "receipt-chain-authority");
    refused(h.verify(&[&forged], None), "untrusted-round-authority");
}

fn copy_dir(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for entry in std::fs::read_dir(from).unwrap().flatten() {
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            copy_dir(&entry.path(), &target);
        } else {
            std::fs::copy(entry.path(), target).unwrap();
        }
    }
}
