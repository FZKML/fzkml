"""Generate supplementary count, roster and header edge vectors for fzknum-1.0.0.

Only the independent Fraction oracle in `reference/numeric.py` is used; no Rust code,
binding or circuit is called. `assets/public/numeric-v1.json` is not read or changed.
Run without arguments to rewrite `assets/public/numeric-v1-edges.json`, or with
`--check` to confirm that the committed file equals a fresh generation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reference.numeric import CONTRACT_VERSION, HEADER, decode, encode, evaluate  # noqa: E402

FIXTURE_VERSION = "numeric-v1-edges"
PATH = ROOT / "assets/public/numeric-v1-edges.json"

# Literal batches: count 4 at each client position, uniform rosters (1,1,1) and
# (4,4,4), and two negative aggregate ties (numerator/denominator = -25.5 and -24.5).
VALID = [
    ("counts-1-1-1", (-5, [7, -9, 11], [3, 4, -2], [1, 1, 1])),
    ("counts-4-4-4", (-7, [-13, 21, 5], [9, -17, 30], [4, 4, 4])),
    ("count-4-client-0", (12, [-20, 6, 31], [-4, 8, -30], [4, 1, 1])),
    ("count-4-client-1", (12, [-20, 6, 31], [-4, 8, -30], [1, 4, 1])),
    ("count-4-client-2", (12, [-20, 6, 31], [-4, 8, -30], [1, 1, 4])),
    ("negative-tie-even-quotient", (-32, [-29, 0, 0], [0, 0, 0], [1, 2, 1])),
    ("negative-tie-odd-quotient", (-32, [-31, 0, 0], [0, 0, 0], [1, 2, 1])),
]


def with_count(data: bytes, client: int, value: int) -> bytes:
    offset = 40 + 20 * client
    return data[:offset] + struct.pack("<I", value) + data[offset + 4 :]


def with_header(data: bytes, features: int, clients: int, scale: int) -> bytes:
    return data[:8] + struct.pack("<HHI", features, clients, scale) + data[16:]


def invalid_cases() -> list[tuple[str, str, bytes]]:
    """(case, input class, bytes). The class names the field the bytes violate."""
    base = encode(1, [2, -3, 4], [-5, 6, -7], [1, 2, 3])
    cases = []
    for client in range(3):
        for value in (0, 5, 0x80000000):
            data = with_count(base, client, value)
            cases.append((f"count-{value:#x}-client-{client}", "count", data))
    zeros = base
    for client in range(3):
        zeros = with_count(zeros, client, 0)
    cases.append(("counts-all-zero", "count", zeros))
    for clients in (0, 2, 4):
        cases.append((f"header-clients-{clients}", "header", with_header(base, 1, clients, 16)))
    cases.append(("header-scale-8", "header", with_header(base, 1, 3, 8)))
    for tag in (b"FZKNUM02", b"FZKNUM00", b"fzknum01"):
        cases.append((f"header-tag-{tag.decode()}", "header", tag + base[8:]))
    # A roster of 0, 2 or 4 clients encoded at its own length (24 + 20*clients bytes),
    # so that only a decoder which trusts the declared client count would accept it.
    for clients in (0, 2, 4):
        rows = b"".join(base[24 + 20 * (i % 3) : 44 + 20 * (i % 3)] for i in range(clients))
        shaped = HEADER[:10] + struct.pack("<H", clients) + HEADER[12:] + base[16:24] + rows
        cases.append((f"shape-clients-{clients}-length-{len(shaped)}", "length", shaped))
    return cases


def oracle_error(data: bytes) -> str:
    try:
        decode(data)
    except ValueError as error:
        return str(error)
    raise AssertionError("edge vector accepted by the oracle")


def build() -> str:
    valid = []
    for case, args in VALID:
        data = encode(*args)
        valid.append({"case": case, "canonical_hex": data.hex(), "expected": evaluate(data)})
    invalid = [
        {"case": case, "class": kind, "hex": data.hex(), "oracle_error": oracle_error(data)}
        for case, kind, data in invalid_cases()
    ]
    document = {
        "contract_version": CONTRACT_VERSION,
        "fixture_version": FIXTURE_VERSION,
        "contract_sha256": hashlib.sha256(
            (ROOT / "specs/numeric-contract-v1.json").read_bytes()
        ).hexdigest(),
        "oracle": "Python standard-library fractions.Fraction; no Rust bindings",
        "generator": "scripts/generate_numeric_edge_vectors.py",
        "supplements": "assets/public/numeric-v1.json (unchanged)",
        "seed": None,
        "valid": valid,
        "invalid": invalid,
    }
    return json.dumps(document, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare instead of writing")
    args = parser.parse_args()
    text = build()
    if args.check:
        if PATH.read_text() != text:
            print(PATH.name + " differs from a fresh generation", file=sys.stderr)
            sys.exit(1)
    else:
        PATH.write_text(text)
    print(PATH.name, hashlib.sha256(text.encode()).hexdigest())
