"""What proof, protection and output noise each cost on the matched workload (#119, #106).

The noise arm is a transparent reference. No private system is run or claimed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from experiments.s05_matched_arms.run import (  # noqa: E402
    first_useful,
    groups,
    load,
    local_step,
    records,
    reference,
)
from python.fzkml_math.pilot_mechanism import (  # noqa: E402
    DEMO_MODULUS,
    MODEL_RANGE,
    Mechanism,
    calibrate,
    exposed_observers,
)
from python.fzkml_math.pilot_sensitivity import sensitivity  # noqa: E402

PLAN = HERE / "plan-v1.json"
LOW, HIGH = MODEL_RANGE
STATES = range(LOW, HIGH + 1)
SOURCES = (
    "experiments/s05_matched_arms/run.py",
    "experiments/s05_matched_arms/plan-v1.json",
    "experiments/s05_matched_arms/observed-v1.json",
    "experiments/s05_noise_arm/plan-v1.json",
    "experiments/s05_noise_arm/run.py",
    "python/fzkml_math/pilot_mechanism.py",
    "python/fzkml_math/pilot_sensitivity.py",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def at_most(p: float, k: int) -> float:
    """P(L <= k) for discrete Laplace noise of ratio p."""
    return 1 - p ** (k + 1) / (1 + p) if k >= 0 else p**-k / (1 + p)


def last_sum(model: int, denominator: int) -> int:
    """Largest sum that rounds to `model` or less, ties to even."""
    top = Fraction((2 * model + 1) * denominator, 2)
    if top.denominator == 1 and round(top / denominator) > model:
        return int(top) - 1
    return math.floor(top)


def next_model_law(total: int, denominator: int, p: float) -> list[float]:
    """Law of the released model in [LOW, HIGH] for a clean weighted sum."""
    below = [at_most(p, last_sum(m, denominator) - total) for m in range(LOW, HIGH)]
    edges = [0.0, *below, 1.0]
    return [b - a for a, b in zip(edges, edges[1:], strict=False)]


def noisy_arm(
    config: dict[str, Any],
    rows: list[list[int]],
    rounds: int,
    p: float,
    copies: int,
    limit: int,
) -> dict[str, float]:
    denominator = copies * sum(config["counts"])
    laws = []
    for w in STATES:
        total = sum(n * local_step(w, *row) for n, row in zip(config["counts"], rows, strict=True))
        laws.append(next_model_law(copies * total, denominator, p))
    error = [max(groups(config, w).values()) for w in STATES]
    # Two chains: the model itself, and the model on paths that were never useful.
    state = [float(w == config["initial_w"]) for w in STATES]
    never = list(state)
    for _ in range(rounds):
        state = [sum(s * law[j] for s, law in zip(state, laws, strict=True)) for j in range(65)]
        never = [
            0.0
            if error[j] <= limit
            else sum(s * law[j] for s, law in zip(never, laws, strict=True))
            for j in range(65)
        ]
    if abs(sum(state) - 1) > 1e-9:
        raise ValueError("probability-mass")
    return {
        "useful_at_last_round": sum(s for s, e in zip(state, error, strict=True) if e <= limit),
        "useful_in_any_round": 1 - sum(never),
        "expected_worst_group_error": sum(s * e for s, e in zip(state, error, strict=True)),
    }


def layer_costs(native: dict[str, Any], seeds: int) -> dict[str, Any]:
    """Seconds per round of the protected arm. Its roles ran in turn in one process."""
    rounds = [r for attempt in native["attempts"][:seeds] for r in attempt["rounds"]]

    def spread(values: list[float]) -> dict[str, float]:
        return {"median": statistics.median(values), "min": min(values), "max": max(values)}

    return {
        "rounds": len(rounds),
        "prove_and_seal": spread([sum(r["prove_seconds"]) for r in rounds]),
        "receive_verify_and_admit": spread([r["receive_seconds"] for r in rounds]),
        "reserve_and_release": spread([r["release_seconds"] for r in rounds]),
        "application_bytes": spread([r["application_bytes"] for r in rounds]),
        "not_separated": "Proof verification is inside receive. Packet sealing is inside prove. "
        "Protection without a proof cannot run: recipients refuse it.",
    }


def analyze(plan: dict[str, Any]) -> dict[str, Any]:
    matched, config = load()
    seeds, rounds, limit = matched["seeds"], matched["rounds"], matched["useful_quality"]
    rows = {seed: records(config, seed) for seed in seeds}
    weights = tuple(config["counts"])
    delta = max(sensitivity(w, weights)["weighted_sum"] for w in STATES)
    clean = {seed: reference(config, rows[seed], rounds)["F"] for seed in seeds}
    arms = []
    for cap in plan["epsilon_caps_per_round"]:
        mechanism = Mechanism(calibrate(delta, Fraction(cap)), 2**16, DEMO_MODULUS)
        for copies in plan["cohort_copies"]:
            by_seed = {
                str(seed): noisy_arm(config, rows[seed], rounds, float(mechanism.p), copies, limit)
                for seed in seeds
            }
            arms.append(
                {
                    "epsilon_per_round_at_most": cap,
                    "epsilon_total_at_most": cap * rounds,
                    "clients": 3 * copies,
                    "noise_ratio": str(mechanism.p),
                    "mean": {
                        key: statistics.fmean(r[key] for r in by_seed.values())
                        for key in by_seed[str(seeds[0])]
                    },
                    "useful_at_last_round_range": [
                        min(r["useful_at_last_round"] for r in by_seed.values()),
                        max(r["useful_at_last_round"] for r in by_seed.values()),
                    ],
                    "by_seed": by_seed,
                }
            )
    run = json.loads((ROOT / plan["matched_run"]).read_bytes())
    return {
        "sensitivity": delta,
        "without_noise": {
            "useful_at_last_round": statistics.fmean(
                max(groups(config, m[-1]).values()) <= limit for m in clean.values()
            ),
            "useful_in_any_round": statistics.fmean(
                first_useful(config, m, limit) is not None for m in clean.values()
            ),
            "expected_worst_group_error": statistics.fmean(
                max(groups(config, m[-1]).values()) for m in clean.values()
            ),
        },
        "with_noise": arms,
        "layer_seconds_per_round": layer_costs(run["native"], len(seeds)),
        "roles_that_still_see_the_clean_sum": exposed_observers(),
    }


def noise_seconds(plan: dict[str, Any], delta: int, draws: int = 2000) -> dict[str, float]:
    """Cost of one noise draw in the Python reference. No runtime implementation exists."""
    result = {}
    for cap in plan["epsilon_caps_per_round"]:
        mechanism = Mechanism(calibrate(delta, Fraction(cap)), 2**16, DEMO_MODULUS)
        start = time.perf_counter()
        for _ in range(draws):
            mechanism.release_sum(0)
        result[str(cap)] = (time.perf_counter() - start) / draws
    return result


def same(a: Any, b: Any) -> bool:
    """Equal up to the last bits of a float, which can differ between hosts."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return bool(a == b)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true", help="compare with observed-v1.json")
    args = parser.parse_args()
    plan = json.loads(PLAN.read_bytes())
    analysis = analyze(plan)
    if args.check:
        observed = json.loads((HERE / "observed-v1.json").read_bytes())
        if not same(json.loads(json.dumps(analysis)), observed["analysis"]):
            raise ValueError("analysis-differs-from-the-retained-run")
        print("noise arm: retained analysis reproduced")
        return

    def git(*command: str) -> str:
        return subprocess.check_output(["git", *command], cwd=ROOT, text=True).strip()

    report = {
        "version": "s05-noise-arm-1",
        "claims": plan["claims"],
        "approved": False,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": bool(git("status", "--porcelain")),
        "source_files": {name: sha(ROOT / name) for name in SOURCES},
        "python": sys.version.split()[0],
        "noise_draw_seconds": noise_seconds(plan, analysis["sensitivity"]),
        "analysis": analysis,
    }
    content = json.dumps(report, indent=1, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(content)
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
