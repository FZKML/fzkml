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

/// Authority rotation between two connected multi-process rounds (OS-29 (#217), OS-17).
///
/// Round 1 releases under the key the ledger was created with. With every round-1
/// process stopped, the operator runs `fzkml-run rotate-authority` as its own process on
/// the round-1 setup and the same ledger: the ledger stores a hand-over record signed by
/// both keys, and the setup's `keys/authority.key` is replaced (the old key file stays as
/// `keys/authority.retired-<sequence>.key`). The operator then derives round 2 with
/// `fzkml-run next-round` (#344), also its own process, from the rotated setup and the
/// ledger head: the round-2 manifest names the new key and is signed by it, with no
/// manual edit. Round 2 then runs as separate processes on the same ledger.
///
/// The trust anchors do not change: they pin the ledger's first key, and the rotation
/// reaches the verifier in receipt 2 (`authority_chain`) and certificate 2 (`rotations`).
/// `fzkml-verify receipt --chain` accepts the two rounds (exit 0). Refused with exit 3:
/// certificate 2 re-signed by the retired key (`receipt-chain-authority`; alone
/// `untrusted-round-authority`), receipt 2 without its hand-over record
/// (`authority-rotation-chain`; alone `untrusted-round-authority`), and a round-2
/// `start` from a setup that still holds the retired key
/// (`wrong-ledger-authority-or-genesis`). After the rotation, `next-round` from a setup
/// that still holds the retired key is refused (`wrong-ledger-authority-or-genesis`)
/// and writes nothing, and a round-2 manifest that names the retired key but is signed
/// by the new one (what `next_round_setup` produced before #344) fails
/// `Manifest::check` and `start` (`authentication-failed`).
#[test]
fn authority_rotation_between_rounds_chain_verifies_against_first_anchor() {
    use ed25519_dalek::Signer;
    use fzkml_core::aggregation::{
        Released, RotationRecord, TrustAnchors, export_receipt, hash, hex,
    };
    use fzkml_run::demo::Cluster;
    use fzkml_run::keys::RoleKeyFile;
    let limit = std::time::Duration::from_secs(180);
    let root = scratch("rotation");
    let export = |cluster: &Cluster, released: &Released| -> (Receipt, PathBuf) {
        let view = LedgerView::open(&cluster.ledger).unwrap();
        let receipt =
            export_receipt(&view, released.context, &cluster.setup.verifier().unwrap()).unwrap();
        let path = root.join(format!("{}.json", hex(&released.release_id)));
        std::fs::write(&path, serde_json::to_vec_pretty(&receipt).unwrap()).unwrap();
        (receipt, path)
    };
    let write = |name: &str, receipt: &Receipt| -> PathBuf {
        let path = root.join(name);
        std::fs::write(&path, serde_json::to_vec_pretty(receipt).unwrap()).unwrap();
        path
    };
    let refused = |receipts: &[&Path], anchors: &Path, code: &str| {
        let (exit, value) = verify(receipts, anchors);
        assert_eq!(exit, Some(3), "{code}: {value}");
        assert_eq!(value["accepted"], false, "{code}");
        assert_eq!(value["code"], code);
    };

    // Round 1 under the first authority key; receipt 1 is exported before the rotation.
    let mut cluster = Cluster::new(&bin(), &root).unwrap();
    let released = cluster.release_round(limit).unwrap();
    cluster.kill_all();
    let (first, first_path) = export(&cluster, &released);
    let anchors_path = root.join("setup/anchors.json");
    let anchors: TrustAnchors =
        serde_json::from_slice(&std::fs::read(&anchors_path).unwrap()).unwrap();
    let old = cluster
        .setup
        .key("authority")
        .unwrap()
        .verifying_key()
        .to_bytes();
    assert_eq!(anchors.authority, old);
    assert_eq!(first.certificate.authority, old);
    assert!(first.authority_chain.is_empty() && first.certificate.rotations.is_empty());
    let (child, release) = (&first.released.child, first.released.release_id);
    // A setup derived before the rotation still holds the retired key.
    let (exit, value) =
        next_round_cli(&cluster.setup.0, &cluster.ledger, &root.join("setup-stale"));
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["authority"], hex(&old));
    let stale = Setup(root.join("setup-stale"));

    // `fzkml-run rotate-authority` as its own process, between the rounds, on the
    // round-1 setup.
    let output = Command::new(bin())
        .arg("rotate-authority")
        .arg("--setup")
        .arg(&cluster.setup.0)
        .arg("--ledger")
        .arg(&cluster.ledger)
        .output()
        .unwrap();
    assert_eq!(
        output.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&output.stdout)
    );
    let record: RotationRecord = serde_json::from_slice(&output.stdout).unwrap();
    record.verify().unwrap();
    let new = cluster.setup.key("authority").unwrap();
    assert_eq!(
        (record.sequence, record.old, record.new),
        (1, old, new.verifying_key().to_bytes())
    );
    let retired_path = std::fs::read_dir(cluster.setup.0.join("keys"))
        .unwrap()
        .flatten()
        .map(|entry| entry.path())
        .find(|path| {
            let name = path.file_name().unwrap().to_string_lossy().into_owned();
            name.starts_with("authority.retired-") && name.ends_with(".key")
        })
        .expect("the retired authority key file is kept");
    let (retired, _) = RoleKeyFile::load(&retired_path).unwrap();
    assert_eq!(retired.verifying_key().to_bytes(), old);
    let view = LedgerView::open(&cluster.ledger).unwrap();
    assert_eq!(view.rotations().unwrap(), vec![record.clone()]);
    assert_eq!(&view.current_head().unwrap(), child);
    drop(view);

    // `fzkml-run next-round` as its own process: round 2 from the rotated setup and the
    // ledger head, signed by and naming the new key.
    let (exit, value) = next_round_cli(
        &cluster.setup.0,
        &cluster.ledger,
        &root.join("setup-round-2"),
    );
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["authority"], hex(&record.new));
    assert_eq!(value["parent_release"], hex(&release));
    assert_eq!(
        (
            value["parent_model"].as_i64(),
            value["parent_sequence"].as_u64()
        ),
        (Some(9), Some(1))
    );
    let setup = Setup(root.join("setup-round-2"));
    let manifest = setup.manifest().unwrap();
    manifest.check().unwrap();
    assert_eq!(manifest.context.authority, record.new);
    assert_eq!(&manifest.context.parent, child);
    assert_eq!(manifest.context.parent_release, Some(release));
    assert_eq!(value["run_id"], hex(&manifest.run_id().unwrap()));
    assert_eq!(
        std::fs::read(setup.0.join("anchors.json")).unwrap(),
        std::fs::read(&anchors_path).unwrap()
    );
    // An output directory that is not empty is refused.
    let (exit, value) = next_round_cli(&cluster.setup.0, &cluster.ledger, &setup.0);
    assert_eq!(
        (exit, value["code"].as_str()),
        (Some(3), Some("setup-write")),
        "{value}"
    );

    // `next-round` from a setup still holding the retired key is refused; nothing is written.
    let refused_dir = root.join("setup-retired");
    let (exit, value) = next_round_cli(&stale.0, &cluster.ledger, &refused_dir);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "wrong-ledger-authority-or-genesis");
    assert!(!refused_dir.exists());

    // The rotated ledger refuses a round-2 start from a setup with the retired key.
    let copy = scratch("rotation-stale").join("ledger.sqlite");
    fzkml_run::ops::backup(&cluster.ledger, &copy).unwrap();
    let (exit, value) = operator_start(&stale.0, &copy);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "wrong-ledger-authority-or-genesis");

    // Negative control for #344: a manifest that copies the previous round's authority
    // (the retired key) but is signed with the new key fails its own check and `start`.
    let (exit, value) = next_round_cli(
        &cluster.setup.0,
        &cluster.ledger,
        &root.join("setup-copied"),
    );
    assert_eq!(exit, Some(0), "{value}");
    let copied = Setup(root.join("setup-copied"));
    let mut manifest = copied.manifest().unwrap();
    manifest.context.authority = stale.manifest().unwrap().context.authority;
    assert_eq!(manifest.context.authority, old);
    manifest.sign(&copied.key("authority").unwrap()).unwrap();
    assert_eq!(manifest.check().unwrap_err().0, "authentication-failed");
    std::fs::write(copied.0.join("manifest.json"), manifest.encode().unwrap()).unwrap();
    let (exit, value) = operator_start(&copied.0, &copy);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "authentication-failed");

    // Round 2 on the setup `next-round` wrote, unchanged.
    cluster.next_round(setup, root.join("run-2")).unwrap();
    let released = cluster.release_round(limit).unwrap();
    cluster.kill_all();
    let (second, second_path) = export(&cluster, &released);
    assert_eq!(second.context.parent, first.released.child);
    assert_eq!(
        second.certificate.predecessor,
        Some(first.certificate.id().unwrap())
    );
    assert_eq!(
        (second.context.authority, second.certificate.authority),
        (record.new, record.new)
    );
    assert_eq!(second.certificate.rotations, vec![record.id().unwrap()]);
    assert_eq!(second.authority_chain, vec![record.clone()]);
    assert_eq!((first.released.model, second.released.model), (9, 10));

    // Accepted against the unchanged anchors: each receipt alone, and the chain.
    for path in [&first_path, &second_path] {
        let (exit, value) = verify(&[path], &anchors_path);
        assert_eq!(exit, Some(0), "{value}");
    }
    let (exit, value) = verify(&[&first_path, &second_path], &anchors_path);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["accepted"], true);
    assert_eq!(value["chain"][1]["parent_model"], 9);
    assert_eq!(value["chain"][1]["model"], 10);

    // Certificate 2 re-signed by the retired key: a valid signature by a key that the
    // certified rotation retired before this release.
    let mut forged = second.clone();
    forged.certificate.authority = old;
    forged.certificate.signature = vec![];
    let body = hash("release-certificate-v1", &forged.certificate).unwrap();
    forged.certificate.signature = retired.sign(&body).to_bytes().to_vec();
    forged.certificate.verify(old).unwrap();
    let forged_path = write("receipt-2-retired-key.json", &forged);
    // Checked alone, the proved context still names the new key, so the
    // context/certificate authority match refuses it first; the chain check below
    // pins the rotation rule in keys_between.
    refused(&[&forged_path], &anchors_path, "untrusted-round-authority");
    refused(
        &[&first_path, &forged_path],
        &anchors_path,
        "receipt-chain-authority",
    );

    // Receipt 2 without the hand-over record: the anchors alone do not trust the new key.
    let mut stripped = second.clone();
    stripped.authority_chain.clear();
    let stripped_path = write("receipt-2-no-rotation.json", &stripped);
    refused(
        &[&stripped_path],
        &anchors_path,
        "untrusted-round-authority",
    );
    refused(
        &[&first_path, &stripped_path],
        &anchors_path,
        "authority-rotation-chain",
    );
}

/// #346: `fzkml-run rotate-authority` killed at each step between two rounds, as its own
/// process on a ledger that has released round 1. Whatever the step:
/// - both private keys stay on disk, and exactly one key file opens the ledger;
/// - while `authority.pending.key` exists, `next-round` refuses the setup (`setup-read`)
///   and writes nothing;
/// - the re-run reports one rotation per interrupted one (`R1` never committed; `R2` and
///   `R3` return the committed record; after `R4` nothing is left to finish);
/// - every key retired so far is refused by the ledger (`next-round` from a setup that
///   holds it as its authority key).
///
/// The setup `next-round` derives gets the current keys and none of the superseded ones.
/// Then round 2 runs under the last key, and the chain verifies from the first anchor
/// with every hand-over in certificate 2.
#[cfg(feature = "fault-injection")]
#[test]
fn rotation_interrupted_at_every_step_recovers_and_round_two_chains() {
    use fzkml_core::aggregation::{Released, RotationRecord, export_receipt, hex};
    use fzkml_run::demo::Cluster;
    use fzkml_run::keys::RoleKeyFile;
    let limit = std::time::Duration::from_secs(180);
    let root = scratch("rotation-steps");
    let mut cluster = Cluster::new(&bin(), &root).unwrap();
    let export = |cluster: &Cluster, released: &Released| -> PathBuf {
        let view = LedgerView::open(&cluster.ledger).unwrap();
        let receipt =
            export_receipt(&view, released.context, &cluster.setup.verifier().unwrap()).unwrap();
        let path = root.join(format!("{}.json", hex(&released.release_id)));
        std::fs::write(&path, serde_json::to_vec_pretty(&receipt).unwrap()).unwrap();
        path
    };
    let released = cluster.release_round(limit).unwrap();
    cluster.kill_all();
    let first_path = export(&cluster, &released);
    let (setup, ledger) = (cluster.setup.0.clone(), cluster.ledger.clone());
    let keys = setup.join("keys");
    let public = |name: &str| {
        RoleKeyFile::load(&keys.join(name))
            .unwrap()
            .0
            .verifying_key()
            .to_bytes()
    };
    let rotate = |fault: Option<&str>| {
        let mut command = Command::new(bin());
        command
            .arg("rotate-authority")
            .arg("--setup")
            .arg(&setup)
            .arg("--ledger")
            .arg(&ledger)
            .env_remove("FZKML_FAULT");
        if let Some(fault) = fault {
            command.env("FZKML_FAULT", fault);
        }
        let output = command.output().unwrap();
        let text = String::from_utf8_lossy(&output.stdout).into_owned();
        (output.status.code(), text)
    };
    let rotations = || LedgerView::open(&ledger).unwrap().rotations().unwrap();
    let refused = |name: &str, code: &str| {
        let out = root.join(name);
        let (exit, value) = next_round_cli(&setup, &ledger, &out);
        assert_eq!(
            (exit, value["code"].as_str()),
            (Some(3), Some(code)),
            "{name}: {value}"
        );
        assert!(!out.exists(), "{name}");
    };

    // The keys the ledger has answered to, oldest first.
    let mut held = vec![public("authority.key")];
    for (step, fault) in ["R1", "R2", "R3", "R4"].into_iter().enumerate() {
        assert_eq!(rotate(Some(fault)).0, Some(86), "{fault}");
        let committed = rotations();
        assert_eq!(
            committed.len(),
            step + usize::from(fault != "R1"),
            "{fault}"
        );
        if fault == "R4" {
            // The rename is done: the rotation is complete although the command died.
            assert!(!keys.join("authority.pending.key").exists());
            assert_eq!(public("authority.key"), committed[step].new);
        } else {
            assert_eq!(public("authority.key"), held[step], "{fault}");
            let pending = public("authority.pending.key");
            assert_eq!(
                fault == "R1",
                committed.last().is_none_or(|r| r.new != pending)
            );
            refused(&format!("setup-pending-{fault}"), "setup-read");
            let (exit, text) = rotate(None);
            assert_eq!(exit, Some(0), "{fault}: {text}");
            let record: RotationRecord = serde_json::from_str(&text).unwrap();
            assert_eq!(record.sequence, step as u64 + 1, "{fault}");
            assert_eq!(record.new == pending, fault != "R1", "{fault}");
            assert!(!keys.join("authority.pending.key").exists());
        }
        let after = rotations();
        assert_eq!(after.len(), step + 1, "{fault}");
        assert_eq!(after[step].old, held[step], "{fault}");
        assert_eq!(public("authority.key"), after[step].new, "{fault}");
        assert_eq!(
            public(&format!("authority.retired-{}.key", step + 1)),
            held[step],
            "{fault}"
        );
        held.push(after[step].new);
    }
    assert_eq!(
        held.iter().collect::<std::collections::BTreeSet<_>>().len(),
        5
    );

    // Every retired key, put back as the setup's authority key, is refused.
    let current = std::fs::read(keys.join("authority.key")).unwrap();
    for sequence in 1..=4 {
        std::fs::copy(
            keys.join(format!("authority.retired-{sequence}.key")),
            keys.join("authority.key"),
        )
        .unwrap();
        refused(
            &format!("setup-retired-{sequence}"),
            "wrong-ledger-authority-or-genesis",
        );
    }
    std::fs::write(keys.join("authority.key"), current).unwrap();

    let files = |setup: &Path| {
        std::fs::read_dir(setup.join("keys"))
            .unwrap()
            .map(|entry| {
                let path = entry.unwrap().path();
                let name = path.file_name().unwrap().to_str().unwrap().to_owned();
                (name, std::fs::read(path).unwrap())
            })
            .collect::<std::collections::BTreeMap<_, _>>()
    };
    let source_keys = files(&setup);
    let (exit, value) = next_round_cli(&setup, &ledger, &root.join("setup-round-2"));
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["authority"], hex(&held[4]));
    // No superseded authority key reaches the new setup, and the old one keeps them all:
    // four retired, one abandoned at `R1` (#346, DEC-9).
    assert!(
        files(&setup) == source_keys,
        "next-round changed its source"
    );
    let (superseded, current): (Vec<_>, Vec<_>) = source_keys
        .into_iter()
        .partition(|(name, _)| name.starts_with("authority.") && name != "authority.key");
    let count = |kind: &str| superseded.iter().filter(|(n, _)| n.contains(kind)).count();
    assert_eq!((count(".retired-"), count(".abandoned-")), (4, 1));
    assert_eq!(superseded.len(), 5);
    assert!(files(&root.join("setup-round-2")) == current.into_iter().collect());
    cluster
        .next_round(Setup(root.join("setup-round-2")), root.join("run-2"))
        .unwrap();
    let released = cluster.release_round(limit).unwrap();
    cluster.kill_all();
    let second_path = export(&cluster, &released);
    let second: Receipt = serde_json::from_slice(&std::fs::read(&second_path).unwrap()).unwrap();
    assert_eq!(second.authority_chain, rotations());
    assert_eq!(second.certificate.rotations.len(), 4);
    let (exit, value) = verify(
        &[&first_path, &second_path],
        &root.join("setup/anchors.json"),
    );
    assert_eq!(exit, Some(0), "{value}");
}

/// `fzkml-run next-round --setup DIR --ledger FILE --out DIR` as its own process:
/// (exit code, stdout JSON).
fn next_round_cli(setup: &Path, ledger: &Path, out: &Path) -> (Option<i32>, serde_json::Value) {
    let output = Command::new(bin())
        .arg("next-round")
        .arg("--setup")
        .arg(setup)
        .arg("--ledger")
        .arg(ledger)
        .arg("--out")
        .arg(out)
        .output()
        .unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(serde_json::Value::Null);
    (output.status.code(), value)
}

/// `fzkml-run next-round` without a rotation (#344): on a copy of the two-round demo
/// ledger, round 3 is derived from the round-2 setup and the head (round 2's child and
/// release), keeps the same authority key, and its run starts. A ledger whose head no
/// release produced (genesis) is refused (`parent-release-mismatch`), and so is a setup
/// whose authority is not the ledger's (`wrong-ledger-authority-or-genesis`); nothing is
/// written. A source setup with a corrupt manifest is refused while the setup is written
/// (`manifest-encoding`) and leaves no partial `--out` behind.
#[test]
fn next_round_cli_without_rotation_keeps_authority_and_starts() {
    use fzkml_core::aggregation::hex;
    let d = demo();
    let second = d.receipt(1);
    let ledger = d.ledger_copy("next-round-plain");
    let from = Setup(d.dir.join("setup-round-2"));
    let out = scratch("next-round-plain-setup").join("setup-round-3");
    let (exit, value) = next_round_cli(&from.0, &ledger, &out);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["parent_release"], hex(&second.released.release_id));
    assert_eq!(
        (
            value["parent_model"].as_i64(),
            value["parent_sequence"].as_u64()
        ),
        (Some(10), Some(2))
    );
    let previous = from.manifest().unwrap();
    let manifest = Setup(out.clone()).manifest().unwrap();
    manifest.check().unwrap();
    assert_eq!(manifest.context.authority, previous.context.authority);
    assert_eq!(value["authority"], hex(&previous.context.authority));
    // Every key file copied into the derived setup stays a private key file (0600, one
    // link), whatever the retired-key custody decision of #346 turns out to be.
    let keys = std::fs::read_dir(out.join("keys")).unwrap();
    let mut copied = 0;
    for entry in keys {
        fzkml_run::keys::read_private(&entry.unwrap().path()).unwrap();
        copied += 1;
    }
    assert!(copied > 0);
    assert_eq!(manifest.context.parent, second.released.child);
    assert_eq!(
        manifest.context.parent_release,
        Some(second.released.release_id)
    );
    assert_ne!(manifest.session, previous.session);
    let (exit, value) = operator_start(&out, &ledger);
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["created"], true);

    let genesis = scratch("next-round-genesis").join("ledger.sqlite");
    let (exit, value) = operator_start(&d.dir.join("setup"), &genesis);
    assert_eq!(exit, Some(0), "{value}");
    let refused = scratch("next-round-genesis-setup").join("out");
    let (exit, value) = next_round_cli(&d.dir.join("setup"), &genesis, &refused);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "parent-release-mismatch");
    assert!(!refused.exists());

    // A fresh setup has its own anchor and authority key and the ledger has no
    // rotations, so only the head's release certificate signer tells the ledgers apart.
    let foreign = scratch("next-round-foreign").join("setup");
    fzkml_run::roles::setup(&foreign, 3600, fzkml_run::keys::now().saturating_sub(60)).unwrap();
    let refused = scratch("next-round-foreign-out").join("out");
    let (exit, value) = next_round_cli(&foreign, &ledger, &refused);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "wrong-ledger-authority-or-genesis");
    assert!(!refused.exists());

    // A source setup that passes every check but whose manifest does not decode is
    // refused while the setup is written; the copied keys are removed again.
    let corrupt = scratch("next-round-corrupt").join("setup");
    let (exit, value) = next_round_cli(&from.0, &ledger, &corrupt);
    assert_eq!(exit, Some(0), "{value}");
    std::fs::write(corrupt.join("manifest.json"), b"{}").unwrap();
    let refused = scratch("next-round-corrupt-out").join("out");
    let (exit, value) = next_round_cli(&corrupt, &ledger, &refused);
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "manifest-encoding");
    assert!(!refused.exists());
    // An --out that existed empty is left empty, and a retry with a good setup succeeds.
    std::fs::create_dir_all(&refused).unwrap();
    let (exit, value) = next_round_cli(&corrupt, &ledger, &refused);
    assert_eq!(
        (exit, value["code"].as_str()),
        (Some(3), Some("manifest-encoding"))
    );
    assert_eq!(std::fs::read_dir(&refused).unwrap().count(), 0);
    let (exit, value) = next_round_cli(&from.0, &ledger, &refused);
    assert_eq!(exit, Some(0), "{value}");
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

/// Equivocation under one authority key (#51 C2): local validity is not global
/// consistency.
///
/// Explicit conditions. The verifier trusts a single authority signing key (the trust
/// anchors) and checks each receipt, and the link between two receipts, against it.
/// It sees no other ledger, so it relies on three assumptions it cannot check:
/// - one trusted authority key signs for one ledger only (no equivocation);
/// - that ledger is never rolled back or restored to fork it (no rollback);
/// - there is no consensus, quorum, witness or transparency log, so nothing compares
///   two ledgers' histories.
///
/// Here the same authority key and trust anchors back two ledgers: the demo's ledger A
/// and the demo's independent `other-ledger` B, both started from the same setup and run
/// with the same genesis (round-1 parent model 8). Each releases round 1 (model 9) and
/// then round 2 (model 10) from its own round-1 release. Each two-round chain is accepted
/// by `fzkml-verify receipt --chain` on its own (the positive equivocation case a local
/// verifier cannot detect); only a mixed pair, round 1 of one ledger with round 2 of the
/// other, is refused (`receipt-chain-predecessor`), because the certificates differ while
/// the released states are equal.
#[test]
fn equivocating_ledgers_under_one_authority_key_each_verify_alone() {
    use fzkml_core::aggregation::{export_receipt, hex};
    use fzkml_run::demo::Cluster;
    let d = demo();
    let read =
        |path: &Path| -> Receipt { serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap() };
    let chain = d.report.chain.as_ref().unwrap();
    let other = d.dir.join("other-ledger");
    let (a1_path, a2_path) = (d.path(0), d.path(1));
    let b1_path = other.join(format!("{}.json", chain.other_ledger_release_id));
    let (a1, a2, b1) = (d.receipt(0), d.receipt(1), read(&b1_path));

    // Round 2 on ledger B: a copy of B after its round 1 (the demo stays read-only),
    // a round-2 setup derived from the same operator setup and authority key, with B's
    // round-1 release as parent, and the role processes run as separate processes.
    let root = scratch("equivocation");
    let authority = root.join("authority");
    std::fs::create_dir_all(&authority).unwrap();
    fzkml_run::ops::backup(
        &other.join("authority/ledger.sqlite"),
        &authority.join("ledger.sqlite"),
    )
    .unwrap();
    let setup = next_round_setup(
        &Setup(d.dir.join("setup")),
        &root.join("setup-round-2"),
        &b1.released.child,
        Some(b1.released.release_id),
    )
    .unwrap();
    let mut cluster = Cluster::with_setup(&bin(), &root, setup).unwrap();
    let released = cluster
        .release_round(std::time::Duration::from_secs(180))
        .unwrap();
    cluster.kill_all();
    let view = LedgerView::open(&cluster.ledger).unwrap();
    let b2 = export_receipt(&view, released.context, &cluster.setup.verifier().unwrap()).unwrap();
    let b2_path = root.join(format!("{}.json", hex(&released.release_id)));
    std::fs::write(&b2_path, serde_json::to_vec_pretty(&b2).unwrap()).unwrap();

    // Round 1: same run and genesis. Both rounds: same released child states under
    // one authority key, but different release and certificate ids (and different
    // round-2 run ids), so there are two histories.
    assert_eq!(a1.certificate.run_id, b1.certificate.run_id);
    assert_eq!(a1.context.parent, b1.context.parent);
    assert_eq!(a1.context.parent.model, 8);
    for (a, b, model) in [(&a1, &b1, 9), (&a2, &b2, 10)] {
        assert_eq!(a.released.child, b.released.child);
        assert_eq!((a.released.model, b.released.model), (model, model));
        assert_ne!(a.released.release_id, b.released.release_id);
        assert_ne!(a.certificate.id().unwrap(), b.certificate.id().unwrap());
    }
    assert_eq!(b2.context.parent, b1.released.child);
    assert_eq!(b2.context.parent_release, Some(b1.released.release_id));
    assert_eq!(
        b2.certificate.predecessor,
        Some(b1.certificate.id().unwrap())
    );
    assert_ne!(a2.certificate.run_id, b2.certificate.run_id);
    // Both ledgers now hold a sequence-2 head for the same state under the same key.
    assert_eq!(view.current_head().unwrap(), b2.released.child);
    assert_eq!(view.releases().unwrap().len(), 2);
    view.verify_events().unwrap();
    let view_a = LedgerView::open(&d.dir.join("authority/ledger.sqlite")).unwrap();
    assert_eq!(view_a.current_head().unwrap(), a2.released.child);

    // Each chain verifies on its own against the same trust anchors (exit 0).
    for (name, first, second) in [("A", &a1_path, &a2_path), ("B", &b1_path, &b2_path)] {
        let (exit, value) = verify(&[first, second], &d.anchors());
        assert_eq!(exit, Some(0), "chain {name}: {value}");
        assert_eq!(value["accepted"], true, "chain {name}");
        assert_eq!(value["chain"][1]["model"], 10, "chain {name}");
    }
    // A mixed pair is refused by the certificate link, in both directions.
    chain_rejects(&a1_path, &b2_path, "receipt-chain-predecessor");
    chain_rejects(&b1_path, &a2_path, "receipt-chain-predecessor");
}

/// #51, #217: three connected rounds on one ledger, every role and operator command its
/// own process, with a `rotate-authority` before round 2 and another before round 3.
///
/// The verifier takes two receipts, so a longer history is checked as overlapping pairs:
/// (1, 2) and (2, 3) are accepted against round 1's anchors. Leaving out the middle
/// round, reversing a pair, altering round 3's parent, dropping either hand-over from
/// receipt 3, or signing round 3 with a retired key is refused. `next-round` cannot start
/// from round 1's or round 2's setup once a later rotation retired its key.
#[test]
fn three_rounds_with_two_rotations_verify_as_overlapping_pairs() {
    use ed25519_dalek::Signer;
    use fzkml_core::aggregation::{export_receipt, hash};
    use fzkml_run::demo::Cluster;
    use fzkml_run::keys::RoleKeyFile;
    let limit = std::time::Duration::from_secs(180);
    let root = scratch("three-rounds");
    let anchors = root.join("setup/anchors.json");
    let mut cluster = Cluster::new(&bin(), &root).unwrap();
    let mut receipts: Vec<Receipt> = Vec::new();
    let mut paths: Vec<PathBuf> = Vec::new();
    let write = |name: &str, receipt: &Receipt| -> PathBuf {
        let path = root.join(name);
        std::fs::write(&path, serde_json::to_vec_pretty(receipt).unwrap()).unwrap();
        path
    };
    for round in 1..=3 {
        if round > 1 {
            let from = cluster.setup.0.clone();
            // The setup as it was before this rotation still holds the key it retires.
            let stale = root.join(format!("setup-stale-{round}"));
            let (exit, value) = next_round_cli(&from, &cluster.ledger, &stale);
            assert_eq!(exit, Some(0), "{value}");
            let output = Command::new(bin())
                .arg("rotate-authority")
                .arg("--setup")
                .arg(&from)
                .arg("--ledger")
                .arg(&cluster.ledger)
                .output()
                .unwrap();
            assert_eq!(output.status.code(), Some(0));
            let out = root.join(format!("setup-from-stale-{round}"));
            let (exit, value) = next_round_cli(&stale, &cluster.ledger, &out);
            assert_eq!(
                (exit, value["code"].as_str()),
                (Some(3), Some("wrong-ledger-authority-or-genesis")),
                "{value}"
            );
            assert!(!out.exists());
            let next = root.join(format!("setup-round-{round}"));
            let (exit, value) = next_round_cli(&from, &cluster.ledger, &next);
            assert_eq!(exit, Some(0), "{value}");
            cluster
                .next_round(Setup(next), root.join(format!("run-{round}")))
                .unwrap();
        }
        let released = cluster.release_round(limit).unwrap();
        cluster.kill_all();
        let view = LedgerView::open(&cluster.ledger).unwrap();
        let key = cluster.setup.verifier().unwrap();
        let receipt = export_receipt(&view, released.context, &key).unwrap();
        paths.push(write(&format!("receipt-{round}.json"), &receipt));
        receipts.push(receipt);
    }
    let models: Vec<i64> = receipts.iter().map(|r| r.released.model).collect();
    assert_eq!(models, [9, 10, 11]);
    assert_eq!(receipts[2].authority_chain.len(), 2);
    let view = LedgerView::open(&cluster.ledger).unwrap();
    assert_eq!(view.releases().unwrap().len(), 3);
    assert_eq!(view.current_head().unwrap(), receipts[2].released.child);

    let accepted = |pair: [&Path; 2]| {
        let (exit, value) = verify(&pair, &anchors);
        assert_eq!(exit, Some(0), "{value}");
        assert_eq!(value["accepted"], true);
    };
    accepted([&paths[0], &paths[1]]);
    accepted([&paths[1], &paths[2]]);

    let refused = |first: &Path, second: &Path, code: &str| {
        let (exit, value) = verify(&[first, second], &anchors);
        assert_eq!(
            (exit, value["code"].as_str()),
            (Some(3), Some(code)),
            "{value}"
        );
    };
    refused(&paths[0], &paths[2], "receipt-chain-order");
    refused(&paths[2], &paths[1], "receipt-chain-order");
    let mut altered = receipts[2].clone();
    altered.context.parent.model += 1;
    let path = write("altered-parent.json", &altered);
    refused(&paths[1], &path, "receipt-chain-parent");
    // Without the first hand-over the two receipts disagree on the key chain; without the
    // second, certificate 3 certifies a rotation that its receipt does not carry.
    for (dropped, code) in [
        (0, "receipt-chain-authority"),
        (1, "authority-rotation-chain"),
    ] {
        let mut missing = receipts[2].clone();
        missing.authority_chain.remove(dropped);
        let path = write(&format!("missing-handover-{dropped}.json"), &missing);
        refused(&paths[1], &path, code);
    }
    // Both retired keys: round 1's, and round 2's (retired just before round 3).
    // Each is read from the setup that retired it, the only one that has to keep it (#346).
    for (setup, sequence) in [("setup", 1), ("setup-round-2", 2)] {
        let name = format!("{setup}/keys/authority.retired-{sequence}.key");
        let (retired, _) = RoleKeyFile::load(&root.join(name)).unwrap();
        let mut forged = receipts[2].clone();
        forged.certificate.authority = retired.verifying_key().to_bytes();
        forged.certificate.signature = vec![];
        let body = hash("release-certificate-v1", &forged.certificate).unwrap();
        forged.certificate.signature = retired.sign(&body).to_bytes().to_vec();
        let path = write(&format!("retired-{sequence}.json"), &forged);
        refused(&paths[1], &path, "receipt-chain-authority");
    }
}
