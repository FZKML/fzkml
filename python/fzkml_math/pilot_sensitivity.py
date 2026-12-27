"""Exact sensitivity of the released pilot-a1 integer function (FZK-R026, issue #54).

Written independently of the Rust code, from `specs/aggregation-v1.json`
(`numeric_relation`, `sharing_encoding`) and its pinned Rust sources:

* ``local_update`` in `crates/fzkml-core/src/aggregation/crypto.rs`
  (w, x, y in [-32, 32]; prediction RNE(w*x, 16); gradient RNE((prediction - y)*x, 16);
  update w - RNE(gradient, 4), refused outside [-80, 80]);
* ``decode`` = `decode_sum` in `crates/fzkml-core/src/aggregation/durable.rs`
  (encoded aggregate E = sum c_i (u_i + 80), S = E - 80 D = sum c_i u_i, public D = sum c_i,
  model = RNE(S, D); E outside [0, 160 D] is refused);
* ``rne`` = `round_even` in `crates/fzkml-core/src/lib.rs`.

`tests/test_pilot_sensitivity.py` pins these against the Rust functions over their whole
domains (SHA-256 of the full tables). The bounds here are exact over the reachable updates,
not over the declared output range, and assume what is listed in `ASSUMPTIONS`. Reference
calculation only: no DP mechanism exists in pilot-a1 and no privacy guarantee follows.
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from itertools import product
from pathlib import Path
from typing import Any

from .sensitivity import FixedMean, rounded_change_bound

ROOT = Path(__file__).resolve().parents[2]
RECORD_PATH = ROOT / "specs/privacy/sensitivity-pilot-a1-v1.json"
INPUT_RANGE = (-32, 32)
OUTPUT_RANGE = (-80, 80)
V2_PARENT_RANGE = (-32, 32)
CLIENTS = 3
WEIGHTS = range(1, 5)
ADJACENCY = "replace-one-client-record"
PROFILES = ("v1-main", "v2-pr244")
ASSUMPTIONS = (
    "three clients on a fixed public roster, public weights c_i in [1, 4]; D = sum c_i is public",
    "one contribution per issuer-attested entity per round (max_contributions_per_entity = 1)",
    "each client contributes one record (x, y), x and y in [-32, 32]; record = client = credential",
    "the parent w is public and in [-32, 32] (local-input-range; State v2 parent range)",
    "the Groth16 relation is sound, so an accepted update equals local_update(w, x, y)",
    "the round releases only with all three contributions; a missing client aborts before freeze",
)


def rne(n: int, d: int) -> int:
    """Ties-to-even division, `round_even` (Rust refuses |n| > 2^20 or d outside [1, 16])."""
    if type(n) is not int or type(d) is not int or not 1 <= d <= 16 or abs(n) > 1 << 20:
        raise ValueError("division-range")
    q, r = divmod(n, d)
    return q + int(2 * r > d or (2 * r == d and q % 2 == 1))


def local_update(w: int, x: int, y: int) -> int:
    if any(type(v) is not int or not INPUT_RANGE[0] <= v <= INPUT_RANGE[1] for v in (w, x, y)):
        raise ValueError("local-input-range")
    prediction = rne(w * x, 16)
    gradient = rne((prediction - y) * x, 16)
    value = w - rne(gradient, 4)
    if not OUTPUT_RANGE[0] <= value <= OUTPUT_RANGE[1]:
        raise ValueError("local-output-range")
    return value


def table_digest() -> str:
    """SHA-256 over 'w,x,y,u\\n' for every w, x, y in [-32, 32], in that loop order."""
    h = hashlib.sha256()
    span = range(INPUT_RANGE[0], INPUT_RANGE[1] + 1)
    for w, x, y in product(span, span, span):
        h.update(f"{w},{x},{y},{local_update(w, x, y)}\n".encode())
    return h.hexdigest()


def rne_digest() -> str:
    """SHA-256 over 'n,d,q\\n' for d in [1, 16] and n in [-80 d, 80 d]."""
    h = hashlib.sha256()
    for d in range(1, 17):
        for n in range(-80 * d, 80 * d + 1):
            h.update(f"{n},{d},{rne(n, d)}\n".encode())
    return h.hexdigest()


@cache
def reachable(w: int) -> tuple[int, ...]:
    """Every update a valid record can produce at parent w, sorted."""
    span = range(INPUT_RANGE[0], INPUT_RANGE[1] + 1)
    return tuple(sorted({local_update(w, x, y) for x in span for y in span}))


def decode(weights: tuple[int, ...], updates: tuple[int, ...]) -> tuple[int, int, int]:
    """(weighted sum S, public denominator D, model RNE(S, D)) as `decode_sum`."""
    if (
        len(weights) != CLIENTS
        or len(updates) != CLIENTS
        or any(type(c) is not int or c not in WEIGHTS for c in weights)
        or any(type(u) is not int or not OUTPUT_RANGE[0] <= u <= OUTPUT_RANGE[1] for u in updates)
    ):
        raise ValueError("unsupported-aggregation-model")
    total = sum(c * u for c, u in zip(weights, updates, strict=True))
    denominator = sum(weights)
    return total, denominator, rne(total, denominator)


def decode_encoded(weights: tuple[int, ...], encoded: int) -> tuple[int, int, int]:
    """(S, D, model) from the offset aggregate that the runtime reconstructs from shares."""
    if len(weights) != CLIENTS or any(type(c) is not int or c not in WEIGHTS for c in weights):
        raise ValueError("unsupported-aggregation-model")
    denominator = sum(weights)
    if type(encoded) is not int or not 0 <= encoded <= 160 * denominator:
        raise ValueError("aggregate-range-overflow")
    total = encoded - 80 * denominator
    return total, denominator, rne(total, denominator)


def decode_digest() -> str:
    """SHA-256 over 'c1,c2,c3,E,S,D,model\\n' for every weight vector and accepted E."""
    h = hashlib.sha256()
    for weights in product(WEIGHTS, repeat=CLIENTS):
        head = ",".join(map(str, weights))
        for encoded in range(160 * sum(weights) + 1):
            total, denominator, model = decode_encoded(weights, encoded)
            h.update(f"{head},{encoded},{total},{denominator},{model}\n".encode())
    return h.hexdigest()


def release(
    profile: str, w: int, weights: tuple[int, ...], records: tuple[tuple[int, int], ...]
) -> dict[str, Any]:
    """What the round outputs: the coordinator-view sum and the public model, or an abort.

    `v2-pr244` aborts after reconstruction when the model leaves the next parent range
    (`released-model-outside-parent-range`, parent-range option A); `v1-main` has no such
    check (the decoded model is always within [-80, 80]).
    """
    if profile not in PROFILES:
        raise ValueError("unknown-profile")
    total, denominator, model = decode(weights, tuple(local_update(w, x, y) for x, y in records))
    released = profile == "v1-main" or V2_PARENT_RANGE[0] <= model <= V2_PARENT_RANGE[1]
    return {
        "weighted_sum": total,
        "denominator": denominator,
        "model": model if released else None,
        "status": "released" if released else "aborted-out-of-range",
    }


@cache
def _rest_sums(w: int, weights: tuple[int, ...], index: int) -> tuple[int, ...]:
    updates = reachable(w)
    others = [c for i, c in enumerate(weights) if i != index]
    return tuple(sorted({others[0] * a + others[1] * b for a in updates for b in updates}))


def sensitivity(w: int, weights: tuple[int, ...], adjacency: str = ADJACENCY) -> dict[str, Any]:
    """Exact L1 sensitivities under replacement of one client's record at parent w.

    Exact because the other two clients range over all their reachable updates and the
    replaced client over both extremes; RNE is monotone, so the extremes attain the maximum.
    """
    if adjacency != ADJACENCY:
        # The roster and D are public context: removing a client is another context
        # (and a round with a missing client aborts), not a neighbouring input.
        raise ValueError("fixed-roster-no-add-remove")
    decode(weights, (0, 0, 0))
    updates = reachable(w)
    width = updates[-1] - updates[0]
    denominator = sum(weights)
    best_sum, best_model, witness = 0, 0, None
    for i, c in enumerate(weights):
        best_sum = max(best_sum, c * width)
        for rest in _rest_sums(w, weights, i):
            change = rne(c * updates[-1] + rest, denominator) - rne(
                c * updates[0] + rest, denominator
            )
            if change > best_model:
                best_model, witness = change, {"client": i, "rest": rest}
    return {
        "parent": w,
        "weights": list(weights),
        "update_range": [updates[0], updates[-1]],
        "weighted_sum": best_sum,
        "model": best_model,
        "model_lattice_bound": rounded_change_bound(max(weights) * width, denominator),
        "declared_cap_bound": FixedMean(OUTPUT_RANGE[1], weights).bound("replace-slot"),
        "witness": witness,
    }


def released_model_sensitivity_v2(w: int, weights: tuple[int, ...]) -> int:
    """Largest model change between two neighbouring inputs that both release under v2.

    RNE(c u + rest, D) is nondecreasing in u, so the in-range models of one client form a
    contiguous run of `reachable(w)`; binary search finds its two ends.
    """
    updates = reachable(w)
    denominator = sum(weights)
    lo, hi = V2_PARENT_RANGE
    best = 0
    for i, c in enumerate(weights):
        for rest in _rest_sums(w, weights, i):

            def model(k: int, c: int = c, rest: int = rest) -> int:
                return rne(c * updates[k] + rest, denominator)

            first = _first(len(updates), lambda k: model(k) >= lo)
            last = _first(len(updates), lambda k: model(k) > hi) - 1
            if first <= last:
                best = max(best, model(last) - model(first))
    return best


def _first(n: int, predicate: Any) -> int:
    """Smallest k in [0, n) with predicate(k) true for a monotone predicate; n if none."""
    low, high = 0, n
    while low < high:
        mid = (low + high) // 2
        if predicate(mid):
            high = mid
        else:
            low = mid + 1
    return low


def abort_splits(w: int, weights: tuple[int, ...]) -> dict[str, Any] | None:
    """A neighbouring pair where `v2-pr244` releases one input and aborts the other."""
    updates = reachable(w)
    denominator = sum(weights)
    lo, hi = V2_PARENT_RANGE
    for i, c in enumerate(weights):
        for rest in _rest_sums(w, weights, i):
            models = (
                rne(c * updates[0] + rest, denominator),
                rne(c * updates[-1] + rest, denominator),
            )
            inside = [lo <= m <= hi for m in models]
            if inside[0] != inside[1]:
                return {"client": i, "rest": rest, "models": list(models)}
    return None


@cache
def _summary() -> str:
    return json.dumps(_compute_summary())


def summary() -> dict[str, Any]:
    """Maxima over every public parent and weight vector (computed once per process)."""
    value: dict[str, Any] = json.loads(_summary())
    return value


def _compute_summary() -> dict[str, Any]:
    """Maxima over every public parent and weight vector, plus where the v2 abort splits."""
    worst_sum: dict[str, Any] = {"weighted_sum": -1}
    worst_model: dict[str, Any] = {"model": -1}
    worst_v2: dict[str, Any] = {"model": -1}
    lattice_gaps = 0
    splits = []
    span = range(V2_PARENT_RANGE[0], V2_PARENT_RANGE[1] + 1)
    for w in span:
        for weights in product(WEIGHTS, repeat=CLIENTS):
            row = sensitivity(w, weights)
            if row["weighted_sum"] > worst_sum["weighted_sum"]:
                worst_sum = row
            if row["model"] > worst_model["model"]:
                worst_model = row
            lattice_gaps += row["model"] != row["model_lattice_bound"]
            v2 = released_model_sensitivity_v2(w, weights)
            if v2 > worst_v2["model"]:
                worst_v2 = {"parent": w, "weights": list(weights), "model": v2}
            split = abort_splits(w, weights)
            if split is not None:
                splits.append({"parent": w, "weights": list(weights), **split})
    return {
        "update_range_all_parents": [
            min(reachable(w)[0] for w in span),
            max(reachable(w)[-1] for w in span),
        ],
        "max_update_width": max(reachable(w)[-1] - reachable(w)[0] for w in span),
        "max_weighted_sum_sensitivity": {
            k: worst_sum[k] for k in ("parent", "weights", "weighted_sum")
        },
        "max_model_sensitivity": {k: worst_model[k] for k in ("parent", "weights", "model")},
        "max_model_sensitivity_v2_both_released": worst_v2,
        "declared_cap_weighted_sum_bound": max(WEIGHTS) * (OUTPUT_RANGE[1] - OUTPUT_RANGE[0]),
        "cases_below_lattice_bound": lattice_gaps,
        "v2_abort_split_cases": len(splits),
        "v2_abort_split_parents": sorted({s["parent"] for s in splits}),
        "v2_abort_split_example": splits[0] if splits else None,
    }


def load_record(path: Path = RECORD_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def require_compatible(record: dict[str, Any], released_function: dict[str, Any]) -> None:
    """Refuse a released function whose sensitivity this record does not cover.

    Any change to a key in `record["released_function"]` (for example a join, compression,
    a robust estimator, hidden optimizer state, more local steps, another record range or
    rounding) needs its own sensitivity extension record.
    """
    covered = record["released_function"]
    changed = sorted(
        k
        for k in set(covered) | set(released_function)
        if covered.get(k) != released_function.get(k)
    )
    if changed:
        raise ValueError("sensitivity-extension-required: " + ",".join(changed))
