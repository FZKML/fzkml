"""Original two-parameter mean least-squares experiment, outside the v1 wire relation."""

from __future__ import annotations

from fractions import Fraction as F
from typing import Any

from .arithmetic import rounded
from .refinement import class_status

SCALES = (1, 2, 4, 8, 16, 32)
X = ((1, 1), (1, 0), (0, 1))
Y = (F(2, 15), F(1, 3), F(-1, 5))
TARGET = (F(1, 3), F(-1, 5))


def gradient(w: tuple[F, ...]) -> tuple[F, F]:
    residuals = [
        sum((a * b for a, b in zip(row, w, strict=True)), F(0)) - y
        for row, y in zip(X, Y, strict=True)
    ]
    return tuple(
        sum((row[j] * r for row, r in zip(X, residuals, strict=True)), F(0)) / 3 for j in range(2)
    )  # type: ignore[return-value]


def objective(w: tuple[F, ...]) -> F:
    return (
        sum(
            (
                (sum((a * b for a, b in zip(row, w, strict=True)), F(0)) - y) ** 2
                for row, y in zip(X, Y, strict=True)
            ),
            F(0),
        )
        / 6
    )


def checked(value: int, bits: int = 64) -> int:
    if type(value) is not int or not -(2 ** (bits - 1)) <= value < 2 ** (bits - 1):
        raise ValueError("signed-integer-overflow")
    return value


def run(scale: int, steps: int = 24) -> dict[str, Any]:
    if (
        type(scale) is not int
        or scale not in SCALES
        or type(steps) is not int
        or not 1 <= steps <= 64
    ):
        raise ValueError("unsupported-experiment-profile")
    reference = (F(1), F(-1))
    encoded = (scale, -scale)
    encoded_y = tuple(rounded((y * scale).numerator, (y * scale).denominator) for y in Y)
    bound = F(0)
    trace = []
    peak = 0
    for step in range(1, steps + 1):
        current = tuple(F(v, scale) for v in encoded)
        g = gradient(reference)
        next_reference = tuple(a - b / 4 for a, b in zip(reference, g, strict=True))
        residuals = []
        for row, y in zip(X, encoded_y, strict=True):
            products = [
                checked(checked(v) * checked(x * scale)) for v, x in zip(encoded, row, strict=True)
            ]
            dot = checked(sum(products))
            prediction = checked(rounded(dot, scale))
            residuals.append(checked(prediction - y))
            peak = max(
                peak, *(abs(v) for v in products), abs(dot), abs(prediction), abs(prediction - y)
            )
        fixed_gradient = []
        for j in range(2):
            numerator = checked(
                sum(checked(row[j] * scale * r) for row, r in zip(X, residuals, strict=True))
            )
            fixed_gradient.append(checked(rounded(numerator, 3 * scale)))
            peak = max(peak, abs(numerator), abs(fixed_gradient[-1]))
        update = tuple(checked(rounded(v, 4)) for v in fixed_gradient)
        candidate = tuple(checked(a - b) for a, b in zip(encoded, update, strict=True))
        if any(abs(v) > 2 * scale for v in candidate):
            raise ValueError("rejected-state-domain-no-clipping")
        fixed = tuple(F(v, scale) for v in candidate)
        ideal_from_fixed = tuple(a - b / 4 for a, b in zip(current, gradient(current), strict=True))
        local = max(abs(a - b) for a, b in zip(fixed, ideal_from_fixed, strict=True))
        local_bound = F(19, 24 * scale)
        bound = F(11, 12) * bound + local_bound
        errors = tuple(abs(a - b) for a, b in zip(fixed, next_reference, strict=True))
        gap = objective(fixed) - objective(next_reference)
        gap_bound = sum((abs(v) for v in gradient(next_reference)), F(0)) * bound + bound**2
        within = local <= local_bound and max(errors) <= bound and abs(gap) <= gap_bound
        if not within:
            raise AssertionError("derived-error-budget-violated")
        trace.append(
            {
                "step": step,
                "exact_parameters": [str(v) for v in next_reference],
                "fixed_encoded_parameters": list(candidate),
                "fixed_parameters": [str(v) for v in fixed],
                "absolute_parameter_errors": [str(v) for v in errors],
                "parameter_linf_error": str(max(errors)),
                "derived_parameter_bound": str(bound),
                "local_update_error": str(local),
                "derived_local_update_bound": str(local_bound),
                "exact_objective": str(objective(next_reference)),
                "fixed_objective": str(objective(fixed)),
                "signed_objective_gap": str(gap),
                "absolute_objective_gap": str(abs(gap)),
                "derived_objective_gap_bound": str(gap_bound),
                "within_bound": within,
                "fixed_gradient_linf": str(max(abs(v) for v in gradient(fixed))),
            }
        )
        reference = next_reference  # type: ignore[assignment]
        encoded = candidate  # type: ignore[assignment]
    # This exact prediction tie cannot be certified by a strict positive margin.
    fixed = tuple(F(v, scale) for v in encoded)
    score = reference[0] + reference[1]
    fixed_score = fixed[0] + fixed[1]
    prediction_bound = 2 * bound
    boundary = class_status(
        (score + F(1, 1000), score), (fixed_score + F(1, 1000), score), prediction_bound
    )
    stable = class_status(
        (score + 4 * prediction_bound + 1, score),
        (fixed_score + 4 * prediction_bound + 1, score),
        prediction_bound,
    )
    return {
        "scale": scale,
        "steps": steps,
        "rate": "1/4",
        "trace": trace,
        "encoded_labels": list(encoded_y),
        "max_observed_abs_integer_intermediate": peak,
        "signed_i64_observed_margin": 2**63 - 1 - peak,
        "conservative_abs_integer_bound": 12 * scale * scale,
        "conservative_signed_i64_margin": 2**63 - 1 - 12 * scale * scale,
        "boundary_classifier": {
            "exact_scores": [str(score + F(1, 1000)), str(score)],
            "fixed_scores": [str(fixed_score + F(1, 1000)), str(score)],
            "derived_uniform_score_bound": str(prediction_bound),
            **boundary,
        },
        "large_margin_classifier": stable,
        "proof_circuit_cost": "not-measured-outside-this-pass",
    }


def experiment() -> dict[str, Any]:
    return {
        "version": "s02-multivariate-refinement-1.0.0",
        "provenance": "original deterministic synthetic least-squares data; not manuscript values",
        "inputs": {"X": X, "Y": [str(v) for v in Y], "optimum": [str(v) for v in TARGET]},
        "derived": {
            "hessian": [["2/3", "1/3"], ["1/3", "2/3"]],
            "mu": "1/3",
            "L": "1",
            "rate": "1/4",
            "linf_contraction": "11/12",
            "local_error_bound": "19/(24*S)",
            "parameter_recurrence": "E_next <= (11/12)*E + 19/(24*S), E0=0",
            "objective_gap": "|J(fixed)-J(exact)| <= ||grad J(exact)||_1 E + E^2",
        },
        "runs": [run(s) for s in SCALES],
        "optimizer_counterexample": {
            "rate": "7",
            "largest_mode_multiplier": "1-7*1=-6",
            "contraction_hypothesis": False,
            "basis": "derived: spectral radius6>1; rate7 is not a supported run",
        },
    }
