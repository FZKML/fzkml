"""Power and failure modes of the unlaunched #105 offer study, on assumed rates only."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from specifications.data_outcomes.randomization import (
    ALPHA,
    CONTROL,
    OFFERS,
    TREATED,
    Unit,
    analyze,
    blocks_needed,
    p_value,
    power_curve,
)

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "experiments/s05_adoption_design"
SOURCES = (
    "experiments/s05_adoption_design/plan-v1.json",
    "experiments/s05_adoption_design/run.py",
    "specifications/data_outcomes/randomization.py",
)
COMMAND = "PYTHONPATH=.:src uv run --locked python experiments/s05_adoption_design/run.py"


def sample_size(plan: dict[str, Any], difference: float) -> dict[str, Any]:
    control = plan["control_rate"]
    power = power_curve(control, control + difference, plan["max_blocks"])
    blocks = blocks_needed(power, plan["target_power"])
    return {
        "difference": difference,
        "blocks": blocks,
        "institutions_per_offer": None if blocks is None else 2 * blocks,
        "institutions": None if blocks is None else 6 * blocks,
        "power": None if blocks is None else power[blocks],
    }


def draw(
    generator: random.Random,
    plan: dict[str, Any],
    difference: float,
    missing: float = 0,
    exposed: float = 0,
    withdrawal: float = 0,
) -> list[Unit]:
    rates = plan["stratum_control_rates"]
    units = []
    for block in range(plan["blocks"]):
        base = rates[block % len(rates)]
        for offer in OFFERS:
            for index in range(2):
                # A control institution exposed to the other offer behaves as if it had it.
                treated = offer == TREATED or (offer == CONTROL and generator.random() < exposed)
                outcome: bool | None = generator.random() < base + difference * treated
                if generator.random() < missing:
                    outcome = None
                if offer == TREATED and outcome is False and generator.random() < withdrawal:
                    outcome = None
                units.append(Unit(f"{block}-{offer}-{index}", str(block), offer, outcome))
    return units


def registered(plan: dict[str, Any], options: dict[str, float]) -> dict[str, Any]:
    generator = random.Random(f"{plan['seed']}-{sorted(options.items())}")
    increase = decrease = covered = intervals = 0
    total = 0.0
    for _ in range(plan["repetitions"]):
        result = analyze(draw(generator, plan, **options))
        increase += result["decision"] == "supports-increase"
        decrease += result["decision"] == "supports-decrease"
        low, high = result["lowest_completion"], result["highest_completion"]
        total += float(low["difference"] + high["difference"]) / 2
        if low["interval95"] and high["interval95"]:
            intervals += 1
            covered += low["interval95"][0] <= options["difference"] <= high["interval95"][1]
    count = plan["repetitions"]
    return {
        "supports_increase": increase / count,
        "supports_decrease": decrease / count,
        "mean_midpoint_difference": total / count,
        "interval_coverage": covered / intervals if intervals else None,
        "intervals_undefined": count - intervals,
    }


def completers_only(plan: dict[str, Any], options: dict[str, float]) -> float:
    """Negative control: drop unknown outcomes when only treated refusals go missing."""
    generator = random.Random(f"{plan['seed']}-completers")
    rejected = 0.0
    for _ in range(plan["repetitions"]):
        blocks: dict[str, list[Unit]] = {}
        for unit in draw(generator, plan, **options):
            if unit.offer != OFFERS[1] and unit.outcome is not None:
                blocks.setdefault(unit.block, []).append(unit)
        rows = [
            (len(b), sum(u.offer == TREATED for u in b), sum(bool(u.outcome) for u in b))
            for b in blocks.values()
        ]
        observed = sum(bool(u.outcome) for b in blocks.values() for u in b if u.offer == TREATED)
        rejected += bool(p_value(rows, observed) <= ALPHA)
    return rejected / plan["repetitions"]


def sites_as_units(plan: dict[str, Any]) -> float:
    """Negative control: one authority decides for several sites; each site is counted."""
    generator = random.Random(f"{plan['seed']}-sites")
    sites, rates = plan["sites_per_authority"], plan["stratum_control_rates"]
    rejected = 0.0
    for _ in range(plan["repetitions"]):
        rows, observed = [], 0
        for block in range(plan["blocks"]):
            decisions = [generator.random() < rates[block % len(rates)] for _ in range(4)]
            rows.append((4 * sites, 2 * sites, sites * sum(decisions)))
            observed += sites * sum(decisions[2:])
        rejected += bool(p_value(rows, observed) <= ALPHA)
    return rejected / plan["repetitions"]


def results(plan: dict[str, Any]) -> dict[str, Any]:
    simulation = plan["simulation"]
    difference = simulation["difference"]
    cases: dict[str, dict[str, float]] = {
        "no-effect": {"difference": 0},
        "effect": {"difference": difference},
        "differential-withdrawal-no-effect": {
            "difference": 0,
            "withdrawal": simulation["treated_negative_withdrawal"],
        },
    }
    for rate in simulation["missing_rates"]:
        cases[f"effect-missing-{rate}"] = {"difference": difference, "missing": rate}
    for share in simulation["exposed_control_shares"]:
        cases[f"effect-exposed-{share}"] = {"difference": difference, "exposed": share}
    with ProcessPoolExecutor(4) as pool:
        sizes = [
            pool.submit(sample_size, plan["sample_size"], d)
            for d in plan["sample_size"]["differences"]
        ]
        completers = pool.submit(
            completers_only, simulation, cases["differential-withdrawal-no-effect"]
        )
        sites = pool.submit(sites_as_units, simulation)
        runs = {name: pool.submit(registered, simulation, c) for name, c in cases.items()}
        return {
            "sample_size": [job.result() for job in sizes],
            "registered_analysis": {name: job.result() for name, job in runs.items()},
            "negative_controls": {
                "sites-counted-as-units-no-effect": sites.result(),
                "completers-only-no-effect": completers.result(),
            },
        }


def check(plan: dict[str, Any], observed: dict[str, Any]) -> dict[str, bool]:
    expected, runs = plan["expectations"], observed["registered_analysis"]
    null = [runs["no-effect"], runs["differential-withdrawal-no-effect"]]
    # Simulated rates carry Monte Carlo error; allow three standard errors.
    limit = expected["valid_size_at_most"]
    limit += 3 * (limit * (1 - limit) / plan["simulation"]["repetitions"]) ** 0.5
    return {
        "registered-analysis-keeps-its-size": all(
            r["supports_increase"] + r["supports_decrease"] <= limit for r in null
        ),
        "interval-coverage": all(
            runs[name]["interval_coverage"] >= expected["interval_coverage_at_least"]
            for name in ("no-effect", "effect")
        ),
        "negative-controls-fail": all(
            rate > expected["negative_controls_exceed"]
            for rate in observed["negative_controls"].values()
        ),
    }


def text(*command: str) -> str:
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    path = parser.parse_args().output
    start = time.perf_counter()
    plan = json.loads((HERE / "plan-v1.json").read_bytes())
    observed = results(plan)
    report = {
        "version": "s05-adoption-design-run-1",
        "claims": ["FZK-R067"],
        "evidence_kind": "simulation",
        "observed_institutions": 0,
        "claimed_effect": None,
        "approved": False,
        "reproduce": COMMAND + " --output RUN.json",
        "source_head": text("git", "rev-parse", "HEAD"),
        "source_dirty": bool(text("git", "status", "--porcelain")),
        "source_files": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES
        },
        "python": platform.python_version(),
        "plan": plan,
        **observed,
        "checks": check(plan, observed),
        "wall_seconds": time.perf_counter() - start,
    }
    path.write_text(json.dumps(report, indent=1, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
