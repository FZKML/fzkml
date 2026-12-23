"""Certified frontier and sampling cases retained from PR #126."""

from __future__ import annotations

import itertools
import json
import unittest
from fractions import Fraction as F
from pathlib import Path

from python.fzkml_math.progress import (
    Frontier,
    capacity,
    client_admission,
    miss_probability,
    pipeline,
    sampled_audit,
)

ROOT = Path(__file__).resolve().parents[1]
VECTOR = json.loads(
    (ROOT / "tests/vectors/synthetic/certified-frontier-v1.json").read_text(encoding="utf-8")
)


class FrontierTests(unittest.TestCase):
    def test_completed_and_descendant_checks_do_not_certify_missing_ancestor(self) -> None:
        f = Frontier()
        f.add("a", "genesis", 1, f.context)
        f.add("b", "a", 2, f.context)
        f.evidence("b", "a", f.context, True)
        self.assertNotIn("b", f.certified)
        with self.assertRaises(ValueError):
            f.release("b", require_real_proof=False)
        f.evidence("a", "genesis", f.context, True)
        self.assertEqual(f.release("b", require_real_proof=False)["assurance"], "simulation-only")
        with self.assertRaisesRegex(ValueError, "real-release"):
            f.release("b")

    def test_stale_context_parent_duplicate_and_conflicting_release(self) -> None:
        f = Frontier()
        for name in ("a", "fork"):
            f.add(name, "genesis", 1, f.context)
            f.evidence(name, "genesis", f.context, True)
        f.release("a", require_real_proof=False)
        with self.assertRaises(ValueError):
            f.release("fork", require_real_proof=False)
        with self.assertRaises(ValueError):
            f.add("a", "genesis", 1, f.context)
        with self.assertRaises(ValueError):
            f.add("wrong", "a", 3, f.context)
        with self.assertRaises(ValueError):
            f.evidence("a", "wrong", f.context, True)
        with self.assertRaises(ValueError):
            f.evidence("a", "genesis", "other-session", True)
        with self.assertRaises(ValueError):
            f.evidence("a", "genesis", f.context, False)

    def test_withheld_data_and_rollback_preserve_accepted_state(self) -> None:
        f = Frontier()
        f.add("a", "genesis", 1, f.context)
        f.evidence("a", "genesis", f.context, True)
        f.release("a", require_real_proof=False)
        f.add("b", "a", 2, f.context)
        f.add("c", "b", 3, f.context)
        f.evidence("c", "b", f.context, True)
        f.evidence("b", "a", f.context, False)
        self.assertEqual(f.invalid, {"b", "c"})
        self.assertEqual(f.released, "a")
        with self.assertRaises(ValueError):
            f.release("c", require_real_proof=False)
        with self.assertRaises(ValueError):
            f.evidence("c", "b", f.context, True)
        f.add("retry", "a", 2, f.context)
        f.available.remove("retry")
        f.evidence("retry", "a", f.context, True)
        with self.assertRaises(ValueError):
            f.release("retry", require_real_proof=False)

    def test_staleness_is_not_reinterpreted_as_fresh(self) -> None:
        self.assertEqual(client_admission(1, 4, 2, True), "stale")
        self.assertEqual(client_admission(2, 4, 2, True), "admitted")
        self.assertEqual(client_admission(4, 4, 2, False), "unavailable")
        with self.assertRaises(ValueError):
            client_admission(5, 4, 2, True)

    def test_pipeline_is_bounded_monotone_and_counts_rework(self) -> None:
        for w in (1, 2, 4, 8):
            clean = pipeline(w)
            bad = pipeline(w, fail_height=4)
            self.assertLessEqual(clean["maximum_speculative_depth"], w)
            self.assertLessEqual(bad["maximum_speculative_depth"], w)
            self.assertEqual(clean["rollback_count"], 0)
            self.assertEqual(bad["rollback_count"], 1)
            self.assertGreater(
                F(bad["time_to_certified_quality_seconds"]),
                F(clean["time_to_certified_quality_seconds"]),
            )
            self.assertGreater(bad["issued_proof_jobs"], clean["issued_proof_jobs"])
            for result in (clean, bad):
                heights = [r["certified_height"] for r in result["trace"]]
                self.assertEqual(sorted(heights), heights)
                self.assertEqual(heights[-1], 16)
                self.assertLessEqual(F(result["certified_per_second"]), F(4))


class ExactSamplingTests(unittest.TestCase):
    def test_without_replacement_matches_independent_enumeration(self) -> None:
        for total in range(1, 9):
            for bad in range(total + 1):
                for k in range(total + 1):
                    choices = list(itertools.combinations(range(total), k))
                    good = sum(all(i >= bad for i in subset) for subset in choices)
                    self.assertEqual(miss_probability(total, bad, k), F(good, len(choices)))
        for values in ((0, 0, 0), (3, 4, 1), (3, 1, 4), (True, 0, 0)):
            with self.assertRaises(ValueError):
                miss_probability(*values)

    def test_synthetic_capacity_vector(self) -> None:
        for case in VECTOR["capacity"]:
            with self.subTest(case["id"]):
                compute = F(case["compute_seconds"])
                prove = F(case["prove_worker_seconds"])
                self.assertEqual(1 / compute, F(case["expected_training_capacity"]))
                self.assertEqual(case["workers"] / prove, F(case["expected_prover_capacity"]))
                self.assertEqual(
                    capacity(compute, prove, case["workers"]), F(case["expected_upper_bound"])
                )
        with self.assertRaises(ValueError):
            capacity(F(0), F(2), 8)

    def test_synthetic_sampling_vector_matches_sequential_draws(self) -> None:
        for case in VECTOR["sampling"]:
            with self.subTest(case["id"]):
                total, bad, samples = case["total"], case["bad"], case["samples"]
                # Independent derivation: draw one step at a time without replacement.
                sequential = F(1)
                for drawn in range(samples):
                    sequential *= F(max(total - bad - drawn, 0), total - drawn)
                self.assertEqual(sequential, F(case["expected_miss"]))
                self.assertEqual(miss_probability(total, bad, samples), sequential)
                self.assertLessEqual(sequential, (1 - F(bad, total)) ** samples)
                self.assertEqual(1 - sequential, F(case["expected_detection"]))

    def test_sampled_audit_is_never_labelled_a_complete_proof(self) -> None:
        for case in VECTOR["sampling"]:
            report = sampled_audit(case["total"], case["bad"], case["samples"])
            self.assertEqual(report["kind"], "sampled-audit")
            self.assertIs(report["complete_execution_proof"], False)
            self.assertEqual(report["unchecked_steps"], case["total"] - case["samples"])
            self.assertEqual(F(report["detection_probability"]), F(case["expected_detection"]))

    def test_pipeline_reports_exclusions_and_simulation_scope(self) -> None:
        report = pipeline(4)
        self.assertEqual(report["kind"], "exact-discrete-event-simulation")
        self.assertEqual(
            [client["reason"] for client in report["excluded_clients"]], ["stale", "unavailable"]
        )
        self.assertGreater(F(report["time_to_certified_quality_seconds"]), 0)
