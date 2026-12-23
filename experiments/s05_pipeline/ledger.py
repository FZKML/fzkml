"""One cost ledger for the protected round, with every cost counted once (#63, #84).

It times operator setup and key generation here, and takes the other stages from the
retained runs of this experiment and of `s05_performance`. A stage nested in another names
it in `within` and is left out of the totals. A value nobody measured is null, with a reason.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments/s05_pipeline"
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from measure_round_cost import host, sha256_file, text, timed  # noqa: E402

from experiments.s05_pipeline.run import phase, require  # noqa: E402

VERSION = "fzkml-s05-cost-ledger-1"
INPUTS = {
    "round": "experiments/s05_pipeline/observed-v1.json",
    "one_process": "experiments/s05_performance/observed-v1.json",
}
REPETITIONS = 5
PROOF_BYTES = 128  # Compressed Groth16 over BN254; asserted by aggregation/admission_tests.rs.
COSTS = (
    "wall_seconds",
    "cpu_seconds",
    "peak_rss_bytes",
    "proof_bytes",
    "communication_bytes",
    "disk_bytes",
)
NOT_SEPARATE = "Not separated inside the role process. The round row holds its CPU and memory."


def operator_steps(tool: Path, repetitions: int = REPETITIONS) -> dict[str, list[dict[str, Any]]]:
    """Cold operator setup, and one role key on its own, each in a fresh process."""
    rows: dict[str, list[dict[str, Any]]] = {"cold_setup": [], "key_generation": []}
    for _ in range(repetitions):
        with tempfile.TemporaryDirectory() as directory:
            setup, key = Path(directory) / "setup", Path(directory) / "key"
            for name, command, output in (
                ("cold_setup", ["setup", "--setup", str(setup)], setup),
                ("key_generation", ["keygen", "--role", "client-1", "--out", str(key)], key),
            ):
                code, usage = timed([str(tool), *command])
                files = [output] if output.is_file() else sorted(output.rglob("*"))
                rows[name].append(
                    {
                        "exit_code": code,
                        "wall_seconds": usage["wall_seconds"],
                        "cpu_seconds": usage["user_seconds"] + usage["system_seconds"],
                        "peak_rss_bytes": usage["peak_rss_bytes"],
                        "disk_bytes": sum(f.stat().st_size for f in files if f.is_file()),
                    }
                )
    return rows


def stage(within: str | None, basis: str, note: str, **costs: float | None) -> dict[str, Any]:
    require(set(costs) <= set(COSTS), "unknown-cost")
    return {"within": within, "basis": basis, "note": note, **{k: costs.get(k) for k in COSTS}}


def build(steps: dict[str, Any], runs: dict[str, Any]) -> dict[str, Any]:
    clean, crashed = runs["round"]["raw"]["clean"], runs["round"]["raw"]["crashed"]
    outcomes = runs["round"]["analysis"]["outcomes"]
    single = runs["one_process"]["analysis"]["round"]

    def mid(value: Any, rows: list[dict[str, Any]] = clean) -> float:
        return float(median(value(row) for row in rows))

    def step(name: str, key: str) -> float:
        return float(median(row[key] for row in steps[name]))

    checks = [v for row in clean for v in row["verifier"]]
    one = "one process, retained s05_performance run"
    real = "role processes, median of clean rounds"
    stages = {
        "cold_setup": stage(
            None,
            "fresh process",
            "Proving parameters, every role key and enrollment. Local test setup.",
            **{key: step("cold_setup", key) for key in steps["cold_setup"][0] if key in COSTS},
        ),
        "key_generation": stage(
            "cold_setup",
            "fresh process",
            "One role signing key alone, process start included.",
            **{
                key: step("key_generation", key)
                for key in steps["key_generation"][0]
                if key in COSTS
            },
        ),
        "round": stage(
            None,
            real,
            "Elapsed time of the round, CPU of all its role processes, largest single process.",
            wall_seconds=mid(lambda r: r["round_seconds"]),
            cpu_seconds=mid(lambda r: sum(p["cpu_seconds"] for p in r["processes"])),
            peak_rss_bytes=mid(lambda r: 1024 * max(p["peak_rss_kb"] for p in r["processes"])),
            proof_bytes=3 * PROOF_BYTES,
            communication_bytes=mid(lambda r: r["socket_bytes"]),
            disk_bytes=mid(lambda r: r["ledger_bytes"]),
        ),
        "load_proving_key": stage(
            "round",
            real,
            f"Three clients and three recipients. {NOT_SEPARATE}",
            wall_seconds=mid(lambda r: phase(r, "load-parameters")),
        ),
        "training": stage(
            "proof_generation",
            one,
            "The public reference calculation of all three updates. The clients' own step is "
            "inside proof generation and is not timed apart.",
            wall_seconds=single["phase_seconds"]["train"],
        ),
        "conversion": stage(
            "round",
            "not measured",
            "The fixture's inputs are already fixed-point integers. scripts/profile_language.py "
            "times float conversion for another relation and needs the locked ml group.",
        ),
        "witness_construction": stage(
            "proof_generation",
            one,
            "Private inputs and blinding for three clients. Circuit witness synthesis is inside "
            "proof generation.",
            wall_seconds=single["phase_seconds"]["witness"],
        ),
        "proof_generation": stage(
            "round",
            real,
            "Three proofs. A client refused for an expired enrollment reuses its proof on retry. "
            f"{NOT_SEPARATE}",
            wall_seconds=mid(lambda r: phase(r, "prove")),
            proof_bytes=3 * PROOF_BYTES,
        ),
        "network_transfer": stage(
            "round",
            real,
            "Bytes sent on local sockets. No link was used, so there is no time.",
            communication_bytes=mid(lambda r: r["socket_bytes"]),
        ),
        "recipient_persistence": stage(
            "round",
            real,
            f"Open, verify the proof and commit nine packets at three recipients. {NOT_SEPARATE}",
            wall_seconds=mid(lambda r: phase(r, "packet-receive")),
        ),
        "authority_operations": stage(
            "round",
            real,
            "Open the ledger, then reserve to durable release, waiting for shares included.",
            wall_seconds=mid(
                lambda r: phase(r, "open-and-republish") + phase(r, "reserve-to-finish")
            ),
            disk_bytes=mid(lambda r: r["ledger_bytes"]),
        ),
        "publication": stage(
            "round",
            real,
            "Durable release to published receipt.",
            wall_seconds=mid(lambda r: phase(r, "finish-to-publish")),
            disk_bytes=mid(lambda r: r["receipt_bytes"]),
        ),
        "verification": stage(
            None,
            "fresh process",
            "One receipt check by an outside verifier.",
            wall_seconds=float(median(v["wall_seconds"] for v in checks)),
            cpu_seconds=float(median(v["user_seconds"] + v["system_seconds"] for v in checks)),
            peak_rss_bytes=float(median(v["peak_rss_bytes"] for v in checks)),
        ),
        "backup_restore": stage(
            None,
            real,
            "Restore the ledger from a backup. CPU and memory belong to the demo process.",
            wall_seconds=mid(lambda r: r["restore_seconds"]),
            disk_bytes=mid(lambda r: r["backup_bytes"]),
        ),
        "crash_recovery": stage(
            None,
            "role processes, median of crashed rounds",
            "Only when the authority dies after the durable release: both ledger openings and "
            "the republication. Not part of the total.",
            wall_seconds=mid(lambda r: phase(r, "open-and-republish"), crashed),
        ),
    }
    roots = [n for n, s in stages.items() if s["within"] is None and n != "crash_recovery"]
    return {
        "reading": "Times of stages within the round are summed over roles that run at the same "
        "time, so they can exceed its elapsed time. Only the stages in total_counts are added.",
        "stages": stages,
        "total_counts": roots,
        "total": {
            "wall_seconds": sum(stages[n]["wall_seconds"] for n in roots),
            # Restore reports no CPU of its own, so this is a lower bound.
            "cpu_seconds_at_least": sum(stages[n]["cpu_seconds"] or 0 for n in roots),
            "largest_process_rss_bytes": max(stages[n]["peak_rss_bytes"] or 0 for n in roots),
        },
        "failures": {
            **outcomes,
            "refused_attempts_in_each_round": 1,
            "crashed_and_recovered": len(crashed),
        },
    }


def check(result: dict[str, Any], runs: dict[str, Any], steps: dict[str, Any]) -> None:
    """Refuse a ledger that counts a cost twice, drops a failure or hides a gap."""
    stages = result["stages"]
    for name, row in stages.items():
        parent = row["within"]
        require(parent is None or parent in stages and parent != name, f"unknown-parent: {name}")
        require(parent is None or name not in result["total_counts"], f"counted-twice: {name}")
        if all(row[key] is None for key in COSTS):
            require(row["basis"] == "not measured", f"unexplained-gap: {name}")
        nested = [s for s in stages.values() if s["within"] == name]
        if parent is not None:
            continue
        for key in ("cpu_seconds", "peak_rss_bytes"):
            inner = [s[key] for s in nested if s[key] is not None]
            require(not inner or max(inner) <= row[key], f"child-exceeds-parent: {name}")
    for row in runs["round"]["raw"]["clean"]:
        # Roles overlap in time, so phases are compared with each role's own lifetime.
        for role in {p["role"] for p in row["processes"]}:
            phases = sum(v for k, v in row["phase_seconds"].items() if k.startswith(role + ":"))
            alive = sum(p["wall_seconds"] for p in row["processes"] if p["role"] == role)
            require(phases <= alive, f"phases-exceed-lifetime: {role}")
    require(all(r["exit_code"] == 0 for rows in steps.values() for r in rows), "setup-failed")
    require(result == build(steps, runs), "ledger-differs-from-its-runs")


def load() -> dict[str, Any]:
    return {name: json.loads((ROOT / path).read_bytes()) for name, path in INPUTS.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "target/release/fzkml-run")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    dirty = bool(text(["git", "-C", str(ROOT), "status", "--porcelain"]))
    runs, steps = load(), operator_steps(options.run.resolve())
    result = build(steps, runs)
    check(result, runs, steps)
    report = {
        "version": VERSION,
        "claims": ["FZK-R035", "FZK-R046"],
        "approved": False,
        "source_head": text(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        "source_dirty": dirty,
        "host": host(),
        "binary": sha256_file(options.run.resolve()),
        "inputs": {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in INPUTS.values()
        },
        "operator_steps": steps,
        "ledger": result,
    }
    if options.output:
        options.output.write_text(json.dumps(report, sort_keys=True, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
