"""The retained backend comparison and its isolated dependency lock (#64, #65)."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "experiments/s05_backends"
sys.path[:0] = [str(HERE), str(ROOT / "scripts"), str(ROOT)]
from check_ci_inventory import validate_experiment_inventory  # noqa: E402

SPEC = importlib.util.spec_from_file_location("s05_backends_run", HERE / "run.py")
assert SPEC and SPEC.loader
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)


class BackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report: dict[str, Any] = json.loads((HERE / "observed-v1.json").read_bytes())

    def test_analysis_recomputes_from_raw_runs(self) -> None:
        analysis = json.loads(json.dumps(run.analyze(self.report["raw"])))
        self.assertEqual(analysis, self.report["analysis"])
        self.assertEqual(self.report["profile"], run.PROFILE)
        self.assertFalse(self.report["source_dirty"])
        self.assertFalse(self.report["approved"])
        self.assertEqual(sorted(self.report["not_run"]), ["attestation", "gpu", "recursion"])

    def test_altered_runs_are_refused(self) -> None:
        def narrower_relation(raw: dict[str, Any]) -> None:
            raw["backends"][-1]["runs"][0]["report"]["statement_sha256"] = "0" * 64

        def accepted_negative(raw: dict[str, Any]) -> None:
            raw["backends"][0]["runs"][0]["report"]["wrong_witness"] = "accepted"

        def different_proof(raw: dict[str, Any]) -> None:
            raw["kernels"]["parallel"][0]["report"]["transcript_sha256"][1] = "0" * 64

        def relabelled_build(raw: dict[str, Any]) -> None:
            raw["round"]["serial"] = raw["round"]["parallel"]

        changes: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (narrower_relation, "backend-relation-differs"),
            (accepted_negative, "backend-negative"),
            (different_proof, "parallel-kernel-changed"),
            (relabelled_build, "round-build-identity"),
        ]
        for change, reason in changes:
            raw = copy.deepcopy(self.report["raw"])
            change(raw)
            with self.assertRaisesRegex(ValueError, reason):
                run.analyze(raw)


class InventoryTests(unittest.TestCase):
    def test_lock_and_inventory_must_match(self) -> None:
        validate_experiment_inventory(ROOT)
        names = ("compliance/experiment-dependencies.json", "compliance/files.json")
        lock = "experiments/s05_backends/Cargo.lock"
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory)
            for name in (*names, lock):
                (copied / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, copied / name)
            validate_experiment_inventory(copied)
            inventory = json.loads((copied / names[0]).read_text())
            for field, reason in (("sha256", "differs"), ("selected_license", "not approved")):
                changed = copy.deepcopy(inventory)
                changed["dependencies"][0][field] = "0" * 64
                (copied / names[0]).write_text(json.dumps(changed))
                with self.assertRaisesRegex(ValueError, reason):
                    validate_experiment_inventory(copied)

    def test_project_lock_gains_no_experiment_crate(self) -> None:
        packages = tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
        names = {p["name"] for p in packages}
        self.assertFalse(names & {"ark-gm17", "ark-marlin", "ark-poly-commit", "rayon"})


if __name__ == "__main__":
    unittest.main()
