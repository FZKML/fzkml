"""Train and compare one exact synthetic federated linear update."""

from __future__ import annotations

import hashlib
import json
import platform
import struct
import subprocess
import sys
import time
import tracemalloc
from fractions import Fraction as Q
from pathlib import Path
from statistics import median

from fzkml_models.adapters import (
    ComponentMessage,
    FixedFactor,
    delivered,
    fixed_aggregate,
    heterogeneous,
)
from fzkml_models.algebra import Matrix, matrix, rne

BASE = matrix([[1, 0, 1], [0, 1, 0]])
BASIS = matrix([[1, 0, 0]])
TRUE_DELTA = matrix([[2, 1, 0], [-1, 0, 1]])
TRAIN = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
TEST = ((1, 1, 0), (1, 0, 1), (-1, 1, 0), (1, -1, -1))
WEIGHTS = tuple(map(Q, (1, 2, 1, 2, 1)))
MASKS = ((True, True), (True, False), (True, True), (True, False), (True, True))
QUANTUM = Q(1, 8)
POLICY = FixedFactor(BASIS, "s03-basis-v1", "s03-base-v1", Q(8), Q(8), QUANTUM)
HIDDEN_STATES = tuple(f"declared-state-{i}" for i in range(5))
OFFSETS = (
    (Q(1, 10), Q(-1, 10)),
    (Q(-1, 10), Q(0)),
    (Q(0), Q(1, 10)),
    (Q(1, 5), Q(0)),
    (Q(-1, 5), Q(-1, 10)),
)


def predict(weights: Matrix, x: tuple[int, ...]) -> tuple[Q, ...]:
    return tuple(
        sum((v * feature for v, feature in zip(row, x, strict=True)), Q(0)) for row in weights
    )


def train(client: int, contaminated: bool, width: int) -> Matrix:
    gradients = [[Q(0) for _ in range(width)] for _ in range(2)]
    for column, x in enumerate(TRAIN):
        current = predict(BASE, x)
        target = predict(TRUE_DELTA, x)
        features = x if width == 3 else predict(BASIS, x)
        for row in range(2):
            offset = OFFSETS[client][row] if column == 0 else Q(0)
            label = current[row] + target[row] + offset
            if contaminated and client == 4:
                label = current[row] + (Q(-5 if row == 0 else 4) if column == 0 else Q(0))
            for coordinate, value in enumerate(features):
                gradients[row][coordinate] += (current[row] - label) * value
    # Three examples, half squared error, one mean-gradient step with rate 3.
    return matrix([[-value for value in row] for row in gradients])


def metric(delta: Matrix) -> Q:
    error = Q(0)
    for x in TEST:
        backbone = predict(BASE, x)
        actual = predict(delta, x)
        target = predict(TRUE_DELTA, x)
        actual = tuple(base + offset for base, offset in zip(backbone, actual, strict=True))
        target = tuple(base + offset for base, offset in zip(backbone, target, strict=True))
        error += sum((a - t) ** 2 for a, t in zip(actual, target, strict=True))
    return error / (len(TEST) * 2)


def encode_update(values: tuple[Q | None, ...]) -> tuple[bytes, tuple[Q | None, ...]]:
    mask = sum(1 << index for index, value in enumerate(values) if value is not None)
    data = bytes([mask]) + b"".join(
        struct.pack("<h", rne(value / QUANTUM)) for value in values if value is not None
    )
    integers = iter(struct.iter_unpack("<h", data[1:]))
    received = tuple(
        QUANTUM * next(integers)[0] if data[0] & (1 << j) else None for j in range(len(values))
    )
    return data, received


def aggregate(
    updates: tuple[tuple[Q | None, ...], ...], weights: tuple[Q, ...], method: str
) -> tuple[Q, ...]:
    output = []
    for column in zip(*updates, strict=True):
        present = [(v, w) for v, w in zip(column, weights, strict=True) if v is not None]
        if not present:
            raise ValueError("empty-component-cohort")
        if method == "coordinate-median":
            output.append(median(v for v, _ in present))
        else:
            output.append(sum(v * w for v, w in present) / sum(w for _, w in present))
    return tuple(output)


def comparison(contaminated: bool) -> list[dict]:
    rows = []
    for mode in ("dense", "fixed-factor", "heterogeneous-fixed-factor"):
        masks = MASKS if mode.startswith("heterogeneous") else ((True, True),) * 5
        width = 3 if mode == "dense" else 1
        updates = tuple(train(i, contaminated, width) for i in range(5))
        unrounded = tuple(
            tuple(
                v if active else None
                for row, active in zip(update, mask, strict=True)
                for v in row[:width]
            )
            for update, mask in zip(updates, masks, strict=True)
        )
        wires = [encode_update(values) for values in unrounded]
        accepted = tuple(values for _, values in wires)
        for values in accepted:
            if sum(v * v for v in values if v is not None) > POLICY.dense_bound**2:
                raise ValueError("delivered-norm-bound")
            if width == 1:
                delivered(POLICY, matrix([[x if x is not None else Q(0)] for x in values]))
        for method in ("weighted-mean", "coordinate-median"):
            coefficients = aggregate(accepted, WEIGHTS, method)
            ideal = aggregate(unrounded, WEIGHTS, method)
            if width == 1 and method == "weighted-mean":
                messages = tuple(
                    ComponentMessage(
                        f"c{i}",
                        values,
                        "initialization-delta",
                        POLICY.initialization,
                        HIDDEN_STATES[i],
                    )
                    for i, values in enumerate(accepted)
                )
                checked = heterogeneous(
                    messages,
                    masks,
                    WEIGHTS,
                    (Q(0), Q(0)),
                    POLICY.initialization,
                    HIDDEN_STATES,
                    "client",
                    Q(8),
                )
                if checked != coefficients:
                    raise ValueError("independent-eligibility-reference-disagreement")
                if mode == "fixed-factor":
                    dense_coefficients = tuple(matrix([[x] for x in values]) for values in accepted)
                    normalized = tuple(weight / sum(WEIGHTS) for weight in WEIGHTS)
                    fixed, _ = fixed_aggregate(
                        POLICY, dense_coefficients, normalized, (POLICY.id,) * len(accepted)
                    )
                    if tuple(row[0] for row in fixed) != coefficients:
                        raise ValueError("fixed-factor-reference-disagreement")
            delta = (
                matrix([coefficients[:3], coefficients[3:]])
                if width == 3
                else matrix([[value, 0, 0] for value in coefficients])
            )
            rows.append(
                {
                    "contaminated_clients": int(contaminated),
                    "mode": mode,
                    "aggregation": method,
                    "participating_clients": 5,
                    "eligible_clients_per_coordinate": [
                        sum(v is not None for v in col) for col in zip(*accepted, strict=True)
                    ],
                    "eligible_weight_mass": [
                        sum(w for w, v in zip(WEIGHTS, col, strict=True) if v is not None)
                        for col in zip(*accepted, strict=True)
                    ],
                    "wire_uplink_bytes": sum(len(raw) for raw, _ in wires),
                    "wire_uplink_hex": [raw.hex() for raw, _ in wires],
                    "input_quantization_error_max": max(
                        abs(v - q)
                        for original, rounded in zip(unrounded, accepted, strict=True)
                        for v, q in zip(original, rounded, strict=True)
                        if v is not None and q is not None
                    ),
                    "aggregate_quantization_error_max": max(
                        abs(a - b) for a, b in zip(coefficients, ideal, strict=True)
                    ),
                    "held_out_mse": metric(delta),
                    "aggregate_delta": delta,
                }
            )
    return rows


def main() -> None:
    if sys.argv[1:]:
        raise SystemExit("Usage: PYTHONPATH=src python experiments/m5_s03_adapters/run.py")
    start = time.process_time_ns()
    tracemalloc.start()
    clean, contaminated = comparison(False), comparison(True)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    cpu = time.process_time_ns() - start
    if contaminated[1]["held_out_mse"] >= contaminated[0]["held_out_mse"]:
        raise ValueError("expected-dense-poisoning-control")
    if [row["wire_uplink_bytes"] for row in clean[::2]] != [65, 25, 21]:
        raise ValueError("wire-accounting")
    report = {
        "schema_version": "s03-adapter-experiment-1",
        "scope": "original-public-synthetic",
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "train_per_client": 3,
        "held_out_records": 4,
        "backbone_shape": [2, 3],
        "rank": 1,
        "backbone": BASE,
        "basis": BASIS,
        "weights": WEIGHTS,
        "learning_rate": 3,
        "client_steps": 1,
        "transmission_quantum": QUANTUM,
        "no_update_held_out_mse": metric(matrix([[0, 0, 0], [0, 0, 0]])),
        "backbone_train_multiplications_per_model_and_contamination_setting": 90,
        "backbone_held_out_multiplications_per_arm": 24,
        "process_cpu_ns": cpu,
        "peak_traced_python_bytes": peak,
        "proof_status": "unproved",
        "privacy_mode": "plaintext-synthetic-reference",
        "rows": clean + contaminated,
    }
    print(json.dumps(report, default=str, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
