"""Retained and current inventories preserve scope and refuse mixed PQ claims."""

import copy
import hashlib
import json
import subprocess
import unittest
from pathlib import Path

from python.fzkml_math.pq_audit import audit

ROOT = Path(__file__).resolve().parents[1]


class PostQuantumAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = json.loads((ROOT / "experiments/s08-assurance/pq-main-v2.json").read_text())
        self.config = self.snapshot["configurations"][0]

    def test_retained_bytes_and_current_primitive_sources_match_the_audit(self) -> None:
        retained = self.snapshot["retained_inventory"]
        self.assertEqual(
            hashlib.sha256((ROOT / retained["path"]).read_bytes()).hexdigest(), retained["sha256"]
        )
        root = f"https://github.com/FZKML/fzkml/blob/{self.config['source_commit']}/"
        for primitive in self.config["primitives"]:
            self.assertTrue(primitive["source"].startswith(root))
            path = primitive["source"].removeprefix(root)
            content = subprocess.check_output(
                ["git", "show", f"{self.config['source_commit']}:{path}"], cwd=ROOT
            )
            self.assertEqual(hashlib.sha256(content).hexdigest(), primitive["source_sha256"])

    def test_retained_configurations_and_current_main_remain_unapproved(self) -> None:
        retained = json.loads((ROOT / "experiments/s02-protected/pq-inventory-v1.json").read_text())
        for configuration in [*retained["configurations"], self.config]:
            self.assertFalse(audit(configuration)["full_stack_pq_supported"])
        self.assertFalse(audit(self.config)["performance_eligible"])

    def test_known_classical_or_unknown_primitive_refuses_whole_stack_claim(self) -> None:
        mixed = copy.deepcopy(self.config)
        mixed["claimed_full_stack_pq"] = True
        mixed["independent_review"] = True
        mixed["review_reference"] = "synthetic fixture review"
        for row in mixed["primitives"]:
            row.update(quantum_status="reviewed", review_evidence="synthetic fixture evidence")
        for status in ("vulnerable", "unknown", "candidate"):
            with self.subTest(status=status):
                mixed["primitives"][0]["quantum_status"] = status
                with self.assertRaisesRegex(ValueError, "unsupported-full-stack"):
                    audit(mixed)

    def test_transcript_slot_is_required_for_the_current_snapshot(self) -> None:
        incomplete = copy.deepcopy(self.config)
        incomplete["primitives"] = [
            row for row in incomplete["primitives"] if row["role"] != "transcript"
        ]
        with self.assertRaisesRegex(ValueError, "incomplete-or-duplicate"):
            audit(incomplete)
