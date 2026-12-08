//! Bounded diagnostics over the published runtime's existing role harness.
#![cfg(feature = "fault-injection")]

use fzkml_core::aggregation::{LedgerRead, LedgerView};
use fzkml_run::{demo::Cluster, transport::socket_path};
use serde_json::{Value, json};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const LIMIT: Duration = Duration::from_secs(120);

#[derive(Clone, Copy)]
struct Case {
    name: &'static str,
    slow_ms: u64,
    unavailable: bool,
    restart: bool,
    cache_probe: Option<bool>,
}

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn elapsed_us(t: Instant) -> u64 {
    u64::try_from(t.elapsed().as_micros()).unwrap()
}

fn process_metrics(directory: &Path) -> (Vec<Value>, usize) {
    let mut rows = Vec::new();
    let mut interrupted = 0;
    for file in std::fs::read_dir(directory).unwrap() {
        let file = file.unwrap();
        let bytes = std::fs::read(file.path()).unwrap();
        let Ok(data) = serde_json::from_slice::<Value>(&bytes) else {
            interrupted += 1;
            continue;
        };
        rows.push(json!({
            "role": data["role"],
            "sent_socket_bytes": data["socket_bytes_sent"],
            "received_socket_bytes": data["socket_bytes_received"],
            "peak_rss_kb": data["peak_rss_kb"].as_u64().filter(|bytes| *bytes > 0),
        }));
    }
    rows.sort_by_key(Value::to_string);
    (rows, interrupted)
}

fn probe(case: Case, verifier: &Path) -> Value {
    let t = Instant::now();
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let scratch =
        Scratch(std::env::temp_dir().join(format!("s07-84-{}-{stamp}", std::process::id())));
    let runtime = Path::new(env!("CARGO_BIN_EXE_fzkml-run"));
    let mut cluster = Cluster::new(runtime, &scratch.0).unwrap();
    let setup_and_register_us = elapsed_us(t);
    let t = Instant::now();
    let recipients: &[u8] = if case.unavailable {
        &[1, 2]
    } else {
        &[1, 2, 3]
    };
    let fault: &[(&str, &str)] = if case.restart {
        &[("FZKML_FAULT", "K4")]
    } else {
        &[]
    };
    cluster.start_roles(recipients, fault).unwrap();
    let role_startup_us = elapsed_us(t);
    let client_start = Instant::now();
    let interrupted_client_us = case.cache_probe.map(|retain| {
        let t = Instant::now();
        cluster
            .spawn("client-1#c0", &["--index", "1"], &[("FZKML_FAULT", "C0")])
            .unwrap();
        let (exit, _) = cluster.wait("client-1#c0", LIMIT).unwrap();
        assert_eq!(exit, Some(86));
        if !retain {
            // This deliberately removes the cached input from the retry's view
            // inside the scratch fixture, before any contribution was sent.
            std::fs::rename(
                cluster.sockets.join("client-retry/client-1"),
                scratch.0.join("withheld-fixture-cache"),
            )
            .unwrap();
        }
        elapsed_us(t)
    });
    let mut launches = Vec::new();
    for index in 1..=3 {
        if index == 3 && case.slow_ms != 0 {
            std::thread::sleep(Duration::from_millis(case.slow_ms));
        }
        cluster
            .client(&format!("client-{index}"), index, &[])
            .unwrap();
        launches.push(elapsed_us(client_start));
    }

    let mut client_exits = Vec::new();
    for index in 1..=3 {
        let (code, out) = cluster.wait(&format!("client-{index}"), LIMIT).unwrap();
        let expected = if case.unavailable { Some(3) } else { Some(0) };
        assert_eq!(
            code, expected,
            "unexpected synthetic client exit in {}",
            case.name
        );
        let record: Value = serde_json::from_str(&out).unwrap();
        if case.unavailable {
            assert_eq!(record["code"], "role-unavailable");
        }
        client_exits.push(json!({"exit": code, "code": record["code"]}));
    }
    let client_completion_us = elapsed_us(client_start);
    let context = cluster.setup.manifest().unwrap().context.id().unwrap();
    let finishing = Instant::now();
    let mut fault_exit = None;
    let mut restart_to_listening_us = None;
    if case.unavailable {
        let status = cluster.operator("cancel").unwrap();
        assert_eq!(status["phase"], "aborted");
        assert_eq!(status["disclosure_class"], "none");
    } else {
        std::fs::write(cluster.sockets.join("release.go"), b"go").unwrap();
        if case.restart {
            fault_exit = cluster.wait("authority", LIMIT).unwrap().0;
            assert_eq!(fault_exit, Some(86));
            std::fs::remove_file(socket_path(&cluster.sockets, "authority")).unwrap();
            let pending = LedgerView::open(&cluster.ledger).unwrap();
            assert_eq!(pending.releases().unwrap().len(), 1);
            assert_eq!(pending.outbox().unwrap()[0].state, "pending");
            let expected_release = pending.releases().unwrap()[0].release_id;
            drop(pending);
            let restarted = Instant::now();
            cluster.spawn("authority#restart", &[], &[]).unwrap();
            cluster.wait_socket("authority").unwrap();
            restart_to_listening_us = Some(elapsed_us(restarted));
            let (code, _) = cluster.wait("coordinator", LIMIT).unwrap();
            assert_eq!(code, Some(0));
            assert_eq!(cluster.released().unwrap().release_id, expected_release);
        } else {
            let (code, _) = cluster.wait("coordinator", LIMIT).unwrap();
            assert_eq!(code, Some(0));
        }
        let status = cluster.operator("resume").unwrap();
        assert_eq!(status["outbox"], "published");
    }
    let finish_or_abort_us = elapsed_us(finishing);
    let status = cluster.operator("status").unwrap();
    cluster.kill_all();

    let ledger = LedgerView::open(&cluster.ledger).unwrap();
    let accepted = ledger.accepted_contributions(context).unwrap().len();
    let releases = ledger.releases().unwrap().len();
    let publications = ledger
        .events(Some(context))
        .unwrap()
        .iter()
        .filter(|event| event.kind == "release-published")
        .count();
    let receipt_exit = if case.unavailable {
        assert_eq!((accepted, releases, publications), (0, 0, 0));
        None
    } else {
        assert_eq!((accepted, releases, publications), (3, 1, 1));
        assert_eq!(cluster.released().unwrap().model, 9);
        let receipt = scratch.0.join("receipt.json");
        let output = Command::new(runtime)
            .arg("export-receipt")
            .arg("--setup")
            .arg(&cluster.setup.0)
            .arg("--ledger")
            .arg(&cluster.ledger)
            .arg("--out")
            .arg(&receipt)
            .output()
            .unwrap();
        assert!(output.status.success());
        let result = Command::new(verifier)
            .arg("receipt")
            .arg(&receipt)
            .arg("--trust")
            .arg(cluster.setup.0.join("anchors.json"))
            .output()
            .unwrap();
        assert!(result.status.success());
        result.status.code()
    };
    let (metrics, interrupted_metrics) = process_metrics(&cluster.sockets.join("metrics"));
    let client_1_proof_calls = case.cache_probe.map(|retain| {
        let logs = std::fs::read_to_string(cluster.sockets.join("logs/client-1.log")).unwrap();
        let count = logs
            .lines()
            .filter(|line| {
                serde_json::from_str::<Value>(line)
                    .is_ok_and(|event| event["event"] == "phase-prove")
            })
            .count();
        assert_eq!(count, if retain { 1 } else { 2 });
        count
    });
    json!({
        "case": case.name, "status": status["phase"], "disclosure": status["disclosure_class"],
        "configured_slow_client_ms": case.slow_ms, "client_spawn_offsets_us": launches,
        "client_exit_codes": client_exits,
        "client_processes": 3 + usize::from(case.cache_probe.is_some()),
        "retained_cache": case.cache_probe,
        "interrupted_client_us": interrupted_client_us, "client_1_proof_calls": client_1_proof_calls,
        "recipient_processes": recipients.len(), "physical_hosts": 1, "virtual_clients": 0,
        "setup_and_register_us": setup_and_register_us, "role_startup_us": role_startup_us,
        "client_completion_us": client_completion_us, "finish_or_abort_us": finish_or_abort_us,
        "authority_fault_exit": fault_exit, "restart_to_listening_us": restart_to_listening_us,
        "accepted": accepted, "releases": releases, "publications": publications,
        "receipt_verifier_exit": receipt_exit, "wall_us": elapsed_us(t),
        "spawned_role_processes": cluster.pids.values().map(Vec::len).sum::<usize>(),
        "process_metrics": metrics,
        "unreadable_metrics_files": interrupted_metrics
    })
}

#[test]
#[ignore = "local process diagnostic; requires the composed release verifier"]
fn bounded_process_cases() {
    let verifier = PathBuf::from(std::env::var_os("S07_VERIFY_BIN").expect("set S07_VERIFY_BIN"));
    for case in [
        Case {
            name: "burst",
            slow_ms: 0,
            unavailable: false,
            restart: false,
            cache_probe: None,
        },
        Case {
            name: "delayed-client",
            slow_ms: 200,
            unavailable: false,
            restart: false,
            cache_probe: None,
        },
        Case {
            name: "unavailable-recipient",
            slow_ms: 0,
            unavailable: true,
            restart: false,
            cache_probe: None,
        },
        Case {
            name: "k4-restart",
            slow_ms: 0,
            unavailable: false,
            restart: true,
            cache_probe: None,
        },
    ] {
        println!("S07_PROCESS {}", probe(case, &verifier));
    }
}

/// Compare the measured proof-generation hotspot at whole-run scope.
#[test]
#[ignore = "local diagnostic; comparing matched synthetic pre-send recoveries"]
fn pre_send_cache_comparison() {
    let verifier = PathBuf::from(std::env::var_os("S07_VERIFY_BIN").expect("set S07_VERIFY_BIN"));
    for (pair, arms) in [[true, false], [false, true]].into_iter().enumerate() {
        for retain in arms {
            let case = Case {
                name: if retain {
                    "c0-cache-retained"
                } else {
                    "c0-cache-withheld"
                },
                slow_ms: 0,
                unavailable: false,
                restart: false,
                cache_probe: Some(retain),
            };
            let mut result = probe(case, &verifier);
            result["pair"] = json!(pair + 1);
            println!("S07_CACHE {result}");
        }
    }
}
