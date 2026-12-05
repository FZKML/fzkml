"""Finite exhaustive IDEAL PLAINTEXT join reference; no PSI or DP implementation."""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from fractions import Fraction as F
from typing import Any

from .data_lineage import ORGS, Row
from .join_reference import JoinPolicy, authorized_join, binary_correspondence

ALIASES = tuple(f"synthetic:person-at-{i}" for i in range(3))
POLICY = JoinPolicy(entity_map=tuple((a, "synthetic:p0") for a in ALIASES))


def rows_for(tables: tuple[tuple[int, ...], ...], person: str = "focus") -> tuple[Row, ...]:
    return tuple(
        Row(
            f"synthetic:{person}-{i}-{j}",
            ALIASES[i] if person == "focus" else "synthetic:p1",
            org,
            1,
            value,
            0,
            "cm",
            "train",
        )
        for i, (org, values) in enumerate(zip(ORGS, tables, strict=True))
        for j, value in enumerate(values)
    )


def join(
    rows: tuple[Row, ...], policy: JoinPolicy = POLICY, *, operator: bool = False
) -> dict[str, Any]:
    return authorized_join(
        rows,
        policy,
        recipient="synthetic:trusted-operator" if operator else policy.recipient,
        purpose=policy.purpose,
    )


def mathematical_output(tables: tuple[tuple[int, ...], ...]) -> F:
    """Direct scalar functionality, independent of Row decoding."""
    chosen = itertools.islice(itertools.product(*tables), 2)
    return F(sum(max(-3, min(3, sum(t))) for t in chosen), 8)


def experiment() -> dict[str, Any]:
    org_states = [
        tuple(v) for length in range(3) for v in itertools.product((-1, 1), repeat=length)
    ]
    states = list(itertools.product(org_states, repeat=3))
    background = rows_for(((1, 1), (1,), (1,)), "background")
    add_bound = POLICY.sensitivity("add-remove-entity")
    replacement_bound = POLICY.sensitivity("replace-entity")
    catalogs = []
    checks = []
    for context, other in (("empty-background", ()), ("fixed-other-person", background)):
        baseline = F(join(other)["public_output"]["value"])
        values = []
        catalog = []
        add_max = F(0)
        add_witness = 0
        for i, tables in enumerate(states):
            rows = rows_for(tables)
            observed = join(rows + other, operator=True)
            value = F(observed["public_output"]["value"])
            expected = mathematical_output(tables) + baseline
            if value != expected:
                raise AssertionError("reference-functionality-disagreement")
            public = join(rows + other)
            if "privileged_synthetic_diagnostics" in public:
                raise AssertionError("diagnostic-leak")
            difference = abs(value - baseline)
            if difference > add_bound:
                raise AssertionError("add-remove-bound")
            if difference > add_max:
                add_max, add_witness = difference, i
            values.append(value)
            catalog.append(
                {
                    "state": i,
                    "organization_values": tables,
                    "output": str(value),
                    "focus_matches_before_cap": observed["privileged_synthetic_diagnostics"][
                        "matched_pairs"
                    ]["synthetic:p0"],
                }
            )
        histogram: Counter[str] = Counter()
        replacement_max = F(0)
        replacement_witness = (0, 0)
        for i, a in enumerate(values):
            for j, b in enumerate(values):
                difference = abs(a - b)
                histogram[str(difference)] += 1
                if difference > replacement_bound:
                    raise AssertionError("replacement-bound")
                if difference > replacement_max:
                    replacement_max, replacement_witness = difference, (i, j)
        checks.append(
            {
                "context": context,
                "baseline_output": str(baseline),
                "add_remove_pairs": len(states),
                "replacement_ordered_pairs_including_identity": len(states) ** 2,
                "maximum_add_remove_difference": str(add_max),
                "add_remove_bound": str(POLICY.sensitivity("add-remove-entity")),
                "maximum_replacement_difference": str(replacement_max),
                "replacement_bound": str(POLICY.sensitivity("replace-entity")),
                "add_remove_witness": catalog[add_witness],
                "replacement_witness": [catalog[i] for i in replacement_witness],
                "replacement_absolute_difference_histogram": dict(sorted(histogram.items())),
                "every_pair_within_bound": True,
            }
        )
        catalogs.append({"context": context, "states": catalog})
    multiplicity = []
    for counts in ((1, 1, 1), (2, 1, 1), (2, 3, 1), (2, 3, 0)):
        tables = tuple((1,) * n for n in counts)
        result = join(rows_for(tables), operator=True)
        diagnostics = result["privileged_synthetic_diagnostics"]
        multiplicity.append(
            {
                "rows_per_organization": counts,
                "raw_join_multiplicity": diagnostics["matched_pairs"]["synthetic:p0"],
                "cap": 2,
                "denominator": 8,
                "discarded_join_combinations": diagnostics["dropped_by_cap"],
                "output": result["public_output"]["value"],
            }
        )
    cap_sweep = []
    duplicate_rows = rows_for(((1, 1), (1, 1, 1), (1,)))
    for cap in (1, 2, 4):
        p = replace(POLICY, cap=cap, denominator=4 * cap)
        r = join(duplicate_rows, p, operator=True)
        cap_sweep.append(
            {
                "cap": cap,
                "denominator": p.denominator,
                "output": r["public_output"]["value"],
                "discarded_join_combinations": r["privileged_synthetic_diagnostics"][
                    "dropped_by_cap"
                ],
            }
        )
    rejections = {}
    duplicate = rows_for(((1,), (1,), (1,)))
    cases: tuple[tuple[str, Callable[[], dict[str, Any]]], ...] = (
        ("same-source-row-id", lambda: join(duplicate + (duplicate[0],))),
        (
            "unauthorized-recipient",
            lambda: authorized_join(
                duplicate, POLICY, recipient="synthetic:intruder", purpose=POLICY.purpose
            ),
        ),
        (
            "unavailable-private-PSI",
            lambda: authorized_join(
                duplicate,
                POLICY,
                recipient=POLICY.recipient,
                purpose=POLICY.purpose,
                require_private_psi=True,
            ),
        ),
    )
    for name, action in cases:
        try:
            action()
        except ValueError as e:
            rejections[name] = str(e)
        else:
            raise AssertionError("required-rejection-missing")
    base = rows_for(((1, 1), (1,), (1,)))
    repeated = base + tuple(replace(r, id=r.id + "-alias", entity="synthetic:p1") for r in base)
    merged = replace(POLICY, entity_map=POLICY.entity_map + (("synthetic:p1", "synthetic:p0"),))
    alias_failure = {
        "split_privacy_unit_output": join(repeated)["public_output"]["value"],
        "single_canonical_unit_output": join(repeated, merged)["public_output"]["value"],
        "scope": "different mappings/functions; not neighbors under the fixed-map theorem",
    }
    law = binary_correspondence()
    return {
        "version": "s02-ideal-join-exhaustive-1.0.0",
        "classification": "ideal-plaintext-reference",
        "provenance": "original public synthetic rows; not manuscript numerical examples",
        "policy": asdict(POLICY),
        "universe": {
            "per_organization_sequences": org_states,
            "states_per_context": len(states),
            "contexts": 2,
            "missing_organization_states_per_context": sum(any(not v for v in t) for t in states),
            "add_remove_pairs_total": 2 * len(states),
            "replacement_ordered_pairs_total": 2 * len(states) ** 2,
        },
        "checks": checks,
        "catalogs": catalogs,
        "multiplicity": multiplicity,
        "cap_sweep": cap_sweep,
        "alias_failure": alias_failure,
        "rejections": rejections,
        "missing_correspondence": {
            "same_marginals": law["same_marginals"],
            "equal_predictor": law["equal_predictor"],
            "opposite_predictor": law["opposite_predictor"],
            "cross_world_prediction_error": str(law["cross_world_prediction_error"]),
        },
        "derived": {
            "add_remove": "K*C/W=2*3/8=3/4",
            "replacement": "2*K*C/W=3/2",
            "argument": (
                "Only one canonical entity changes, with at most K clipped slots. "
                "Other entities and fixed W stay unchanged. Apply the triangle "
                "inequality; finite enumeration is a separate check."
            ),
        },
        "PSI_status": "not-implemented",
        "DP_guarantee": False,
    }
