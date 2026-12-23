"""Matched protected inference (#82) and the generative claim boundary (#96)."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from python.fzkml_math.protected import Paillier  # noqa: E402


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / f"experiments/{name}/run.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load("s05_protected_inference")


class ProtectedInferenceTests(unittest.TestCase):
    def test_all_arms_give_the_reference_score(self) -> None:
        # A small key keeps the test quick. The measured run uses 2048 bits.
        key = Paillier.generate(256)
        expected = [run.reference(record) for record in run.RECORDS]
        self.assertEqual(
            [run.under_encryption(key, record)["score"] for record in run.RECORDS], expected
        )
        self.assertEqual([row["score"] for row in run.with_workers(run.RECORDS)], expected)

    def test_dishonest_and_missing_workers(self) -> None:
        shifted = run.with_workers(run.RECORDS[:1], shift=1)
        self.assertEqual(shifted[0]["score"], run.reference(run.RECORDS[0]) + 1)
        with self.assertRaisesRegex(ValueError, "missing-worker"):
            run.with_workers(run.RECORDS, running=2)

    def test_two_shares_fit_every_record(self) -> None:
        shares = run.share(run.RECORDS[0])
        for other in run.RECORDS:
            third = [
                (x - a - b) % run.PRIME for x, a, b in zip(other, shares[0], shares[1], strict=True)
            ]
            total = [sum(column) % run.PRIME for column in zip(*shares[:2], third, strict=True)]
            self.assertEqual(total, [x % run.PRIME for x in other])
        with self.assertRaisesRegex(ValueError, "missing-output-share"):
            run.reconstruct([1, 2])
        with self.assertRaisesRegex(ValueError, "record-domain"):
            run.share((17, 0, 0, 0))

    def test_retained_run_recomputes_and_refuses_changes(self) -> None:
        path = ROOT / "experiments/s05_protected_inference/observed-v1.json"
        report = json.loads(path.read_bytes())
        self.assertEqual(run.analyze(report["raw"]), report["analysis"])
        self.assertFalse(report["source_dirty"] or report["approved"])
        self.assertEqual(report["attested_execution"]["status"], "not-run")

        def wrong_score(raw: dict[str, Any]) -> None:
            raw["shares"][0][0]["score"] += 1

        def hidden_malleability(raw: dict[str, Any]) -> None:
            raw["paillier"][0][0]["shifted_result_accepted_as"] -= 1

        def dropped_arm(raw: dict[str, Any]) -> None:
            raw["paillier"] = []

        changes: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (wrong_score, "shares-output-differs"),
            (hidden_malleability, "malleability-control"),
            (dropped_arm, "arm-missing"),
        ]
        for change, reason in changes:
            raw = copy.deepcopy(report["raw"])
            change(raw)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                run.analyze(raw)


class GenerativeClaimTests(unittest.TestCase):
    def test_manifest_counts_the_full_path_and_claims_no_proof(self) -> None:
        path = ROOT / "experiments/s05_generative_claims/claims-v1.json"
        manifest = json.loads(path.read_bytes())
        fixture = json.loads((ROOT / "experiments/m5_s03_families/fixture-v1.json").read_bytes())
        families = load("m5_s03_families")
        diffusion, agent = (
            manifest["workloads"][name] for name in ("diffusion", "world_model_and_agent")
        )
        denoised = families.denoising(fixture[diffusion["toy"]])
        self.assertEqual(diffusion["evaluations"], denoised["denoiser_calls"])
        rollout = families.world(fixture[agent["toy"]])
        self.assertEqual(agent["evaluations"], rollout["total_environment_steps"])
        for workload in (diffusion, agent):
            for claim in workload["claims"].values():
                self.assertIn(claim["proof"], ("not-run", "not-applicable"))
        self.assertEqual(manifest["follow_up"]["status"], "specified, not run")
        self.assertFalse(manifest["approved"])


if __name__ == "__main__":
    unittest.main()
