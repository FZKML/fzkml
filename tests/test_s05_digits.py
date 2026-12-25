"""The digits run (#90): reference checks on made-up rows, and the retained record recomputes."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.m5.cases import score  # noqa: E402
from experiments.s05_digits import run  # noqa: E402

PLAN: dict[str, Any] = json.loads(run.PLAN.read_bytes())
RECORD = run.HERE / "observed-v1.json"
COUNTS: dict[str, run.Counts] = {
    "train": {"-1": [90, 40, 10, 4, 1], "1": [2, 5, 12, 50, 80]},
    "heldout": {"-1": [40, 20, 5, 3, 1], "1": [1, 3, 8, 20, 40]},
}


def fake_native() -> dict[str, Any]:
    """Stands in for the prover, so these tests make no proof."""
    first = run.small_arms(PLAN, 0, COUNTS["train"], COUNTS["heldout"])
    model = first["final_weights"]["I"]
    rows = {
        "train": [(t["input"], t["output"]) for t in first["trace"]],
        "inference": [([*model, x], [score(model, x)]) for x in run.FEATURES],
    }
    timing = {"native_seconds": 1e-7, "prove_seconds": 1.0, "verify_seconds": 0.002}
    native: dict[str, Any] = {"proof_mode": "genuine-groth16-local-setup"}
    for name, pairs in rows.items():
        proofs = [
            {"input": i, "output": o, "proof_bytes": 128, "changed_output_refused": True, **timing}
            for i, o in pairs
        ]
        native[name] = {"constraints": 1, "setup_seconds": 1.0, "proofs": proofs}
    return native


class DigitsTests(unittest.TestCase):
    def test_reader_rejects_wrong_rows_and_keeps_two_digits(self) -> None:
        good = [",".join(["3"] * 64 + [str(d)]) for d in (0, 1, 7)]
        bad = [",".join(["3"] * 63 + ["0"]), ",".join(["17"] * 64 + ["0"])]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rows"
            path.write_text("\n".join(good))
            self.assertEqual([y for _, y in run.read(path, 3)], [-1, 1])
            with self.assertRaisesRegex(ValueError, "row-count"):
                run.read(path, 4)
            for line, reason in zip(bad, ("row-shape", "pixel-range"), strict=True):
                path.write_text(line)
                with self.assertRaisesRegex(ValueError, reason):
                    run.read(path, 1)

    def test_feature_uses_only_the_centre_and_stays_in_the_proved_range(self) -> None:
        blank, full = [0] * 64, [16] * 64
        self.assertEqual((run.feature(blank), run.feature(full)), (-2, 2))
        for i in run.CENTRE:
            full[i] = 0
        self.assertEqual(run.feature(full), -2)

    def test_float_arm_takes_the_same_gradient_as_the_integer_arm(self) -> None:
        weights, x, y = [1, 1, -2, 1], 2, 1
        change = run.exact_change(weights, x, y)
        expected = [w - float(c) for w, c in zip(weights, change, strict=True)]
        self.assertEqual(run.float_step([float(w) for w in weights], x, y), expected)

    def test_wrong_proof_outputs_and_missing_seeds_are_refused(self) -> None:
        large = [{"-1": 1.0, "1": 1.0, "balanced": 1.0}] * 10
        native = fake_native()
        run.analyze(PLAN, COUNTS, large, native)
        with self.assertRaisesRegex(ValueError, "missing-seed"):
            run.analyze(PLAN, COUNTS, large[:9], native)
        changed = copy.deepcopy(native)
        changed["train"]["proofs"][3]["output"][0] += 1
        with self.assertRaisesRegex(ValueError, "proof-differs"):
            run.analyze(PLAN, COUNTS, large, changed)
        changed = copy.deepcopy(native)
        changed["inference"]["proofs"].pop()
        with self.assertRaisesRegex(ValueError, "proof-differs"):
            run.analyze(PLAN, COUNTS, large, changed)
        with self.assertRaisesRegex(ValueError, "proof-mode"):
            run.analyze(PLAN, COUNTS, large, {**native, "proof_mode": "mock"})

    @unittest.skipUnless(RECORD.exists(), "the dataset run is not retained yet")
    def test_retained_record_recomputes(self) -> None:
        record = json.loads(RECORD.read_bytes())
        self.assertIs(record["approved"], False)
        self.assertIs(record["source_dirty"], False)
        self.assertEqual(
            record["source_files"], {name: run.sha(ROOT / name) for name in run.SOURCES}
        )
        analysis = run.analyze(PLAN, record["counts"], record["large_arm"], record["native"])
        self.assertEqual(json.loads(json.dumps(analysis)), record["analysis"])


if __name__ == "__main__":
    unittest.main()
