"""Certified frontier and sampling cases retained from PR #126 through PR #276."""

from __future__ import annotations

import itertools
import json
import runpy
import unittest
from fractions import Fraction as F
from pathlib import Path

from python.fzkml_math.progress import (
    Frontier,
    capacity,
    client_admission,
    miss_probability,
    pipeline,
    trace_assurance,
)

ROOT = Path(__file__).resolve().parents[1]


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

    def test_capacity_and_fixed_bad_step_examples(self) -> None:
        # Original arithmetic. The manuscript-derived vector of PR #276 is not included;
        # experiments/s05_certified_frontier/README.md records its digest.
        self.assertEqual(capacity(F(1, 5), F(2), 8), F(4))
        self.assertEqual(capacity(F(1, 2), F(1, 8), 1), F(2))
        # One bad step among N, k distinct samples: detection is exactly k/N.
        self.assertEqual(1 - miss_probability(100_000, 1, 1_000), F(1, 100))
        exact = miss_probability(100_000, 1_000, 1_000)
        with_replacement = (1 - F(1, 100)) ** 1_000
        self.assertLess(exact, with_replacement)
        self.assertGreater(exact, 0)
        self.assertEqual(miss_probability(10, 3, 8), 0)
        self.assertEqual(miss_probability(10, 0, 10), 1)
        for compute, prove, workers in ((F(0), F(2), 8), (F(1), F(0), 8), (F(1), F(1), 0)):
            with self.assertRaises(ValueError):
                capacity(compute, prove, workers)

    def test_a_sample_is_never_labelled_a_complete_check(self) -> None:
        for samples in range(17):
            for bad in (0, 1, 16):
                row = trace_assurance(16, bad, samples)
                self.assertEqual(row["label"] == "every-step-checked", samples == 16)
        # Certain detection is still a sample: 14 of 16 steps cannot miss three bad ones.
        certain = trace_assurance(16, 3, 14)
        self.assertEqual(certain["detection_probability"], "1")
        self.assertEqual(certain["label"], "sampled-audit")
        self.assertEqual(trace_assurance(16, 0, 16)["detection_probability"], "no-bad-step")


class RetainedSimulationTests(unittest.TestCase):
    def test_retained_observation_regenerates_exactly(self) -> None:
        directory = ROOT / "experiments/s05_certified_frontier"
        module = runpy.run_path(str(directory / "run.py"))
        self.assertEqual(
            json.loads((directory / "observation-v1.json").read_bytes()), module["observe"]()
        )
