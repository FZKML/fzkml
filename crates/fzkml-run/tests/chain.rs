//! Two connected rounds across processes and the receipt chain (OS-29 (#217)).
//! One two-round demo run (`rounds: 2`) is shared by the tests in this file; the
//! verifier and the operator CLI run as separate processes.
use fzkml_core::aggregation::{LedgerRead, LedgerView, Receipt};
use fzkml_run::api::Manifest;
use fzkml_run::demo::{DemoOptions, DemoReport, Variant, run_demo};
use fzkml_run::roles::{Setup, next_round_setup};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;

fn bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_fzkml-run"))
}

/// `fzkml-verify` lives in fzkml-core; build it (once per test process, a no-op when
/// current) next to `fzkml-run` so a stale verifier is never used.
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

fn scratch(name: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!("fzc-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    std::fs::create_dir_all(&path).unwrap();
    path
}

struct Demo {
    report: DemoReport,
    dir: PathBuf,
}
fn demo() -> &'static Demo {
    static DEMO: OnceLock<Demo> = OnceLock::new();
    DEMO.get_or_init(|| {
        let dir = std::env::temp_dir().join(format!("fzc-chain-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let report = run_demo(&DemoOptions {
            bin: bin(),
            verifier: verifier(),
            output: dir.clone(),
            variant: Variant::A,
            with_backup_restore: true,
            authority_fault: cfg!(feature = "fault-injection").then(|| "K4".to_string()),
            rounds: 2,
            canary_inputs: false,
        })
        .unwrap();
        Demo { report, dir }
    })
}
impl Demo {
    fn path(&self, round: usize) -> PathBuf {
        self.dir
            .join(format!("{}.json", self.report.rounds[round].release_id))
    }
    fn receipt(&self, round: usize) -> Receipt {
        serde_json::from_slice(&std::fs::read(self.path(round)).unwrap()).unwrap()
    }
    fn anchors(&self) -> PathBuf {
        self.dir.join("anchors.json")
    }
    fn bundle(&self, name: &str) -> (PathBuf, PathBuf) {
        let dir = self.dir.join("chain-mutations").join(name);
        (dir.join("receipt-1.json"), dir.join("receipt-2.json"))
    }
    /// A copy of the demo's authority ledger (the demo itself stays read-only).
    fn ledger_copy(&self, name: &str) -> PathBuf {
        let path = scratch(name).join("ledger.sqlite");
        fzkml_run::ops::backup(&self.dir.join("authority/ledger.sqlite"), &path).unwrap();
        path
    }
}

/// `fzkml-verify receipt [--chain] <receipt>... --trust <anchors>` with a cleared
/// environment from an unrelated working directory.
fn verify(receipts: &[&Path], anchors: &Path) -> (Option<i32>, serde_json::Value) {
    let mut cmd = Command::new(verifier());
    cmd.arg("receipt");
    if receipts.len() > 1 {
        cmd.arg("--chain");
    }
    let output = cmd
        .args(receipts)
        .arg("--trust")
        .arg(anchors)
        .env_clear()
        .current_dir(std::env::temp_dir())
        .output()
        .unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(serde_json::Value::Null);
    (output.status.code(), value)
}
fn chain_rejects(first: &Path, second: &Path, code: &str) {
    let (exit, value) = verify(&[first, second], &demo().anchors());
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["accepted"], false);
    assert_eq!(value["code"], code);
}

/// Operator `start` as a separate `fzkml-run` process: (exit code, stdout JSON).
fn operator_start(setup: &Path, ledger: &Path) -> (Option<i32>, serde_json::Value) {
    let output = Command::new(bin())
        .arg("start")
        .arg("--setup")
        .arg(setup)
        .arg("--ledger")
        .arg(ledger)
        .output()
        .unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(serde_json::Value::Null);
    (output.status.code(), value)
}

/// One round's (parent model, weighted sum, denominator, released model).
type RoundValues = (i64, i64, u32, i64);

/// Python exact oracle: `evaluate` of the repository's `reference/numeric.py` (the
/// sgd-rne-v1 local update and weighted round-half-to-even average, in
/// `fractions.Fraction`) on the fixture inputs and weights 1, 2, 1, for two rounds from
/// parent 8. The snippet only encodes each round's input with `numeric.encode`, calls
/// `numeric.evaluate`, and feeds its `output` to the next round as the parent; it does
/// no arithmetic of its own. Python runs isolated (`-I`) with the reference directory,
/// taken from `CARGO_MANIFEST_DIR`, put on `sys.path` explicitly; the first line it
/// prints is the imported module's path, checked here so no other `numeric` is used.
/// Other lines: parent, sum, denominator, model.
fn python_oracle() -> Vec<RoundValues> {
    const ORACLE: &str = "
import sys
sys.path.insert(0, sys.argv[1])
import numeric
x, y, counts, w = [16, -8, 24], [16, -16, 8], [1, 2, 1], 8
print(numeric.__file__)
for _ in range(2):
    r = numeric.evaluate(numeric.encode(w, x, y, counts))
    print(w, r['numerator'], r['denominator'], r['output'])
    w = r['output']
";
    let reference = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../reference");
    let reference = reference
        .canonicalize()
        .expect("reference directory exists");
    let output = Command::new("python3")
        .args(["-I", "-c", ORACLE])
        .arg(&reference)
        .output()
        .expect("python3 runs the exact oracle");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout).unwrap();
    let mut lines = stdout.lines();
    let module = Path::new(lines.next().unwrap()).canonicalize().unwrap();
    assert_eq!(module, reference.join("numeric.py"));
    lines
        .map(|line| {
            let v: Vec<i64> = line.split(' ').map(|n| n.parse().unwrap()).collect();
            (v[0], v[1], v[2] as u32, v[3])
        })
        .collect()
}

/// The demo's per-round values in oracle order.
fn observed(report: &DemoReport) -> Vec<RoundValues> {
    report
        .rounds
        .iter()
        .map(|r| (r.parent_model, r.weighted_sum, r.denominator, r.model))
        .collect()
}

/// Whether the demo's rounds are exactly the oracle's, round for round.
fn matches_oracle(oracle: &[RoundValues], rounds: &[RoundValues]) -> bool {
    oracle == rounds
}

fn authority_pids(round: &fzkml_run::demo::RoundReport) -> Vec<u64> {
    round
        .per_process
        .iter()
        .filter(|p| p["role"] == "authority")
        .map(|p| p["pid"].as_u64().unwrap())
        .collect()
}

#[test]
fn two_round_chain_multiprocess_releases_twice() {
    let d = demo();
    let r = &d.report;
    assert_eq!(r.outcome, "released");
    assert_eq!(r.rounds.len(), 2);
    let oracle = python_oracle();
    assert_eq!(oracle, vec![(8, 36, 4, 9), (9, 40, 4, 10)]);
    let rounds = observed(r);
    assert!(matches_oracle(&oracle, &rounds), "{rounds:?} != {oracle:?}");
    for round in &r.rounds {
        assert!(round.oracle_match);
        assert!(round.wall_seconds > 0.0 && round.socket_bytes > 0);
        assert!(round.per_process.iter().all(|p| {
            p["peak_rss_kb"].as_u64().is_some() && p["wall_seconds"].as_f64().is_some()
        }));
    }
    // Round 2 is a second run on the same ledger whose parent is round 1's child.
    let (first, second) = (d.receipt(0), d.receipt(1));
    assert_eq!(second.context.parent, first.released.child);
    assert_eq!(second.released.parent, first.certificate.child);
    assert_eq!(second.released.child.sequence, 2);
    assert_eq!(
        second.certificate.predecessor,
        Some(first.certificate.id().unwrap())
    );
    assert_ne!(second.certificate.run_id, first.certificate.run_id);
    // Every round-2 authority process is a different process from round 1's.
    let (one, two) = (authority_pids(&r.rounds[0]), authority_pids(&r.rounds[1]));
    assert!(!two.is_empty() && two.iter().all(|pid| !one.contains(pid)));
    let (exit, value) = verify(&[&d.path(0), &d.path(1)], &d.anchors());
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["accepted"], true);
    assert_eq!(value["chain"][0]["model"], 9);
    assert_eq!(value["chain"][1]["model"], 10);
    assert_eq!(value["chain"][1]["parent_model"], 9);
    let chain = r.chain.as_ref().unwrap();
    assert_eq!(chain.verifier_exit, Some(0));
    assert_eq!(chain.mutations.len(), 5);
    assert!(chain.mutations.iter().all(|m| m.exit == Some(3)));
    // Single-receipt checks are unchanged for both receipts.
    for round in 0..2 {
        let (exit, value) = verify(&[&d.path(round)], &d.anchors());
        assert_eq!(exit, Some(0), "{value}");
    }
}

/// Negative control for the oracle comparison: the demo's rounds match, and a
/// one-unit change to either round's model, a wrong round's model, swapped rounds or a
/// missing round do not.
#[test]
fn oracle_comparison_rejects_perturbed_models() {
    let oracle = python_oracle();
    let rounds = observed(&demo().report);
    assert!(matches_oracle(&oracle, &rounds), "{rounds:?} != {oracle:?}");
    for i in 0..rounds.len() {
        for delta in [-1, 1] {
            let mut perturbed = rounds.clone();
            perturbed[i].3 += delta;
            assert!(!matches_oracle(&oracle, &perturbed), "round {i} {delta:+}");
        }
    }
    let mut wrong_round = rounds.clone();
    wrong_round[1].3 = rounds[0].3;
    assert!(!matches_oracle(&oracle, &wrong_round));
    let swapped: Vec<RoundValues> = rounds.iter().rev().copied().collect();
    assert!(!matches_oracle(&oracle, &swapped));
    assert!(!matches_oracle(&oracle, &rounds[..1]));
}

#[test]
fn round2_with_stale_parent_rejected() {
    let d = demo();
    let (first, second) = (d.receipt(0), d.receipt(1));
    let setup = Setup(d.dir.join("setup"));
    // The ledger refuses to open a round whose parent is not its head: the genesis state
    // round 1 consumed, and round 1's child after round 2 consumed it.
    // Each names the release that produced its parent (v2 `parent_release`; none for
    // genesis), so the refusal is the ledger's stale-parent rule, not lineage.
    for (name, parent, parent_release) in [
        ("genesis", first.context.parent.clone(), None),
        (
            "round-1-child",
            second.context.parent.clone(),
            Some(first.released.release_id),
        ),
    ] {
        let ledger = d.ledger_copy(&format!("stale-{name}"));
        let dir = scratch(&format!("stale-setup-{name}"));
        next_round_setup(&setup, &dir, &parent, parent_release).unwrap();
        let (exit, value) = operator_start(&dir, &ledger);
        assert_eq!(exit, Some(3), "{name}: {value}");
        assert_eq!(value["code"], "stale-parent", "{name}");
    }
    // The verifier refuses a receipt 2 that claims the stale parent.
    let (a, b) = d.bundle("round2_with_stale_parent");
    chain_rejects(&a, &b, "receipt-chain-parent");
}

#[test]
fn reordered_receipts_rejected() {
    let d = demo();
    chain_rejects(&d.path(1), &d.path(0), "receipt-chain-order");
    chain_rejects(&d.path(0), &d.path(0), "receipt-chain-order");
    let (a, b) = d.bundle("reordered_receipts");
    chain_rejects(&a, &b, "receipt-chain-order");
}

#[test]
fn receipt2_without_certificate1_rejected() {
    let d = demo();
    let (a, b) = d.bundle("receipt2_without_certificate1");
    // Authority-signed and valid on its own: only the chain link is missing.
    let (exit, value) = verify(&[&b], &d.anchors());
    assert_eq!(exit, Some(0), "{value}");
    let mutated: Receipt = serde_json::from_slice(&std::fs::read(&b).unwrap()).unwrap();
    assert_eq!(mutated.certificate.predecessor, None);
    chain_rejects(&a, &b, "receipt-chain-predecessor");
    // Receipt 2 alone, or no trust anchors, is a usage error (exit 2), not a verdict.
    let usage = |args: &[&str]| {
        Command::new(verifier())
            .arg("receipt")
            .args(args)
            .env_clear()
            .output()
            .unwrap()
            .status
            .code()
    };
    let (two, anchors) = (d.path(1), d.anchors());
    let (two, anchors) = (two.to_str().unwrap(), anchors.to_str().unwrap());
    assert_eq!(usage(&["--chain", two, "--trust", anchors]), Some(2));
    assert_eq!(usage(&["--chain", two, two]), Some(2));
    assert_eq!(
        usage(&[
            "--chain",
            "/nonexistent/receipt.json",
            two,
            "--trust",
            anchors
        ]),
        Some(2)
    );
}

#[test]
fn receipt2_linking_other_ledger_certificate_rejected() {
    let d = demo();
    let chain = d.report.chain.as_ref().unwrap();
    let other_path = d
        .dir
        .join("other-ledger")
        .join(format!("{}.json", chain.other_ledger_release_id));
    let other: Receipt = serde_json::from_slice(&std::fs::read(&other_path).unwrap()).unwrap();
    let first = d.receipt(0);
    // Same run and the same released child state; only the certificate differs.
    assert_eq!(other.certificate.run_id, first.certificate.run_id);
    assert_eq!(other.released.child, first.released.child);
    assert_ne!(
        other.certificate.id().unwrap(),
        first.certificate.id().unwrap()
    );
    let (exit, value) = verify(&[&other_path], &d.anchors());
    assert_eq!(exit, Some(0), "{value}");
    chain_rejects(&other_path, &d.path(1), "receipt-chain-predecessor");
    let (a, b) = d.bundle("receipt2_linking_other_ledger_certificate");
    chain_rejects(&a, &b, "receipt-chain-predecessor");
}

#[test]
fn receipt2_with_other_parent_release_rejected() {
    // v2 `parent_release` link of `verify_chain` (checked after the certificate
    // predecessor). Only that field of receipt 2 changes; not one of the demo's five
    // chain mutations.
    let d = demo();
    let dir = scratch("other-parent-release");
    let mutate = |parent_release, name: &str| {
        let mut second = d.receipt(1);
        second.context.parent_release = parent_release;
        let path = dir.join(name);
        std::fs::write(&path, serde_json::to_vec(&second).unwrap()).unwrap();
        path
    };
    // Another release: the chain link names it; alone the certificate no longer matches.
    let other = mutate(Some([7; 32]), "other.json");
    chain_rejects(&d.path(0), &other, "receipt-chain-parent");
    let (exit, value) = verify(&[&other], &d.anchors());
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "release-certificate-mismatch");
    // No parent release for a sequence-1 parent: the v2 context itself is invalid.
    let none = mutate(None, "none.json");
    chain_rejects(&d.path(0), &none, "parent-release-mismatch");
    let (exit, value) = verify(&[&none], &d.anchors());
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "parent-release-mismatch");
}

#[test]
fn released_model_outside_next_context_range_rejected() {
    let d = demo();
    // v2 (OS-27, DEC-7 option A): a state outside +-32 is not a valid state at all and
    // `finish` never releases one (fzkml-core `released_model_outside_next_parent_range_
    // follows_v2_rule`). An operator-signed round-2 manifest whose parent is such a state
    // is refused by `start` before anything is written.
    let dir = scratch("outside-range-setup");
    let first = d.receipt(0);
    let setup = next_round_setup(
        &Setup(d.dir.join("setup")),
        &dir,
        &first.released.child,
        Some(first.released.release_id),
    )
    .unwrap();
    let mut manifest = setup.manifest().unwrap();
    manifest.context.parent.model = 33;
    assert_eq!(
        manifest.context.parent.validate().unwrap_err().0,
        "unsupported-complete-state",
        "v2 state range is +-32"
    );
    assert_eq!(
        manifest.context.validate().unwrap_err().0,
        "unsupported-complete-state"
    );
    manifest.sign(&setup.key("authority").unwrap()).unwrap();
    std::fs::write(dir.join("manifest.json"), manifest.encode().unwrap()).unwrap();
    assert_eq!(
        Manifest::decode(&std::fs::read(dir.join("manifest.json")).unwrap())
            .unwrap()
            .check()
            .unwrap_err()
            .0,
        "unsupported-profile"
    );
    let ledger = d.ledger_copy("outside-range");
    let (exit, value) = operator_start(&dir, &ledger);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "unsupported-profile");
    // The verifier refuses a chain whose receipt 1 claims a release outside +-32.
    let (a, b) = d.bundle("released_model_outside_next_context_range");
    chain_rejects(&a, &b, "unsupported-complete-state");
}

#[test]
fn authority_restart_between_rounds_keeps_head_and_chain() {
    let d = demo();
    let r = &d.report;
    let (first, second) = (d.receipt(0), d.receipt(1));
    // Between rounds every round-1 process had exited; a fresh authority process on the
    // same ledger reported round 1 released and published, head = round 1's child.
    let between = r.between_rounds.as_ref().unwrap();
    assert_eq!(between["phase"], "released");
    assert_eq!(between["outbox"], "published");
    assert_eq!(between["release_id"], r.rounds[0].release_id);
    assert_eq!(
        (
            between["head_model"].as_i64(),
            between["head_sequence"].as_u64()
        ),
        (Some(9), Some(1))
    );
    let pid = between["authority_pid"].as_u64().unwrap();
    assert!(!authority_pids(&r.rounds[0]).contains(&pid));
    assert!(!authority_pids(&r.rounds[1]).contains(&pid));
    if cfg!(feature = "fault-injection") {
        // Round 1 itself also restarted its authority at K4.
        assert_eq!(r.authority_fault_exit, Some(86));
    }
    // After round 2 the same ledger holds both releases and the head is round 2's child.
    let view = LedgerView::open(&d.dir.join("authority/ledger.sqlite")).unwrap();
    assert_eq!(view.current_head().unwrap(), second.released.child);
    for receipt in [&first, &second] {
        let round = view.round(receipt.released.context).unwrap().unwrap();
        assert_eq!(round.result.as_ref(), Some(&receipt.released));
        let release = view.release_for(receipt.released.context).unwrap().unwrap();
        assert_eq!(release.certificate, receipt.certificate);
    }
    assert_eq!(view.releases().unwrap().len(), 2);
    view.verify_events().unwrap();
    let reconciliation = &r.backup_restore.as_ref().unwrap()["reconciliation"];
    assert_eq!(
        reconciliation["ledger_release_ids"],
        serde_json::json!([r.rounds[0].release_id, r.rounds[1].release_id])
    );
    let (exit, value) = verify(&[&d.path(0), &d.path(1)], &d.anchors());
    assert_eq!(exit, Some(0), "{value}");
}
