"""Research contracts for #60, #61 and #62: statistics, audit, compression, evaluation.

The four test classes and their helpers come from `tests/test_privacy_performance.py` at
`6274a553cab1eb8e7d71d75a98e66d14de8f0852`. The only change is `GOLDEN`: the upstream file
read its numbers from an asset that is not ported. The inputs are synthetic teaching values,
and `tests/test_s02_research_checks.py` derives the expected values independently.
"""

from __future__ import annotations

import math
import unittest
from dataclasses import replace
from fractions import Fraction as F
from typing import Any, Literal

from fzkml_ci.validate import Invalid
from fzkml_research.audit import AuditPlan, Trial, audit
from fzkml_research.compression import (
    CompressionChain,
    Compressor,
    dense_bound_from_projection,
    encode,
    kernel_vector,
    norm_squared,
    replacement_l2_bound,
)
from fzkml_research.evaluation import (
    Classifier,
    HoldoutLedger,
    SyntheticRecord,
    counts,
    measured_gap,
    private_gap_certificate,
)
from fzkml_research.statistics import binomial_tail, lower_bound, rate_test_power, upper_bound

GOLDEN: dict[str, dict[str, Any]] = {
    "audit-ch48-2": {
        "verified_inputs": {
            "n_D": 1000,
            "events_D": 100,
            "n_D_prime": 1000,
            "events_D_prime": 0,
            "one_sided_error": 0.025,
            "delta": 1e-6,
        },
        "expected": {
            "p_lower": 0.0821053,
            "q_upper": 0.00368208,
            "epsilon_lower": 3.10451,
        },
        "tolerances": {"probability": 5e-8, "epsilon": 5e-6},
    },
    "fairness-ch56-4": {
        "verified_inputs": {
            "epsilon": 1,
            "beta": 0.01,
            "alpha": 0.04,
            "noisy_denominators": [1000, 100],
            "noisy_gap": 0.04,
        },
        "expected": {"noise_bound": 11.9829, "upper_bound": 0.5898},
        "tolerances": {"noise_bound": 5e-5, "upper_bound": 5e-5},
    },
    "error-feedback-ch54-4": {
        "verified_inputs": {"fresh": ["3/5", "3/5"]},
        "expected": {
            "first_sent": ["3/5", "0"],
            "first_residual": ["0", "3/5"],
            "second_sent": ["0", "6/5"],
        },
    },
}


def golden(identifier: str) -> dict[str, Any]:
    return GOLDEN[identifier]


def vector(*values: str | int) -> tuple[F, ...]:
    return tuple(map(F, values))


class StatisticalTests(unittest.TestCase):
    def test_exact_fraction_distribution_and_coverage(self) -> None:
        # Independent rational PMF oracle: no implementation tail/inversion reuse.
        for n in range(1, 9):
            for p in (F(1, 10), F(1, 2), F(9, 10)):
                masses = [math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]
                for k in range(n + 1):
                    self.assertAlmostEqual(
                        binomial_tail(k, n, float(p)), float(sum(masses[k:])), places=14
                    )
                lower_failure = sum(
                    masses[k] for k in range(n + 1) if lower_bound(k, n, 0.05) > float(p)
                )
                upper_failure = sum(
                    masses[k] for k in range(n + 1) if upper_bound(k, n, 0.05) < float(p)
                )
                self.assertLessEqual(lower_failure, F(1, 20))
                self.assertLessEqual(upper_failure, F(1, 20))

    def test_manuscript_audit_golden(self) -> None:
        case = golden("audit-ch48-2")
        inputs, expected, tol = case["verified_inputs"], case["expected"], case["tolerances"]
        p = lower_bound(inputs["events_D"], inputs["n_D"], inputs["one_sided_error"])
        q = upper_bound(inputs["events_D_prime"], inputs["n_D_prime"], inputs["one_sided_error"])
        self.assertAlmostEqual(p, expected["p_lower"], delta=tol["probability"])
        self.assertAlmostEqual(q, expected["q_upper"], delta=tol["probability"])
        self.assertAlmostEqual(q, 1 - 0.025 ** (1 / 1000), places=14)
        self.assertAlmostEqual(
            math.log((p - inputs["delta"]) / q), expected["epsilon_lower"], delta=tol["epsilon"]
        )

    def test_bound_edges_and_invalid_inputs(self) -> None:
        self.assertEqual(lower_bound(0, 5, 0.025), 0)
        self.assertEqual(upper_bound(5, 5, 0.025), 1)
        self.assertAlmostEqual(lower_bound(5, 5, 0.025), 0.025**0.2, places=14)
        for k, n, error in [
            (1, 0, 0.05),
            (-1, 10, 0.05),
            (11, 10, 0.05),
            (True, 1, 0.05),
            (1, 10, 0),
            (1, 10, float("nan")),
        ]:
            with self.assertRaises(Invalid):
                lower_bound(k, n, error)
        power = rate_test_power(10, 0.1, 0.5, 0.05)
        self.assertEqual(power["critical_events"], 4)
        self.assertEqual(power["power"], 53 / 64)


def trials(n: int = 20) -> list[Trial]:
    sides: tuple[Literal["D"], Literal["D-prime"]] = ("D", "D-prime")
    return [
        Trial(
            f"synthetic:t-{side}-{i}",
            f"synthetic:model-{side}-{i}",
            f"synthetic:rng-{side}-{i}",
            side,
            "completed",
            i < n // 2 if side == "D" else False,
        )
        for side in sides
        for i in range(n)
    ]


def plan() -> AuditPlan:
    return AuditPlan(
        "synthetic:fixed-attack",
        "released-model-observer",
        "add-remove-one-record",
        "record",
        "synthetic:predeclared-threshold",
        True,
        True,
        (),
    )


class AuditTests(unittest.TestCase):
    def test_failed_trials_and_inconclusive_outcome_retained(self) -> None:
        data = trials()
        data[0] = replace(data[0], status="failed", event=None)
        report = audit(plan(), data)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["counts"]["D"]["invited"], 20)
        self.assertEqual(report["counts"]["D"]["completed"], 19)
        self.assertIsNone(report["epsilon_lower_bound"])
        report = audit(replace(plan(), claimed_epsilon=100), trials())
        self.assertEqual(report["status"], "inconclusive")
        self.assertIn("cannot certify DP", report["limitations"][0])

    def test_correlated_models_rng_calibration_and_adaptive_threshold_rejected(self) -> None:
        for field in ("trial_id", "model_run_id", "randomization_id"):
            data = trials()
            data[1] = replace(data[1], **{field: getattr(data[0], field)})
            with self.assertRaises(Invalid):
                audit(plan(), data)
        for bad in [
            replace(plan(), preregistered=False),
            replace(plan(), independent_mechanism_runs=False),
            replace(plan(), calibration_run_ids=(trials()[0].model_run_id,)),
        ]:
            with self.assertRaises(Invalid):
                audit(bad, trials())

    def test_multiplicity_and_power_are_visible(self) -> None:
        first = audit(plan(), trials())
        adjusted = audit(replace(plan(), registered_tests=10), trials())
        self.assertLessEqual(adjusted["epsilon_lower_bound"], first["epsilon_lower_bound"])
        self.assertEqual(adjusted["registered_tests"], 10)
        self.assertIn("not estimated", adjusted["power"])


class CompressionTests(unittest.TestCase):
    def test_manuscript_error_feedback_and_postclip(self) -> None:
        case = golden("error-feedback-ch54-4")
        update = tuple(map(F, case["verified_inputs"]["fresh"]))
        chain = CompressionChain(Compressor("top1-v1", "top1", 2, F(1)), "synthetic:model-v1")
        first = chain.step(
            update,
            expected_digest=chain.snapshot.digest(),
            round_id=0,
            model_lineage="synthetic:model-v1",
        )
        self.assertEqual(first, tuple(map(F, case["expected"]["first_sent"])))
        self.assertEqual(chain.snapshot.residual, tuple(map(F, case["expected"]["first_residual"])))
        sent = chain.step(
            update,
            expected_digest=chain.snapshot.digest(),
            round_id=1,
            model_lineage="synthetic:model-v1",
        )
        self.assertEqual(sent, tuple(map(F, case["expected"]["second_sent"])))
        self.assertGreater(norm_squared(sent), 1)
        safe = CompressionChain(
            Compressor("postclip-v1", "top1-postclip", 2, F(1)), "synthetic:model-v1"
        )
        for i in range(10):
            before = safe.snapshot.residual
            y = safe.step(
                update,
                expected_digest=safe.snapshot.digest(),
                round_id=i,
                model_lineage="synthetic:model-v1",
            )
            self.assertLessEqual(norm_squared(y), 1)
            self.assertEqual(
                tuple(a + b - c for a, b, c in zip(before, update, y, strict=True)),
                safe.snapshot.residual,
            )

    def test_noninjective_kernel_and_dense_bound_rejected(self) -> None:
        matrix = (vector(1, 1, 0), vector(0, 0, 1))
        kernel = kernel_vector(matrix)
        self.assertGreater(norm_squared(kernel), 0)
        for scale in [1, 100, 10000]:
            large = tuple(scale * v for v in kernel)
            self.assertFalse(any(encode(matrix, large)))
            self.assertEqual(norm_squared(large), scale**2 * norm_squared(kernel))
        with self.assertRaises(ValueError):
            dense_bound_from_projection(matrix)
        with self.assertRaises(Invalid):
            kernel_vector((vector(1, 0), vector(0, 1)))

    def test_state_lineage_version_and_randomness_bound(self) -> None:
        c = Compressor("random-v1", "unbiased-random1", 2, F(1), (0, 1))
        chain = CompressionChain(c, "synthetic:model")
        initial = chain.snapshot.digest()
        y = chain.step(
            vector(1, 0), expected_digest=initial, round_id=0, model_lineage="synthetic:model"
        )
        self.assertEqual(y, vector(2, 0))
        self.assertEqual(replacement_l2_bound(c, 0, False), 4)
        self.assertEqual(replacement_l2_bound(c, 1, True), 8)
        with self.assertRaises(Invalid):
            chain.step(
                vector(0, 0), expected_digest=initial, round_id=0, model_lineage="synthetic:model"
            )
        with self.assertRaises(Invalid):
            chain.step(
                vector(0, 0),
                expected_digest=chain.snapshot.digest(),
                round_id=1,
                model_lineage="other",
            )
        chain.compressor = replace(c, version="changed")
        with self.assertRaises(Invalid):
            chain.step(
                vector(0, 0),
                expected_digest=chain.snapshot.digest(),
                round_id=1,
                model_lineage="synthetic:model",
            )


def classifier_records() -> tuple[Classifier, tuple[SyntheticRecord, ...]]:
    classifier = Classifier(vector(1), F(0))
    data = (
        SyntheticRecord("synthetic:a", 0, True, vector(1)),
        SyntheticRecord("synthetic:b", 0, True, vector(-1)),
        SyntheticRecord("synthetic:c", 1, True, vector(1)),
    )
    return classifier, data


class EvaluationTests(unittest.TestCase):
    def test_manuscript_fairness_golden_and_allowances(self) -> None:
        case = golden("fairness-ch56-4")
        x = case["verified_inputs"]
        kwargs = dict(
            epsilon=x["epsilon"],
            alpha=x["alpha"],
            beta=x["beta"],
            fixed_classifier=True,
            iid_units=True,
            ideal_laplace_assumption=True,
        )
        base = private_gap_certificate(tuple(x["noisy_denominators"]), x["noisy_gap"], **kwargs)
        self.assertAlmostEqual(
            base["noise_bound"],
            case["expected"]["noise_bound"],
            delta=case["tolerances"]["noise_bound"],
        )
        self.assertAlmostEqual(
            base["upper_bound"],
            case["expected"]["upper_bound"],
            delta=case["tolerances"]["upper_bound"],
        )
        self.assertEqual(base["confidence"], 0.95)
        more = private_gap_certificate(
            (1000, 100),
            0.04,
            missing_fractions=(0.01, 0.02),
            distribution_shift_tv=(0.03, 0.04),
            **kwargs,
        )
        self.assertAlmostEqual(more["upper_bound"], base["upper_bound"] + 0.1)
        for changed in [
            dict(fixed_classifier=False),
            dict(iid_units=False),
            dict(ideal_laplace_assumption=False),
        ]:
            opts = {**kwargs, **changed}
            self.assertEqual(
                private_gap_certificate((1000, 100), 0.04, **opts)["status"], "inconclusive"
            )
        self.assertIsNone(private_gap_certificate((1000, 1), 0.04, **kwargs)["upper_bound"])
        with self.assertRaises(Invalid):
            private_gap_certificate((1000, 100, 100), 0.04, **kwargs)  # type: ignore[arg-type]

    def test_frozen_model_holdout_query_budget_and_idempotence(self) -> None:
        classifier, data = classifier_records()
        with self.assertRaises(Invalid):
            Classifier((1.0,), F(0))  # type: ignore[arg-type]
        with self.assertRaises(Invalid):
            classifier.predict((float("nan"),))  # type: ignore[arg-type]
        self.assertEqual(counts(classifier, data), (1, 2, 1, 1))
        self.assertEqual(measured_gap((1, 2, 1, 1)), F(1, 2))
        ledger = HoldoutLedger(
            "model-observer", "synthetic:holdout-v1", "synthetic-record", classifier.digest(), F(2)
        )
        first = ledger.release("synthetic:q1", classifier, data, F(1), lambda: 0.0)
        cached = ledger.release("synthetic:q1", classifier, data, F(1), lambda: 999.0)
        self.assertEqual(first, cached)
        self.assertEqual(ledger.spent, 1)
        ledger.release("synthetic:q2", classifier, data, F(1), lambda: 0.0)
        self.assertEqual(ledger.spent, 2)
        with self.assertRaises(Invalid):
            ledger.release("synthetic:q3", classifier, data, F(1), lambda: 0.0)
        with self.assertRaises(Invalid):
            ledger.release(
                "synthetic:q1", replace(classifier, threshold=F(2)), data, F(1), lambda: 0.0
            )
        with self.assertRaises(Invalid):
            ledger.release("synthetic:q-new", classifier, data[:-1], F(1), lambda: 0.0)
        with self.assertRaises(Invalid):
            counts(classifier, (data[0], data[0]))

    def test_failed_noise_does_not_refund_privacy_reservation(self) -> None:
        classifier, data = classifier_records()
        ledger = HoldoutLedger(
            "observer", "synthetic:v1", "synthetic-record", classifier.digest(), F(1)
        )
        with self.assertRaises(Invalid):
            ledger.release("synthetic:q", classifier, data, F(1), lambda: float("nan"))
        self.assertEqual(ledger.spent, 1)
        with self.assertRaises(Invalid):
            ledger.release("synthetic:q", classifier, data, F(1), lambda: 0.0)

    def test_count_vector_l1_sensitivity_two_on_add_remove(self) -> None:
        classifier, data = classifier_records()
        base = counts(classifier, data)
        for group in (0, 1):
            for positive in (False, True):
                for feature in (-1, 1):
                    neighbor = counts(
                        classifier,
                        data
                        + (SyntheticRecord("synthetic:new", group, positive, vector(feature)),),
                    )
                    self.assertLessEqual(
                        sum(abs(a - b) for a, b in zip(base, neighbor, strict=True)), 2
                    )


if __name__ == "__main__":
    unittest.main()
