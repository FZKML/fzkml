"""Illustrative sample-size sensitivity for the unrecruited #105 study."""

from __future__ import annotations

import json
from fractions import Fraction
from math import ceil, sqrt
from statistics import NormalDist


def planning_result() -> dict[str, object]:
    normal = NormalDist()
    alpha, power = 0.05, 0.8
    critical = normal.inv_cdf(1 - alpha / 2)
    target = normal.inv_cdf(power)
    control = Fraction(1, 5)
    missing = Fraction(1, 10)
    scenarios = []
    for difference in (Fraction(1, 10), Fraction(3, 20), Fraction(1, 5)):
        treated = control + difference
        pooled = (control + treated) / 2
        null_sd = sqrt(2 * pooled * (1 - pooled))
        alternative_sd = sqrt(control * (1 - control) + treated * (1 - treated))
        n = ceil(((critical * null_sd + target * alternative_sd) / float(difference)) ** 2)
        observed_contrast = (1 - missing) * difference
        scenarios.append(
            {
                "hypothetical_difference": str(difference),
                "per_offer_complete": n,
                "three_offer_complete": 3 * n,
                "attrition_risk_difference_interval": [
                    str(observed_contrast - missing),
                    str(observed_contrast + missing),
                ],
            }
        )
    return {
        "version": "s06-study-feasibility-v1",
        "observed_institutions": 0,
        "recruitment_authorized": False,
        "nominal_alpha": alpha,
        "nominal_power": power,
        "hypothetical_locality_rate": str(control),
        "hypothetical_missing_share_each_arm": str(missing),
        "scenarios": scenarios,
    }


if __name__ == "__main__":
    print(json.dumps(planning_result(), indent=2))
