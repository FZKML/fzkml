"""Run the bounded M5 proofs and references and record them with provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cases  # noqa: E402
import workloads  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments/m5"
COMMAND = (
    "cargo build --release --locked -p fzkml-core --bin fzkml-m5-proof && "
    "uv run --locked python experiments/m5/run.py --output RUN.json"
)
SOURCES = (
    "crates/fzkml-core/src/bin/fzkml-m5-proof.rs",
    "crates/fzkml-core/src/model_workloads.rs",
    "crates/fzkml-core/src/proof.rs",
    "experiments/m5/cases.py",
    "experiments/m5/contract-v1.json",
    "experiments/m5/run.py",
    "experiments/m5/run-v1.schema.json",
    "experiments/m5/workloads.py",
    "Cargo.lock",
    "uv.lock",
)
# Host timings change between runs, so --check does not compare them.
TIMINGS = {"cpu_time_ns", "host_cpu_tokens_per_second", "actual_host_cpu_ns"}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text(*command: str) -> str:
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def stable(value: Any) -> Any:
    """JSON form of a reference observation without its host timings."""
    if isinstance(value, dict):
        return {str(k): stable(v) for k, v in value.items() if k not in TIMINGS}
    return [stable(v) for v in value] if isinstance(value, (list, tuple)) else value


def native_step_seconds() -> float:
    values = cases.TRAIN["train-clean-label"]
    start = time.perf_counter()
    for _ in range(10_000):
        cases.train(values)
    return (time.perf_counter() - start) / 10_000


def attempt(binary: Path, timeout: int) -> dict[str, Any]:
    """One process. A failure is a result row, never a dropped repetition."""
    start = time.perf_counter()
    process = subprocess.Popen(
        [str(binary)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    )
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return {"outcome": "timeout", "wall_seconds": time.perf_counter() - start}
    wall = time.perf_counter() - start
    if process.returncode:
        return {"outcome": "failed", "exit_code": process.returncode, "wall_seconds": wall}
    return {"outcome": "completed", "wall_seconds": wall, **json.loads(output)}


def check_proofs(run: dict[str, Any], relation_source: str) -> None:
    if run["relation_source_sha256"] != relation_source:
        raise ValueError("binary-built-from-other-relation-source")
    seen = {
        relation["relation"]: {case["id"]: case["output"] for case in relation["cases"]}
        for relation in run["relations"]
    }
    if seen != cases.expected():
        raise ValueError("proof-and-reference-outputs-differ")
    required = {"output", "commitment", "malformed-proof", "truncated-proof", "other-key"}
    for relation in run["relations"]:
        for index, case in enumerate(relation["cases"]):
            if set(case["rejected"]) != required | ({"other-case-proof"} if index else set()):
                raise ValueError("missing-substitution-check")


def cpu() -> str:
    info = Path("/proc/cpuinfo")
    if info.is_file():
        for line in info.read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def record(binary: Path, repetitions: int, timeout: int) -> dict[str, Any]:
    contract = json.loads((HERE / "contract-v1.json").read_bytes())
    return {
        "version": "fzkml-m5-run-3",
        "claims": sorted({"FZK-R025", *(row["claim"] for row in contract["scope"].values())}),
        "source_head": text("git", "rev-parse", "HEAD"),
        "source_dirty": bool(text("git", "status", "--porcelain")),
        "source_files": {name: digest(ROOT / name) for name in SOURCES},
        "dataset_provenance": contract["provenance"],
        "scope": contract["scope"],
        "reproduce": COMMAND,
        "environment": {
            "os": platform.platform(),
            "cpu": cpu(),
            "logical_cpus": os.cpu_count(),
            "rustc": text("rustc", "--version"),
            "python": platform.python_version(),
            "binary_sha256": digest(binary),
        },
        "proof_mode": "genuine-groth16-bn254-local-setup",
        "attempts": [attempt(binary, timeout) for _ in range(repetitions)],
        "native_train_step_seconds": native_step_seconds(),
        "observations": stable(workloads.observations()),
        "harmful_updates": cases.harmful(),
        "participation": cases.participation(),
        "excluded": [
            "Compilation and process start are outside the per-phase times.",
            "Protected aggregation, distributed proving, network, GPU and energy were not run.",
            "Setup is a local single-process setup, not a ceremony.",
            "Witnesses, blindings and keys are never written.",
        ],
        "approved": False,
    }


def validate(report: dict[str, Any], *, current_tree: bool = True) -> None:
    """Without current_tree, check a historical run against the source it recorded."""
    Draft202012Validator(json.loads((HERE / "run-v1.schema.json").read_bytes())).validate(report)
    if current_tree and report["source_files"] != {name: digest(ROOT / name) for name in SOURCES}:
        raise ValueError("run-source-digest-differs")
    if report["scope"] != json.loads((HERE / "contract-v1.json").read_bytes())["scope"]:
        raise ValueError("scope-differs-from-contract")
    if stable(report["observations"]) != stable(workloads.observations()):
        raise ValueError("reference-observations-differ")
    if report["harmful_updates"] != cases.harmful():
        raise ValueError("harmful-update-report-differs")
    if report["participation"] != cases.participation():
        raise ValueError("participation-report-differs")
    completed = [run for run in report["attempts"] if run["outcome"] == "completed"]
    if not completed:
        raise ValueError("no-completed-proof-run")
    for run in completed:
        check_proofs(run, report["source_files"]["crates/fzkml-core/src/model_workloads.rs"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/release/fzkml-m5-proof")
    parser.add_argument("--repetitions", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", type=Path, help="recheck a stored run; generates no proof")
    args = parser.parse_args()
    if args.check:
        validate(json.loads(args.check.read_bytes()))
        return
    report = record(args.binary.resolve(), args.repetitions, args.timeout)
    content = json.dumps(report, indent=1, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(content)
    else:
        print(content, end="")
    # The record is written first, so a failed run is retained as well as reported.
    validate(json.loads(content))


if __name__ == "__main__":
    main()
