"""Cost of a protected round from setup to recovery, across real role processes (#63, #84).

Every sample is one `fzkml-run demo` on synthetic inputs. Samples run one at a time.
Byte and size drift fails the check. Times never do: they describe this host only.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments/s05_pipeline"
sys.path.insert(0, str(ROOT / "scripts"))
from measure_round_cost import (  # noqa: E402
    VERIFIER_REPEATS,
    host,
    sha256_file,
    spread,
    text,
    timed,
)

VERSION = "fzkml-s05-pipeline-1"
FULL: dict[str, Any] = {"clean": 5, "crashed": 5, "deadlines": [8, 11, 13, 16], "per_deadline": 3}
QUICK: dict[str, Any] = {"clean": 1, "crashed": 1, "deadlines": [1], "per_deadline": 1}
# The authority stops after the release is durable and before it is published.
CRASH, CRASH_EXIT = "K4", 86
CLIENTS = RECIPIENTS = 3
SEALED_FRAME_BYTES = 115
UNAVAILABLE = {
    "network": "Roles share one host. Socket bytes are measured; no link, latency or loss is.",
    "gpu": "No accelerator on this host and none authorized.",
    "consensus": "One trusted authority with one SQLite ledger. No replication was run.",
    "client:local-update": "Inside the client lifetime, not timed. "
    "experiments/s05_performance times it in one process.",
    "clean-shutdown CPU": "A role killed by the demo keeps the CPU of its last metrics write.",
}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sample(
    tools: dict[str, Path], deadline: float, *flags: str, verify: bool = True
) -> dict[str, Any]:
    """One round. A crash, refusal or timeout is a row with its cost, never dropped."""
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "round"
        command = [str(tools["run"]), "demo", "--out", str(out), "--verifier", str(tools["verify"])]
        start = time.perf_counter()
        # Its own process group, so that a deadline stops every role process as well.
        process = subprocess.Popen(
            [*command, *flags],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        outcome = "completed"
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            if time.perf_counter() - start > deadline:
                outcome = "timed-out"
                os.killpg(process.pid, signal.SIGKILL)
                _, status, usage = os.wait4(process.pid, 0)
                break
            time.sleep(0.01)
        process.returncode = os.waitstatus_to_exitcode(status)
        row: dict[str, Any] = {
            "outcome": outcome,
            "exit_code": process.returncode,
            "wall_seconds": time.perf_counter() - start,
            # Children the demo reaped. A killed demo reaps none, so this is a lower bound then.
            "cpu_seconds": usage.ru_utime + usage.ru_stime,
        }
        report_path = out / "demo-report.json"
        if outcome == "completed" and (process.returncode or not report_path.is_file()):
            row["outcome"] = "failed"
        if row["outcome"] != "completed":
            return row
        report = json.loads(report_path.read_text())
        require(report["outcome"] == "released" and report["model"] == 9, "round-reference")
        require(all(m["exit"] == 3 for m in report["mutations"]), "mutation-accepted")
        row.update(
            {
                "round_seconds": report["rounds"][0]["wall_seconds"],
                "phase_seconds": report["phase_seconds"],
                "processes": [
                    {k: v for k, v in p.items() if k != "pid"} for p in report["per_process"]
                ],
                "socket_bytes": report["socket_bytes"],
                "receipt_bytes": report["receipt_bytes"],
                "ledger_bytes": (out / "authority/ledger.sqlite").stat().st_size,
                "authority_exit": report["authority_fault_exit"],
            }
        )
        if report["backup_restore"]:
            row["restore_seconds"] = report["backup_restore"]["restore_seconds"]
            row["backup_bytes"] = report["backup_restore"]["backup_bytes"]
        if verify:
            receipt, trust = out / f"{report['release_id']}.json", out / "anchors.json"
            checks = [
                timed([str(tools["verify"]), "receipt", str(receipt), "--trust", str(trust)])
                for _ in range(VERIFIER_REPEATS)
            ]
            require(all(code == 0 for code, _ in checks), "receipt-rejected")
            row["verifier"] = [usage for _, usage in checks]
        return row


def phase(row: dict[str, Any], name: str) -> float:
    """Total over the roles that report this phase."""
    return float(sum(v for key, v in row["phase_seconds"].items() if key.endswith(":" + name)))


def role_cost(row: dict[str, Any], kind: str, key: str) -> list[float]:
    return [
        float(p[key]) for p in row["processes"] if p["role"].startswith(kind) and p[key] is not None
    ]


def analyze(raw: dict[str, Any]) -> dict[str, Any]:
    clean, crashed = raw["clean"], raw["crashed"]
    for row in clean:
        require(row["outcome"] == "completed" and row["authority_exit"] is None, "clean-round")
    for row in crashed:
        require(
            row["outcome"] == "completed" and row["authority_exit"] == CRASH_EXIT, "crash-recovery"
        )

    def over(rows: list[dict[str, Any]], value: Any) -> dict[str, float]:
        return spread([float(value(row)) for row in rows])

    roles = {}
    for kind in ("authority", "coordinator", "client", "recipient"):
        roles[kind] = {
            "cpu_seconds": over(clean, lambda r, k=kind: sum(role_cost(r, k, "cpu_seconds"))),
            "load_proving_key_seconds": over(
                clean,
                lambda r, k=kind: sum(
                    v
                    for name, v in r["phase_seconds"].items()
                    if name.startswith(k) and name.endswith(":load-parameters")
                ),
            ),
            "peak_rss_kb": over(clean, lambda r, k=kind: max(role_cost(r, k, "peak_rss_kb"))),
        }
    role_cpu = over(clean, lambda r: sum(role_cost(r, "", "cpu_seconds")))
    total_cpu = over(clean, lambda r: r["cpu_seconds"])
    frames = CLIENTS * RECIPIENTS
    attempts = [row for group in raw["deadlines"] for row in group["runs"]]
    return {
        "phases": {
            "load_proving_key": over(clean, lambda r: phase(r, "load-parameters")),
            "prove": over(clean, lambda r: phase(r, "prove")),
            "seal": over(clean, lambda r: phase(r, "packet-seal")),
            "receive": over(clean, lambda r: phase(r, "packet-receive")),
            "reserve_to_durable_release": over(clean, lambda r: phase(r, "reserve-to-finish")),
            "publish": over(clean, lambda r: phase(r, "finish-to-publish")),
            "verify_receipt": spread([v["wall_seconds"] for r in clean for v in r["verifier"]]),
            "open_ledger_at_start": over(clean, lambda r: phase(r, "open-and-republish")),
            "restore_from_backup": over(clean, lambda r: r["restore_seconds"]),
        },
        "round_seconds": over(clean, lambda r: r["round_seconds"]),
        "whole_run_seconds": over(clean, lambda r: r["wall_seconds"]),
        "cpu_seconds": {
            "whole_run": total_cpu,
            "role_processes": role_cpu,
            "setup_and_harness": over(
                clean, lambda r: r["cpu_seconds"] - sum(role_cost(r, "", "cpu_seconds"))
            ),
        },
        "roles": roles,
        "communication": {
            "measured_socket_bytes": over(clean, lambda r: r["socket_bytes"]),
            "calculated_sealed_packet_bytes": frames * SEALED_FRAME_BYTES,
            "calculated_from": f"{frames} frames of {SEALED_FRAME_BYTES} bytes",
        },
        "stored_bytes": {
            "receipt": over(clean, lambda r: r["receipt_bytes"]),
            "ledger": over(clean, lambda r: r["ledger_bytes"]),
            "backup": over(clean, lambda r: r["backup_bytes"]),
        },
        "crash_after_durable_release": {
            "runs": len(crashed),
            "released_once_after_restart": len(crashed),
            "round_seconds": over(crashed, lambda r: r["round_seconds"]),
            # Two authority starts: an empty ledger, then the one with a release to publish.
            "open_ledger_and_republish": over(crashed, lambda r: phase(r, "open-and-republish")),
        },
        "deadlines": [
            {
                "deadline_seconds": group["deadline_seconds"],
                "attempts": len(group["runs"]),
                "completed": sum(r["outcome"] == "completed" for r in group["runs"]),
                "timed_out": sum(r["outcome"] == "timed-out" for r in group["runs"]),
                "failed": sum(r["outcome"] == "failed" for r in group["runs"]),
            }
            for group in raw["deadlines"]
        ],
        "outcomes": {
            name: sum(r["outcome"] == name for r in [*clean, *crashed, *attempts])
            for name in ("completed", "timed-out", "failed")
        },
    }


def compare(baseline: dict[str, Any], analysis: dict[str, Any]) -> dict[str, float]:
    """Refuse size drift. Return time ratios, which are advice and depend on the host."""
    tolerance = baseline["size_tolerance"]
    for name, expected in baseline["sizes"].items():
        group, key = name.split("/")
        value = analysis[group][key]
        actual = value["median"] if isinstance(value, dict) else value
        require(abs(actual - expected) <= tolerance * expected, f"size-drift: {name} {actual}")
    return {
        name: analysis["phases"][name]["median"] / seconds
        for name, seconds in baseline["advisory_seconds"].items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    release = ROOT / "target/release"
    parser.add_argument("--run", type=Path, default=release / "fzkml-run")
    parser.add_argument("--verify", type=Path, default=release / "fzkml-verify")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    tools = {"run": options.run.resolve(), "verify": options.verify.resolve()}
    profile = QUICK if options.quick else FULL
    dirty = bool(text(["git", "-C", str(ROOT), "status", "--porcelain"]))
    backup = "--with-backup-restore"
    raw = {
        "clean": [sample(tools, 120, backup) for _ in range(profile["clean"])],
        "crashed": [sample(tools, 120, "--fault", CRASH) for _ in range(profile["crashed"])],
        "deadlines": [
            {
                "deadline_seconds": seconds,
                "runs": [
                    sample(tools, seconds, verify=False) for _ in range(profile["per_deadline"])
                ],
            }
            for seconds in profile["deadlines"]
        ],
    }
    report: dict[str, Any] = {
        "version": VERSION,
        "claims": ["FZK-R035", "FZK-R046"],
        "profile": profile,
        "source_head": text(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        "source_dirty": dirty,
        "approved": False,
        "host": host(),
        "binaries": {name: sha256_file(path) for name, path in tools.items()},
        "unavailable": UNAVAILABLE,
        "raw": raw,
        "analysis": analyze(raw),
    }
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(json.dumps(report, sort_keys=True) + "\n")
    print(json.dumps(report["analysis"], indent=1))
    baseline = HERE / "baseline-v1.json"
    if baseline.is_file():
        ratios = compare(json.loads(baseline.read_bytes()), report["analysis"])
        print("times against the retained host (advice only):", json.dumps(ratios))


if __name__ == "__main__":
    main()
