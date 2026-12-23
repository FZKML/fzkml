"""Bounded measured CPU queueing and local restart; simulations stay separate."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import deque
from datetime import UTC, datetime
from fractions import Fraction as Q
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from fzkml_ci.research import write
from fzkml_ci.validate import ROOT, load, public_tree, require

from . import capacity as cp
from .experiment import validate_native

CONFIG = "specs/models/queue-recovery-v1.json"
SCHEMA = "specs/models/queue-recovery-schema-v1.json"
BINARY = ROOT / "target/release/fzkml-models"
PINS = [
    CONFIG,
    SCHEMA,
    "src/fzkml_models/queue_recovery.py",
    "src/fzkml_models/capacity.py",
    "src/fzkml_models/experiment.py",
    "scripts/queue-recovery",
    "Cargo.lock",
    "uv.lock",
    "rust-toolchain.toml",
    "tools-requirements.txt",
    "crates/fzkml-models/Cargo.toml",
    "crates/fzkml-models/src/main.rs",
    "specs/models/model-capacity-v1.json",
    "assets/public/model-capacity-v1.json",
]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def peak_waiting(intervals: list[tuple[Any, Any]]) -> int:
    """Half-open waiting intervals: departures precede arrivals at the same time."""
    events = [(a, 1) for a, b in intervals if b > a]
    events += [(b, -1) for a, b in intervals if b > a]
    depth = peak = 0
    for _, delta in sorted(events):
        depth += delta
        peak = max(peak, depth)
    return peak


def simulate(config: dict[str, Any], name: str) -> dict[str, Any]:
    interval = Q(0) if name == "burst" else Q(str(config["steady_interval_seconds"]))
    jobs = tuple(
        cp.Job(
            f"job-{i:02}",
            interval * i,
            Q(config["simulated_service_seconds"]),
            interval * i + Q(str(config["relative_deadline_seconds"])),
        )
        for i in range(config["jobs"])
    )
    results = cp.simulate(jobs, (Q(1),), config["queue_limit"])
    rows = []
    waits = []
    for job, result in zip(jobs, results, strict=True):
        start = job.arrival + Q(str(result["queue_wait"]))
        end = job.arrival + Q(str(result["latency"]))
        waits.append((job.arrival, start))
        rows.append(
            {
                "id": job.client,
                "arrival": str(job.arrival),
                "start": str(start),
                "finish": str(end),
                "status": result["status"],
            }
        )
    return {
        "schedule": name,
        "classification": "deterministic-schedule-simulation",
        "service_seconds_assumed": config["simulated_service_seconds"],
        "peak_queue_depth": peak_waiting(waits),
        "completed_work": len(rows),
        "deadline_timeouts": sum(r["status"] == "deadline" for r in rows),
        "process_timeouts": 0,
        "recovery_after_last_arrival_seconds": str(
            max(Q(str(r["finish"])) for r in rows) - jobs[-1].arrival
        ),
        "jobs": rows,
    }


def cpu_schedule(
    command: list[str], payload: bytes, config: dict[str, Any], name: str
) -> dict[str, Any]:
    """One physical process at a time; process launch, decoding and polling included."""
    interval = 0.0 if name == "burst" else config["steady_interval_seconds"]
    rows: list[dict[str, Any]] = []
    waiting: deque[dict[str, Any]] = deque()
    active: tuple[subprocess.Popen[bytes], dict[str, Any]] | None = None
    samples: list[dict[str, Any]] = []
    peak = arrived = 0
    epoch = time.perf_counter()
    with tempfile.TemporaryFile() as input_file:
        input_file.write(payload)
        input_file.flush()
        try:
            while arrived < config["jobs"] or waiting or active:
                now = time.perf_counter() - epoch
                while arrived < config["jobs"] and arrived * interval <= now:
                    row = {
                        "id": f"job-{arrived:02}",
                        "scheduled_arrival_seconds": arrived * interval,
                        "enqueued_seconds": now,
                        "start_seconds": None,
                        "finish_seconds": None,
                        "status": "queued",
                        "return_code": None,
                        "deadline_missed": None,
                        "stdout_sha256": None,
                        "stderr_sha256": None,
                    }
                    rows.append(row)
                    waiting.append(row)
                    arrived += 1
                if active:
                    child, row = active
                    return_code = child.poll()
                    timed_out = (
                        return_code is None
                        and now - row["start_seconds"] >= config["hard_process_timeout_seconds"]
                    )
                    if return_code is not None or timed_out:
                        if child.poll() is None:
                            child.kill()
                        stdout, stderr = child.communicate(timeout=5)
                        finished = time.perf_counter() - epoch
                        require(len(stdout) + len(stderr) < 64_000, "bounded-verifier-response")
                        try:
                            valid = json.loads(stdout) == {
                                "cryptographically_verified": True,
                                "key_authorization": "external-assumption",
                            }
                        except (ValueError, UnicodeDecodeError):
                            valid = False
                        status = (
                            "process-timeout"
                            if timed_out
                            else "verified"
                            if child.returncode == 0 and valid
                            else "failed"
                        )
                        row.update(
                            finish_seconds=finished,
                            return_code=child.returncode,
                            status=status,
                            deadline_missed=finished
                            > row["scheduled_arrival_seconds"]
                            + config["relative_deadline_seconds"],
                            stdout_sha256=sha(stdout),
                            stderr_sha256=sha(stderr),
                        )
                        active = None
                if active is None and waiting:
                    row = waiting.popleft()
                    input_file.seek(0)
                    row.update(start_seconds=time.perf_counter() - epoch, status="running")
                    child = subprocess.Popen(
                        command,
                        cwd=ROOT,
                        stdin=input_file,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    active = (child, row)
                peak = max(peak, len(waiting))
                observation = {
                    "waiting": len(waiting),
                    "active": active[1]["id"] if active else None,
                }
                if not samples or any(samples[-1][k] != v for k, v in observation.items()):
                    samples.append({"seconds": time.perf_counter() - epoch, **observation})
                if arrived < config["jobs"] or waiting or active:
                    time.sleep(config["poll_interval_seconds"])
        finally:
            if active:
                active[0].kill()
                active[0].communicate(timeout=5)
    return {
        "schedule": name,
        "status": "completed",
        "classification": "measured-local-CPU",
        "jobs": rows,
        "queue_samples": samples,
        "summary": {
            "peak_queue_depth": peak,
            "completed_work": sum(r["status"] != "process-timeout" for r in rows),
            "verified_jobs": sum(r["status"] == "verified" for r in rows),
            "on_time_verified_jobs": sum(
                r["status"] == "verified" and not r["deadline_missed"] for r in rows
            ),
            "failed_jobs": sum(r["status"] == "failed" for r in rows),
            "deadline_timeouts": sum(r["deadline_missed"] for r in rows),
            "process_timeouts": sum(r["status"] == "process-timeout" for r in rows),
            "makespan_seconds": rows[-1]["finish_seconds"],
            "recovery_after_last_arrival_seconds": rows[-1]["finish_seconds"]
            - rows[-1]["scheduled_arrival_seconds"],
            "max_arrival_lag_seconds": max(
                r["enqueued_seconds"] - r["scheduled_arrival_seconds"] for r in rows
            ),
        },
    }


def ledger(path: Path) -> cp.ReleaseLedger:
    return cp.ReleaseLedger(path, "queue84-public", ("a", "b"), "fixed-public-roster-v1")


def crash_child(path: Path) -> None:
    authority = ledger(path)

    def abort_before_commit(statement: str) -> None:
        if statement == "COMMIT":
            os._exit(86)

    authority.db.set_trace_callback(abort_before_commit)
    authority.finalize()
    raise ValueError("abort-not-executed")


def recover_child(path: Path) -> dict[str, Any]:
    begin = time.perf_counter()
    authority = ledger(path)
    opened = time.perf_counter()
    try:
        before = authority.db.execute("SELECT count(*) FROM output").fetchone()[0]
        require(before == 0, "aborted-output-survived")
        receipt = authority.finalize()
        committed = time.perf_counter()
        authority.submit("a", 2)
        retry = authority.finalize()
        after = authority.db.execute("SELECT count(*) FROM output").fetchone()[0]
        require(receipt == retry and receipt[1] == 5 and after == 1, "restart-idempotence")
        try:
            authority.submit("a", 99)
        except ValueError:
            pass
        else:
            raise ValueError("conflicting-retry-accepted")
    finally:
        authority.close()
    try:
        wrong = cp.ReleaseLedger(path, "queue84-public", ("a", "b"), "changed-context")
    except ValueError:
        pass
    else:
        wrong.close()
        raise ValueError("context-drift-accepted")
    return {
        "open_seconds": opened - begin,
        "finalize_seconds": committed - opened,
        "authority_checks_seconds": time.perf_counter() - begin,
        "output_records_before": before,
        "output_records_after": after,
        "receipt": receipt[0],
        "released_sum": receipt[1],
        "same_receipt_after_retry": True,
        "conflicting_retry_rejected": True,
        "context_drift_rejected": True,
    }


def measure_recovery() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "public.sqlite"
        authority = ledger(path)
        authority.submit("a", 2)
        authority.submit("b", 3)
        authority.close()
        command = [sys.executable, "-m", "fzkml_models.queue_recovery"]
        start = time.perf_counter()
        crashed = subprocess.run(
            [*command, "--crash-child", str(path)], capture_output=True, timeout=10, check=False
        )
        abort_wall = time.perf_counter() - start
        require(crashed.returncode == 86, "expected-precommit-process-abort")
        start = time.perf_counter()
        restarted = subprocess.run(
            [*command, "--recover-child", str(path)], capture_output=True, timeout=10, check=True
        )
        recovery_wall = time.perf_counter() - start
        return {
            "classification": "measured-local-SQLite-process-restart",
            "status": "passed",
            "abort_return_code": crashed.returncode,
            "abort_process_wall_seconds": abort_wall,
            "recovery_wall_seconds": recovery_wall,
            **json.loads(restarted.stdout),
        }


def hardware() -> dict[str, Any]:
    info: dict[str, Any] = {
        "architecture": platform.machine(),
        "os": platform.system(),
        "os_release": platform.release(),
        "macOS_version": platform.mac_ver()[0] or None,
        "cpu_model": None,
        "logical_cpus": os.cpu_count(),
        "ram_bytes": None,
        "physical_machines": 1,
        "remote_clients": 0,
        "GPU_used": False,
    }
    if sys.platform == "darwin":
        for key, field in [("machdep.cpu.brand_string", "cpu_model"), ("hw.memsize", "ram_bytes")]:
            value = subprocess.check_output(["sysctl", "-n", key], text=True).strip()
            info[field] = int(value) if field == "ram_bytes" else value
    return info


def manifest_without_versions(data: bytes) -> dict[str, Any]:
    """A Cargo manifest with dependency version strings removed; everything else stays."""
    manifest = tomllib.loads(data.decode())
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
        for name, spec in manifest.get(section, {}).items():
            kept = {"version": spec} if isinstance(spec, str) else dict(spec)
            kept.pop("version", None)
            manifest[section][name] = kept
    return manifest


def bootstrap_without_versions(data: bytes) -> str:
    """The hash-locked tool list with exact versions and hashes removed; names stay."""
    text = re.sub(r"==[0-9][0-9.]*", "==", data.decode())
    return re.sub(r" \\\n    --hash=sha256:[a-f0-9]{64}", "", text)


def validate(result: dict[str, Any], payload: bytes) -> None:
    schema = load(ROOT / SCHEMA)
    Draft202012Validator.check_schema(schema)
    require(Draft202012Validator(schema).is_valid(result), "queue-recovery-schema")
    public_tree(result)
    require(
        result["publication_review"]["approved"] is False and result["claim_ids"] == [],
        "no-scientific-promotion",
    )
    require(result["status"] == "completed", "study-incomplete")
    require(
        result["source"]["dirty"] is False and result["artifact"]["sha256"] == sha(payload),
        "queue-source-artifact",
    )
    files = result["source"]["files"]
    require(set(files) == set(PINS), "queue-source-coverage")
    for path, digest in files.items():
        original = subprocess.check_output(
            ["git", "show", result["source"]["sha"] + ":" + path], cwd=ROOT
        )
        require(sha(original) == digest, "queue-tested-revision-drift")
        # The workspace may add unrelated crates, dependency locks move with reviewed
        # updates (OS-20, #208) and the archival validator can evolve. These files
        # are still bound to their exact measured commit above.
        if path not in {
            "Cargo.lock",
            "uv.lock",
            "src/fzkml_models/experiment.py",
            "src/fzkml_models/queue_recovery.py",
        }:
            current = (ROOT / path).read_bytes()
            if path == "crates/fzkml-models/Cargo.toml":
                # Reviewed bumps move exact version pins with Cargo.lock; features, the
                # dependency set and package fields stay bound.
                same = manifest_without_versions(current) == manifest_without_versions(original)
            elif path == "tools-requirements.txt":
                same = bootstrap_without_versions(current) == bootstrap_without_versions(original)
            else:
                same = sha(current) == digest
            require(same, "queue-source-drift")
    require(result["config"] == load(ROOT / CONFIG), "queue-config-drift")
    require(
        result["simulation"] == [simulate(result["config"], n) for n in ["burst", "steady"]],
        "queue-simulation-drift",
    )
    if result["status"] == "completed":
        require(
            len(result["cpu_runs"]) == 6 and len(result["recovery_runs"]) == 3, "queue-repetitions"
        )
        require(
            {(r["repetition"], r["schedule"]) for r in result["cpu_runs"]}
            == {(i, s) for i in range(3) for s in ["burst", "steady"]}
            and {r["repetition"] for r in result["recovery_runs"]} == {0, 1, 2},
            "queue-repetition-identities",
        )
        for run in result["cpu_runs"]:
            rows, summary = run["jobs"], run["summary"]
            require(
                len(rows) == 12 and {r["id"] for r in rows} == {f"job-{i:02}" for i in range(12)},
                "queue-job-denominator",
            )
            for row in rows:
                index = int(row["id"].removeprefix("job-"))
                interval = (
                    0 if run["schedule"] == "burst" else result["config"]["steady_interval_seconds"]
                )
                require(
                    row["scheduled_arrival_seconds"] == index * interval,
                    "queue-arrival-schedule",
                )
                require(
                    0
                    <= row["scheduled_arrival_seconds"]
                    <= row["enqueued_seconds"]
                    <= row["start_seconds"]
                    <= row["finish_seconds"],
                    "queue-time-order",
                )
                require(
                    row["deadline_missed"]
                    == (
                        row["finish_seconds"]
                        > row["scheduled_arrival_seconds"]
                        + result["config"]["relative_deadline_seconds"]
                    ),
                    "queue-deadline-censoring",
                )
                require(
                    row["status"] != "verified" or row["return_code"] == 0,
                    "queue-successful-verifier-process",
                )
            require(
                summary["verified_jobs"] == sum(r["status"] == "verified" for r in rows)
                and summary["failed_jobs"] == sum(r["status"] == "failed" for r in rows)
                and summary["process_timeouts"]
                == sum(r["status"] == "process-timeout" for r in rows)
                and summary["deadline_timeouts"] == sum(r["deadline_missed"] for r in rows),
                "queue-summary-counts",
            )
            require(
                summary["verified_jobs"] + summary["failed_jobs"] + summary["process_timeouts"]
                == 12,
                "queue-completion-bias",
            )
            require(
                summary["on_time_verified_jobs"]
                == sum(r["status"] == "verified" and not r["deadline_missed"] for r in rows)
                and summary["completed_work"] == 12 - summary["process_timeouts"]
                and summary["peak_queue_depth"] == max(s["waiting"] for s in run["queue_samples"])
                and summary["recovery_after_last_arrival_seconds"]
                == rows[-1]["finish_seconds"] - rows[-1]["scheduled_arrival_seconds"]
                and summary["makespan_seconds"] == rows[-1]["finish_seconds"],
                "queue-summary-timings",
            )
        require(
            all(
                r["same_receipt_after_retry"]
                and r["output_records_before"] == 0
                and r["output_records_after"] == 1
                and r["abort_return_code"] == 86
                for r in result["recovery_runs"]
            ),
            "queue-recovery-idempotence",
        )


def run(output: Path) -> None:
    require(not output.exists(), "new-study-directory-required")
    require(
        not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT),
        "clean-study-source-required",
    )
    config = load(ROOT / CONFIG)
    require(
        config["jobs"] == 12 and config["repetitions"] == 3 and config["workers"] == 1,
        "fixed-study-budget",
    )
    output.mkdir(parents=True)
    tools = {
        "python": platform.python_version(),
        "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        "uv": subprocess.check_output(["uv", "--version"], text=True).strip(),
    }
    require(
        tools["python"] == "3.11.14"
        and tools["rust"].split()[1] == "1.85.1"
        and tools["uv"].split()[1] == "0.13.17",
        "study-tool-pins",
    )
    result: dict[str, Any] = {
        "version": "queue-recovery-1.0.0",
        "issue": 84,
        "status": "running",
        "started_at_UTC": datetime.now(UTC).isoformat(),
        "source": {
            "sha": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip(),
            "dirty": False,
            "files": {p: sha((ROOT / p).read_bytes()) for p in PINS},
        },
        "tools": tools,
        "hardware": hardware(),
        "config": config,
        "native_binary_sha256": sha(BINARY.read_bytes()),
        "artifact": None,
        "simulation": [simulate(config, n) for n in ["burst", "steady"]],
        "cpu_runs": [],
        "recovery_runs": [],
        "failure": None,
        "claim_ids": [],
        "publication_review": {
            "approved": False,
            "reason": (
                "Original synthetic engineering measurements; independent scientific "
                "review/publication policy pending."
            ),
        },
        "reproduction": './scripts/queue-recovery run --output "$PWD/reports/queue84"',
        "limitations": [
            (
                "One local machine, one native verifier at a time, 12 logical jobs; no remote "
                "client population."
            ),
            (
                "The identical fresh two-proof bundle is replayed; these are not independent "
                "proofs, client admissions or release consumptions."
            ),
            (
                "Process startup, key decode/preparation, verification, OS scheduling and up- "
                "to-1ms polling are included in service time; no warm persistent-verifier "
                "isolation."
            ),
            (
                "Nominal arrivals can lag; each raw row records enqueue lag. Service is non- "
                "preemptive until hard timeout; late jobs are retained."
            ),
            (
                "Queue drain includes late/failed work; it is not evidence that all jobs met "
                "their deadline."
            ),
            (
                "SQLite probe is an abrupt local process exit immediately before COMMIT, not "
                "machine power failure, malicious rollback, consensus or external delivery."
            ),
            (
                "No per-job CPU/RSS, network, energy, enrollment, multi-machine distribution, "
                "rate sweep or saturation instrumentation."
            ),
            (
                "No time-to-quality (#106), DP, production security or independent-review "
                "claim. Simulation service time is assumed, never fitted to CPU observations."
            ),
        ],
    }
    write(output / "run.json", result)
    try:
        start = time.perf_counter()
        generated = subprocess.run(
            [str(BINARY)], cwd=ROOT, capture_output=True, timeout=240, check=True
        )
        generation_wall = time.perf_counter() - start
        require(len(generated.stdout) <= 64_000, "bounded-generated-artifact")
        value = json.loads(generated.stdout)
        validate_native(value)
        payload = generated.stdout
        (output / "proof-bundle.json").write_bytes(payload)
        result["artifact"] = {
            "sha256": sha(payload),
            "bytes": len(payload),
            "path": "proof-bundle.json",
            "generation_wall_seconds_excluded_from_queue": generation_wall,
            "key_digests": [r["key_digest"] for r in value["proofs"]],
            "relations": [r["relation"] for r in value["proofs"]],
        }
        for index in range(3):
            for name in ["burst", "steady"] if index % 2 == 0 else ["steady", "burst"]:
                measured = cpu_schedule([str(BINARY), "--verify"], payload, config, name)
                measured["repetition"] = index
                result["cpu_runs"].append(measured)
                write(output / "run.json", result)
            recovered = measure_recovery()
            recovered["repetition"] = index
            result["recovery_runs"].append(recovered)
            write(output / "run.json", result)
        require(
            not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT),
            "study-source-mutated",
        )
        result["status"] = "completed"
        validate(result, payload)
        require(
            all(r["summary"]["verified_jobs"] == 12 for r in result["cpu_runs"]),
            "actual-verification-failed",
        )
    except BaseException as error:
        result["status"] = "failed"
        result["failure"] = type(error).__name__ + ": " + str(error)
        raise
    finally:
        write(output / "run.json", result)
    print("Bounded CPU queueing/recovery measurements completed; independent review pending.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["run", "validate"])
    parser.add_argument("--output", type=Path, default=ROOT / "reports/queue84")
    parser.add_argument("--run", type=Path)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--crash-child", type=Path)
    parser.add_argument("--recover-child", type=Path)
    args = parser.parse_args()
    if args.crash_child:
        crash_child(args.crash_child)
    elif args.recover_child:
        print(json.dumps(recover_child(args.recover_child)))
    elif args.command == "run":
        run(args.output.absolute())
    elif args.command == "validate" and args.run and args.artifact:
        result = load(args.run)
        validate(result, args.artifact.read_bytes())
        validate_native(
            load(args.artifact), dependency_digest=result["source"]["files"]["Cargo.lock"]
        )
        print("Study metadata/raw rows consistent; publication and independent review pending.")
    else:
        parser.error("choose run, or validate --run FILE --artifact FILE")


if __name__ == "__main__":
    main()
