"""Independent checks of the research references for #60, #61 and #62.

Expected values are recomputed here with exact integers or fractions, without the functions
under test. Synthetic inputs only; none of this is a DP proof or a deployment result.
"""

from __future__ import annotations

import math
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from typing import Literal

from fzkml_ci.validate import Invalid
from fzkml_research.audit import (
    AuditPlan,
    AuditRegistry,
    RegisteredTest,
    Trial,
    audit,
    audit_family,
)
from fzkml_research.compression import CompressionChain, Compressor, Vector, replacement_l2_bound
from fzkml_research.evaluation import (
    Classifier,
    SyntheticRecord,
    counts,
    private_gap_certificate,
)
from fzkml_research.statistics import lower_bound, upper_bound
from fzkml_transcript.entropy import EntropyPolicy
from fzkml_transcript.ledger import (
    LedgerPolicy,
    MechanismContract,
    Observation,
    ReferenceAccountant,
)

Mode = Literal["top1", "unbiased-random1", "top1-postclip"]
MODES: tuple[Mode, ...] = ("top1", "unbiased-random1", "top1-postclip")


def binomial(n: int, p: F) -> list[F]:
    return [math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]


class GoldenDerivationTests(unittest.TestCase):
    """The teaching values, from exact integer tails and the closed forms."""

    def test_audit_bounds_bracket_the_exact_binomial_tail(self) -> None:
        scale, events, n = 10**8, 100, 1000

        def tail(numerator: int) -> F:
            """P[Binomial(n, numerator/scale) >= events], with integers only."""
            rest = scale - numerator
            below = sum(math.comb(n, k) * numerator**k * rest ** (n - k) for k in range(events))
            return 1 - F(below, scale**n)

        value = lower_bound(events, n, 0.025)
        cell = math.floor(value * scale)
        self.assertLess(tail(cell), F(1, 40))
        self.assertGreater(tail(cell + 1), F(1, 40))
        self.assertAlmostEqual(value, 0.0821053, delta=5e-8)
        # Zero events: the upper bound solves (1 - q)^n = 1/40.
        q = 1 - 0.025 ** (1 / n)
        self.assertAlmostEqual(upper_bound(0, n, 0.025), q, places=14)
        self.assertAlmostEqual(math.log((value - 1e-6) / q), 3.10451, delta=5e-6)

    def test_gap_certificate_from_its_closed_form(self) -> None:
        b = 2 * math.log(400)  # scale 2/epsilon, four counts, beta = 1/100
        expected = 0.04
        for noisy in (1000, 100):
            expected += 2 * b / (noisy - 2 * b) + math.sqrt(math.log(100) / (2 * (noisy - b)))
        self.assertAlmostEqual(b, 11.9829, delta=5e-5)
        self.assertAlmostEqual(expected, 0.5898, delta=5e-5)
        result = private_gap_certificate(
            (1000, 100),
            0.04,
            epsilon=1,
            alpha=0.04,
            beta=0.01,
            fixed_classifier=True,
            iid_units=True,
            ideal_laplace_assumption=True,
        )
        self.assertAlmostEqual(result["upper_bound"], expected, places=12)


def updates() -> list[tuple[int, int]]:
    """Every update with entries in quarters {-4..4 step 2} and L2 norm at most 1 (= 4)."""
    grid = range(-4, 5, 2)
    return [(x, y) for x, y in product(grid, grid) if x * x + y * y <= 16]


def recurrence(
    mode: Mode, tape: tuple[int, ...], history: tuple[tuple[int, int], ...]
) -> tuple[list[tuple[int, int]], tuple[int, int]]:
    """Error feedback in integer quarters, written from the definition."""
    residual, sent = (0, 0), []
    for round_id, update in enumerate(history):
        total = (update[0] + residual[0], update[1] + residual[1])
        if mode == "unbiased-random1":
            index = tape[round_id]
            value = 2 * total[index]
        else:
            index = 0 if abs(total[0]) >= abs(total[1]) else 1
            value = total[index]
            if mode == "top1-postclip":
                value = max(-4, min(4, value))
        out = (value, 0) if index == 0 else (0, value)
        sent.append(out)
        residual = (total[0] - out[0], total[1] - out[1])
    return sent, residual


class CompressionSensitivityTests(unittest.TestCase):
    def test_every_short_history_matches_the_definition_and_the_bound(self) -> None:
        """All histories of up to 3 rounds. Replacement may change every update."""
        domain = updates()
        self.assertEqual(len(domain), 13)
        largest: dict[tuple[str, int], int] = {}
        for mode in MODES:
            for tape in ((0, 1, 0), (0, 0, 0)) if mode == "unbiased-random1" else ((),):
                config = Compressor("v1", mode, 2, F(1), tape)
                for rounds in (1, 2, 3):
                    reached: set[tuple[int, int]] = set()
                    for history in product(domain, repeat=rounds):
                        sent, residual = recurrence(mode, tape, history)
                        reached.add(sent[-1])
                        # What was sent plus what is held back is the dense sum.
                        for axis in (0, 1):
                            self.assertEqual(
                                sum(s[axis] for s in sent) + residual[axis],
                                sum(u[axis] for u in history),
                            )
                        if rounds < 3:
                            self.check_chain(config, history, sent, residual)
                    diameter = max(
                        (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 for a in reached for b in reached
                    )
                    bound = replacement_l2_bound(config, rounds - 1, True)
                    self.assertLessEqual(F(diameter, 16), bound**2)
                    key = (mode, rounds)
                    largest[key] = max(largest.get(key, 0), diameter)
        # Post-clipping keeps the diameter at 2C. Without it, error feedback enlarges it.
        self.assertEqual([largest["top1-postclip", r] for r in (1, 2, 3)], [64, 64, 64])
        self.assertEqual(largest["top1", 1], 64)
        self.assertGreater(largest["top1", 2], 64)
        self.assertGreater(largest["unbiased-random1", 2], largest["unbiased-random1", 1])

    def check_chain(
        self,
        config: Compressor,
        history: tuple[tuple[int, int], ...],
        sent: list[tuple[int, int]],
        residual: tuple[int, int],
    ) -> None:
        def quarters(v: tuple[int, int]) -> Vector:
            return (F(v[0], 4), F(v[1], 4))

        chain = CompressionChain(config, "synthetic:model")
        for round_id, update in enumerate(history):
            out = chain.step(
                quarters(update),
                expected_digest=chain.snapshot.digest(),
                round_id=round_id,
                model_lineage="synthetic:model",
            )
            self.assertEqual(out, quarters(sent[round_id]))
        self.assertEqual(chain.snapshot.residual, quarters(residual))

    def test_fresh_clipping_alone_does_not_bound_the_sent_update(self) -> None:
        """Using the fresh bound 2C for a later round would be wrong for top-one."""
        config = Compressor("v1", "top1", 2, F(1))
        history = ((-4, 0), (0, 0))
        self.assertEqual(recurrence("top1", (), history)[0][-1], (0, 0))
        worst = max(abs(recurrence("top1", (), h)[0][-1][1]) for h in product(updates(), repeat=2))
        self.assertGreater(2 * F(worst, 4), replacement_l2_bound(config, 0, True))
        self.assertLessEqual(2 * F(worst, 4), replacement_l2_bound(config, 1, True))


def registered(index: int, trials: int = 20) -> RegisteredTest:
    return RegisteredTest(
        f"synthetic:test-{index}",
        "synthetic:fixed-attack",
        "released-model-observer",
        "add-remove-one-record",
        "record",
        f"synthetic:threshold-{index}",
        trials,
        (f"synthetic:calibration-{index}",),
        0.0,
        0.0,
        "Power not estimated.",
    )


def rows(index: int, hits: int, other: int, trials: int = 20) -> list[Trial]:
    sides: tuple[tuple[Literal["D", "D-prime"], int], ...] = (("D", hits), ("D-prime", other))
    return [
        Trial(
            f"synthetic:t{index}-{side}-{i}",
            f"synthetic:m{index}-{side}-{i}",
            f"synthetic:r{index}-{side}-{i}",
            side,
            "completed",
            i < events,
        )
        for side, events in sides
        for i in range(trials)
    ]


class AuditRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = AuditRegistry(
            "synthetic:registry-1", 0.05, tuple(registered(i) for i in range(3))
        )
        self.published = self.registry.digest()
        self.trials = {f"synthetic:test-{i}": rows(i, 20 * (i == 0), 0) for i in range(3)}

    def test_digest_is_pinned_and_covers_every_field(self) -> None:
        self.assertEqual(self.published, PINNED_REGISTRY)
        first = self.registry.tests[0]
        changes: list[RegisteredTest] = [
            replace(first, test_id="synthetic:other"),
            replace(first, attack_id="x"),
            replace(first, observer="x"),
            replace(first, adjacency="x"),
            replace(first, privacy_unit="x"),
            replace(first, threshold_id="x"),
            replace(first, trials_per_side=21),
            replace(first, calibration_run_ids=()),
            replace(first, delta=1e-6),
            replace(first, claimed_epsilon=1.0),
            replace(first, power_declaration="x"),
        ]
        self.assertEqual(len(changes), len(RegisteredTest.__dataclass_fields__))
        rest = self.registry.tests[1:]
        registries = [replace(self.registry, tests=(t, *rest)) for t in changes]
        registries += [
            replace(self.registry, registry_id="x"),
            replace(self.registry, family_error=0.1),
            replace(self.registry, tests=rest),
            replace(self.registry, tests=self.registry.tests[::-1]),
        ]
        for changed in registries:
            self.assertNotEqual(changed.digest(), self.published)
            with self.assertRaisesRegex(Invalid, "audit-registry-digest"):
                audit_family(changed, self.published, self.trials)

    def test_all_registered_tests_stay_in_the_report(self) -> None:
        self.trials["synthetic:test-2"] = []
        failed = self.trials["synthetic:test-1"]
        failed[0] = replace(failed[0], status="failed", event=None)
        report = audit_family(self.registry, self.published, self.trials)
        self.assertEqual(report["registered_tests"], 3)
        self.assertEqual(report["per_bound_error"], 0.05 / 6)
        self.assertEqual(report["contradictions"], ["synthetic:test-0"])
        # 20 of 20 against 0 of 20: p^20 = (1 - q)^20 = the error of one bound.
        p = (0.05 / 6) ** (1 / 20)
        bound = report["results"]["synthetic:test-0"]["epsilon_lower_bound"]
        self.assertAlmostEqual(bound, math.log(p / (1 - p)), places=12)
        self.assertEqual(report["not_run"], ["synthetic:test-2"])
        self.assertEqual(list(report["results"]), [t.test_id for t in self.registry.tests])
        incomplete = report["results"]["synthetic:test-1"]
        self.assertEqual(incomplete["counts"]["D"], {"invited": 20, "completed": 19, "events": 0})
        self.assertEqual(incomplete["status"], "inconclusive")
        for result in report["results"].values():
            self.assertNotIn("proof", str(result.get("status")))

    def test_tests_cannot_be_dropped_added_or_resized_after_registration(self) -> None:
        dropped = {k: v for k, v in self.trials.items() if k != "synthetic:test-1"}
        with self.assertRaisesRegex(Invalid, "audit-registered-test-missing"):
            audit_family(self.registry, self.published, dropped)
        with self.assertRaisesRegex(Invalid, "audit-test-not-registered"):
            audit_family(
                self.registry, self.published, {**self.trials, "synthetic:test-9": rows(9, 1, 0)}
            )
        for resized in (rows(0, 20, 0, 21), rows(0, 19, 0, 20)[1:]):
            with self.assertRaisesRegex(Invalid, "audit-sample-size-not-registered"):
                audit_family(
                    self.registry, self.published, {**self.trials, "synthetic:test-0": resized}
                )
        with self.assertRaisesRegex(Invalid, "audit-registry-duplicate-test"):
            replace(self.registry, tests=(registered(0), registered(0))).digest()

    def test_calibration_runs_cannot_score_the_membership_event(self) -> None:
        reused = self.trials["synthetic:test-0"]
        reused[3] = replace(reused[3], model_run_id="synthetic:calibration-0")
        with self.assertRaisesRegex(Invalid, "audit-calibration-overlap"):
            audit_family(self.registry, self.published, self.trials)

    def test_family_false_contradictions_with_and_without_the_registered_count(self) -> None:
        """Exact error of K independent null tests (epsilon = delta = 0, equal event rates)."""
        n, family = 60, 50
        p = F(1, 2)
        mass = binomial(n, p)

        def false_rate(registered_tests: int) -> F:
            error = 0.05 / (2 * registered_tests)
            low = [lower_bound(k, n, error) for k in range(n + 1)]
            high = [upper_bound(k, n, error) for k in range(n + 1)]
            return sum(
                (mass[x] * mass[y] for x in range(n + 1) for y in range(n + 1) if low[x] > high[y]),
                F(0),
            )

        def any_false(single: F) -> F:
            return 1 - (1 - single) ** family

        corrected, undeclared = false_rate(family), false_rate(1)
        self.assertLessEqual(any_false(corrected), F(1, 20))
        # Each test alone keeps its 5% error, but the family of 50 does not.
        self.assertLessEqual(undeclared, F(1, 20))
        self.assertGreater(any_false(undeclared), F(1, 20))

    def test_single_audit_uses_only_the_count_it_is_told(self) -> None:
        """Why the registry exists: `audit` accepts a self-declared count of one."""
        report = audit_family(self.registry, self.published, self.trials)
        with_family = report["results"]["synthetic:test-0"]["epsilon_lower_bound"]
        test = self.registry.tests[0]
        alone = audit(_plan_for(test, registered_tests=1), self.trials["synthetic:test-0"])[
            "epsilon_lower_bound"
        ]
        self.assertGreater(alone, with_family)


def _plan_for(test: RegisteredTest, registered_tests: int) -> AuditPlan:
    return AuditPlan(
        test.attack_id,
        test.observer,
        test.adjacency,
        test.privacy_unit,
        test.threshold_id,
        True,
        True,
        test.calibration_run_ids,
        registered_tests=registered_tests,
        delta=test.delta,
        claimed_epsilon=test.claimed_epsilon,
    )


# SHA-256 over the domain and the hand-written canonical JSON, computed outside this code.
PINNED_REGISTRY = "a10a6da2fd3e0da829fd6023ffcc75555eb4cc9f889767f0fe36c8ad393da9be"


class CertificateTests(unittest.TestCase):
    ARGS = {"epsilon": 1.0, "alpha": 0.04, "beta": 0.01}

    def certificate(self, denominators: tuple[float, float], gap: float) -> dict[str, object]:
        return private_gap_certificate(
            denominators,
            gap,
            epsilon=self.ARGS["epsilon"],
            alpha=self.ARGS["alpha"],
            beta=self.ARGS["beta"],
            fixed_classifier=True,
            iid_units=True,
            ideal_laplace_assumption=True,
        )

    def test_reports_parameters_threshold_and_assumptions_in_every_outcome(self) -> None:
        b = 2 * math.log(400)
        for ok in (True, False):
            for denominators in ((1000.0, 100.0), (1000.0, 2 * b)):
                result = private_gap_certificate(
                    denominators,
                    0.04,
                    epsilon=self.ARGS["epsilon"],
                    alpha=self.ARGS["alpha"],
                    beta=self.ARGS["beta"],
                    fixed_classifier=True,
                    iid_units=ok,
                    ideal_laplace_assumption=True,
                )
                self.assertEqual({k: result[k] for k in self.ARGS}, self.ARGS)
                self.assertAlmostEqual(result["denominator_threshold"], 2 * b, places=12)
                self.assertEqual(result["noisy_denominators"], list(denominators))
                self.assertEqual(result["adjacency"], "add-remove-one-record")
                self.assertEqual(
                    result["assumptions"],
                    {"fixed_classifier": True, "iid_units": ok, "ideal_laplace": True},
                )
                supported = ok and denominators[1] == 100
                self.assertEqual(result["upper_bound"] is not None, supported)

    def test_error_budget_from_exact_binomial_tails(self) -> None:
        """Noise: four Laplace tails sum to beta. Sampling: each group costs at most alpha/2."""
        b = 2 * math.log(4 / self.ARGS["beta"])
        self.assertAlmostEqual(4 * math.exp(-b / 2), self.ARGS["beta"], places=14)
        for n in (60, 150):
            radius = math.sqrt(math.log(4 / self.ARGS["alpha"]) / (2 * n))
            for p in (F(1, 20), F(1, 2), F(9, 10)):
                outside = sum(
                    (m for k, m in enumerate(binomial(n, p)) if abs(k / n - float(p)) > radius),
                    F(0),
                )
                self.assertLessEqual(outside, F(self.ARGS["alpha"]) / 2)

    def test_bound_covers_every_noise_corner_inside_the_error_budget(self) -> None:
        """If the noise is within b and each rate within its radius, the true gap is covered."""
        b = 2 * math.log(400)
        noise = [-b, -b / 2, 0.0, b / 2, b]
        checked = 0
        smallest = 1.0
        for n0, n1 in ((400, 400), (2000, 90)):
            radii = [math.sqrt(math.log(100) / (2 * n)) for n in (n0, n1)]
            for k0, k1 in product((0, n0 // 3, n0), (0, n1 // 2, n1)):
                truth = max(
                    abs(
                        min(1.0, max(0.0, k0 / n0 + s0 * radii[0]))
                        - min(1.0, max(0.0, k1 / n1 + s1 * radii[1]))
                    )
                    for s0, s1 in product((-1, 1), repeat=2)
                )
                for e0, d0, e1, d1 in product(noise, repeat=4):
                    released = abs((k0 + e0) / (n0 + d0) - (k1 + e1) / (n1 + d1))
                    result = self.certificate((n0 + d0, n1 + d1), min(1.0, released))
                    bound = result["upper_bound"]
                    if bound is None:
                        continue
                    assert isinstance(bound, float)
                    self.assertGreaterEqual(bound + 1e-12, truth)
                    smallest = min(smallest, bound - truth)
                    checked += 1
        self.assertGreater(checked, 10_000)
        self.assertLess(smallest, 0.1)

    def test_count_sensitivity_is_two_for_add_remove_and_four_for_replacement(self) -> None:
        classifier = Classifier((F(1),), F(0))
        kinds = [
            (group, label, F(x)) for group in (0, 1) for label in (False, True) for x in (-1, 1)
        ]

        def record(name: str, kind: tuple[int, bool, F]) -> SyntheticRecord:
            group: Literal[0, 1] = 1 if kind[0] else 0
            return SyntheticRecord(f"synthetic:{name}", group, kind[1], (kind[2],))

        base = (record("a", kinds[-1]), record("b", kinds[2]))

        def l1(left: tuple[SyntheticRecord, ...], right: tuple[SyntheticRecord, ...]) -> int:
            pairs = zip(counts(classifier, left), counts(classifier, right), strict=True)
            return sum(abs(x - y) for x, y in pairs)

        added = [l1(base, (*base, record("new", k))) for k in kinds]
        replaced = [
            l1((*base, record("new", k)), (*base, record("new", j))) for k in kinds for j in kinds
        ]
        self.assertEqual((max(added), max(replaced)), (2, 4))


class EvaluationQueriesInTheObserverLedgerTests(unittest.TestCase):
    def test_each_new_validation_query_is_charged_once_and_survives_restart(self) -> None:
        entropy = EntropyPolicy("synthetic:source", True, True, True, True, True)
        contract = MechanismContract(
            "synthetic:validation-counts",
            F(1),
            F(0),
            "synthetic:theorem-interface",
            "synthetic:entropy-interface",
            "synthetic-conformance-only",
            entropy,
        )
        policy = LedgerPolicy(
            "synthetic:model-observer",
            "synthetic-record",
            "2" * 64,
            ("synthetic:holdout-v1",),
            F(2),
            F(0),
            (contract,),
        )

        def query(index: int) -> Observation:
            return Observation(
                f"synthetic:query-{index}",
                f"synthetic:metric-{index}",
                "evaluation",
                "accounted-release",
                f"{index:064x}",
                "synthetic:validation-query",
                "synthetic:validation-counts",
                f"synthetic:validation-{index}",
            )

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.jsonl"
            ledger = ReferenceAccountant(path, policy, create=True)
            receipt = ledger.authorize(query(1))
            self.assertEqual(ledger.authorize(query(1)), receipt)
            self.assertEqual(ledger.summary()["epsilon"], "1")
            ledger = ReferenceAccountant(path, policy)
            ledger.authorize(query(2))
            self.assertEqual(ledger.summary()["epsilon"], "2")
            with self.assertRaisesRegex(ValueError, "budget exhausted"):
                ledger.authorize(query(3))
            self.assertEqual(ledger.summary()["events"], 2)


if __name__ == "__main__":
    unittest.main()
