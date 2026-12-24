"""Exact decision-model sensitivity for a prospective institution-level study."""

from __future__ import annotations

import hashlib
import itertools
import json
import subprocess
from fractions import Fraction as Q
from pathlib import Path
from typing import Any

from specifications.data_outcomes.design import validate_adoption

PLAN = Path("specifications/data_outcomes/adoption-v1.json")
OFFERS = ("locality-only", "secure-aggregate", "verified-protected")
BASELINE = (Q(1, 2), Q(3, 5), Q(4, 5), Q(9, 10))
SECURE = (Q(3, 5), Q(13, 20), Q(3, 4), Q(9, 10))
WILLING = (Q(2, 5), Q(1, 2), Q(3, 5))
AUTHORIZATION = (Q(1, 2), Q(3, 5), Q(7, 10))
TRANSFER = (Q(1, 2), Q(4, 5))


def endpoints(willing: Q, authorization: Q, transfer: Q, novel: Q) -> dict[str, Q]:
    if any(not 0 <= rate <= 1 for rate in (willing, authorization, transfer, novel)):
        raise ValueError("rate-out-of-range")
    # This hypothetical decision tree requires a willing champion before an
    # institution can authorize. The prospective study records them separately.
    authorized = willing * authorization
    delivered = authorized * transfer
    return {
        "willingness": willing,
        "authorization": authorized,
        "delivered": delivered,
        "authorized_delivered_validated_novel": delivered * novel,
    }


def simulation() -> dict[str, Any]:
    plan_bytes = PLAN.read_bytes()
    plan = json.loads(plan_bytes)
    validate_adoption(plan)
    if tuple(plan["comparison"]) != OFFERS:
        raise ValueError("offer-drift")
    baseline = endpoints(*BASELINE)
    secure = endpoints(*SECURE)
    primary = "authorized_delivered_validated_novel"
    cases: list[dict[str, Any]] = []
    for willing, authorization, transfer in itertools.product(WILLING, AUTHORIZATION, TRANSFER):
        verified = endpoints(willing, authorization, transfer, Q(9, 10))
        contrast = verified[primary] - baseline[primary]
        cases.append(
            {
                "verified_rates": [willing, authorization, transfer, Q(9, 10)],
                "verified_endpoints": verified,
                "primary_contrast_vs_locality": contrast,
                "willingness_contrast_vs_locality": willing - baseline["willingness"],
                "authorization_contrast_vs_locality": verified["authorization"]
                - baseline["authorization"],
            }
        )
    signs = {
        key: sum(compare(row["primary_contrast_vs_locality"], 0) for row in cases)
        for key, compare in (
            ("negative", lambda a, b: a < b),
            ("zero", lambda a, b: a == b),
            ("positive", lambda a, b: a > b),
        )
    }
    reversal = sum(
        r["willingness_contrast_vs_locality"] > 0 and r["primary_contrast_vs_locality"] < 0
        for r in cases
    )
    if not reversal or sum(signs.values()) != len(cases):
        raise ValueError("missing-model-sensitivity")
    return {
        "schema_version": "s03-participation-simulation-1.0.0",
        "evidence_kind": "simulation",
        "observed_institutions": 0,
        "recruitment_authorized": False,
        "claimed_empirical_effect": None,
        "scientific_release_approved": False,
        "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
        "conditional_rate_order": [
            "willing",
            "authorized_given_willing",
            "delivered_given_authorized",
            "validated_novel_given_delivered",
        ],
        "fixed_offer_assumptions": {OFFERS[0]: BASELINE, OFFERS[1]: SECURE},
        "fixed_offer_endpoints": {OFFERS[0]: baseline, OFFERS[1]: secure},
        "scenario_count": len(cases),
        "contrast_signs": signs,
        "higher_willingness_lower_primary_cases": reversal,
        "scenarios": cases,
        "limitations": [
            "Assumed rates were selected for sensitivity, not fit to data.",
            "Scenarios have no population weights or empirical uncertainty.",
            "The actual study must measure and retain consent, withdrawal and missing outcomes.",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(simulation(), default=str, indent=2, sort_keys=True))
