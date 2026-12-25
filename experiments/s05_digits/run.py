"""Matched public-data run of the tiny ReLU classifier (#90). See plan-v1.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import random
import statistics
import subprocess
import sys
import time
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from experiments.m5.cases import score, train  # noqa: E402

PLAN = HERE / "plan-v1.json"
VERSION = "fzkml-s05-digits-1"
CENTRE = (27, 28, 35, 36)
FEATURES = (-2, -1, 0, 1, 2)
LABELS = {0: -1, 1: 1}
T_95 = 2.2621571627409915  # Student t, nine degrees of freedom.
SOURCES = (
    "Cargo.lock",
    "crates/fzkml-core/src/bin/fzkml-m5-trace.rs",
    "crates/fzkml-core/src/model_workloads.rs",
    "experiments/m5/cases.py",
    "experiments/s05_digits/plan-v1.json",
    "experiments/s05_digits/run.py",
)
Row = tuple[tuple[int, ...], int]
Counts = dict[str, list[int]]


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path, rows: int) -> list[Row]:
    """The rows of digits 0 and 1, after checking the whole file."""
    result = []
    lines = path.read_text(encoding="ascii").split()
    require(len(lines) == rows, "row-count")
    for line in lines:
        *pixels, digit = (int(v) for v in line.split(","))
        require(len(pixels) == 64 and 0 <= digit <= 9, "row-shape")
        require(all(0 <= p <= 16 for p in pixels), "pixel-range")
        if digit in LABELS:
            result.append((tuple(pixels), LABELS[digit]))
    return result


def feature(pixels: Sequence[int]) -> int:
    return round(Fraction(sum(pixels[i] for i in CENTRE), 16)) - 2


def count(rows: list[Row]) -> Counts:
    """How many rows have each feature, by label. Every small-network arm depends only on this."""
    table = {str(label): [0] * len(FEATURES) for label in (-1, 1)}
    for pixels, label in rows:
        table[str(label)][FEATURES.index(feature(pixels))] += 1
    return table


def accuracy(scores: Sequence[float], heldout: Counts) -> dict[str, float]:
    """Class accuracies and their mean, from the score of each feature."""
    result = {}
    for label in (-1, 1):
        cells = heldout[str(label)]
        good = sum(n for n, s in zip(cells, scores, strict=True) if s * label > 0)
        result[str(label)] = good / sum(cells)
    return {**result, "balanced": statistics.fmean(result.values())}


def float_step(weights: list[float], x: int, y: int) -> list[float]:
    a, b, c, d = weights
    h = (max(0.0, a * x), max(0.0, b * x))
    error = h[0] * c + h[1] * d - y
    gradient = (
        error * c * x if h[0] > 0 else 0.0,
        error * d * x if h[1] > 0 else 0.0,
        error * h[0],
        error * h[1],
    )
    return [w - g / 4 for w, g in zip(weights, gradient, strict=True)]


def float_scores(weights: list[float]) -> list[float]:
    a, b, c, d = weights
    return [max(0.0, a * x) * c + max(0.0, b * x) * d for x in FEATURES]


def exact_change(weights: Sequence[int], x: int, y: int) -> list[Fraction]:
    a, b, c, d = weights
    error = score(weights, x) - y
    gradient = (
        error * c * x if a * x > 0 else 0,
        error * d * x if b * x > 0 else 0,
        error * max(0, a * x),
        error * max(0, b * x),
    )
    return [Fraction(g, 4) for g in gradient]


def small_arms(plan: dict[str, Any], seed: int, table: Counts, heldout: Counts) -> dict[str, Any]:
    """Arms I, F and N of one seed, on identical draws."""
    rng = random.Random(seed)
    start = [rng.choice((-2, -1, 1, 2)) for _ in range(4)]
    cells = [(x, y) for y in (-1, 1) for x in FEATURES]
    weights = [n for y in (-1, 1) for n in table[str(y)]]
    draws = rng.choices(cells, weights=weights, k=plan["steps"])
    integer, floating = list(start), [float(w) for w in start]
    trace, refused, errors = [], 0, []
    for x, y in draws:
        attempted = [*integer, x, y]
        output = train(attempted)
        change = exact_change(integer, x, y)
        errors += [abs((w - o) - e) for w, o, e in zip(integer, output, change, strict=True)]
        kept = all(-4 <= w <= 4 for w in output)
        trace.append({"input": attempted, "output": output, "refused": not kept})
        refused += not kept
        integer = output if kept else integer
        if all(math.isfinite(w) for w in floating):
            floating = float_step(floating, x, y)
    scores = [score(integer, x) for x in FEATURES]
    return {
        "seed": seed,
        "initial_weights": start,
        "final_weights": {"I": integer, "F": [w if math.isfinite(w) else None for w in floating]},
        "float_diverged": not all(math.isfinite(w) for w in floating),
        "refused_steps": refused,
        "rounding_error": {"mean": float(sum(errors) / len(errors)), "max": float(max(errors))},
        "accuracy": {
            "I": accuracy(scores, heldout),
            "F": accuracy(float_scores(floating), heldout),
            "N": accuracy([score(start, x) for x in FEATURES], heldout),
        },
        "trace": trace,
    }


def large_arm(seed: int, rows: list[Row], heldout: list[Row]) -> dict[str, float]:
    """Arm R: 64 pixels, 8 ReLU units with bias, half squared error, plain SGD."""
    rng = random.Random(f"large-{seed}")
    units = range(8)
    first = [[rng.gauss(0, 0.2) for _ in range(65)] for _ in units]
    second = [rng.gauss(0, 0.2) for _ in range(9)]

    def forward(pixels: Sequence[int]) -> tuple[list[float], list[float], float]:
        x = [p / 16 for p in pixels] + [1.0]
        h = [max(0.0, sum(w * v for w, v in zip(unit, x, strict=True))) for unit in first] + [1.0]
        return x, h, sum(w * v for w, v in zip(second, h, strict=True))

    for _ in range(5):
        for i in rng.sample(range(len(rows)), len(rows)):
            pixels, label = rows[i]
            x, h, value = forward(pixels)
            step = 0.05 * (value - label)
            for unit in units:
                if h[unit] > 0:
                    scale = step * second[unit]
                    first[unit] = [w - scale * v for w, v in zip(first[unit], x, strict=True)]
            for j, v in enumerate(h):
                second[j] -= step * v
    result = {}
    for label in (-1, 1):
        chosen = [p for p, y in heldout if y == label]
        result[str(label)] = sum(forward(p)[2] * label > 0 for p in chosen) / len(chosen)
    return {**result, "balanced": statistics.fmean(result.values())}


def interval(values: list[float]) -> dict[str, float]:
    require(len(values) == 10, "ten-seeds")
    mean = statistics.fmean(values)
    half = T_95 * statistics.stdev(values) / math.sqrt(len(values))
    return {"mean": mean, "low": mean - half, "high": mean + half}


def analyze(
    plan: dict[str, Any], counts: dict[str, Counts], large: list[dict[str, float]], native: Any
) -> dict[str, Any]:
    """Everything except arm R's training recomputes from the counts. Raises on any mismatch."""
    require(native["proof_mode"] == "genuine-groth16-local-setup", "proof-mode")
    seeds = plan["seeds"]
    require(len(large) == len(seeds), "missing-seed")
    rows = [small_arms(plan, seed, counts["train"], counts["heldout"]) for seed in seeds]
    first = rows[0]
    model = first["final_weights"]["I"]
    expected = {
        "train": [(t["input"], t["output"]) for t in first["trace"]],
        "inference": [([*model, x], [score(model, x)]) for x in FEATURES],
    }
    cost: dict[str, Any] = {}
    for name, pairs in expected.items():
        proofs = native[name]["proofs"]
        require([(p["input"], p["output"]) for p in proofs] == pairs, "proof-differs")
        require(all(p["changed_output_refused"] is True for p in proofs), "substitution")
        total = {k: sum(p[f"{k}_seconds"] for p in proofs) for k in ("native", "prove", "verify")}
        cost[name] = {
            "proofs": len(proofs),
            "constraints": native[name]["constraints"],
            "setup_seconds": native[name]["setup_seconds"],
            "total_seconds": total,
            "median_prove_seconds": statistics.median(p["prove_seconds"] for p in proofs),
            "proof_bytes": sum(p["proof_bytes"] for p in proofs),
            "prove_over_native": total["prove"] / total["native"],
        }
    balanced = {arm: [r["accuracy"][arm]["balanced"] for r in rows] for arm in ("I", "F", "N")}
    balanced["R"] = [r["balanced"] for r in large]

    def contrast(a: str, b: str) -> dict[str, float]:
        return interval([p - q for p, q in zip(balanced[a], balanced[b], strict=True)])

    primary = contrast("F", "I")
    return {
        "seeds": [{k: v for k, v in r.items() if k != "trace"} for r in rows],
        "mean_balanced_accuracy": {arm: statistics.fmean(v) for arm, v in balanced.items()},
        "primary_float_minus_integer": primary,
        "decision": {
            "loss_shown": primary["low"] > 0,
            "within_margin": primary["high"] < plan["margin"],
        },
        "large_minus_integer": contrast("R", "I"),
        "integer_minus_untrained": contrast("I", "N"),
        "refused_steps": sum(r["refused_steps"] for r in rows),
        "float_diverged_seeds": sum(r["float_diverged"] for r in rows),
        "proof_cost_seed_0": cost,
    }


def prove(binary: Path, trace: dict[str, Any]) -> Any:
    done = subprocess.run(
        [str(binary)], input=json.dumps(trace), capture_output=True, text=True, timeout=900
    )
    require(done.returncode == 0, f"prover: {done.stderr.strip()[:200]}")
    return json.loads(done.stdout)


def text(*command: str) -> str:
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def execute(plan: dict[str, Any], train_rows: list[Row], heldout: list[Row], binary: Path) -> Any:
    counts = {"train": count(train_rows), "heldout": count(heldout)}
    require(all(sum(c) for t in counts.values() for c in t.values()), "empty-class")
    first = small_arms(plan, plan["seeds"][0], counts["train"], counts["heldout"])
    model = first["final_weights"]["I"]
    trace = {
        "train": [t["input"] for t in first["trace"]],
        "inference": [[*model, x] for x in FEATURES],
    }
    native = prove(binary, trace)
    started = time.perf_counter()
    large = [large_arm(seed, train_rows, heldout) for seed in plan["seeds"]]
    return {
        "counts": counts,
        "large_arm": large,
        "large_arm_seconds": time.perf_counter() - started,
        "native": native,
        "analysis": analyze(plan, counts, large, native),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="folder with optdigits.tra and optdigits.tes")
    parser.add_argument("--binary", type=Path, default=ROOT / "target/release/fzkml-m5-trace")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(PLAN.read_bytes())
    dirty = bool(text("git", "status", "--porcelain"))
    files = plan["dataset"]["files"]
    paths = {k: args.data / files[k]["name"] for k in ("train", "heldout")}
    rows = {k: read(paths[k], files[k]["rows"]) for k in paths}
    report = {
        "version": VERSION,
        "approved": False,
        "claims": plan["claims"],
        "source_head": text("git", "rev-parse", "HEAD"),
        "source_dirty": dirty,
        "source_files": {name: sha(ROOT / name) for name in SOURCES},
        "dataset_files": {files[k]["name"]: sha(paths[k]) for k in paths},
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "rustc": text("rustc", "--version"),
            "binary": sha(args.binary),
        },
        **execute(plan, rows["train"], rows["heldout"], args.binary.resolve()),
    }
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
