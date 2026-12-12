"""Edge vectors, header tags and rejection codes of fzknum-1.0.0 without torch.

The reference oracle is always exercised. The Rust CLI part runs when a built
`fzkml-contract` is found (`FZKML_CONTRACT_BIN`, `$CARGO_TARGET_DIR` or `target/`), and
the binding part runs when `fzkml_native` is installed; otherwise those parts skip.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reference.numeric import HEADER, decode, encode, evaluate  # noqa: E402

EDGES = ROOT / "assets/public/numeric-v1-edges.json"
TAGS = (b"FZKNUM02", b"FZKNUM00", b"fzknum01")
BASE = encode(1, [2, -3, 4], [-5, 6, -7], [1, 2, 3])
NA = "not applicable"


def contract_binary() -> Path | None:
    candidates = []
    if os.environ.get("FZKML_CONTRACT_BIN"):
        candidates.append(Path(os.environ["FZKML_CONTRACT_BIN"]))
    for target in (os.environ.get("CARGO_TARGET_DIR"), str(ROOT / "target")):
        if target:
            candidates += [Path(target) / "release/fzkml-contract"]
            candidates += [Path(target) / "debug/fzkml-contract"]
    return next((path for path in candidates if path.is_file()), None)


def binding() -> ModuleType | None:
    if importlib.util.find_spec("fzkml_native") is None:
        return None
    return importlib.import_module("fzkml_native._native")


BINARY = contract_binary()
NATIVE = binding()


def cli(args: list[str], stdin: bytes = b"") -> tuple[int, str, str]:
    assert BINARY is not None
    result = subprocess.run(
        [str(BINARY), *args], input=stdin, capture_output=True, timeout=10, check=False
    )
    return result.returncode, result.stdout.decode().strip(), result.stderr.decode().strip()


def cli_evaluate(data: bytes) -> tuple[int, str, str]:
    return cli(["evaluate"], data.hex().encode() + b"\n")


def oracle_code(data: bytes) -> str:
    try:
        decode(data)
    except ValueError as error:
        return str(error)
    return "accepted"


def binding_code(data: bytes) -> str:
    assert NATIVE is not None
    try:
        NATIVE.evaluate_batch(data)
    except ValueError as error:
        return str(error)
    return "accepted"


def at(data: bytes, offset: int, packed: bytes) -> bytes:
    return data[:offset] + packed + data[offset + len(packed) :]


def edges() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(EDGES.read_text())
    return document


# Each failure class: an example batch (or CLI-only invocation) and the code returned by
# the oracle, the CLI and the binding. The same rows appear in specs/NUMERIC-CONTRACT.md.
BATCH_CLASSES: dict[str, tuple[list[bytes], str, str, str]] = {
    "Length other than 84 bytes": (
        [b"", BASE[:83], BASE + b"\0", BASE[:24], BASE[:64], BASE + BASE[24:44]],
        "canonical-length-or-header",
        "canonical-hex",
        "canonical-length",
    ),
    "Header tag other than FZKNUM01": (
        [tag + BASE[8:] for tag in TAGS],
        "canonical-length-or-header",
        "canonical-length-or-header",
        "canonical-length-or-header",
    ),
    "Features, clients or scale other than 1, 3, 16": (
        [at(BASE, 8, struct.pack("<H", 2))]
        + [at(BASE, 10, struct.pack("<H", clients)) for clients in (0, 2, 4)]
        + [at(BASE, 12, struct.pack("<I", 8))],
        "canonical-length-or-header",
        "canonical-length-or-header",
        "canonical-length-or-header",
    ),
    "Weight or input outside [-32, 32]": (
        [at(BASE, 16, struct.pack("<q", 33)), at(BASE, 24, struct.pack("<q", -33))]
        + [at(BASE, 72, struct.pack("<q", -(1 << 63)))],
        "integer-range",
        "input-range",
        "input-range",
    ),
    "Count outside 1..4": (
        [at(BASE, 40 + 20 * i, struct.pack("<I", v)) for i in range(3) for v in (0, 5, 1 << 31)],
        "integer-range",
        "count-range",
        "count-range",
    ),
}
CLI_CLASSES: dict[str, tuple[list[tuple[list[str], bytes]], str]] = {
    "CLI stdin not 168 lowercase hex digits": (
        [
            (["evaluate"], BASE.hex().upper().encode()),
            (["evaluate"], BASE.hex().encode() + b"\r\n"),
            (["evaluate"], BASE.hex()[:-1].encode() + b"g"),
        ],
        "canonical-hex",
    ),
    "CLI stdin not UTF-8": ([(["evaluate"], b"\xff" * 168)], "input-encoding"),
    "CLI round divisor outside 1..16 or numerator outside ±2^20": (
        [(["round", "1", "0"], b""), (["round", "1", "17"], b""), (["round", "1048577", "1"], b"")],
        "division-range",
    ),
    "Non-integer CLI argument": (
        [(["round", "x", "1"], b""), (["check", "1.5"], BASE.hex().encode())],
        "integer",
    ),
}


def documented_rows() -> dict[str, list[str]]:
    text = (ROOT / "specs/NUMERIC-CONTRACT.md").read_text()
    section = text.split("## Rejection codes", 1)[1].split("\n## ", 1)[0]
    table = [line.strip() for line in section.splitlines() if line.startswith("|")]
    rows = {}
    for line in table[2:]:  # skip the header and separator rows
        cells = [cell.strip().replace("`", "") for cell in line.strip("|").split("|")]
        rows[cells[0]] = cells[1:]
    return rows


class EdgeFixtureOracleTests(unittest.TestCase):
    def test_fixture_is_a_fresh_oracle_generation(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "generate_numeric_edge_vectors", ROOT / "scripts/generate_numeric_edge_vectors.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.build(), EDGES.read_text())

    def test_identity_and_oracle_results(self) -> None:
        fixture = edges()
        contract = (ROOT / "specs/numeric-contract-v1.json").read_bytes()
        self.assertEqual(fixture["contract_sha256"], hashlib.sha256(contract).hexdigest())
        self.assertEqual(fixture["fixture_version"], "numeric-v1-edges")
        for case in fixture["valid"]:
            self.assertEqual(evaluate(bytes.fromhex(case["canonical_hex"])), case["expected"])
        for case in fixture["invalid"]:
            data = bytes.fromhex(case["hex"])
            with self.assertRaises(ValueError) as caught:
                evaluate(data)
            self.assertEqual(str(caught.exception), case["oracle_error"], case["case"])

    def test_required_edges_are_present(self) -> None:
        fixture = edges()
        cases = {case["case"]: bytes.fromhex(case["hex"]) for case in fixture["invalid"]}
        for client in range(3):
            for value in (0, 5, 1 << 31):
                data = cases[f"count-{value:#x}-client-{client}"]
                self.assertEqual(struct.unpack_from("<I", data, 40 + 20 * client)[0], value)
                self.assertEqual(data[: 40 + 20 * client], BASE[: 40 + 20 * client])
        zeros = cases["counts-all-zero"]
        self.assertEqual(
            [struct.unpack_from("<I", zeros, 40 + 20 * i)[0] for i in range(3)], [0] * 3
        )
        for clients in (0, 2, 4):
            data = cases[f"header-clients-{clients}"]
            self.assertEqual((len(data), struct.unpack_from("<H", data, 10)[0]), (84, clients))
        counts = [decode(bytes.fromhex(case["canonical_hex"]))[3] for case in fixture["valid"]]
        for expected in ([1, 1, 1], [4, 4, 4], [4, 1, 1], [1, 4, 1], [1, 1, 4]):
            self.assertIn(expected, counts)
        ties = [
            Fraction(case["expected"]["numerator"], case["expected"]["denominator"])
            for case in fixture["valid"]
        ]
        self.assertIn(Fraction(-51, 2), ties)
        self.assertIn(Fraction(-49, 2), ties)

    def test_other_header_tags_refused_by_oracle(self) -> None:
        self.assertEqual(oracle_code(BASE), "accepted")
        for tag in TAGS:
            self.assertEqual(oracle_code(tag + BASE[8:]), "canonical-length-or-header")
        self.assertEqual(HEADER[:8], b"FZKNUM01")


class AggregationReadingTests(unittest.TestCase):
    """#28 criterion 2 holds as the count-weighted mean of the clients' rounded updates."""

    def test_output_is_count_weighted_mean_of_rounded_updates(self) -> None:
        fixture = json.loads((ROOT / "assets/public/numeric-v1.json").read_text())
        centralized_differs = 0
        for case in fixture["valid"]:
            data = bytes.fromhex(case["canonical_hex"])
            w, _, _, counts = decode(data)
            result = evaluate(data)
            updates, gradients = (
                cast(list[int], result["updates"]),
                cast(list[int], result["gradients"]),
            )
            weighted = sum(c * u for c, u in zip(counts, updates, strict=True))
            self.assertEqual(result["output"], round(Fraction(weighted, sum(counts))))
            gradient = sum(c * g for c, g in zip(counts, gradients, strict=True))
            centralized = w - round(Fraction(gradient, 4 * sum(counts)))
            centralized_differs += centralized != result["output"]
        self.assertEqual((len(fixture["valid"]), centralized_differs), (261, 35))

    def test_pinned_vector_where_one_centralized_step_differs(self) -> None:
        data = encode(30, [18, -8, -23], [21, -11, 23], [4, 4, 1])
        result = evaluate(data)
        self.assertEqual(result["updates"], [26, 30, 6])
        self.assertEqual((result["numerator"], result["denominator"]), (230, 9))
        self.assertEqual(result["output"], 26)
        self.assertEqual(result["gradients"], [15, 2, 95])
        # One centralized step on the count-weighted gradient: 30 - RNE(163/36) = 25.
        self.assertEqual(30 - round(Fraction(4 * 15 + 4 * 2 + 1 * 95, 4 * 9)), 25)
        if BINARY is not None:
            self.assertEqual(cli_evaluate(data), (0, "26", ""))


@unittest.skipIf(BINARY is None, "fzkml-contract is not built")
class EdgeFixtureCliTests(unittest.TestCase):
    def test_cli_matches_oracle_on_edge_fixture(self) -> None:
        fixture = edges()
        for case in fixture["valid"]:
            data = bytes.fromhex(case["canonical_hex"])
            self.assertEqual(cli_evaluate(data), (0, str(case["expected"]["output"]), ""))
        cli_code = {
            "count": "count-range",
            "header": "canonical-length-or-header",
            "length": "canonical-hex",
        }
        for case in fixture["invalid"]:
            found = cli_evaluate(bytes.fromhex(case["hex"]))
            self.assertEqual(found, (2, "", cli_code[case["class"]]), case["case"])

    def test_other_header_tags_refused_by_cli(self) -> None:
        self.assertEqual(cli_evaluate(BASE)[0], 0)
        for tag in TAGS:
            self.assertEqual(cli_evaluate(tag + BASE[8:]), (2, "", "canonical-length-or-header"))


class RejectionCodeTableTests(unittest.TestCase):
    """The contract's code table states what each implementation returns today."""

    def test_table_rows_match_the_measured_codes(self) -> None:
        rows = documented_rows()
        expected = {name: [o, c, b] for name, (_, o, c, b) in BATCH_CLASSES.items()}
        expected.update({name: [NA, code, NA] for name, (_, code) in CLI_CLASSES.items()})
        self.assertEqual(rows, expected)

    def test_oracle_column(self) -> None:
        for name, (examples, code, _, _) in BATCH_CLASSES.items():
            for data in examples:
                self.assertEqual(oracle_code(data), code, name)

    @unittest.skipIf(BINARY is None, "fzkml-contract is not built")
    def test_cli_column(self) -> None:
        for name, (examples, _, code, _) in BATCH_CLASSES.items():
            for data in examples:
                self.assertEqual(cli_evaluate(data), (2, "", code), name)
        for name, (invocations, code) in CLI_CLASSES.items():
            for args, stdin in invocations:
                self.assertEqual(cli(args, stdin), (2, "", code), name)

    @unittest.skipIf(NATIVE is None, "fzkml_native is not installed")
    def test_binding_column(self) -> None:
        for name, (examples, _, _, code) in BATCH_CLASSES.items():
            for data in examples:
                self.assertEqual(binding_code(data), code, name)


if __name__ == "__main__":
    unittest.main()
