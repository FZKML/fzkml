"""Measure the cost of one pinned synthetic pilot-a1 round by role (OS-30, #236).

Runs the clean multi-process round (`fzkml-run demo`, variant A, one round, no fault
injection, no backup/restore) RUNS times on this host and re-runs the receipt
verifier on each receipt as its own process. Writes one JSON record with the host,
toolchain and binary digests, every attempt (failed ones included), per-role costs
and their spread, and the phases this harness cannot separate.

Usage: scripts/measure_round_cost.py [--runs 3] [--work DIR] [--output FILE]

Units are in the key names (`_seconds`, `_bytes`). The demo reports a process's
lifetime, not its CPU time, so role wall time includes time spent waiting on other
roles; proving is the only client phase the demo times separately. The ledger and
receipts stay in the work directory: they carry the coordinator view and are never
copied into the record, which keeps only their digests and sizes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "target/release/fzkml-run"
VERIFY = ROOT / "target/release/fzkml-verify"
ROLES = (
    "authority",
    "coordinator",
    "client-1",
    "client-2",
    "client-3",
    "recipient-1",
    "recipient-2",
    "recipient-3",
)
VERIFIER_REPEATS = 3
# Phases the round has but this harness cannot measure separately on main.
UNAVAILABLE = {
    "client:packet-seal": "HPKE sealing is not on main (OS-28, #216, in PR #244); "
    "packets on main are framed, not encrypted.",
    "recipient:packet-open": "as client:packet-seal.",
    "recipient:compute": "the demo reports a recipient's process lifetime, RSS and socket "
    "bytes, not its CPU time or share-combination time.",
    "coordinator:compute": "as recipient:compute.",
    "client:local-update": "the demo times proving only; the local update and packet "
    "framing are inside the client's lifetime.",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def text(command: list[str]) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip()


def host() -> dict[str, Any]:
    cpu = ""
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    memory = 0
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemTotal:"):
                memory = int(line.split()[1]) * 1024
    return {
        "cpu_model": cpu,
        "logical_cpus": os.cpu_count(),
        "memory_bytes": memory,
        "kernel": platform.release(),
        "machine": platform.machine(),
        "os": text(["sh", "-c", ". /etc/os-release && echo $PRETTY_NAME"]),
        "python": platform.python_version(),
        "rustc": text(["rustc", "--version"]),
        "cargo": text(["cargo", "--version"]),
    }


def timed(command: list[str]) -> tuple[int, dict[str, float]]:
    """Run one child and read its own rusage with wait4, so no other child counts."""
    start = time.perf_counter()
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _, status, usage = os.wait4(process.pid, 0)
    wall = time.perf_counter() - start
    process.returncode = os.waitstatus_to_exitcode(status)
    return process.returncode, {
        "wall_seconds": wall,
        "user_seconds": usage.ru_utime,
        "system_seconds": usage.ru_stime,
        "peak_rss_bytes": usage.ru_maxrss * 1024,
    }


def by_role(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per-role cost from one internal demo report (crates/fzkml-run/src/demo.rs)."""
    roles: dict[str, dict[str, Any]] = {}
    for process in report.get("per_process", []):
        role = str(process["role"])
        entry = roles.setdefault(
            role,
            {"processes": 0, "wall_seconds": 0.0, "peak_rss_bytes": 0, "socket_bytes": 0},
        )
        entry["processes"] += 1
        entry["wall_seconds"] += float(process.get("wall_seconds") or 0.0)
        entry["peak_rss_bytes"] = max(
            entry["peak_rss_bytes"], int(process.get("peak_rss_kb") or 0) * 1024
        )
        entry["socket_bytes"] += int(process.get("socket_bytes_sent") or 0) + int(
            process.get("socket_bytes_received") or 0
        )
    phases = report.get("phase_seconds", {})
    for role, entry in roles.items():
        prove = phases.get(f"{role}:prove")
        if prove is not None:
            entry["prove_seconds"] = float(prove)
    if "authority" in roles:
        for name in ("reserve-to-finish", "finish-to-publish"):
            value = phases.get(f"authority:{name}")
            if value is not None:
                roles["authority"][name.replace("-", "_") + "_seconds"] = float(value)
    return roles


def spread(values: list[float]) -> dict[str, float]:
    return {
        "min": min(values),
        "median": statistics.median(values),
        "max": max(values),
    }


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """min/median/max per role metric over the completed runs."""
    done = [r for r in runs if r["status"] == "completed"]
    summary: dict[str, Any] = {"completed_runs": len(done), "roles": {}}
    if not done:
        return summary
    summary["round_wall_seconds"] = spread([r["round_wall_seconds"] for r in done])
    for role in sorted({role for r in done for role in r["roles"]}):
        metrics: dict[str, Any] = {}
        keys = sorted({k for r in done for k in r["roles"].get(role, {}) if k != "processes"})
        for key in keys:
            values = [r["roles"][role][key] for r in done if key in r["roles"].get(role, {})]
            metrics[key] = spread([float(v) for v in values])
        summary["roles"][role] = metrics
    verifier = [v for r in done for v in r["verifier"]["samples"]]
    summary["roles"]["verifier"] = {
        key: spread([float(v[key]) for v in verifier])
        for key in ("wall_seconds", "user_seconds", "system_seconds", "peak_rss_bytes")
    }
    return summary


def attempt(index: int, work: Path) -> dict[str, Any]:
    out = work / f"run-{index}"
    shutil.rmtree(out, ignore_errors=True)
    command = [str(RUN), "demo", "--out", str(out), "--verifier", str(VERIFY)]
    start = time.perf_counter()
    exit_code, usage = timed(command)
    record: dict[str, Any] = {
        "attempt": index,
        "command": "target/release/fzkml-run demo --out <work>/run-N "
        "--verifier target/release/fzkml-verify",
        "exit_code": exit_code,
        "harness_wall_seconds": time.perf_counter() - start,
        "demo_process": usage,
    }
    report_path = out / "demo-report.json"
    if exit_code != 0 or not report_path.is_file():
        record["status"] = "failed"
        record["reason"] = "demo exit code" if exit_code else "demo-report.json missing"
        return record
    report = json.loads(report_path.read_text())
    if report.get("outcome") != "released":
        record["status"] = "failed"
        record["reason"] = f"round outcome {report.get('outcome')}"
        return record
    receipt = out / f"{report['release_id']}.json"
    samples = []
    for _ in range(VERIFIER_REPEATS):
        code, sample = timed(
            [str(VERIFY), "receipt", str(receipt), "--trust", str(out / "anchors.json")]
        )
        if code != 0:
            record["status"] = "failed"
            record["reason"] = f"fzkml-verify receipt exit {code}"
            return record
        samples.append(sample)
    ledger = out / "authority" / "ledger.sqlite"
    record.update(
        {
            "status": "completed",
            "model": report.get("model"),
            "round_wall_seconds": float(report["wall_seconds"]),
            "socket_bytes_total": int(report.get("socket_bytes") or 0),
            "receipt_bytes": int(report.get("receipt_bytes") or 0),
            "roles": by_role(report),
            "verifier": {
                "command": "target/release/fzkml-verify receipt <receipt> --trust <anchors>",
                "samples": samples,
            },
            "retained_locally": {
                "ledger": {
                    "path": "<work>/run-N/authority/ledger.sqlite",
                    "sha256": sha256_file(ledger) if ledger.is_file() else None,
                    "bytes": ledger.stat().st_size if ledger.is_file() else None,
                },
                "receipt": {
                    "path": f"<work>/run-N/{receipt.name}",
                    "sha256": sha256_file(receipt),
                    "bytes": receipt.stat().st_size,
                },
            },
        }
    )
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--work", type=Path, default=ROOT / ".tools/round-cost")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.runs < 3:
        parser.error("--runs must be at least 3 (#236)")
    build_start = time.perf_counter()
    for build in (
        ["cargo", "build", "--release", "--locked", "-p", "fzkml-run", "--features",
         "fault-injection"],
        ["cargo", "build", "--release", "--locked", "-p", "fzkml-core", "--bin", "fzkml-verify"],
    ):
        subprocess.run(build, cwd=ROOT, check=True)
    build_seconds = time.perf_counter() - build_start
    args.work.mkdir(parents=True, exist_ok=True)
    runs: list[dict[str, Any]] = []
    # Up to two extra attempts replace failures; every attempt stays in the record.
    index = 0
    while sum(r["status"] == "completed" for r in runs) < args.runs and index < args.runs + 2:
        index += 1
        runs.append(attempt(index, args.work))
    source = text(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    dirty = bool(text(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"]))
    record = {
        "version": 1,
        "id": "round-cost-pilot-a1-v1",
        "issue": "#236",
        "profile": "pilot-a1",
        "round": "fzkml-run demo variant A, one round, no fault injection, no backup/restore; "
        "synthetic inputs, one host, every role a separate process over Unix sockets",
        "source_sha": source,
        "source_dirty": dirty,
        "host": host(),
        "harness": sha256_file(Path(__file__)),
        "binaries": {
            "fzkml-run": sha256_file(RUN),
            "fzkml-verify": sha256_file(VERIFY),
        },
        "build_seconds": build_seconds,
        "runs_requested": args.runs,
        "attempts": runs,
        "summary": summarize(runs),
        "unavailable_phases": UNAVAILABLE,
        "limitations": [
            "One host, synthetic inputs, one configuration (three clients, three recipients, "
            "threshold 2); nothing here predicts other hosts, sizes or a network deployment.",
            "Role wall_seconds is process lifetime, including waits on other roles.",
            "peak_rss_bytes per role is the largest process of that role.",
            "The verifier is timed as a separate process per sample with wait4 rusage.",
            "Proving is the only client phase timed separately; see unavailable_phases.",
        ],
    }
    if args.output is None:
        json.dump(record, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return 0 if record["summary"]["completed_runs"] >= args.runs else 1


if __name__ == "__main__":
    sys.exit(main())
