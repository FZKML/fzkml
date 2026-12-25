"""One linear inference in the clear, under Paillier and by three share-holders (#82).

All arms compute the same integer score for the same record. They protect different things
from different parties, so their times are not a ranking of equal guarantees.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from python.fzkml_math.protected import Paillier  # noqa: E402

VERSION = "fzkml-s05-protected-inference-1"
# Prime field of the shares. Scores stay far below half of it, so signs decode uniquely.
PRIME = 2**61 - 1
WORKERS = 3
WEIGHTS = (3, -2, 5, 1)
BIAS = 7
RECORDS = ((4, -3, 2, 0), (-16, 16, -16, 16), (0, 0, 0, 0))
WORD = 8


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def check(record: tuple[int, ...]) -> None:
    require(
        len(record) == len(WEIGHTS) and all(type(v) is int and abs(v) <= 16 for v in record),
        "record-domain",
    )


def reference(record: tuple[int, ...]) -> int:
    check(record)
    return sum(w * x for w, x in zip(WEIGHTS, record, strict=True)) + BIAS


def under_encryption(key: Paillier, record: tuple[int, ...]) -> dict[str, Any]:
    """The client holds the key and the record; the helper holds the weights."""
    check(record)
    start = time.perf_counter()
    encrypted = [key.encrypt(value) for value in record]
    encrypt = time.perf_counter() - start
    start = time.perf_counter()
    # A fresh encryption of the bias also hides which weights produced the product.
    result = key.encrypt(BIAS)
    for value, weight in zip(encrypted, WEIGHTS, strict=True):
        result = result * key.multiply_public(value, weight) % key.n**2
    evaluate = time.perf_counter() - start
    start = time.perf_counter()
    score = key.decrypt(result)
    width = (2 * key.n.bit_length() + 7) // 8
    return {
        "score": score,
        "input_seconds": encrypt,
        "evaluate_seconds": evaluate,
        "output_seconds": time.perf_counter() - start,
        "payload_bytes": width * (len(record) + 1),
        "rounds": 2,
        "shifted_result_accepted_as": key.decrypt(result * (1 + key.n) % key.n**2),
    }


def share(record: tuple[int, ...]) -> list[list[int]]:
    check(record)
    first = [[secrets.randbelow(PRIME) for _ in record] for _ in range(WORKERS - 1)]
    last = [(x - sum(row[i] for row in first)) % PRIME for i, x in enumerate(record)]
    return [*first, last]


def reconstruct(shares: list[int]) -> int:
    require(len(shares) == WORKERS, "missing-output-share")
    value = sum(shares) % PRIME
    return value if 2 * value < PRIME else value - PRIME


def receive(stream: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        block = stream.recv(size - len(data))
        require(block, "worker-disconnected")
        data += block
    return data


def worker(index: int, port: int, shift: int) -> None:
    """One share-holder process: public weights, its own shares, no peer messages."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as stream:
        stream.sendall(bytes([index]))
        while data := stream.recv(1):
            data += receive(stream, WORD * len(WEIGHTS) - 1)
            start = time.perf_counter_ns()
            values = [
                int.from_bytes(data[i : i + WORD], "little") for i in range(0, len(data), WORD)
            ]
            total = sum(w * x for w, x in zip(WEIGHTS, values, strict=True))
            result = (total + (BIAS if index == 0 else 0) + shift) % PRIME
            spent = time.perf_counter_ns() - start
            stream.sendall(result.to_bytes(WORD, "little") + spent.to_bytes(WORD, "little"))


def with_workers(
    records: tuple[tuple[int, ...], ...], *, running: int = WORKERS, shift: int = 0
) -> list[dict[str, Any]]:
    """Share each record between processes, evaluate locally, open only the score."""
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(5 if running == WORKERS else 1)
    port = server.getsockname()[1]
    processes = [
        subprocess.Popen(
            [sys.executable, __file__, "--worker", str(i), str(port), str(shift if i == 1 else 0)]
        )
        for i in range(running)
    ]
    streams: dict[int, socket.socket] = {}
    try:
        while len(streams) < WORKERS:
            try:
                stream, _ = server.accept()
            except TimeoutError as error:
                raise ValueError("missing-worker") from error
            stream.settimeout(5)
            streams[receive(stream, 1)[0]] = stream
        rows = []
        for record in records:
            start = time.perf_counter()
            shares = share(record)
            split = time.perf_counter() - start
            start = time.perf_counter()
            for index, values in enumerate(shares):
                streams[index].sendall(b"".join(v.to_bytes(WORD, "little") for v in values))
            replies = [receive(streams[i], 2 * WORD) for i in range(WORKERS)]
            exchange = time.perf_counter() - start
            start = time.perf_counter()
            score = reconstruct([int.from_bytes(r[:WORD], "little") for r in replies])
            rows.append(
                {
                    "score": score,
                    "input_seconds": split,
                    "evaluate_seconds": max(int.from_bytes(r[WORD:], "little") for r in replies)
                    / 1e9,
                    "exchange_seconds": exchange,
                    "output_seconds": time.perf_counter() - start,
                    "payload_bytes": WORKERS * WORD * (len(record) + 1),
                    "rounds": 2,
                }
            )
        return rows
    finally:
        for stream in streams.values():
            stream.close()
        server.close()
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    timed = [name for name in rows[0] if name.endswith("_seconds")]
    return {name: statistics.median(row[name] for row in rows) for name in timed} | {
        "payload_bytes": rows[0]["payload_bytes"],
        "rounds": rows[0]["rounds"],
    }


def analyze(raw: dict[str, Any]) -> dict[str, Any]:
    expected = [reference(record) for record in RECORDS]
    require(raw["clear"] == expected, "clear-reference")
    for arm in ("paillier", "shares"):
        require(raw[arm] and raw[arm][0], "arm-missing")
        for repetition in raw[arm]:
            require([row["score"] for row in repetition] == expected, f"{arm}-output-differs")
    for repetition in raw["paillier"]:
        for row in repetition:
            require(row["shifted_result_accepted_as"] == row["score"] + 1, "malleability-control")
    require(raw["dishonest_worker_scores"] == [s + 1 for s in expected], "dishonest-control")
    require(raw["missing_worker"] == "missing-worker", "missing-worker-control")
    flat = {arm: [row for rep in raw[arm] for row in rep] for arm in ("paillier", "shares")}
    return {
        "scores": expected,
        "paillier": summary(flat["paillier"])
        | {"key_generation_seconds": statistics.median(raw["key_generation_seconds"])},
        "shares": summary(flat["shares"]),
        "wrong_results_detected": {"paillier": False, "shares": False},
    }


def measure(repetitions: int) -> dict[str, Any]:
    keys, generation = [], []
    for _ in range(repetitions):
        start = time.perf_counter()
        keys.append(Paillier.generate())
        generation.append(time.perf_counter() - start)
    try:
        with_workers(RECORDS, running=WORKERS - 1)
    except ValueError as error:
        missing = str(error)
    else:
        missing = "accepted"
    return {
        "clear": [reference(record) for record in RECORDS],
        "key_generation_seconds": generation,
        "paillier": [[under_encryption(key, record) for record in RECORDS] for key in keys],
        "shares": [with_workers(RECORDS) for _ in range(repetitions)],
        "dishonest_worker_scores": [row["score"] for row in with_workers(RECORDS, shift=1)],
        "missing_worker": missing,
    }


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def main() -> None:
    if sys.argv[1:2] == ["--worker"]:
        worker(*(int(value) for value in sys.argv[2:5]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, choices=range(1, 11), default=5)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    dirty = bool(git("status", "--porcelain"))
    raw = measure(options.repetitions)
    report = {
        "version": VERSION,
        "source_head": git("rev-parse", "HEAD"),
        "source_dirty": dirty,
        "approved": False,
        "workload": {"weights": WEIGHTS, "bias": BIAS, "records": RECORDS},
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
        },
        "attested_execution": {
            "status": "not-run",
            "reason": "No enclave hardware, quote verifier or trust root is available.",
        },
        "analysis": analyze(raw),
        "raw": raw,
    }
    if options.output:
        options.output.write_text(json.dumps(report, sort_keys=True, indent=1) + "\n")
    print(json.dumps(report["analysis"], indent=1))


if __name__ == "__main__":
    main()
