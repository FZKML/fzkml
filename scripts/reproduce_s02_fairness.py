"""Frozen PR124 conditional confidence fixture; no implemented private evaluator."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import subprocess
from pathlib import Path
from typing import Any

from fzkml_research.evaluation import private_gap_certificate

ROOT = Path(__file__).resolve().parents[1]
BASE = "7dc673aa3519bb2b82020fa189e7b85656e54d98"


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    paths = [
        "src/fzkml_research/evaluation.py",
        "tests/vectors/book/manuscript-v1.json",
        "tests/test_s02_math.py",
    ]
    for p in paths:
        assert (
            subprocess.check_output(["git", "show", f"{BASE}:{p}"], cwd=ROOT)
            == (ROOT / p).read_bytes()
        )
    fixture = json.loads((ROOT / paths[1]).read_text())
    v = next(v for v in fixture["vectors"] if v["id"] == "fairness-ch56-4")
    x = v["verified_inputs"]
    opts: dict[str, Any] = dict(
        epsilon=x["epsilon"],
        alpha=x["alpha"],
        beta=x["beta"],
        fixed_classifier=True,
        iid_units=True,
        ideal_laplace_assumption=True,
    )
    adequate = private_gap_certificate(tuple(x["noisy_denominators"]), x["noisy_gap"], **opts)
    # Independently evaluate the written inequalities, not the implementation's intermediate fields.
    b = 2 / x["epsilon"] * math.log(4 / x["beta"])
    ratio = sum(2 * b / (n - 2 * b) for n in x["noisy_denominators"])
    sampling = sum(
        math.sqrt(math.log(4 / x["alpha"]) / (2 * (n - b))) for n in x["noisy_denominators"]
    )
    expected = min(1, x["noisy_gap"] + ratio + sampling)
    assert adequate["status"] == "conditional-confidence" and adequate["confidence"] == 0.95
    assert math.isclose(adequate["upper_bound"], expected, rel_tol=0, abs_tol=1e-14)
    assert abs(expected - v["expected"]["upper_bound"]) <= v["tolerances"]["upper_bound"]
    insufficient = []
    for denominators in ((10, 10), (1000, 1), (1, 100), (1000, 2 * b)):
        r = private_gap_certificate(denominators, x["noisy_gap"], **opts)
        assert r["status"] == "inconclusive" and r["upper_bound"] is None
        insufficient.append({"noisy_denominators": list(denominators), "result": r})
    missing_assumptions = []
    for assumption in ("fixed_classifier", "iid_units", "ideal_laplace_assumption"):
        r = private_gap_certificate(
            tuple(x["noisy_denominators"]), x["noisy_gap"], **{**opts, assumption: False}
        )
        assert r["status"] == "inconclusive" and r["upper_bound"] is None
        missing_assumptions.append({"absent": assumption, "result": r})
    allowances = private_gap_certificate(
        tuple(x["noisy_denominators"]),
        x["noisy_gap"],
        missing_fractions=(0.01, 0.02),
        distribution_shift_tv=(0.03, 0.04),
        **opts,
    )
    assert math.isclose(allowances["upper_bound"], expected + 0.1, abs_tol=1e-14)
    report = {
        "schema_version": "s02-fairness-evidence-1.0.0",
        "reference_sha": BASE,
        "runner_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "tracked_dirty": bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT
            )
        ),
        "source_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths},
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_fixture": {
            "version": fixture["fixture_version"],
            "id": v["id"],
            "edition": fixture["source"]["observed_edition"],
            "source_version": fixture["source_version"],
            "chapter": v["chapter"],
            "section": v["section"],
            "equation_locator": v["equation"],
            "source_node_ids": [n["id"] for n in v["source_nodes"]],
        },
        "result_class": "analytic-floating-point-reference-not-measured-deployment-fairness",
        "verified_inputs": x,
        "adequate": adequate,
        "independent_formula_upper_bound": expected,
        "denominator_rule": "both already-released noisy n_g must be strictly greater than 2*b",
        "b": b,
        "strict_noisy_denominator_threshold": 2 * b,
        "insufficient": insufficient,
        "missing_assumptions": missing_assumptions,
        "source_reference_allowances": allowances,
        "confidence": {
            "value": 0.95,
            "alpha_sampling": 0.04,
            "beta_noise": 0.01,
            "rule": "1-alpha-beta, conditional on the declared assumptions",
        },
        "assumptions": [
            "classifier and group/positive-label definitions fixed before evaluation",
            "IID evaluation units in the relevant conditional groups",
            "four count coordinates, add/remove-record L1 sensitivity2",
            "ideal independent Laplace scale2/epsilon and valid released count model",
            "externally justified missingness and group-conditional TV-shift allowances",
        ],
        "private_implementation_gaps": [
            "reviewed finite-arithmetic DP sampler and actual hidden entropy",
            "protected counts, data/group/model binding and exact observer scope",
            "durable concurrent holdout/query/retry/release ledger",
            "private denominator handling without additional count disclosure",
            "adaptive classifier/holdout reuse accounting and generalization",
            "independent statistics/privacy/security review",
        ],
        "limitations": [
            "No private manuscript text/export or current-edition reinspection.",
            "Ordinary floats, not machine-checked numerical enclosures.",
            "A noisy gap, a conditional bound and deployment fairness are distinct.",
            "Existing synthetic noise tape is not a DP implementation.",
        ],
        "budget": "tiny analytic fixture and boundaries; CPU limit10s; no network/backend/GPU",
        "publication_approved": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"conditional U={expected}; confidence=.95; insufficient denominators inconclusive")


if __name__ == "__main__":
    main()
