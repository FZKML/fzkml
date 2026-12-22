"""#148: paired local and ordinary federated baseline on one preregistered cell, offline."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/s03_paired_cell"))
sys.path.insert(0, str(ROOT / "src"))
import paired_cell as cell  # noqa: E402


def attempts(result: Mapping[str, Any], arm: str, seed: int) -> list[dict[str, Any]]:
    return [r for r in result["attempts"] if r["arm"] == arm and r["seed"] == seed]


def completed(result: Mapping[str, Any], arm: str, seed: int) -> dict[str, Any]:
    return next(r for r in attempts(result, arm, seed) if r["status"] == "completed")


class PairedCellTests(unittest.TestCase):
    result: dict[str, Any]
    wall: dict[str, float]

    @classmethod
    def setUpClass(cls) -> None:
        cls.result, cls.wall = cell.execute()

    def test_selected_cell_is_preregistered_and_arms_share_inputs(self) -> None:
        plan = cell.preregistration()
        self.assertIn(self.result["cell"], plan["cells"])
        self.assertEqual(self.result["paired_seeds"], plan["seeds"])
        self.assertEqual(self.result["plan"]["sha256"], cell.PLAN_SHA256)
        self.assertTrue(self.result["intentional_differences"])
        for realized in self.result["realized_population"]:
            seed = realized["seed"]
            with self.subTest(seed=seed):
                rows = attempts(self.result, "L", seed) + attempts(self.result, "F", seed)
                self.assertEqual({r["train_sha256"] for r in rows}, {realized["train_sha256"]})
                self.assertEqual(
                    {json.dumps(r["split_sha256"], sort_keys=True) for r in rows},
                    {json.dumps(realized["split_sha256"], sort_keys=True)},
                )
                self.assertEqual(len({json.dumps(r["budget"], sort_keys=True) for r in rows}), 1)
                self.assertEqual((realized["train_entities"], realized["train_rows"]), (32, 32))
                self.assertEqual(realized["duplicate_clusters"], 32)
                self.assertEqual(realized["sources"], {"0": 8, "1": 8, "2": 8, "3": 8})
                self.assertEqual(realized["corrupted_labels"], 0)
                self.assertEqual(realized["held_out_entities"], {"future": 24, "site": 24})

    def test_paired_split_digest_mismatch_rejected(self) -> None:
        local, federated = completed(self.result, "L", 1), completed(self.result, "F", 1)
        cell.pair(local, federated)
        for split in cell.SPLITS:
            with self.subTest(split=split):
                changed = copy.deepcopy(federated)
                changed["split_sha256"][split] = cell.digest("another split")
                with self.assertRaisesRegex(cell.PilotError, "paired-split-mismatch"):
                    cell.pair(local, changed)
        train, test = cell.population(cell.SELECTED, 1)
        other = copy.deepcopy(test)
        other["future"][0]["x"] += 1e-9
        drifted, _ = cell.run_attempt("F", 1, 1, train, other)
        with self.assertRaisesRegex(cell.PilotError, "paired-split-mismatch"):
            cell.pair(local, drifted)
        self.assertIn("paired-split-mismatch", self.result["negative_controls"])

    def test_interrupted_run_preserved_as_incomplete(self) -> None:
        stopped = [r for r in self.result["attempts"] if r["status"] == "incomplete"]
        self.assertEqual(len(stopped), 1)
        record = stopped[0]
        self.assertEqual((record["arm"], record["seed"], record["attempt"]), ("F", 0, 1))
        self.assertEqual(record["completed_steps_per_participant"], 2)
        self.assertEqual(record["consumed_row_gradients"], 64)
        self.assertEqual(record["holdout_predictions"], 0)
        self.assertIsNone(record["quality"])
        self.assertIsNone(record["final_models"])
        self.assertEqual(record["reason"], "deliberate-stop-after-2-of-6-steps")
        arms = self.result["arms"]
        self.assertEqual(arms["F"]["attempts"], {"completed": 20, "failed": 0, "incomplete": 1})
        self.assertEqual(arms["L"]["attempts"], {"completed": 20, "failed": 0, "incomplete": 0})
        self.assertEqual(arms["F"]["consumed_row_gradients"], 20 * 192 + 64)
        self.assertEqual(self.result["pairs"][0]["attempts"], {"L": 1, "F": 2})
        with self.assertRaisesRegex(cell.PilotError, "paired-attempt-not-completed"):
            cell.pair(completed(self.result, "L", 0), record)

    def test_unretried_interruption_is_a_missing_pair_not_imputed(self) -> None:
        stops = {("F", 0, 1): 2, ("F", 0, 2): 5}
        result, _ = cell.execute(seeds=[0, 1], interruptions=stops)
        self.assertEqual([m["seed"] for m in result["missing_pairs"]], [0])
        self.assertEqual(result["missing_pairs"][0]["completed_arms"], ["L"])
        self.assertEqual([p["seed"] for p in result["pairs"]], [1])
        self.assertEqual(result["arms"]["F"]["attempts"]["incomplete"], 2)
        self.assertEqual(result["arms"]["F"]["seeds_with_completed_attempt"], [1])
        only = completed(result, "F", 1)["quality"]["future"]["mse"]
        self.assertEqual(result["arms"]["F"]["future_mean_mse"], only)
        future = result["paired_local_minus_federated_mse"]["future"]
        self.assertEqual(future["complete_seed_pairs"], 1)

    def test_failed_attempts_counted_and_not_compared(self) -> None:
        def overflowing(
            cell_: Mapping[str, Any], seed: int
        ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
            train, test = cell.population(cell_, seed)
            if seed == 2:
                for row in train:
                    row["x"] *= 1e300
            return train, test

        result, wall = cell.execute(seeds=[1, 2], populate=overflowing)
        for arm in cell.EXECUTED:
            with self.subTest(arm=arm):
                self.assertEqual(
                    result["arms"][arm]["attempts"], {"completed": 1, "failed": 2, "incomplete": 0}
                )
                self.assertTrue(all(r["quality"] is None for r in attempts(result, arm, 2)))
        self.assertEqual([m["seed"] for m in result["missing_pairs"]], [2])
        bundle = cell.result_bundle(result, wall, "1" * 40)
        cell.validate_result_bundle(bundle)
        outcome = {r["run_id"]: r["outcome"]["status"] for r in bundle["results"]}
        self.assertEqual(outcome["synthetic:s03-paired-cell-F-seed-2"], "failed")

    def test_protected_and_proof_arms_marked_unexecuted(self) -> None:
        for arm in ("P", "Z"):
            with self.subTest(arm=arm):
                self.assertEqual(self.result["arms"][arm]["status"], "unexecuted")
                self.assertEqual(self.result["arms"][arm]["attempts"], 0)
                self.assertFalse([r for r in self.result["attempts"] if r["arm"] == arm])
                train, test = cell.population(cell.SELECTED, 0)
                with self.assertRaisesRegex(cell.PilotError, "unexecutable-arm"):
                    cell.run_attempt(arm, 0, 1, train, test)
        self.assertEqual({r["arm"] for r in self.result["attempts"]}, {"L", "F"})
        self.assertIn("does not decide the four-arm hypothesis", self.result["scope"])

    def test_result_rows_reuse_the_result_schema(self) -> None:
        bundle = cell.result_bundle(self.result, self.wall, "1" * 40)
        cell.validate_result_bundle(bundle)
        rows = {r["run_id"]: r for r in bundle["results"]}
        self.assertEqual(len(rows), 4 * 20)
        for arm in ("P", "Z"):
            row = rows[f"synthetic:s03-paired-cell-{arm}-seed-0"]
            self.assertEqual((row["outcome"]["status"], row["repetitions"]), ("not-run", []))
        stopped, retried = rows["synthetic:s03-paired-cell-F-seed-0"]["repetitions"]
        self.assertEqual((stopped["status"], stopped["excluded"]), ("inconclusive", True))
        self.assertEqual((retried["status"], retried["excluded"]), ("successful", False))

    def test_reproduction_is_deterministic(self) -> None:
        again, wall = cell.execute()
        self.assertEqual(cell.digest(again), cell.digest(self.result))
        self.assertEqual(again, self.result)
        self.assertEqual(set(wall), set(self.wall))
        self.assertEqual(
            self.result["utility"]["release_id"],
            cell.digest(
                {
                    "cell": cell.SELECTED,
                    "arm": "F",
                    "model_id": "s03-paired-cell-linear",
                    "model_version": "1",
                    "seeds": list(range(20)),
                    "final_models": [completed(again, "F", s)["final_models"] for s in range(20)],
                }
            ).removeprefix("sha256:"),
        )

    def test_cli_run_writes_a_validated_record(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "pilot" / "cell.json"
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(cell.main(["run", "--output", str(output)]), 0)
            self.assertIn(cell.digest(self.result), printed.getvalue())
            document = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(document["result_digest"], cell.digest(self.result))
        self.assertEqual(document["result"], self.result)
        cell.validate_result_bundle(document["result_1_1_0"])

    def test_checked_in_evidence_reproduces(self) -> None:
        evidence = json.loads((ROOT / cell.EVIDENCE).read_text(encoding="utf-8"))
        self.assertEqual(evidence["result"], self.result)
        self.assertEqual(evidence["result_digest"], cell.digest(self.result))
        self.assertIs(evidence["run"]["source_dirty"], False)
        self.assertEqual(
            cell.check(ROOT / cell.EVIDENCE)["result_digest"], cell.digest(self.result)
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cell.json"
            edited = copy.deepcopy(evidence)
            edited["result"]["arms"]["F"]["future_mean_mse"] = 0.01
            path.write_text(json.dumps(edited), encoding="utf-8")
            with self.assertRaisesRegex(cell.PilotError, "evidence-digest-differs"):
                cell.check(path)
            edited["result_digest"] = cell.digest(edited["result"])
            path.write_text(json.dumps(edited), encoding="utf-8")
            with self.assertRaisesRegex(cell.PilotError, "evidence-not-reproduced"):
                cell.check(path)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cell.main(["check", "--evidence", str(path)]), 1)
                self.assertEqual(cell.main(["check", "--evidence", temp + "/absent"]), 2)


if __name__ == "__main__":
    unittest.main()
