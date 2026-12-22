"""Reproduce #184's synthetic split and test a checksum-refreshed false result."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from specifications.data_outcomes.industrial_pilot import (
    ARTIFACTS,
    HERE,
    ROOT,
    read,
    run_bundle,
    sha,
    verify_bundle,
    write,
)


class IndustrialPilotTests(unittest.TestCase):
    def test_against_retained_artifacts_and_reject_changed_result(self) -> None:
        archive = ROOT / "experiments/s03_industrial_evidence"
        archived_manifest = read(archive / "manifest.json")
        self.assertEqual(
            archived_manifest["source"]["commit"],
            "83683d517d39caa70fbca2142d9425995fce6de0",
        )
        cards = read(HERE / "sector-cards-v1.json")
        Draft202012Validator(read(HERE / "sector-schema-v1.json")).validate(cards)
        self.assertTrue(all(card["FZKML_deployment_outcome"] is False for card in cards["cards"]))
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "run"
            generated = run_bundle(folder)
            self.assertEqual(generated["artifacts"], archived_manifest["artifacts"])
            for name in ARTIFACTS:
                self.assertEqual((folder / name).read_bytes(), (archive / name).read_bytes())
            splits = read(folder / "splits.json")
            self.assertEqual(
                tuple(len(splits[name]) for name in ("train", "temporal", "sites", "excluded")),
                (96, 16, 24, 152),
            )
            self.assertEqual(verify_bundle(folder), generated)

            result_path = folder / "result.json"
            result = json.loads(result_path.read_bytes())
            result["weights"][0] = "0"
            write(result_path, result)
            generated["artifacts"]["result.json"] = sha(result_path)
            write(folder / "manifest.json", generated)
            with self.assertRaisesRegex(ValueError, "pilot-data-split-or-metric-mismatch"):
                verify_bundle(folder)
