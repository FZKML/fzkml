"""The S05 study catalogue names real files, tests and issues, and the gate record recomputes."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from experiments.s05_evidence.gate_seeds import capability  # noqa: E402

HERE = ROOT / "experiments/s05_evidence"
ISSUES = {19, 53, 63, 64, 65, 76, *range(78, 97), 103, 104, 105, 106, 119}


def digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def tests_in(module: str) -> set[str]:
    tree = ast.parse((ROOT / (module.replace(".", "/") + ".py")).read_text())
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def check(catalogue: dict[str, Any]) -> None:
    studies = catalogue["studies"]
    if catalogue["approved"] is not False:
        raise ValueError("approved")
    if {i for s in studies for i in s["issues"]} != ISSUES:
        raise ValueError("issue-coverage")
    for study in studies:
        if not (study["mutations"] and study["still_needs"] and study["does_not_show"]):
            raise ValueError("incomplete-study")
        for path, expected in {**study["records"], **study["fixtures"]}.items():
            if digest(ROOT / path) != expected:
                raise ValueError(f"digest: {path}")
        modules = re.findall(r"tests\.\w+", " ".join(study["check"]))
        for name in study["mutations"]:
            module, _, function = name.rpartition(".")
            if module not in modules or function not in tests_in(module):
                raise ValueError(f"unknown-mutation: {name}")
        for path in re.findall(r"[\w/]+\.(?:py|toml)", " ".join(study["rerun"])):
            if not (ROOT / path).is_file():
                raise ValueError(f"unknown-command: {path}")


class EvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalogue: dict[str, Any] = json.loads((HERE / "studies-v1.json").read_bytes())
        self.gate: dict[str, Any] = json.loads((HERE / "gate-seeds-v1.json").read_bytes())

    def test_catalogue_matches_files_tests_and_issues(self) -> None:
        check(self.catalogue)

    def test_catalogue_drift_is_refused(self) -> None:
        def drop(c: dict[str, Any]) -> None:
            c["studies"] = [s for s in c["studies"] if 119 not in s["issues"]]

        for reason, change in (
            ("approved", lambda c: c.update(approved=True)),
            ("issue-coverage", drop),
            ("incomplete-study", lambda c: c["studies"][0].update(mutations=[])),
            ("digest", lambda c: c["studies"][0]["records"].update({"README.md": "sha256:0"})),
            ("unknown-mutation", lambda c: c["studies"][0].update(mutations=["tests.x.y"])),
            ("unknown-command", lambda c: c["studies"][0].update(rerun=["python gone.py"])),
        ):
            changed = copy.deepcopy(self.catalogue)
            change(changed)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                check(changed)

    def test_gate_record_recomputes_from_genuine_rounds(self) -> None:
        self.assertFalse(self.gate["source_dirty"] or self.gate["approved"])
        self.assertEqual(capability(self.gate["native"]), self.gate["capability"])
        self.assertEqual([a["seed"] for a in self.gate["capability"]["attempts"]], [17, 23, 41])

    def test_gate_record_refuses_mock_missing_or_altered_rounds(self) -> None:
        def rounds(n: dict[str, Any]) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = n["attempts"][0]["rounds"]
            return result

        for reason, change in (
            ("proof-mode", lambda n: n.update(proof_mode="mock")),
            ("seed", lambda n: n["attempts"].pop(0)),
            ("differs", lambda n: rounds(n)[0].update(model=99)),
            ("without-proof", lambda n: rounds(n)[0]["prove_seconds"].pop()),
        ):
            native = copy.deepcopy(self.gate["native"])
            change(native)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                capability(native)


if __name__ == "__main__":
    unittest.main()
