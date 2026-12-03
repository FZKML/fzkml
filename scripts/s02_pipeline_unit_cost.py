"""Measure existing local exact-transition proofs and all scheduled attempt costs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from fzkml_native import CONTRACT_SHA256, CanonicalBatch, ProofResult, ResearchSession, _native

from python.fzkml_math.cost_accounting import Attempt, Outcome, unit_costs
from python.fzkml_math.numeric import decode, evaluate

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "experiments/s02-pipeline-unit-cost/fixture-v1.json"


def cpu() -> int:
    return time.process_time_ns()


def snapshot() -> tuple[int, int]:
    return time.perf_counter_ns(), cpu()


@contextmanager
def phase(phases: list[dict[str, Any]], name: str) -> Iterator[dict[str, Any]]:
    before = resource.getrusage(resource.RUSAGE_SELF)
    start, cpu_start = snapshot()
    observations: dict[str, Any] = {}
    try:
        yield observations
    finally:
        wall_end, cpu_end = snapshot()
        end = resource.getrusage(resource.RUSAGE_SELF)
        phases.append(
            {
                "phase": name,
                "wall_ns": wall_end - start,
                "cpu_ns": cpu_end - cpu_start,
                "process_rss_high_water_bytes": int(end.ru_maxrss)
                * (1 if sys.platform == "darwin" else 1024),
                "input_block_operations": end.ru_inblock - before.ru_inblock,
                "output_block_operations": end.ru_oublock - before.ru_oublock,
                **observations,
            }
        )


class Pipeline:
    def __init__(self, directory: Path, fixture: dict[str, Any]) -> None:
        self.directory = directory
        self.fixture = fixture
        self.attempts: list[dict[str, Any]] = []

    def read_batch(
        self, phases: list[dict[str, Any]]
    ) -> tuple[CanonicalBatch, list[int], list[int]]:
        case = self.fixture["case"]
        with phase(phases, "preprocessing") as measure:
            contents = (ROOT / case["path"]).read_bytes()
            measure["application_bytes_read"] = len(contents)
            if hashlib.sha256(contents).hexdigest() != case["sha256"]:
                raise ValueError("numeric fixture digest mismatch")
            batch = CanonicalBatch(
                bytes.fromhex(json.loads(contents)["valid"][case["index"]]["canonical_hex"])
            )
            _, _, _, weights = decode(batch.data)
            if len(weights) != case["contributions_per_verified_batch"]:
                raise ValueError("declared contribution count differs from the canonical batch")
        with phase(phases, "local-reference") as measure:
            # The standalone oracle also calculates a preview of the aggregate.
            trace = evaluate(batch.data)
            updates = trace["updates"]
            if not isinstance(updates, list):
                raise ValueError("unexpected reference update shape")
            measure["preview_output"] = trace["output"]
        return batch, updates, weights

    def wait(self, phases: list[dict[str, Any]], name: str, duration_ns: int) -> None:
        with phase(phases, name) as measure:
            measure["simulated_delay_requested_ns"] = duration_ns
            time.sleep(duration_ns / 1_000_000_000)

    def record(
        self,
        start: tuple[int, int],
        phases: list[dict[str, Any]],
        name: str,
        outcome: Outcome,
        reason: str,
        accepted: int = 0,
        certified: int = 0,
    ) -> None:
        stop = snapshot()
        model = Attempt(outcome, stop[0] - start[0], stop[1] - start[1], accepted, certified)
        self.attempts.append(
            {
                "id": name,
                "reason": reason,
                **asdict(model),
                "phase_measurements": phases,
                "unattributed_wall_ns": model.wall_ns - sum(row["wall_ns"] for row in phases),
                "unattributed_cpu_ns": model.cpu_ns - sum(row["cpu_ns"] for row in phases),
            }
        )

    def publish(
        self,
        batch: CanonicalBatch,
        result: ProofResult,
        updates: list[int],
        weights: list[int],
        phases: list[dict[str, Any]],
        name: str,
    ) -> None:
        with phase(phases, "aggregation") as measure:
            output = round(
                Fraction(sum(a * b for a, b in zip(updates, weights, strict=True)), sum(weights))
            )
            if output != result.output or output != self.fixture["case"]["expected_output"]:
                raise ValueError("verified output differs from the independently reduced batch")
            measure["result"] = output
        with phase(phases, "publication") as measure:
            # Local receipt only. The ephemeral verification key is not retained.
            payload = (
                json.dumps(
                    {
                        "statement_sha256": hashlib.sha256(batch.data).hexdigest(),
                        "proof_sha256": hashlib.sha256(result.proof).hexdigest(),
                        "key_id": result.key_id,
                        "verified_output": output,
                    },
                    sort_keys=True,
                ).encode()
                + b"\n"
            )
            with (self.directory / (name + "-receipt.json")).open("xb") as output_file:
                output_file.write(payload)
                output_file.flush()
                os.fsync(output_file.fileno())
            measure["application_bytes_written"] = len(payload)

    def run(self) -> None:
        schedule = self.fixture["schedule"]
        for cold in (True, False):
            start = snapshot()
            phases: list[dict[str, Any]] = []
            name = "cold" if cold else "warm"
            if cold:
                with phase(phases, "cold-key-setup"):
                    session = ResearchSession()
                self.wait(phases, "waiting", schedule["cold_wait_ns"])
            batch, updates, weights = self.read_batch(phases)
            with phase(phases, "witness-and-proof") as measure:
                result = session.prove(batch)
                measure.update(
                    host_witness_wall_seconds=result.witness_seconds,
                    backend_prove_wall_seconds=result.proving_seconds,
                    proof_bytes=len(result.proof),
                )
            with phase(phases, "verification") as measure:
                accepted = session.verify(
                    batch, result if cold else replace(result, output=result.output + 1)
                )
                measure["verified"] = accepted
            if accepted != cold:
                raise ValueError("unexpected verification outcome")
            if cold:
                self.publish(batch, result, updates, weights, phases, "cold")
                self.record(
                    start, phases, name, "successful", "verified and published", len(weights), 1
                )
            else:
                self.record(start, phases, name, "rejected", "wrong public output rejected")

        phases = []
        start = snapshot()
        self.wait(phases, "retry", schedule["retry_wait_ns"])
        with phase(phases, "verification") as measure:
            measure["verified"] = session.verify(batch, result)
            if not measure["verified"]:
                raise ValueError("warm proof retry did not verify")
        self.publish(batch, result, updates, weights, phases, "warm-retry")
        self.record(
            start, phases, "warm-retry", "successful", "existing proof verified", len(weights), 1
        )

        phases = []
        start = snapshot()
        with phase(phases, "admission"):
            skip = schedule["skip_before_admission"] is True
        if not skip:
            raise ValueError("invalid skipped-attempt fixture")
        self.record(start, phases, "skipped", "skipped", "modeled admission closed before work")

        phases = []
        start = snapshot()
        budget = schedule["timeout_budget_ns"]
        if not 0 < budget < schedule["timeout_requested_delay_ns"]:
            raise ValueError("invalid simulated deadline")
        self.wait(phases, "waiting", budget)
        phases[-1]["simulated_transfer_ns"] = schedule["timeout_requested_delay_ns"]
        self.record(start, phases, "timeout", "timed-out", "simulated transfer exceeds deadline")

        phases = []
        start = snapshot()
        try:
            with phase(phases, "preprocessing"):
                (self.directory / "missing-input.json").read_bytes()
        except FileNotFoundError:
            self.record(start, phases, "failed", "failed", "local FileNotFoundError")
        else:
            raise ValueError("missing-input negative unexpectedly succeeded")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform not in {"darwin", "linux"}:
        raise SystemExit("RSS unit not configured for this platform")
    fixture = json.loads(FIXTURE.read_text())
    if fixture["version"] != "s02-pipeline-unit-cost-1.0.0":
        raise ValueError("unsupported fixture version")
    if (
        hashlib.sha256((ROOT / "specs/numeric-contract-v1.json").read_bytes()).hexdigest()
        != CONTRACT_SHA256
    ):
        raise ValueError("native contract mismatch")
    args.output.mkdir()
    pipeline = Pipeline(args.output, fixture)
    wall, process = snapshot()
    pipeline.run()
    elapsed_wall, elapsed_process = snapshot()
    keys = Attempt.__dataclass_fields__.keys()
    attempts = [Attempt(**{k: r[k] for k in keys}) for r in pipeline.attempts]
    report = {
        "version": fixture["version"],
        "tested_sha": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "tracked_dirty": bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True
            )
        ),
        "fixture": fixture,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "native_binary_sha256": hashlib.sha256(Path(_native.__file__).read_bytes()).hexdigest(),
        "cargo_lock_sha256": hashlib.sha256((ROOT / "Cargo.lock").read_bytes()).hexdigest(),
        "rayon_threads_requested": os.environ.get("RAYON_NUM_THREADS"),
        "attempts": pipeline.attempts,
        "comparison": unit_costs(attempts),
        "schedule_wall_ns": elapsed_wall - wall,
        "schedule_cpu_ns": elapsed_process - process,
        "process_rss_high_water_bytes": max(
            phase["process_rss_high_water_bytes"]
            for trial in pipeline.attempts
            for phase in trial["phase_measurements"]
        ),
        "unavailable": [
            "VRAM",
            "physical disk bytes",
            "actual network bytes and RTT",
            "phase-local memory peak",
            "separate native witness/prove CPU",
            "constraint-system quality convergence and time-to-quality",
        ],
    }
    with (args.output / "run.json").open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
