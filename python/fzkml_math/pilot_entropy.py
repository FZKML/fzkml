"""FZK-R028 (#56): honest entropy, noise thresholds and selective abort for pilot-a1.

Exact-law reference calculations for the #55 mechanism (`pilot_mechanism`). They model what
happens when the noise is retried, reused, ground, or known to a coalition. They are
counterexamples and accounting rules, not a proof that any deployed sampler is honest. The
runtime adds no output noise today (#55), so none of this is enforced.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

from fzkml_transcript.entropy import EntropyPolicy, half_normal_delta_floor
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps
from python.fzkml_math.distributions import conditioned, hockey_stick, postprocess

VERSION = "entropy-pilot-a1-v1"
RECORD_PATH = Path(__file__).resolve().parents[2] / "specs/privacy/entropy-pilot-a1-v1.json"

Accept = Callable[[int], bool]


# 1. Selective retry (conditioning) versus a public decision on one draw (post-processing).


def in_model_range(denominator: int) -> Accept:
    """The v2 range test applied to the noisy sum: accept when RNE(r, D) is in [-32, 32]."""
    low, high = pm.MODEL_RANGE
    return lambda r: low <= ps.rne(r, denominator) <= high


def retry_law(mech: pm.Mechanism, weighted_sum: int, accept: Accept) -> dict[int, Fraction]:
    """Output law when fresh noise is drawn until `accept` holds: the conditioned law."""
    return conditioned(mech.output_law(weighted_sum), accept)


def acceptance(mech: pm.Mechanism, weighted_sum: int, accept: Accept) -> Fraction:
    return sum((v for r, v in mech.output_law(weighted_sum).items() if accept(r)), Fraction(0))


def clamp_law(mech: pm.Mechanism, weighted_sum: int, denominator: int) -> dict[int, Fraction]:
    """Output law of the #55 release: one draw, then RNE and the clamp (post-processing)."""
    low, high = pm.MODEL_RANGE
    return postprocess(
        mech.output_law(weighted_sum), lambda r: max(low, min(high, ps.rne(r, denominator)))
    )


def one_shot_filter_law(
    mech: pm.Mechanism, weighted_sum: int, accept: Accept
) -> dict[int, Fraction]:
    """One draw; publish it if accepted, else publish a fixed refusal symbol (post-processing)."""
    refusal = mech.modulus  # outside the centred residues
    return postprocess(mech.output_law(weighted_sum), lambda r: r if accept(r) else refusal)


def release_with_retry(
    mech: pm.Mechanism, weighted_sum: int, accept: Accept, uniform: pm.Uniform, limit: int
) -> tuple[int, int]:
    """The forbidden sampler loop, for replay tests only: returns (output, attempts)."""
    for attempt in range(1, limit + 1):
        out = mech.release_sum(weighted_sum, uniform)
        if accept(out):
            return out, attempt
    raise ValueError("retry-limit")


def half_laplace_delta_floor(mech: pm.Mechanism, delta: int) -> Fraction:
    """Retry until L >= 0 (the discrete half-normal analogue): delta is exactly 1 - p^Delta.

    S + L given L >= 0 has support [S, oo). The neighbour S + Delta puts no mass on
    [S, S + Delta), so every finite epsilon leaves at least this delta.
    """
    if delta < 1:
        raise ValueError("positive-sensitivity")
    return 1 - mech.p**delta


def half_laplace_laws(
    mech: pm.Mechanism, s: int, s2: int, depth: int
) -> tuple[dict[Any, Fraction], dict[Any, Fraction]]:
    """Exact laws of s + G and s2 + G (G ~ L given L >= 0), tails beyond `depth` merged."""
    p, top = mech.p, max(s, s2) + depth

    def one(start: int) -> dict[Any, Fraction]:
        out: dict[Any, Fraction] = {k: (1 - p) * p ** (k - start) for k in range(start, top + 1)}
        out["tail"] = p ** (top + 1 - start)
        return out

    return one(s), one(s2)


# 2. Residual noise after collusion and dropout, with independent shares.


def residual(
    shares: Mapping[str, tuple[int, int]],
    survivors: frozenset[str],
    colluding: frozenset[str],
    *,
    independent: bool,
) -> dict[str, Any]:
    """Noise left unknown to a coalition when each contributor adds discrete Laplace (a, b).

    Dropped contributors add nothing; colluding ones are known and subtracted. The pure
    privacy loss per unit of sensitivity is at most ln(b/a) of the noisiest unknown share
    (smallest b/a): the other unknown shares are independent, data-independent noise added
    to its output (post-processing). Summing shares does not lower the pure bound
    (`sum_of_two_pmf`).
    """
    if not independent:
        raise ValueError("explicit independent-noise model required")
    if not (survivors | colluding) <= shares.keys():
        raise ValueError("unknown noise contributor")
    unknown = sorted(survivors - colluding)
    variance = sum((dl_variance(*shares[n]) for n in unknown), Fraction(0))
    if not unknown:
        return {"unknown": [], "variance": variance, "unit_exp_epsilon": None}
    noisiest = min(unknown, key=lambda n: Fraction(shares[n][1], shares[n][0]))
    a, b = shares[noisiest]
    return {"unknown": unknown, "variance": variance, "unit_exp_epsilon": Fraction(b, a)}


def dl_variance(a: int, b: int) -> Fraction:
    p = Fraction(a, b)
    return 2 * p / (1 - p) ** 2


def folded_sum_law(
    modulus: int, mechs: tuple[pm.Mechanism, ...], weighted_sum: int
) -> dict[int, Fraction]:
    """Exact law of the centred residue of S plus independent shares (no shares: no noise)."""
    if any(x.modulus != modulus for x in mechs):
        raise ValueError("one-modulus")
    half = modulus // 2
    law = {r: Fraction(0) for r in range(-half, half + 1)}
    law[(weighted_sum + half) % modulus - half] = Fraction(1)
    for mech in mechs:
        noise = {r: mech.pmf_folded(r) for r in law}
        out = dict.fromkeys(law, Fraction(0))
        for r, v in law.items():
            if v:
                for k, w in noise.items():
                    out[mech.center(r + k)] += v * w
        law = out
    return {r: v for r, v in law.items() if v}


def sum_of_two_pmf(mech: pm.Mechanism, k: int) -> Fraction:
    """Exact P[L1 + L2 = k] for independent discrete Laplace L1, L2 with the same p.

    L1 + L2 = N1 - N2 with N ~ NegBin(2, p), P[N = n] = (n + 1)(1 - p)^2 p^n, so with q = p^2
    the sum is (1 - p)^4 p^|k| * (2q / (1 - q)^3 + (|k| + 1) / (1 - q)^2).
    """
    p = mech.p
    q = p * p
    n = abs(k)
    return (1 - p) ** 4 * p**n * (2 * q / (1 - q) ** 3 + Fraction(n + 1) / (1 - q) ** 2)


# 3. Seed grinding: the sampler picks the best of K candidate noises.


def ground_pmf(mech: pm.Mechanism, k: int, candidates: int) -> Fraction:
    """P[L* = k] when L* is the candidate with the smallest |L| among K independent draws.

    P[|L*| > t] = P[|L| > t]^K, and each sign is equally likely, so for k != 0
    P[L* = k] = (tail(|k| - 1)^K - tail(|k|)^K) / 2, and P[L* = 0] = 1 - tail(0)^K.
    In the tail the law decays like p^(K|k|): pure epsilon grows K-fold.
    """
    if type(candidates) is not int or candidates < 1:
        raise ValueError("candidate-count")
    if k == 0:
        return 1 - mech.tail(0) ** candidates
    n = abs(k)
    return (mech.tail(n - 1) ** candidates - mech.tail(n) ** candidates) / 2


# 4. The entropy gate: which declared assumption blocks each counterexample.

GATE = {
    # counterexample -> EntropyPolicy field that must hold (False blocks the guarantee)
    "selective-retry": "retry_rule",
    "noise-chosen-after-adversary-sees-it": "adversary_fixed_before_honest_seed",
    "seed-known-to-observer": "hidden_from_observer",
    "noise-depends-on-data": "independent_of_data",
    "correlated-or-reused-shares": "independent_contributions",
    "dropout-or-inclusion-depends-on-noise": "inclusion_independent_of_noise",
}


def violated(policy: EntropyPolicy, field: str) -> EntropyPolicy:
    """The same policy with one assumption withdrawn."""
    values = {f: getattr(policy, f) for f in policy.__dataclass_fields__}
    values[field] = "retry-until-accepted" if field == "retry_rule" else False
    return EntropyPolicy(**values)


# Summary for the record.

DEMO = pm.Mechanism(pm.calibrate(200, Fraction(1), 256), 256, 1025)


def witness() -> tuple[int, int, int]:
    """#54's worst-case neighbouring weighted sums at w = -32, c = (1, 1, 4), and D."""
    weights = (1, 1, 4)
    row = ps.sensitivity(-32, weights)
    i, rest = row["witness"]["client"], row["witness"]["rest"]
    updates = ps.reachable(-32)
    return weights[i] * updates[0] + rest, weights[i] * updates[-1] + rest, sum(weights)


def _f(value: Fraction, digits: int = 6) -> float:
    return round(float(value), digits)


@cache
def _summary() -> str:
    s, s2, d = witness()
    delta = abs(s2 - s)
    accept = in_model_range(d)
    bound = DEMO.exp_epsilon(delta)
    left, right = retry_law(DEMO, s, accept), retry_law(DEMO, s2, accept)
    retry = {
        "profile": {"a": DEMO.a, "b": DEMO.b, "modulus": DEMO.modulus},
        "witness_sums": [s, s2],
        "denominator": d,
        "acceptance": [_f(acceptance(DEMO, s, accept)), _f(acceptance(DEMO, s2, accept))],
        "hockey_stick_at_exp_epsilon": _f(
            max(hockey_stick(left, right, bound), hockey_stick(right, left, bound))
        ),
        "hockey_stick_at_exp_2_epsilon": _f(
            max(hockey_stick(left, right, bound**2), hockey_stick(right, left, bound**2))
        ),
        "clamp_hockey_stick_at_exp_epsilon": _f(
            hockey_stick(clamp_law(DEMO, s, d), clamp_law(DEMO, s2, d), bound)
        ),
    }
    half = []
    for cap in pm.PROFILES:
        mech = pm.Mechanism(pm.calibrate(delta, cap), 2**16, pm.DEMO_MODULUS)
        half.append(
            {
                "epsilon_cap": str(cap),
                "delta_floor_discrete": _f(half_laplace_delta_floor(mech, delta), 9),
            }
        )
    grind = []
    for cap in pm.PROFILES:
        mech = pm.Mechanism(pm.calibrate(delta, cap), 2**16, pm.DEMO_MODULUS)
        for k in (2, 4):
            grind.append(
                {
                    "epsilon_cap": str(cap),
                    "candidates": k,
                    "epsilon_at_least": round(k * delta * math.log(mech.b / mech.a), 4),
                }
            )
    return json.dumps(
        {
            "sensitivity_used": delta,
            "selective_retry": retry,
            "half_normal_continuous_delta_floor_at_0.1": half_normal_delta_floor(0.1),
            "half_laplace_delta_floor": half,
            "grinding_epsilon_lower_bound": grind,
            "gate": GATE,
        }
    )


def summary() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(_summary())
    return value


def load_record(path: Path = RECORD_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value
