"""Public synthetic checkpoint and memory cases retained from PRs #125 and #156."""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
import tracemalloc
from typing import Any


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def word(index: int) -> bytes:
    return ((index * 6364136223846793005 + 17) % (1 << 64)).to_bytes(8, "little")


def checkpoint(
    context: dict[str, Any], sequence: int, offset: int, prefix: bytes
) -> dict[str, Any]:
    return {
        "context": digest(context),
        "sequence": sequence,
        "offset": offset,
        "prefix_sha256": hashlib.sha256(prefix).hexdigest(),
    }


def check_checkpoint(
    record: dict[str, Any], context: dict[str, Any], sequence: int, offset: int, prefix: bytes
) -> None:
    require(0 <= offset <= context["n"] and len(prefix) == offset * 8, "checkpoint-offset")
    require(record == checkpoint(context, sequence, offset, prefix), "checkpoint-binding-or-replay")


def check_external(payload: bytes, count: int, expected_hash: str) -> None:
    require(
        len(payload) == count * 8 and hashlib.sha256(payload).hexdigest() == expected_hash,
        "external-witness-truncated-or-changed",
    )


def memory_case(n: int, strategy: str) -> dict[str, Any]:
    if n not in (64, 256, 1024) or strategy not in ("ram", "recompute", "external-memory"):
        raise ValueError("bounded-reference-policy")
    tracemalloc.start()
    prepare_start = time.perf_counter()
    fixed = hashlib.sha256()
    for i in range(n):
        fixed.update(word(i))
    expected = fixed.hexdigest()
    statement = digest({"relation": "synthetic-witness-hash-v1", "n": n, "witness": expected})
    prepare_seconds = time.perf_counter() - prepare_start
    started = time.perf_counter()
    generated = read_bytes = written = storage_peak = 0
    result = ""
    if strategy == "ram":
        values = [word(i) for i in range(n)]
        generated = n
        result = hashlib.sha256(b"".join(values)).hexdigest()
    elif strategy == "recompute":
        for _ in range(2):
            h = hashlib.sha256()
            for i in range(n):
                h.update(word(i))
                generated += 1
            result = h.hexdigest()
            if result != expected:
                raise ValueError("recomputed-witness-changed")
    else:
        with tempfile.TemporaryFile() as witness:
            for i in range(n):
                written += witness.write(word(i))
                generated += 1
            witness.flush()
            storage_peak = witness.tell()
            witness.seek(0)
            h = hashlib.sha256()
            while block := witness.read(256):
                read_bytes += len(block)
                h.update(block)
            result = h.hexdigest()
    elapsed = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    if result != expected:
        raise ValueError("statement-witness-mismatch")
    return {
        "n": n,
        "strategy": strategy,
        "statement_sha256": statement,
        "witness_sha256": result,
        "prepare_seconds": prepare_seconds,
        "reference_compute_seconds": elapsed,
        "peak_python_allocated_bytes": peak,
        "prepare_generated_records": n,
        "compute_generated_records": generated,
        "application_file_read_bytes": read_bytes,
        "application_file_write_bytes": written,
        "temporary_file_bytes_peak": storage_peak,
        "peak_process_rss_bytes": None,
        "peak_vram_bytes": None,
        "prove_seconds": None,
        "verify_seconds": None,
        "proof_outcome": "not-run",
    }
