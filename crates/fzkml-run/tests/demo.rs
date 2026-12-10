//! Multi-process demo and separate-process receipt verification (OS-13 (#201)).
//! One demo run is shared by the tests in this file.
use fzkml_run::demo::{DemoOptions, DemoReport, Variant, run_demo};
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

fn output(name: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!("fzd-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&path);
    path
}

struct Demo {
    report: DemoReport,
    dir: PathBuf,
}
fn demo() -> &'static Demo {
    static DEMO: OnceLock<Demo> = OnceLock::new();
    DEMO.get_or_init(|| {
        let dir = output("a");
        let report = run_demo(&DemoOptions {
            bin: bin(),
            verifier: verifier(),
            output: dir.clone(),
            variant: Variant::A,
            with_backup_restore: true,
            authority_fault: cfg!(feature = "fault-injection").then(|| "K4".to_string()),
            rounds: 1,
            canary_inputs: false,
        })
        .unwrap();
        Demo { report, dir }
    })
}
impl Demo {
    fn receipt(&self) -> PathBuf {
        self.dir
            .join(format!("{}.json", self.report.release_id.as_ref().unwrap()))
    }
}

/// Run the verifier with a cleared environment from an unrelated working directory.
fn verify(receipt: &Path, anchors: &Path) -> (Option<i32>, serde_json::Value) {
    let output = Command::new(verifier())
        .arg("receipt")
        .arg(receipt)
        .arg("--trust")
        .arg(anchors)
        .env_clear()
        .current_dir(std::env::temp_dir())
        .output()
        .unwrap();
    let value = serde_json::from_slice(&output.stdout).unwrap_or(serde_json::Value::Null);
    (output.status.code(), value)
}

fn rejects(mutation: &str, code: &str) {
    let d = demo();
    let path = d.dir.join("mutations").join(format!("{mutation}.json"));
    let (exit, value) = verify(&path, &d.dir.join("anchors.json"));
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], code);
}

#[test]
fn demo_completes_with_recipient3_killed_and_authority_restart_k4() {
    let r = &demo().report;
    assert_eq!(r.outcome, "released");
    assert_eq!(
        (r.weighted_sum, r.denominator, r.model),
        (Some(36), Some(4), Some(9))
    );
    // Authority, coordinator, three recipients, three clients and the refused client.
    assert!(r.distinct_pids >= 9, "{:?}", r.pids);
    if cfg!(feature = "fault-injection") {
        assert_eq!(r.authority_fault_exit, Some(86));
        assert!(r.pids.contains_key("authority#restarted"));
    }
    assert!(r.steps.iter().any(|s| s.contains("recipient-3 killed")));
    assert_eq!(r.final_status["outbox"], "published");
    // The operator status is not the coordinator view (DEC-9): model and release id only.
    assert_eq!(
        r.final_status["release"],
        serde_json::json!({"release_id": r.release_id, "model": 9})
    );
    assert!(r.socket_bytes > 0 && r.receipt_bytes.unwrap() > 0);
    assert!(
        r.per_process
            .iter()
            .all(|p| p["peak_rss_kb"].as_u64().is_some())
    );
    let restore = r.backup_restore.as_ref().unwrap();
    assert_eq!(
        restore["reconciliation"]["ledger_release_ids"],
        serde_json::json!([r.release_id.clone().unwrap()])
    );
    assert!(demo().dir.join("demo-report.json").exists());
}

#[test]
fn verifier_accepts_receipt_in_clean_environment() {
    let d = demo();
    let (exit, value) = verify(&d.receipt(), &d.dir.join("anchors.json"));
    assert_eq!(exit, Some(0), "{value}");
    assert_eq!(value["accepted"], true);
    assert_eq!(value["release_id"], d.report.release_id.clone().unwrap());
    assert_eq!(value["model"], 9);
}

#[test]
fn verifier_rejects_changed_model() {
    rejects("changed_model", "release-certificate-mismatch");
}
#[test]
fn verifier_rejects_removed_contribution() {
    rejects("removed_contribution", "accepted-set-incomplete");
}
#[test]
fn verifier_rejects_swapped_share() {
    rejects("swapped_share", "aggregate-conservation");
}
#[test]
fn verifier_rejects_wrong_verifying_key() {
    rejects("wrong_verifying_key", "wrong-verifying-key");
}
#[test]
fn verifier_rejects_foreign_permit() {
    rejects("foreign_permit", "authentication-failed");
}

/// A receipt whose second aggregate share is a verbatim copy of the first: every share
/// still carries a valid recipient signature, so only the verifier's distinct-recipient
/// check stands between it and a reconstruction from one recipient (#50). Built here, not
/// in `mutations/`, so the demo's five-mutation set stays as specified.
#[test]
fn verifier_rejects_duplicate_share() {
    let d = demo();
    let mut receipt: serde_json::Value =
        serde_json::from_slice(&std::fs::read(d.receipt()).unwrap()).unwrap();
    let shares = receipt["shares"].as_array_mut().unwrap();
    assert!(shares.len() >= 2, "{shares:?}");
    // The released receipt names distinct recipients; only the copy makes a duplicate.
    assert_ne!(shares[0]["recipient"], shares[1]["recipient"]);
    shares[1] = shares[0].clone();
    let path = d.dir.join("duplicate_share.json");
    std::fs::write(&path, serde_json::to_vec(&receipt).unwrap()).unwrap();
    let (exit, value) = verify(&path, &d.dir.join("anchors.json"));
    assert_eq!(exit, Some(3), "{value}");
    assert_eq!(value["code"], "duplicate-recipient", "{value}");
}

#[test]
fn verifier_rejects_untrusted_anchors() {
    let d = demo();
    let mut anchors: serde_json::Value =
        serde_json::from_slice(&std::fs::read(d.dir.join("anchors.json")).unwrap()).unwrap();
    anchors["authority"] = serde_json::json!(vec![7u8; 32]);
    let path = d.dir.join("foreign-anchors.json");
    std::fs::write(&path, serde_json::to_vec(&anchors).unwrap()).unwrap();
    let (exit, value) = verify(&d.receipt(), &path);
    assert_eq!(exit, Some(3), "{value}");
}

#[test]
fn unenrolled_client_refused_and_visible_in_status() {
    let status = demo().report.refused_client_status.as_ref().unwrap();
    let refused = &status["submissions"][1];
    assert_eq!(refused["state"], "rejected");
    assert_eq!(refused["code"], "enrollment-expired");
    assert!(
        refused["explanation"]
            .as_str()
            .unwrap()
            .contains("re-enroll")
    );
}

#[test]
fn receipt_missing_any_rule7_field_rejected() {
    let d = demo();
    let receipt: serde_json::Value =
        serde_json::from_slice(&std::fs::read(d.receipt()).unwrap()).unwrap();
    let fields: Vec<String> = receipt["certificate"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    assert!(fields.len() >= 20, "{fields:?}");
    let dir = d.dir.join("missing");
    std::fs::create_dir_all(&dir).unwrap();
    for field in &fields {
        let mut mutated = receipt.clone();
        mutated["certificate"]
            .as_object_mut()
            .unwrap()
            .remove(field);
        let path = dir.join(format!("{field}.json"));
        std::fs::write(&path, serde_json::to_vec(&mutated).unwrap()).unwrap();
        let (exit, value) = verify(&path, &d.dir.join("anchors.json"));
        assert_eq!(exit, Some(3), "{field}: {value}");
        assert_eq!(value["code"], "receipt-encoding", "{field}");
    }
}

#[test]
fn variant_b_recipient_lost_before_ack_aborts_without_disclosure() {
    let dir = output("b");
    let report = run_demo(&DemoOptions {
        bin: bin(),
        verifier: verifier(),
        output: dir.clone(),
        variant: Variant::B,
        with_backup_restore: false,
        authority_fault: None,
        rounds: 1,
        canary_inputs: false,
    })
    .unwrap();
    assert_eq!(report.outcome, "aborted-without-disclosure");
    assert_eq!(report.final_status["phase"], "aborted");
    assert_eq!(report.final_status["disclosure_class"], "none");
    assert!(report.release_id.is_none());
    let _ = std::fs::remove_dir_all(dir);
}

/// JSON log lines of `role` in the shared demo run whose event is `event`.
fn demo_log_events(role: &str, event: &str) -> Vec<serde_json::Value> {
    std::fs::read_to_string(demo().dir.join("run/logs").join(format!("{role}.log")))
        .unwrap_or_default()
        .lines()
        .filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok())
        .filter(|line| line["event"] == event)
        .collect()
}

/// S3: after the K4 authority restart the coordinator's re-sent Finish is served from
/// the committed release: one release and one publication event in the ledger, one
/// aggregate share request per serving recipient, and (with the fault) a `redelivered`
/// attempt under the same coordinator attempt as the release.
#[test]
fn k4_restart_served_cached_finish_once() {
    use fzkml_core::aggregation::{LedgerRead, LedgerView, hex};
    let d = demo();
    let ledger = d.dir.join("authority/ledger.sqlite");
    let events = LedgerView::open(&ledger).unwrap().events(None).unwrap();
    let release_id = d.report.release_id.clone().unwrap();
    for kind in ["disclosure-reserved", "round-released", "release-published"] {
        let matching: Vec<_> = events.iter().filter(|e| e.kind == kind).collect();
        assert_eq!(matching.len(), 1, "{kind}: {events:?}");
        assert_eq!(hex(&matching[0].subject), release_id, "{kind}");
    }
    for role in ["recipient-1", "recipient-2"] {
        let aggregate = demo_log_events(role, "aggregate");
        assert_eq!(aggregate.len(), 1, "{role}: {aggregate:?}");
        assert!(aggregate[0].get("code").is_none(), "{role}: {aggregate:?}");
    }
    assert!(demo_log_events("recipient-3", "aggregate").is_empty());
    let db =
        rusqlite::Connection::open_with_flags(&ledger, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
            .unwrap();
    let mut query = db
        .prepare("SELECT attempt,outcome FROM attempts ORDER BY outcome")
        .unwrap();
    let attempts: Vec<(Vec<u8>, String)> = query
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    let outcomes: Vec<&str> = attempts.iter().map(|(_, o)| o.as_str()).collect();
    if cfg!(feature = "fault-injection") {
        assert_eq!(outcomes, ["redelivered", "released", "reserved"]);
        assert_eq!(attempts[0].0, attempts[1].0);
        assert!(!demo_log_events("coordinator", "authority-reconnect").is_empty());
        assert_eq!(demo_log_events("authority", "release-republished").len(), 1);
    } else {
        assert_eq!(outcomes, ["released", "reserved"]);
    }
}
