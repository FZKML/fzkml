"""Compare proof systems on one relation and one exact kernel change (#64, #65)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "s05_performance_run", ROOT / "experiments/s05_performance/run.py"
)
assert SPEC and SPEC.loader
BASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BASE)
PHASES, amdahl, execute = BASE.PHASES, BASE.amdahl, BASE.execute
median, require = BASE.median, BASE.require

VERSION = "fzkml-s05-backends-1"
BACKENDS = ("groth16-ark-0.5", "groth16-ark-0.3", "gm17-ark-0.3", "marlin-ark-0.3")
PROFILE = {"repetitions": 3, "backend_n": [62, 254, 1022, 4094], "kernel_n": 16382}
ACCELERATED = ("setup", "prove", "verify")


def rounds(tools: dict[str, Path], repetitions: int) -> dict[str, list[dict[str, Any]]]:
    """The project's unmodified three-client protected round under both builds."""
    runs: dict[str, list[dict[str, Any]]] = {"serial": [], "parallel": []}
    for _ in range(repetitions):
        for build, rows in runs.items():
            with tempfile.TemporaryDirectory() as directory:
                row = execute([str(tools[build]), "round", str(Path(directory) / "ledger.sqlite")])
            require(row["outcome"] == "completed", "round-failed")
            report = row["report"].pop("report")
            require(report["reference_match"] is True, "round-reference")
            row["report"] |= {k: report[k] for k in ("seconds", "application_bytes")}
            rows.append(row)
    return runs


def analyze_rounds(measured: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    require(all(measured[b] for b in ("serial", "parallel")), "round-missing")
    for build, rows in measured.items():
        require(
            all(r["report"]["parallel_feature"] is (build == "parallel") for r in rows),
            "round-build-identity",
        )
    phase = {
        build: {name: median(rows, "report", "seconds", name) for name in PHASES}
        for build, rows in measured.items()
    }
    wall = {build: median(rows, "wall_seconds") for build, rows in measured.items()}
    before = sum(phase["serial"][name] for name in ACCELERATED)
    after = sum(phase["parallel"][name] for name in ACCELERATED)
    share = Fraction(before / wall["serial"]).limit_denominator(10**6)
    gain = Fraction(before / after).limit_denominator(10**6)
    return {
        "phase_seconds": phase,
        "wall_seconds": wall,
        "cpu_seconds": {b: median(r, "cpu_seconds") for b, r in measured.items()},
        "peak_rss_bytes": {b: median(r, "peak_rss_bytes") for b, r in measured.items()},
        "application_bytes": {
            b: [r["report"]["application_bytes"] for r in rows] for b, rows in measured.items()
        },
        "amdahl": {
            "accelerated_phases": list(ACCELERATED),
            "accelerated_share_of_serial_wall": float(share),
            "acceleration_of_that_share": float(gain),
            "predicted_speedup": float(amdahl(share, gain)),
            "observed_speedup": wall["serial"] / wall["parallel"],
        },
    }


def backends(tool: Path, sizes: list[int], repetitions: int) -> list[dict[str, Any]]:
    rows = []
    for n in sizes:
        for backend in BACKENDS:
            runs = [execute([str(tool), backend, str(n)]) for _ in range(repetitions)]
            rows.append({"backend": backend, "n": n, "runs": runs})
    return rows


def analyze_backends(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    statements: dict[int, set[str]] = {}
    output = []
    for row in rows:
        reports = [r["report"] for r in row["runs"]]
        for run, report in zip(row["runs"], reports, strict=True):
            require(run["outcome"] == "completed", "backend-failed")
            require(
                (report["backend"], report["n"]) == (row["backend"], row["n"]), "backend-identity"
            )
            require(
                {report["wrong_statement"], report["wrong_witness"]}
                <= {"rejected-by-verifier", "refused-by-prover"},
                "backend-negative",
            )
            statements.setdefault(row["n"], set()).add(report["statement_sha256"])
        fields = ("circuit_setup_seconds", "prove_seconds", "verify_seconds", "proof_bytes")
        output.append(
            {"backend": row["backend"], "n": row["n"]}
            | {field: median(reports, field) for field in fields}
            | {
                "universal_setup_seconds": median(reports, "universal_setup_seconds")
                if row["backend"].startswith("marlin")
                else None,
                "verifying_key_bytes": reports[0]["verifying_key_bytes"],
                "peak_rss_bytes": median(row["runs"], "peak_rss_bytes"),
            }
        )
    require(all(len(group) == 1 for group in statements.values()), "backend-relation-differs")
    return output


def kernels(tools: dict[str, Path], n: int, repetitions: int) -> dict[str, Any]:
    command = [BACKENDS[0], str(n)]
    return {
        build: [execute([str(tools[build]), *command]) for _ in range(repetitions)]
        for build in ("serial", "parallel")
    }


def analyze_kernels(measured: dict[str, Any]) -> dict[str, Any]:
    digests = {tuple(r["report"]["transcript_sha256"]) for rows in measured.values() for r in rows}
    require(len(digests) == 1, "parallel-kernel-changed-key-or-proof")
    for build, rows in measured.items():
        require(
            all(r["report"]["parallel_feature"] is (build == "parallel") for r in rows),
            "kernel-build-identity",
        )
    result: dict[str, Any] = {"identical_key_and_proof_bytes": True}
    for field in ("circuit_setup_seconds", "prove_seconds", "verify_seconds"):
        pair = {build: median(rows, "report", field) for build, rows in measured.items()}
        result[field] = pair | {"speedup": pair["serial"] / pair["parallel"]}
    for field in ("cpu_seconds", "peak_rss_bytes"):
        result[field] = {build: median(rows, field) for build, rows in measured.items()}
    return result


def analyze(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "backends": analyze_backends(raw["backends"]),
        "kernels": analyze_kernels(raw["kernels"]),
        "round": analyze_rounds(raw["round"]),
    }


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", type=Path, required=True)
    parser.add_argument("--parallel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    tools = {k: getattr(options, k).resolve() for k in ("serial", "parallel")}
    dirty = bool(git("status", "--porcelain"))
    count: Any = PROFILE["repetitions"]
    sizes: Any = PROFILE["backend_n"]
    largest: Any = PROFILE["kernel_n"]
    raw = {
        "round": rounds(tools, count),
        "kernels": kernels(tools, largest, count),
        "backends": backends(tools["serial"], sizes, count),
    }
    cpu = [
        line.split(":", 1)[1].strip()
        for line in Path("/proc/cpuinfo").read_text().splitlines()
        if line.startswith("model name")
    ]
    report = {
        "version": VERSION,
        "profile": PROFILE,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": dirty,
        "approved": False,
        "environment": {
            "cpu": cpu[0] if cpu else platform.machine(),
            "logical_cpus": os.cpu_count(),
            "os": platform.platform(),
            "binaries_sha256": {
                name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in tools.items()
            },
        },
        "not_run": {
            "gpu": "No accelerator on this host.",
            "recursion": "No recursion-capable backend was compared.",
            "attestation": "No attested-execution hardware on this host.",
        },
        "analysis": analyze(raw),
        "raw": raw,
    }
    options.output.write_text(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    print(json.dumps(report["analysis"], indent=1))


if __name__ == "__main__":
    main()
