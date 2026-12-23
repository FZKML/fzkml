"""Independent-mechanism-run audits with explicit observer and multiplicity scope."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from typing import Any, Literal

from fzkml_ci.validate import require

from .statistics import lower_bound, upper_bound


@dataclass(frozen=True)
class Trial:
    trial_id: str
    model_run_id: str
    randomization_id: str
    side: Literal["D", "D-prime"]
    status: Literal["completed", "failed", "timed-out"]
    event: bool | None


@dataclass(frozen=True)
class AuditPlan:
    attack_id: str
    observer: str
    adjacency: str
    privacy_unit: str
    threshold_id: str
    preregistered: bool
    independent_mechanism_runs: bool
    calibration_run_ids: tuple[str, ...]
    registered_tests: int = 1
    family_error: float = 0.05
    delta: float = 1e-6
    claimed_epsilon: float = 1.0
    power_declaration: str = "Joint audit power not estimated; insufficient power remains possible."


def audit(plan: AuditPlan, trials: list[Trial]) -> dict[str, Any]:
    require(bool(trials) and len(trials) <= 40_000, "audit-size")
    require(plan.preregistered and plan.independent_mechanism_runs, "audit-independence-plan")
    require(
        type(plan.registered_tests) is int and 1 <= plan.registered_tests <= 1000,
        "audit-multiplicity",
    )
    require(math.isfinite(plan.family_error) and 0 < plan.family_error < 1, "audit-error-budget")
    require(
        math.isfinite(plan.delta)
        and 0 <= plan.delta < 1
        and math.isfinite(plan.claimed_epsilon)
        and plan.claimed_epsilon >= 0,
        "audit-privacy-parameters",
    )
    require(
        all(
            (
                plan.attack_id,
                plan.observer,
                plan.adjacency,
                plan.privacy_unit,
                plan.threshold_id,
                plan.power_declaration,
            )
        ),
        "audit-scope-required",
    )
    for field in ("trial_id", "model_run_id", "randomization_id"):
        values = [getattr(t, field) for t in trials]
        require(all(values) and len(set(values)) == len(values), "correlated-or-duplicate-run")
    require(
        not set(plan.calibration_run_ids) & {t.model_run_id for t in trials},
        "audit-calibration-overlap",
    )
    for t in trials:
        require(
            t.side in {"D", "D-prime"} and t.status in {"completed", "failed", "timed-out"},
            "audit-trial-type",
        )
        require(
            (t.status == "completed" and type(t.event) is bool)
            or (t.status != "completed" and t.event is None),
            "audit-outcome",
        )
    counts = {
        side: {
            "invited": sum(t.side == side for t in trials),
            "completed": sum(t.side == side and t.status == "completed" for t in trials),
            "events": sum(t.side == side and t.event is True for t in trials),
        }
        for side in ("D", "D-prime")
    }
    require(all(0 < c["invited"] <= 20_000 for c in counts.values()), "audit-both-sides-required")
    result: dict[str, Any] = {
        "attack": plan.attack_id,
        "observer": plan.observer,
        "adjacency": plan.adjacency,
        "privacy_unit": plan.privacy_unit,
        "threshold": plan.threshold_id,
        "counts": counts,
        "registered_tests": plan.registered_tests,
        "confidence": 1 - plan.family_error,
        "power": plan.power_declaration,
        "status": "inconclusive",
        "epsilon_lower_bound": None,
        "limitations": [
            "An unsuccessful attack cannot certify DP.",
            "Identifiers and declared independence require experiment-design review.",
            "This tests one fixed event and neighboring input pair, in one direction.",
        ],
    }
    if any(c["invited"] != c["completed"] for c in counts.values()):
        result["reason"] = "Incomplete trials retained; no complete-case binomial inference."
        return result
    error = plan.family_error / (2 * plan.registered_tests)
    p = lower_bound(counts["D"]["events"], counts["D"]["completed"], error)
    q = upper_bound(counts["D-prime"]["events"], counts["D-prime"]["completed"], error)
    bound = max(0.0, math.log((p - plan.delta) / q)) if p > plan.delta and q > 0 else 0.0
    result.update(
        p_lower=p,
        q_upper=q,
        epsilon_lower_bound=bound,
        status="contradiction-under-assumptions"
        if bound > plan.claimed_epsilon
        else "inconclusive",
        reason="Compare this lower bound to the claimed upper bound under the declared design.",
    )
    return result


REGISTRY_DOMAIN = b"fzkml-audit-registry-v1\0"


@dataclass(frozen=True)
class RegisteredTest:
    """One audit test as fixed before its trials: event, scope, sample size and claim."""

    test_id: str
    attack_id: str
    observer: str
    adjacency: str
    privacy_unit: str
    threshold_id: str
    trials_per_side: int
    calibration_run_ids: tuple[str, ...]
    delta: float
    claimed_epsilon: float
    power_declaration: str


@dataclass(frozen=True)
class AuditRegistry:
    """Every test of one family. The digest is published before any trial is run."""

    registry_id: str
    family_error: float
    tests: tuple[RegisteredTest, ...]

    def digest(self) -> str:
        ids = [t.test_id for t in self.tests]
        require(
            bool(self.registry_id) and 1 <= len(ids) <= 1000 and all(ids),
            "audit-registry-domain",
        )
        require(len(set(ids)) == len(ids), "audit-registry-duplicate-test")
        require(
            all(type(t.trials_per_side) is int and t.trials_per_side > 0 for t in self.tests),
            "audit-registry-domain",
        )
        body = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(REGISTRY_DOMAIN + body.encode()).hexdigest()


def audit_family(
    registry: AuditRegistry, published_digest: str, trials: dict[str, list[Trial]]
) -> dict[str, Any]:
    """Audit every registered test against the digest published before the trials.

    The error of each test is `family_error` divided by the registered count, so leaving a
    test out cannot loosen the others. A test without trials must be passed as an empty list
    and stays in the report. Bonferroni's bound holds when tests share runs.
    """
    digest = registry.digest()
    require(digest == published_digest, "audit-registry-digest")
    known = {t.test_id for t in registry.tests}
    require(set(trials) <= known, "audit-test-not-registered")
    require(set(trials) == known, "audit-registered-test-missing")
    results: dict[str, dict[str, Any]] = {}
    for test in registry.tests:
        rows = trials[test.test_id]
        if not rows:
            results[test.test_id] = {
                "status": "inconclusive",
                "reason": "Registered test was not run.",
                "epsilon_lower_bound": None,
            }
            continue
        for side in ("D", "D-prime"):
            require(
                sum(t.side == side for t in rows) == test.trials_per_side,
                "audit-sample-size-not-registered",
            )
        plan = AuditPlan(
            attack_id=test.attack_id,
            observer=test.observer,
            adjacency=test.adjacency,
            privacy_unit=test.privacy_unit,
            threshold_id=test.threshold_id,
            preregistered=True,
            independent_mechanism_runs=True,
            calibration_run_ids=test.calibration_run_ids,
            registered_tests=len(registry.tests),
            family_error=registry.family_error,
            delta=test.delta,
            claimed_epsilon=test.claimed_epsilon,
            power_declaration=test.power_declaration,
        )
        results[test.test_id] = audit(plan, rows)
    return {
        "registry_id": registry.registry_id,
        "registry_digest": digest,
        "registered_tests": len(registry.tests),
        "family_error": registry.family_error,
        "per_bound_error": registry.family_error / (2 * len(registry.tests)),
        "not_run": [k for k, v in results.items() if "counts" not in v],
        "contradictions": [
            k for k, v in results.items() if v["status"] == "contradiction-under-assumptions"
        ],
        "results": results,
        "limitations": [
            "The digest fixes the registered family. It does not show when it was published.",
            "Independent mechanism runs are declared by the caller, not checked here.",
            "A family without a contradiction does not certify DP.",
        ],
    }
