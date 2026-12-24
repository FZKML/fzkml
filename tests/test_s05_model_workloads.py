"""Bounded M5 references, the proved-case oracle and stored-run negatives (#88-#95, #53)."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any

from fzkml_models.adapters import (
    ComponentMessage,
    heterogeneous,
    heterogeneous_sensitivity_squared,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/m5"))
import cases  # noqa: E402
import run  # noqa: E402
from workloads import (  # noqa: E402
    Interaction,
    authorized_edges,
    correspondence,
    cosine_gate,
    graph,
    language,
    neural,
    robust,
    time_series,
    transfer,
)


class WorkloadTests(unittest.TestCase):
    def test_sum_is_insufficient_and_median_can_change_by_diameter(self) -> None:
        result = robust()
        self.assertEqual(result["same_sum"], [0, 0])
        self.assertEqual(result["different_medians"], [0, -2])
        self.assertEqual(result["adjacent_medians"], [-4, 4])
        self.assertTrue(result["outlier_hits_target_with_mean"])
        self.assertFalse(result["outlier_hits_target_with_median"])
        self.assertEqual(result["expected_output"], [1, 0])
        self.assertFalse(cosine_gate((0, 0), (1, 0)))
        self.assertFalse(cosine_gate((-1, 1), (1, 0)))
        self.assertFalse(cosine_gate((4, 4), (1, 0)))

    def test_independent_neural_fixture_backpropagates_in_both_layers(self) -> None:
        result = neural()
        self.assertEqual(result["expected_inference_output"], [-2])
        self.assertEqual(result["raw_gradient"], [12, -6, -6, -6])
        self.assertEqual(result["expected_training_output"], [-2, 3, 0, 3])
        self.assertEqual(result["integer_class_correct"], {"-1": 0, "1": 1})
        self.assertEqual(result["rational_class_correct"], {"-1": 2, "1": 1})

    def test_adaptation_and_retrieval_have_distinct_outputs(self) -> None:
        result = language()
        self.assertLess(result["baseline_correct"], result["adapted_correct"])
        self.assertEqual(result["public_query_matches"], ("public-1",))
        self.assertEqual(result["restricted_query_matches"], ("public-1", "internal-1"))
        self.assertTrue(result["unfiltered_canary_visible"])
        self.assertFalse(result["public_canary_visible"])

    def test_generated_canary_is_retained_under_naive_release(self) -> None:
        result = transfer()
        self.assertTrue(result["synthetic_generation_memorized_canary"])
        self.assertTrue(result["distillation"]["raw_unique_canary_disclosed"])
        self.assertFalse(result["distillation"]["cohort_release_canary_disclosed"])
        self.assertEqual(result["privacy_mechanism"], "none")

    def test_unpaired_views_cannot_select_the_predictor(self) -> None:
        result = correspondence()
        self.assertTrue(result["marginals_equal"])
        self.assertEqual(result["paired_correct"], {"equal": 2, "opposite": 2})
        self.assertEqual(result["fixed_identity_correct"], {"equal": 2, "opposite": 0})
        self.assertEqual(result["best_deterministic_unpaired_worst_case_correct"], 1)
        self.assertTrue(result["swapped_ids_change_optimum"])
        self.assertEqual(result["missing_modality_rows_abstained"], 1)

    def test_graph_enforces_user_cap_and_rejects_unknown_links(self) -> None:
        row = Interaction("u", "a", "a")
        with self.assertRaisesRegex(ValueError, "duplicate-edge"):
            authorized_edges([row, row], {"u": "a"})
        with self.assertRaisesRegex(ValueError, "user-contribution-cap"):
            authorized_edges(
                [row, Interaction("u", "a", "b"), Interaction("u", "a", "c")], {"u": "a"}
            )
        with self.assertRaisesRegex(ValueError, "unauthorized-edge"):
            authorized_edges([row], {"u": "b"})
        self.assertEqual(graph()["top1_hits"], 2)
        self.assertEqual(graph()["unauthorized_join_rejected"], "unauthorized-edge")

    def test_forecasting_counts_nonparticipation_and_leaves_temporal_gap(self) -> None:
        result = time_series()
        self.assertEqual((result["invited"], result["completed"], result["admitted"]), (4, 3, 2))
        self.assertEqual(result["sources"]["mountain"]["payload_bytes"], 0)
        self.assertTrue(result["sources"]["south"]["completed"])
        self.assertFalse(result["sources"]["south"]["admitted"])
        self.assertLess(result["training_times"][1], result["test_times"][0])
        comparison = result["availability_comparison"]
        self.assertEqual(comparison["forecast_cutoffs"], [11, 15])
        schedules = comparison["schedules"]
        expected = {"staggered": (4, 3, 2, 2, 1), "intermittent": (4, 2, 1, 3, 1)}
        self.assertEqual(set(schedules), set(expected))
        for name, totals in expected.items():
            schedule = schedules[name]
            self.assertEqual(
                tuple(
                    schedule[key]
                    for key in (
                        "invited",
                        "completed",
                        "admitted",
                        "missed_deadlines",
                        "late_completions",
                    )
                ),
                totals,
            )
            self.assertEqual(set(schedule["sources"]), set(result["sources"]))
        intermittent = schedules["intermittent"]["sources"]
        self.assertEqual(intermittent["north"]["modeled_completion_ms"], 15)
        self.assertTrue(intermittent["north"]["missed_deadline"])
        self.assertTrue(intermittent["south"]["admitted"])
        self.assertIsNone(intermittent["coast"]["modeled_available_at_ms"])
        self.assertFalse(intermittent["coast"]["completed"])


class ProvedCaseTests(unittest.TestCase):
    def test_oracle_matches_the_other_two_references(self) -> None:
        expected = cases.expected()
        self.assertEqual(expected["median"]["median-retained"], robust()["expected_output"])
        self.assertEqual(expected["train"]["train-retained"], neural()["expected_training_output"])
        vectors = json.loads((ROOT / "experiments/s06_robust_neural/vectors-v1.json").read_bytes())
        for vector, name in zip(
            vectors["neural"], ("train-retained", "train-zero-relu"), strict=True
        ):
            self.assertEqual(tuple(vector["input"]), cases.TRAIN[name])
            self.assertEqual(expected["train"][name], vector["weights_after"])

    def test_eligibility_agrees_with_the_adapter_reference(self) -> None:
        values = cases.ELIGIBILITY["eligibility-delta"]
        rows = [values[i : i + 10] for i in range(2, 32, 10)]
        masks = tuple(tuple(bool(row[4 + a]) for a in range(2)) for row in rows)
        messages = tuple(
            ComponentMessage(
                client=f"client-{i}",
                values=tuple(
                    Fraction(row[6 + a] + row[8 + a]) if mask[a] else None for a in range(2)
                ),
                kind="initialization-delta",
                initialization="shared",
                hidden_state="declared",
            )
            for i, (row, mask) in enumerate(zip(rows, masks, strict=True))
        )
        reference = heterogeneous(
            messages,
            masks,
            tuple(Fraction(row[3]) for row in rows),
            (Fraction(1), Fraction(-2)),
            "shared",
            ("declared",) * 3,
            "client",
            Fraction(4),
        )
        output = cases.eligibility(values)
        proved = [Fraction(output[3], output[4]), Fraction(output[5], output[6])]
        self.assertEqual(list(reference), proved)
        self.assertEqual(proved, [3, Fraction(-5, 3)])
        self.assertEqual(cases.zero_padded(values), [2, Fraction(-7, 4)])

    def test_hidden_state_alone_moves_the_release_within_the_whole_client_bound(self) -> None:
        report = cases.participation()
        hidden = report["hidden_state_only"]
        change = [Fraction(value) for value in hidden["output_change"]]
        self.assertEqual(change, [0, Fraction(-4, 3)])
        bound = heterogeneous_sensitivity_squared(
            tuple(tuple(row) for row in report["eligible"]),
            (Fraction(1), Fraction(1), Fraction(2)),
            Fraction(4),
        )
        self.assertEqual(Fraction(hidden["whole_client_squared_l2_bound"]), bound)
        self.assertLessEqual(sum(value * value for value in change), bound)
        self.assertEqual(report["influence_share"], [["1/2", "0"], ["1/2", "1/3"], ["0", "2/3"]])

    def test_eligibility_reference_refuses_each_invalid_message(self) -> None:
        valid = cases.ELIGIBILITY["eligibility-delta"]
        for reason, index, value in (
            ("mixed-message-kind", 12, 1),
            ("initial-state", 23, 0),
            ("value-in-absent-component", 11, 2),
            ("update-shape-or-norm", 10, 4),
        ):
            changed = list(valid)
            changed[index] = value
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                cases.eligibility(changed)

    def test_equal_norm_opposing_updates_pass_and_diverge(self) -> None:
        result = cases.harmful()["opposing_updates"]
        first, second = result["changed_client_squared_norms"]
        self.assertEqual(first, second)
        self.assertLessEqual(first, result["both_satisfy_norm_bound"])
        loss = result["squared_error_to_target"]
        self.assertEqual((loss["positive"], loss["before"], loss["negative"]), (0, 13, 52))

    def test_flipped_label_step_is_valid_and_worse_than_no_step(self) -> None:
        clean, flipped = cases.TRAIN["train-clean-label"], cases.TRAIN["train-flipped-label"]
        self.assertEqual(clean[:5], flipped[:5])
        self.assertEqual(clean[5], -flipped[5])
        result = cases.harmful()["label_poisoning"]
        loss = {
            name: Fraction(result[name]["heldout_half_squared_error"])
            for name in ("before", "clean_step", "poisoned_step")
        }
        self.assertLess(loss["clean_step"], loss["before"])
        self.assertLess(loss["before"], loss["poisoned_step"])
        self.assertEqual(result["poisoned_step"]["heldout_correct"], 0)

    def test_out_of_norm_update_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "update-shape-or-norm"):
            cases.median((4, 4, *cases.MEDIAN["median-retained"][2:]))


class StoredRunTests(unittest.TestCase):
    """Mutations of the retained run. No proof is generated here."""

    def setUp(self) -> None:
        self.report: dict[str, Any] = json.loads(
            (ROOT / "experiments/m5/observed-x86_64.json").read_bytes()
        )

    def reject(self, message: str) -> None:
        with self.assertRaisesRegex(Exception, message):
            run.validate(self.report, current_tree=False)

    def test_retained_run_is_clean_and_unapproved(self) -> None:
        run.validate(self.report, current_tree=False)
        self.assertFalse(self.report["source_dirty"])
        self.assertFalse(self.report["approved"])

    def test_wrong_output_missing_negative_and_other_source_are_refused(self) -> None:
        original = copy.deepcopy(self.report)
        self.report["attempts"][0]["relations"][2]["cases"][0]["output"][0] += 1
        self.reject("proof-and-reference-outputs-differ")
        self.report = copy.deepcopy(original)
        rejected = self.report["attempts"][0]["relations"][0]["cases"][0]["rejected"]
        rejected[rejected.index("other-key")] = "output"
        self.reject("missing-substitution-check")
        self.report = copy.deepcopy(original)
        self.report["attempts"][0]["relation_source_sha256"] = "0" * 64
        self.reject("binary-built-from-other-relation-source")
        self.report = copy.deepcopy(original)
        self.report["harmful_updates"]["label_poisoning"]["poisoned_step"]["heldout_correct"] = 4
        self.reject("harmful-update-report-differs")
        self.report = copy.deepcopy(original)
        self.report["participation"]["influence_share"][0][0] = "1/3"
        self.reject("participation-report-differs")
        self.report = copy.deepcopy(original)
        self.report["observations"]["93"]["proof_status"] = "proved"
        self.reject("reference-observations-differ")

    def test_mock_mode_approval_and_failed_only_runs_are_refused(self) -> None:
        original = copy.deepcopy(self.report)
        self.report["proof_mode"] = "mock"
        self.reject("genuine-groth16")
        self.report = copy.deepcopy(original)
        self.report["approved"] = True
        self.reject("False was expected")
        self.report = copy.deepcopy(original)
        self.report["attempts"] = [{"outcome": "timeout", "wall_seconds": 1.0}]
        self.reject("no-completed-proof-run")

    def test_failed_process_becomes_a_result_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fails"
            binary.write_text("#!/bin/sh\nexit 3\n")
            binary.chmod(0o755)
            row = run.attempt(binary, 5)
            self.assertEqual((row["outcome"], row["exit_code"]), ("failed", 3))
            binary.write_text("#!/bin/sh\nexec sleep 5\n")
            self.assertEqual(run.attempt(binary, 1)["outcome"], "timeout")


if __name__ == "__main__":
    unittest.main()
