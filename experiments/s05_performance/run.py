"""Measure round cost, witness memory and precision (#63, #76, #85).

Cases run one at a time, each in its own process, so times and peaks are not shared.
Nothing here is a pass/fail performance threshold.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from python.fzkml_math.cost_profile import (  # noqa: E402
    Event,
    LiveSample,
    amdahl,
    batch_cost,
    ledger,
    summarize,
)
from python.fzkml_math.multivariate_refinement import run as refine  # noqa: E402

VERSION = "fzkml-s05-performance-1"
STRATEGIES = ("ram", "recompute", "external-file")
# Order in which the fixture runs its phases; each figure sums over the three clients.
PHASES = {
    "setup": "setup",
    "prepare": "prepare",
    "witness": "witness",
    "train": "train",
    "prove": "prove",
    "communicate": "transfer",
    "verify": "verify",
    "aggregate": "aggregate",
    "release": "release",
}
FULL = {
    "repetitions": 3,
    "memory_n": [64, 256, 1024, 16384],
}
QUICK = {"repetitions": 1, "memory_n": [64]}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def high_water(pid: int) -> int | None:
    """Peak resident bytes of a live process since its exec.

    `wait4` is not used for this: its figure starts from the parent's own memory.
    """
    try:
        text = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None
    lines = [line for line in text.splitlines() if line.startswith("VmHWM:")]
    return int(lines[0].split()[1]) * 1024 if lines else None


def execute(command: list[str], timeout: float = 120) -> dict[str, Any]:
    """Run one case and keep its cost whatever the outcome."""
    with tempfile.TemporaryFile() as output:
        started = time.perf_counter()
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.DEVNULL)
        outcome = "completed"
        peak = None
        while True:
            peak = high_water(process.pid) or peak
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            if time.perf_counter() - started > timeout:
                process.kill()
                _, status, usage = os.wait4(process.pid, 0)
                outcome = "timed-out"
                break
            time.sleep(0.002)
        wall = time.perf_counter() - started
        process.returncode = os.waitstatus_to_exitcode(status)
        if outcome == "completed" and process.returncode:
            outcome = "failed"
        output.seek(0)
        text = output.read()
    return {
        "outcome": outcome,
        "exit_code": process.returncode,
        "wall_seconds": wall,
        "cpu_seconds": usage.ru_utime + usage.ru_stime,
        "peak_rss_bytes": peak,
        "report": json.loads(text) if text.strip() else None,
    }


def rounds(demo: Path, repetitions: int) -> dict[str, Any]:
    """The existing three-client protected round, each time from a cold process."""
    runs = []
    for _ in range(repetitions):
        with tempfile.TemporaryDirectory() as directory:
            row = execute([str(demo), str(Path(directory) / "ledger.sqlite")])
            row["disk_bytes"] = sum(p.stat().st_size for p in Path(directory).iterdir())
        require(row["outcome"] == "completed", "round-failed")
        require(row["report"]["reference_match"] is True, "round-reference")
        row["report"] = {k: row["report"][k] for k in ("seconds", "application_bytes")}
        runs.append(row)
    # A first attempt that is killed, then the retry. Its cost must stay in the ledger.
    with tempfile.TemporaryDirectory() as directory:
        killed = execute([str(demo), f"{directory}/ledger.sqlite"], 1.0)
    require(killed["outcome"] == "timed-out", "deadline-not-reached")
    return {"runs": runs, "killed_first_attempt": killed}


def nanoseconds(seconds: float) -> int:
    return round(seconds * 1e9)


def cost_ledger(killed: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """One killed attempt, then one full round. Phases are laid end to end."""
    clock = nanoseconds(killed["wall_seconds"])
    events = [
        Event("killed", "attempt-1", "host", "unattributed", 0, clock, None, status="failed"),
    ]
    for name, phase in PHASES.items():
        end = clock + nanoseconds(row["report"]["seconds"][name])
        events.append(
            Event(
                name,
                "attempt-2",
                "host",
                phase,
                clock,
                end,
                None,
                bytes_sent=row["report"]["application_bytes"] if phase == "transfer" else 0,
                setup_mode="cold" if phase == "setup" else "not-applicable",
            )
        )
        clock = end
    samples = [LiveSample(clock, "host", row["peak_rss_bytes"], row["disk_bytes"], None)]
    summary = summarize(events, samples, [], budget_ns=2 * clock, quality_target=Fraction(0))
    attributed = sum(row["report"]["seconds"][name] for name in PHASES)
    return {
        "ledger": ledger(events, samples),
        "summary": summary,
        "unattributed_seconds": row["wall_seconds"] - attributed,
        "process_cpu_seconds": killed["cpu_seconds"] + row["cpu_seconds"],
    }


def median(rows: list[dict[str, Any]], *path: str) -> float:
    values = []
    for row in rows:
        value: Any = row
        for key in path:
            value = value[key]
        values.append(value)
    return float(statistics.median(values))


def analyze_rounds(measured: dict[str, Any]) -> dict[str, Any]:
    runs = measured["runs"]
    phase = {name: median(runs, "report", "seconds", name) for name in PHASES}
    wall = median(runs, "wall_seconds")
    setup = Fraction(phase["setup"]).limit_denominator(10**6)
    per_proof = Fraction(phase["prove"] / 3).limit_denominator(10**6)
    spacing = Fraction(1, 2)
    batches = {}
    for size in (1, 3, 10, 100):
        cost = batch_cost(setup, per_proof, size, spacing)
        batches[str(size)] = {key: float(value) for key, value in cost.items()}
    limits = {}
    for name in PHASES:
        share = Fraction(phase[name] / wall).limit_denominator(10**6)
        limits[name] = {
            "share_of_wall": float(share),
            "round_speedup_if_phase_is_twice_as_fast": float(amdahl(share, Fraction(2))),
            "round_speedup_if_phase_is_free": float(1 / (1 - share)),
        }
    return {
        "phase_seconds": phase,
        "wall_seconds": wall,
        "wall_seconds_with_warm_setup": wall - phase["setup"],
        "cpu_seconds": median(runs, "cpu_seconds"),
        "peak_rss_bytes": median(runs, "peak_rss_bytes"),
        "disk_bytes": median(runs, "disk_bytes"),
        "application_bytes": [run["report"]["application_bytes"] for run in runs],
        "amdahl": limits,
        "batch_model": {
            "kind": "analytical, from the measured setup and per-proof medians",
            "arrival_spacing_seconds": float(spacing),
            "by_batch_size": batches,
        },
        "cost_with_retry": cost_ledger(measured["killed_first_attempt"], runs[0]),
    }


def memory(tool: Path, sizes: list[int], repetitions: int) -> dict[str, Any]:
    cases = []
    for n in sizes:
        for strategy in STRATEGIES:
            runs = []
            for _ in range(repetitions):
                with tempfile.TemporaryDirectory() as directory:
                    runs.append(execute([str(tool), "chain", strategy, str(n), "s", directory]))
            cases.append({"n": n, "strategy": strategy, "runs": runs})
    n = max(sizes)
    base = [str(tool), "chain", "external-file", str(n)]
    faults: dict[str, Any] = {}
    stop = str(n * 5 // 8)
    with tempfile.TemporaryDirectory() as directory:
        faults["killed"] = execute([*base, "session-a", directory, stop])
        faults["replayed_in_other_session"] = execute([*base, "session-b", directory])
        faults["resumed"] = execute([*base, "session-a", directory])
        witness = Path(directory) / "witness.bin"
        original = witness.read_bytes()
        witness.write_bytes(original[:8] + bytes([original[8] ^ 1]) + original[9:])
        faults["corrupted"] = execute([*base, "session-a", directory])
        witness.write_bytes(original[:-3])
        faults["truncated"] = execute([*base, "session-a", directory])
    with tempfile.TemporaryDirectory() as directory:
        faults["killed_without_checkpoint"] = execute(
            [str(tool), "chain", "ram", str(n), "session-a", directory, stop]
        )
        faults["restarted_from_zero"] = execute(
            [str(tool), "chain", "ram", str(n), "session-a", directory]
        )
    return {"cases": cases, "faults": faults, "fault_n": n}


def analyze_memory(measured: dict[str, Any]) -> dict[str, Any]:
    output = []
    statements: dict[int, set[str]] = {}
    for case in measured["cases"]:
        reports = [r["report"] for r in case["runs"]]
        require(all(r["outcome"] == "completed" for r in case["runs"]), "memory-case-failed")
        n = case["n"]
        for report in reports:
            require(report["wrong_statement_rejected"] is True, "memory-negative")
            statements.setdefault(n, set()).add(report["statement_sha256"])
            require(
                report["generated_words"] == n * (2 if case["strategy"] == "recompute" else 1),
                "recomputation-count",
            )
        output.append(
            {
                "n": n,
                "strategy": case["strategy"],
                "prove_seconds": median(reports, "prove_seconds"),
                "verify_seconds": median(reports, "verify_seconds"),
                "setup_seconds": median(reports, "setup_seconds"),
                "peak_rss_after": {
                    phase: median(reports, "peak_rss_bytes", phase)
                    for phase in ("evaluated", "setup", "proved")
                },
                "disk_bytes_peak": reports[0]["disk_bytes_peak"],
                "file_bytes_read": reports[0]["file_bytes_read"],
                "file_bytes_written": reports[0]["file_bytes_written"],
                "generated_words": reports[0]["generated_words"],
            }
        )
    require(all(len(group) == 1 for group in statements.values()), "strategy-changed-statement")
    faults = measured["faults"]
    refused = {
        "replayed_in_other_session": "checkpoint-replay",
        "corrupted": "external-witness-changed",
        "truncated": "external-witness-truncated",
    }
    for name, reason in refused.items():
        require(faults[name]["report"] == {"refused": reason}, f"fault-{name}")
    for name in ("killed", "killed_without_checkpoint"):
        require(faults[name]["exit_code"] < 0 and faults[name]["report"] is None, f"fault-{name}")
    n = measured["fault_n"]
    resumed, restarted = faults["resumed"]["report"], faults["restarted_from_zero"]["report"]
    require(
        {resumed["statement_sha256"], restarted["statement_sha256"]} == statements[n],
        "resume-changed-statement",
    )
    require(
        resumed["resumed_from"] == n // 2 and resumed["generated_words"] == n // 2,
        "resume-position",
    )
    return {
        "cases": output,
        "faults": {
            **refused,
            "killed_at_word": n * 5 // 8,
            "resumed_from_word": resumed["resumed_from"],
            "words_regenerated": {
                "with_checkpoint": resumed["generated_words"],
                "without_checkpoint": restarted["generated_words"],
            },
        },
    }


def precision(tool: Path, repetitions: int) -> list[dict[str, Any]]:
    return [execute([str(tool), "precision"]) for _ in range(repetitions)]


def analyze_precision(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for index in range(6):
        rows = [run["report"][index] for run in runs]
        scale = rows[0]["scale"]
        reference = refine(scale)
        first, last = reference["trace"][0], reference["trace"][-1]
        for row in rows:
            require(row["output"] == first["fixed_encoded_parameters"], "precision-reference")
            require(row["wrong_output_rejected"] is True, "precision-negative")
        output.append(
            {
                "scale": scale,
                "constraints_per_step": rows[0]["constraints"],
                "prove_seconds": median(rows, "prove_seconds"),
                "verify_seconds": median(rows, "verify_seconds"),
                "parameter_error_after_24_steps": float(Fraction(last["parameter_linf_error"])),
                "derived_error_bound_after_24_steps": float(
                    Fraction(last["derived_parameter_bound"])
                ),
                "objective_gap_after_24_steps": float(Fraction(last["absolute_objective_gap"])),
            }
        )
    return output


def analyze(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "round": analyze_rounds(raw["round"]),
        "memory": analyze_memory(raw["memory"]),
        "precision": analyze_precision(raw["precision"]),
    }


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    release = ROOT / "target/release"
    parser.add_argument("--demo", type=Path, default=release / "fzkml-aggregate-demo")
    parser.add_argument("--scaling", type=Path, default=release / "fzkml-scaling")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    tools = {k: getattr(options, k).resolve() for k in ("demo", "scaling")}
    profile: dict[str, Any] = QUICK if options.quick else FULL
    dirty = bool(git("status", "--porcelain"))
    count = profile["repetitions"]
    raw = {
        "round": rounds(tools["demo"], count),
        "memory": memory(tools["scaling"], profile["memory_n"], count),
        "precision": precision(tools["scaling"], count),
    }
    cpu = [
        line.split(":", 1)[1].strip()
        for line in Path("/proc/cpuinfo").read_text().splitlines()
        if line.startswith("model name")
    ]
    report = {
        "version": VERSION,
        "profile": profile,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": dirty,
        "approved": False,
        "environment": {
            "cpu": cpu[0] if cpu else platform.machine(),
            "logical_cpus": os.cpu_count(),
            "os": platform.platform(),
            "python": platform.python_version(),
            "binaries_sha256": {name: sha(path) for name, path in tools.items()},
        },
        "not_run": {
            "gpu": "No accelerator on this host.",
            "recursive_proof": "No recursion-capable backend is admitted.",
            "network_transfer": "Bytes are logical application messages in one process.",
        },
        "analysis": analyze(raw),
        "raw": raw,
    }
    text = json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n"
    if options.output:
        options.output.write_text(text)
    print(json.dumps(report["analysis"], indent=1))


if __name__ == "__main__":
    main()
