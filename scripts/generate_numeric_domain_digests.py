"""Digests of the whole `fzknum-1.0.0` input domain, computed by the oracle only.

The relation factors into finite tables: one local update per (w, x, y) and one rounded
division per (numerator, divisor). `docs/NUMERIC-DOMAIN-CHECK.md` explains why agreement on
both tables is agreement on every batch. Rust recomputes the same digests from the host code
in `crates/fzkml-core/tests/numeric_whole_domain.rs`. This file never calls Rust.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import struct
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reference.numeric import CONTRACT_VERSION, encode, evaluate  # noqa: E402

OUTPUT = ROOT / "specs/numeric-domain-v1.json"
VALUES = range(-32, 33)
NAMES = ("predictions", "gradients", "updates")


def local_rows(w: int) -> tuple[bytes, dict[str, list[int]]]:
    """(prediction, gradient, update) as i16le for every x, then every y, and the columns."""
    pairs = [(x, y) for x in VALUES for y in VALUES]
    pairs += pairs[:2]  # 4225 = 3 * 1408 + 1: fill the last batch, then cut the repeats
    columns: dict[str, list[int]] = {name: [] for name in NAMES}
    for i in range(0, len(pairs), 3):
        xs, ys = zip(*pairs[i : i + 3], strict=True)
        result = evaluate(encode(w, list(xs), list(ys), [1, 1, 1]))
        for name, column in columns.items():
            values = result[name]
            assert isinstance(values, list)
            column.extend(values)
    kept = {name: column[: 65 * 65] for name, column in columns.items()}
    rows = zip(*(kept[name] for name in NAMES), strict=True)
    return b"".join(struct.pack("<hhh", *row) for row in rows), kept


def aggregate_rows(updates: list[set[int]]) -> bytes:
    """(divisor, numerator, output) as i16le for every aggregate some valid batch reaches.

    `updates[k]` holds the local updates reachable from the k-th weight; the three clients
    share that weight. A set of integers is a bit mask, offset by 80 per unit of count.
    """
    reach = dict.fromkeys(range(3, 13), 0)
    for values in updates:
        spread = {c: sum(1 << (c * (u + 80)) for u in values) for c in range(1, 5)}
        for counts in itertools.combinations_with_replacement(range(1, 5), 3):
            mask = 1
            for count in counts:
                mask = _sum(mask, spread[count])
            reach[sum(counts)] |= mask
    rows = []
    for d, mask in reach.items():
        for bit in range(mask.bit_length()):
            if mask >> bit & 1:
                n = bit - 80 * d
                rows.append(struct.pack("<hhh", d, n, round(Fraction(n, d))))
    return b"".join(rows)


def _sum(left: int, right: int) -> int:
    """Mask of all pairwise sums."""
    result = 0
    while right:
        low = right & -right
        result |= left << (low.bit_length() - 1)
        right ^= low
    return result


def build() -> dict[str, object]:
    local = [local_rows(w) for w in VALUES]
    aggregate = aggregate_rows([set(columns["updates"]) for _, columns in local])
    return {
        "version": "numeric-domain-v1",
        "contract_version": CONTRACT_VERSION,
        "contract_sha256": hashlib.sha256(
            (ROOT / "specs/numeric-contract-v1.json").read_bytes()
        ).hexdigest(),
        "generated_by": "scripts/generate_numeric_domain_digests.py (reference/numeric.py only)",
        "local_update": {
            "rows_per_digest": 65 * 65,
            "row": "prediction, gradient, update as i16le; x ascending, then y ascending",
            "reached": {
                name: [min(min(r[1][name]) for r in local), max(max(r[1][name]) for r in local)]
                for name in NAMES
            },
            "sha256_by_w_from_minus_32": [hashlib.sha256(r[0]).hexdigest() for r in local],
        },
        "aggregate": {
            "rows": len(aggregate) // 6,
            "row": "divisor, numerator, output as i16le; divisor, then numerator ascending",
            "sha256": hashlib.sha256(aggregate).hexdigest(),
        },
    }


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
