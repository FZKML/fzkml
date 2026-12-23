"""The mutation runner itself: it must not report a kill that did not happen."""

from __future__ import annotations

import importlib
import unittest
from typing import Any

# By name: a static import would give mypy two names for this script once scripts/ is on its path.
runner: Any = importlib.import_module("scripts.check_regression_mutations")
FILE = "src/fzkml_transcript/sampling.py"


class RegressionMutations(unittest.TestCase):
    def test_every_topic_has_mutations_with_exactly_one_anchor(self) -> None:
        for rows in runner.load()["topics"].values():
            for row in rows:
                self.assertNotEqual(runner.mutated(row), (runner.ROOT / row["file"]).read_text())

    def test_a_moved_anchor_is_an_error(self) -> None:
        for old in ("no such line", "raise ValueError("):
            with self.assertRaisesRegex(ValueError, "mutation-anchor"):
                runner.mutated({"file": FILE, "old": old, "new": "", "assumption": "x"})

    def test_a_survivor_and_a_broken_module_are_both_reported(self) -> None:
        row = {"file": FILE, "test": "test_transcript_privacy", "assumption": "x"}
        harmless = row | {"old": "no inferred DP amplification", "new": "none"}
        broken = row | {"old": "def validate_law(", "new": "def validate_law(("}
        found = list(runner.problems({"topics": {"t": [harmless, broken]}}))
        self.assertEqual(
            [line.split(" although")[0] for line in found],
            ["test_transcript_privacy: pass", "test_transcript_privacy: broken"],
        )


if __name__ == "__main__":
    unittest.main()
