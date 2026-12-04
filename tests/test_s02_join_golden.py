"""Golden and reference-file drift checks for the ported ideal join fixture (issue #197).

New test; it applies the checks of the upstream `scripts/run_s02_join_exhaustive.py`
(codex/s02/join-exhaustive cf8ba25c230e442a54ae71586c5f6cd6ffb21a5b) without its
evidence-writing command, which is not ported.
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from python.fzkml_math.data_lineage import canonical
from python.fzkml_math.join_exhaustive import experiment

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/vectors/synthetic/join-exhaustive-v1.json"


class JoinGoldenTests(unittest.TestCase):
    def test_reference_files_and_golden_result_unchanged(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        self.assertEqual(fixture["classification"], "ideal-plaintext-reference")
        for name, expected in fixture["reference_files"].items():
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), expected, name)
        result = {k: v for k, v in experiment().items() if k != "catalogs"}
        self.assertEqual(canonical(result), canonical(fixture["expected"]))


if __name__ == "__main__":
    unittest.main()
