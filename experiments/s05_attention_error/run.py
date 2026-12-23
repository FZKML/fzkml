"""Fixed-point error of one attention head: bound, observed error and bit budget (#85)."""

from __future__ import annotations

import argparse
import json
import random
from decimal import Decimal, localcontext
from fractions import Fraction as F
from typing import Any

VERSION = "fzkml-s05-attention-error-1"
WIDTH, TOKENS, CLASSES, CASES, SEED = 4, 4, 2, 200, 85
SCALES = tuple(2**bits for bits in range(3, 13))
TARGET = F(1, 32)
# Decimal exponentials carry 50 digits. This slack covers their rounding.
SLACK = F(1, 10**30)
Head = tuple[list[F], list[list[F]], list[list[F]]]


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def head(source: random.Random, limit: int = 1) -> Head:
    """One query, its keys and its values, every entry a rational within the limit."""

    def row(size: int) -> list[F]:
        return [F(source.randint(-1000 * limit, 1000 * limit), 1000) for _ in range(size)]

    return row(WIDTH), [row(WIDTH) for _ in range(TOKENS)], [row(CLASSES) for _ in range(TOKENS)]


def softmax(scores: list[F]) -> list[F]:
    with localcontext() as context:
        context.prec = 50
        powers = [(Decimal(s.numerator) / Decimal(s.denominator)).exp() for s in scores]
        total = sum(powers)
        return [F(power / total) for power in powers]


def exact(sample: Head) -> list[F]:
    query, keys, values = sample
    # The usual division by the square root of the width, here exactly 2.
    weights = softmax(
        [sum((q * k for q, k in zip(query, key, strict=True)), F(0)) / 2 for key in keys]
    )
    return [
        sum((w * v[c] for w, v in zip(weights, values, strict=True)), F(0)) for c in range(CLASSES)
    ]


def fixed(sample: Head, scale: int, weight_scale: int) -> list[F]:
    """Round inputs, scores, weights and outputs to nearest, ties to even."""
    query, keys, values = sample
    q = [round(x * scale) for x in query]
    ks = [[round(x * scale) for x in key] for key in keys]
    vs = [[round(x * scale) for x in value] for value in values]
    scores = [round(F(sum(a * b for a, b in zip(q, k, strict=True)), 2 * scale)) for k in ks]
    weights = [round(w * weight_scale) for w in softmax([F(z, scale) for z in scores])]
    return [
        F(round(F(sum(w * v[c] for w, v in zip(weights, vs, strict=True)), weight_scale)), scale)
        for c in range(CLASSES)
    ]


def bound(scale: int, weight_scale: int) -> F:
    """Largest output error when every input entry lies in [-1, 1]. The README derives it."""
    half = F(1, 2 * scale)
    score = WIDTH * half + half
    weights = score + F(TOKENS, 2 * weight_scale)
    return weights + half + half + SLACK


def bits(scale: int, weight_scale: int) -> int:
    """Bits to range-check: every input entry, then every attention weight."""
    entries = WIDTH + TOKENS * WIDTH + TOKENS * CLASSES
    return entries * (scale.bit_length() + 1) + TOKENS * weight_scale.bit_length()


def largest_integer(scale: int, weight_scale: int) -> int:
    score = WIDTH * scale**2
    output = (weight_scale + TOKENS) * scale
    return max(score, output)


def error(sample: Head, scale: int, weight_scale: int) -> F:
    pairs = zip(exact(sample), fixed(sample, scale, weight_scale), strict=True)
    return max(abs(a - b) for a, b in pairs)


def allocate(target: F) -> dict[str, Any]:
    """Cheapest pair of scales whose bound meets the target, and the cheapest equal pair."""
    pairs = [(a, b) for a in SCALES for b in SCALES if bound(a, b) <= target]
    require(pairs, "no-feasible-precision")
    best = min(pairs, key=lambda pair: (bits(*pair), pair))
    equal = min((pair for pair in pairs if pair[0] == pair[1]), key=lambda pair: bits(*pair))
    return {
        name: {
            "scale": pair[0],
            "weight_scale": pair[1],
            "bits": bits(*pair),
            "bound": float(bound(*pair)),
        }
        for name, pair in (("separate", best), ("equal", equal))
    }


def run() -> dict[str, Any]:
    source = random.Random(SEED)
    samples = [head(source) for _ in range(CASES)]
    reference = [exact(sample) for sample in samples]
    rows = []
    for scale in SCALES:
        limit = bound(scale, scale)
        observed, certified, unchanged = F(0), 0, 0
        for sample, truth in zip(samples, reference, strict=True):
            rounded = fixed(sample, scale, scale)
            worst = max(abs(a - b) for a, b in zip(truth, rounded, strict=True))
            require(worst <= limit, "bound-violated")
            observed = max(observed, worst)
            same = (truth[0] > truth[1]) == (rounded[0] > rounded[1])
            # Each logit moves by at most the bound, so their difference moves by twice that.
            proven = abs(truth[0] - truth[1]) > 2 * limit
            require(same or not proven, "certified-class-changed")
            certified += proven
            unchanged += same
        rows.append(
            {
                "scale": scale,
                "bound": float(limit),
                "largest_error": float(observed),
                "certified_unchanged": certified,
                "observed_unchanged": unchanged,
                "bits": bits(scale, scale),
                "largest_integer": largest_integer(scale, scale),
                "signed_64_bit_room": 2**63 - 1 - largest_integer(scale, scale),
            }
        )
    # Entries up to 8 break the assumption the bound rests on.
    outside = random.Random(SEED)
    wide = max(error(head(outside, 8), 64, 64) for _ in range(CASES))
    require(wide > bound(64, 64), "domain-counterexample")
    return {
        "version": VERSION,
        "approved": False,
        "data": "original synthetic",
        "cases": CASES,
        "seed": SEED,
        "scales": rows,
        "allocation": {"target": str(TARGET)} | allocate(TARGET),
        "outside_domain": {
            "scale": 64,
            "bound": float(bound(64, 64)),
            "largest_error": float(wide),
        },
    }


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=1))


if __name__ == "__main__":
    main()
