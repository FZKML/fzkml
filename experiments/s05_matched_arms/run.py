"""Matched local, federated and protected-with-proof arms on the CI-24 workload (#119, #106)."""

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
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from fzkml_ci.evidence_gates import numeric_trace  # noqa: E402
from fzkml_models.matched_outcomes import evaluate  # noqa: E402

PLAN = HERE / "plan-v1.json"
SOURCES = (
    "crates/fzkml-core/src/aggregation/crypto.rs",
    "crates/fzkml-core/src/aggregation/durable.rs",
    "crates/fzkml-core/src/aggregation/mod.rs",
    "crates/fzkml-core/src/aggregation/roles.rs",
    "crates/fzkml-core/src/bin/fzkml-matched-arms.rs",
    "experiments/s05_matched_arms/plan-v1.json",
    "experiments/s05_matched_arms/run.py",
    "src/fzkml_ci/evidence_gates.py",
    "src/fzkml_models/matched_outcomes.py",
    "Cargo.lock",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load() -> tuple[dict[str, Any], dict[str, Any]]:
    plan = json.loads(PLAN.read_bytes())
    if sha(ROOT / plan["fixture"]) != plan["fixture_sha256"]:
        raise ValueError("fixture-digest-mismatch")
    return plan, json.loads((ROOT / plan["fixture"]).read_bytes())["outcomes"]


def records(config: dict[str, Any], seed: int, bad: bool = False) -> list[list[int]]:
    """The records of the CI-24 batch, read from its own encoding."""
    batch, _, _ = numeric_trace(seed, config, bad)
    rows = [batch[24 + 20 * i : 40 + 20 * i] for i in range(3)]
    return [[int.from_bytes(r[k : k + 8], "little", signed=True) for k in (0, 8)] for r in rows]


def nearest_even(n: int, d: int) -> int:
    return round(Fraction(n, d))


def local_step(w: int, x: int, y: int) -> int:
    return w - nearest_even(nearest_even((nearest_even(w * x, 16) - y) * x, 16), 4)


def reference(config: dict[str, Any], rows: list[list[int]], rounds: int) -> dict[str, list[int]]:
    counts = config["counts"]
    local = federated = config["initial_w"]
    history: dict[str, list[int]] = {"L": [], "F": []}
    for _ in range(rounds):
        local = local_step(local, *rows[0])
        total = sum(n * local_step(federated, *row) for n, row in zip(counts, rows, strict=True))
        federated = nearest_even(total, sum(counts))
        history["L"].append(local)
        history["F"].append(federated)
    return history


def groups(config: dict[str, Any], model: int) -> dict[str, int]:
    result = evaluate(model, config["heldout"])
    return {"A": result["A"]["absolute_error"], "B": result["B"]["absolute_error"]}


def first_useful(config: dict[str, Any], models: list[int], limit: int) -> int | None:
    """Index of the first model that meets the useful quality, or None if censored."""
    for index, model in enumerate(models):
        if max(groups(config, model).values()) <= limit:
            return index
    return None


def protected(binary: Path, attempts: list[dict[str, Any]], counts: list[int]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="fzkml-matched-") as directory:
        done = subprocess.run(
            [str(binary), directory],
            input=json.dumps({"counts": counts, "attempts": attempts}),
            capture_output=True,
            text=True,
            timeout=600,
            check=True,
        )
    report: dict[str, Any] = json.loads(done.stdout)
    return report


def native_attempts(
    plan: dict[str, Any], config: dict[str, Any], seeds: list[int], rounds: int
) -> list[dict[str, Any]]:
    def attempt(seed: int, bad: bool, missing: int | None, length: int) -> dict[str, Any]:
        return {
            "seed": seed,
            "initial_w": config["initial_w"],
            "rounds": [records(config, seed, bad)] * length,
            "client_missing_in_round": missing,
        }

    return [
        *(attempt(seed, False, None, rounds) for seed in seeds),
        attempt(seeds[0], True, None, 2),
        attempt(seeds[0], False, 1, 2),
    ]


def analyze(
    plan: dict[str, Any],
    config: dict[str, Any],
    seeds: list[int],
    rounds: int,
    native: dict[str, Any],
) -> dict[str, Any]:
    """Recompute every model outside Rust, then compare. Raises on any mismatch."""
    *main, harmful, missing = native["attempts"]
    if native["proof_mode"] != "genuine-groth16-local-setup":
        raise ValueError("proof-mode")
    if [a["seed"] for a in main] != seeds:
        raise ValueError("missing-or-extra-seed")
    limit = plan["useful_quality"]
    rows = []
    for seed, attempt in zip(seeds, main, strict=True):
        expected = reference(config, records(config, seed), rounds)
        models = [r["model"] for r in attempt["rounds"]]
        if attempt["status"] != "completed" or models != expected["F"]:
            raise ValueError("protected-arm-differs-from-federated-arm")
        reached = first_useful(config, models, limit)
        local = first_useful(config, expected["L"], limit)
        rows.append(
            {
                "seed": seed,
                "models": {"L": expected["L"], "F": expected["F"], "Z": models},
                "final_group_error": {
                    "L": groups(config, expected["L"][-1]),
                    "F": groups(config, expected["F"][-1]),
                    "Z": groups(config, models[-1]),
                },
                "rounds_to_useful": {
                    "L": None if local is None else local + 1,
                    "F": None if reached is None else reached + 1,
                    "Z": None if reached is None else reached + 1,
                },
                "seconds_to_certified_useful": None
                if reached is None
                else attempt["rounds"][reached]["released_at_seconds"],
                "censored_at_seconds": attempt["rounds"][-1]["released_at_seconds"]
                if reached is None
                else None,
                "application_bytes": sum(r["application_bytes"] for r in attempt["rounds"]),
            }
        )
    bad = reference(config, records(config, seeds[0], True), 2)["F"]
    if harmful["status"] != "completed" or [r["model"] for r in harmful["rounds"]] != bad:
        raise ValueError("harmful-control")
    if (missing["status"], len(missing["rounds"])) != ("incomplete", 1):
        raise ValueError("missing-client-control")
    clean = rows[0]["models"]["F"]
    proofs = [s for a in main for r in a["rounds"] for s in r["prove_seconds"]]
    times = [r["seconds_to_certified_useful"] for r in rows]
    observed = [t for t in times if t is not None]
    return {
        "seeds": rows,
        "attempts_planned": len(seeds) + 2,
        "useful_seeds": {
            arm: sum(r["rounds_to_useful"][arm] is not None for r in rows)
            for arm in ("L", "F", "Z")
        },
        "seconds_to_certified_useful": {
            "reached": len(observed),
            "censored": len(times) - len(observed),
            "median_of_reached": statistics.median(observed) if observed else None,
            "range_of_reached": [min(observed), max(observed)] if observed else None,
        },
        "prove_seconds": {
            "proofs": len(proofs),
            "median": statistics.median(proofs),
            "range": [min(proofs), max(proofs)],
        },
        "harmful_label": {
            "all_proofs_valid": True,
            "models_clean_then_harmful": [clean[:2], bad],
            "group_error_clean": groups(config, clean[1]),
            "group_error_harmful": groups(config, bad[1]),
        },
        "missing_client": {
            "status": missing["status"],
            "reason": missing["reason"],
            "released_rounds": len(missing["rounds"]),
            "seconds_lost": missing["unreleased_seconds"],
        },
    }


def text(*command: str) -> str:
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def cpu() -> str:
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.machine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/release/fzkml-matched-arms")
    parser.add_argument("--quick", action="store_true", help="two seeds and two rounds, for CI")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    plan, config = load()
    seeds, rounds = (plan["seeds"][:2], 2) if args.quick else (plan["seeds"], plan["rounds"])
    binary = args.binary.resolve()
    native = protected(binary, native_attempts(plan, config, seeds, rounds), config["counts"])
    report = {
        "version": "s05-matched-arms-1",
        "claims": plan["claims"],
        "profile": "quick" if args.quick else "planned",
        "plan_sha256": sha(PLAN),
        "source_head": text("git", "rev-parse", "HEAD"),
        "source_dirty": bool(text("git", "status", "--porcelain")),
        "source_files": {name: sha(ROOT / name) for name in SOURCES},
        "environment": {
            "os": platform.platform(),
            "cpu": cpu(),
            "logical_cpus": os.cpu_count(),
            "rustc": text("rustc", "--version"),
            "python": platform.python_version(),
            "binary_sha256": sha(binary),
        },
        "arms_not_run": {"P": plan["arms"]["P"]},
        "physical_processes": 1,
        "simulated_clients": 3,
        "native": native,
        "analysis": analyze(plan, config, seeds, rounds, native),
        "approved": False,
    }
    content = json.dumps(report, indent=1, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(content)
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
