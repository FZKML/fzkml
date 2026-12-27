"""FZK-R027 (#55): discrete Laplace output noise matched to the pilot-a1 released function.

Reference calculation for the function of `pilot_sensitivity` (#54). It is not wired into
the runtime: the authority, coordinator, operator, clients (status) and auditor (receipt)
still see the clean weighted sum, so this noise protects only observers that never see it.
Distribution tests are conformance checks, not a proof; the proof is in
`specs/privacy/mechanism-pilot-a1-v1.md`.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

from python.fzkml_math import pilot_sensitivity as ps

VERSION = "mechanism-pilot-a1-v1"
RECORD_PATH = Path(__file__).resolve().parents[2] / "specs/privacy/mechanism-pilot-a1-v1.json"
VIEWS_PATH = Path(__file__).resolve().parents[2] / "specs/privacy/observer-views-pilot-a1-v1.json"
THEOREM = (
    "Discrete Laplace on Z, P[L=k] = (1-p)/(1+p) p^|k| with p = a/b. For an integer query q "
    "with |q(x) - q(x')| <= Delta on neighbouring inputs, q(x) + L is (Delta ln(b/a), 0)-DP. "
    "Published source: Canonne, Kamath, Steinke (2020), The Discrete Gaussian for Differential "
    "Privacy, discrete Laplace definition and privacy lemma (cited in this repository as "
    "Definition 28 and Lemma 29; numbering not re-read in this change). Self-contained proof "
    "in specs/privacy/mechanism-pilot-a1-v1.md."
)
MODEL_RANGE = (-32, 32)
MAX_WEIGHTED_SUM = 34 * 12  # reachable |u| <= 34 (#54) times the largest D = 3 * 4

Uniform = Callable[[int], int]


@dataclass(frozen=True)
class Mechanism:
    """Noise ratio p = a/b, released modulo an odd modulus as a centred residue."""

    a: int
    b: int
    modulus: int

    def __post_init__(self) -> None:
        if not all(type(v) is int for v in (self.a, self.b, self.modulus)):
            raise ValueError("integer-mechanism-parameters")
        if not (1 <= self.a < self.b <= 2**16 and 3 <= self.modulus <= 2**20):
            raise ValueError("unsupported-finite-mechanism")
        if self.modulus % 2 == 0:
            raise ValueError("unsupported-finite-mechanism")

    @property
    def p(self) -> Fraction:
        return Fraction(self.a, self.b)

    # Sampler: exact for an ideal uniform source; the loop length reveals G (timing).
    def geometric(self, uniform: Uniform) -> int:
        count = 0
        while True:
            draw = uniform(self.b)
            if type(draw) is not int or not 0 <= draw < self.b:
                raise ValueError("uniform-source-contract")
            if draw >= self.a:
                return count
            count += 1

    def noise(self, uniform: Uniform) -> int:
        return self.geometric(uniform) - self.geometric(uniform)

    def center(self, value: int) -> int:
        half = self.modulus // 2
        return (value + half) % self.modulus - half

    def release_sum(self, weighted_sum: int, uniform: Uniform = secrets.randbelow) -> int:
        return self.center(weighted_sum + self.noise(uniform))

    # Exact laws.
    def pmf_z(self, k: int) -> Fraction:
        p = self.p
        return (1 - p) / (1 + p) * p ** abs(k)

    def pmf_folded(self, residue: int) -> Fraction:
        """Law of L mod m at the centred residue: sum over k = residue (mod m) of pmf_z(k)."""
        p, m = self.p, self.modulus
        d = residue % m
        return (1 - p) / (1 + p) * (p**d + p ** (m - d)) / (1 - p**m)

    def output_law(self, weighted_sum: int) -> dict[int, Fraction]:
        half = self.modulus // 2
        return {r: self.pmf_folded(r - weighted_sum) for r in range(-half, half + 1)}

    # Accounting.
    def exp_epsilon(self, delta: int) -> Fraction:
        return Fraction(self.b, self.a) ** delta

    def epsilon_upper(self, delta: int, releases: int = 1) -> Fraction:
        """Rational upper bound releases * delta * (b-a)/a >= releases * delta * ln(b/a)."""
        if type(releases) is not int or releases < 1:
            raise ValueError("release-count")
        return Fraction(releases * delta * (self.b - self.a), self.a)

    def tail(self, t: int) -> Fraction:
        """P(|L| > t) for t >= 0, exactly 2 p^(t+1) / (1 + p)."""
        p = self.p
        return 2 * p ** (t + 1) / (1 + p)

    def wrap_bound(self, max_abs_sum: int = MAX_WEIGHTED_SUM) -> Fraction:
        """Upper bound on P(centred residue != S + L) when |S| <= max_abs_sum."""
        t = self.modulus // 2 - max_abs_sum
        if t < 0:
            raise ValueError("modulus-below-sum-range")
        return self.tail(t)


def release(
    mechanism: Mechanism,
    w: int,
    weights: tuple[int, ...],
    records: tuple[tuple[int, int], ...],
    uniform: Uniform = secrets.randbelow,
) -> dict[str, Any]:
    """Noisy weighted sum, then RNE and a clamp; never an abort that reads the clean sum."""
    # Wrapping keeps the DP bound but can turn a large positive sum into a negative one.
    if mechanism.wrap_bound() >= Fraction(1, 2**64):
        raise ValueError("modulus-wrap-bound")
    updates = tuple(ps.local_update(w, x, y) for x, y in records)
    total, denominator, _ = ps.decode(weights, updates)
    noisy = mechanism.release_sum(total, uniform)
    model = ps.rne(noisy, denominator)
    low, high = MODEL_RANGE
    return {
        "noisy_weighted_sum": noisy,
        "denominator": denominator,
        "model": max(low, min(high, model)),
        "clamped": not low <= model <= high,
    }


def calibrate(delta: int, epsilon_cap: Fraction, b: int = 2**16) -> int:
    """Smallest a (largest p, least noise) with delta * (b-a)/a <= epsilon_cap."""
    if not isinstance(epsilon_cap, Fraction) or epsilon_cap <= 0 or delta < 1:
        raise ValueError("epsilon-cap")
    # delta*(b-a)/a <= cap  <=>  a >= delta*b/(cap+delta)
    bound = Fraction(delta * b) / (epsilon_cap + delta)
    a = -(-bound.numerator // bound.denominator)
    if not 1 <= a < b:
        raise ValueError("unsupported-finite-mechanism")
    return a


def exposed_observers(path: Path = VIEWS_PATH) -> dict[str, str]:
    """Observers whose view includes the clean weighted sum (#249 observer table)."""
    views = json.loads(path.read_text(encoding="utf-8"))["views"]
    return {
        v["observer"]: v["access"]
        for v in views
        if v["item"] == "weighted-sum" and not v["access"].startswith("none")
    }


def released_function_digest() -> str:
    function = ps.load_record()["released_function"]
    encoded = json.dumps(function, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def require_compatible(record: dict[str, Any]) -> None:
    """Refuse when #54's released function changed: its sensitivity no longer applies."""
    if record["released_function_sha256"] != released_function_digest():
        raise ValueError("sensitivity-extension-required: released_function")


PROFILES = (
    # Illustrative points, not a policy decision: epsilon caps per released round.
    Fraction(1),
    Fraction(4),
    Fraction(16),
)
DEMO_MODULUS = 2**16 + 1


@cache
def _summary() -> str:
    delta = ps.summary()["max_weighted_sum_sensitivity"]["weighted_sum"]
    rows = []
    for cap in PROFILES:
        mech = Mechanism(calibrate(delta, cap), 2**16, DEMO_MODULUS)
        # Accuracy indicator only: P(|L| <= floor(D/2)), the noise moving S by at most
        # half the denominator before RNE. Not the probability that the model is unchanged.
        within = {d: 1 - mech.tail(d // 2) for d in (3, 4, 6, 12)}
        rows.append(
            {
                "epsilon_cap": str(cap),
                "a": mech.a,
                "b": mech.b,
                "epsilon_upper": str(mech.epsilon_upper(delta)),
                "noise_stddev_approx": round((2 * float(mech.p)) ** 0.5 / (1 - float(mech.p)), 1),
                "p_abs_noise_at_most_half_denominator": {str(d): str(v) for d, v in within.items()},
                "p_abs_noise_at_most_half_denominator_approx": {
                    str(d): round(float(v), 4) for d, v in within.items()
                },
                "wrap_bound_below_2^-64": mech.wrap_bound() < Fraction(1, 2**64),
            }
        )
    return json.dumps(
        {
            "sensitivity_used": delta,
            "modulus": DEMO_MODULUS,
            "max_abs_weighted_sum": MAX_WEIGHTED_SUM,
            "profiles": rows,
            "observers_seeing_clean_sum": sorted(exposed_observers()),
        }
    )


def summary() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(_summary())
    return value


def load_record(path: Path = RECORD_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value
