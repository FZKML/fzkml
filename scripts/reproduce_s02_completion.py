"""Exact existing inclusion fixtures with explicit synthetic population stages."""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import subprocess
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from fzkml_transcript.sampling import (
    PopulationTrace,
    amplification_status,
    dependent_variance,
    inclusion_probabilities,
    weighted_moments,
)

ROOT = Path(__file__).resolve().parents[1]
BASE = "7dc673aa3519bb2b82020fa189e7b85656e54d98"
G = {"a": (F(1),), "b": (F(-1),)}
W = {"a": F(1, 2), "b": F(1, 2)}


def describe(law: dict[frozenset[str], F]) -> dict[str, Any]:
    p = inclusion_probabilities(tuple(G), law)
    mean, variance = weighted_moments(G, W, law)
    assert variance == dependent_variance(G, W, law)
    outcomes = []
    for subset, probability in law.items():
        value = sum((W[c] * G[c][0] / p[c] for c in subset), F(0))
        outcomes.append(
            {
                "completed_accepted_released": sorted(subset),
                "probability": str(probability),
                "estimate": str(value),
            }
        )
    return {
        "outcomes": outcomes,
        "final_inclusion": {k: str(v) for k, v in p.items()},
        "mean": str(mean[0]),
        "variance": str(variance),
        "joint_a_b": str(sum((q for s, q in law.items() if {"a", "b"} <= s), F(0))),
        "stage_probabilities": {
            c: {
                "invited": "1",
                "selected": "1",
                "completed": str(p[c]),
                "accepted": str(p[c]),
                "released": str(p[c]),
                "completion_given_invited": str(p[c]),
                "acceptance_given_completed": "1",
            }
            for c in G
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    paths = [
        "src/fzkml_transcript/sampling.py",
        "tests/test_s02_math.py",
        "python/reference-sources.json",
    ]
    for p in paths:
        assert (
            subprocess.check_output(["git", "show", f"{BASE}:{p}"], cwd=ROOT)
            == (ROOT / p).read_bytes()
        )
    exclusive = {frozenset({"a"}): F(1, 2), frozenset({"b"}): F(1, 2)}
    together = {frozenset(): F(1, 2), frozenset({"a", "b"}): F(1, 2)}
    pair = {"exclusive": describe(exclusive), "together": describe(together)}
    assert [v["variance"] for v in pair.values()] == ["1", "0"]
    assert pair["exclusive"]["final_inclusion"] == pair["together"]["final_inclusion"]
    completion_law = {frozenset({"a"}): F(9, 10), frozenset({"a", "b"}): F(1, 10)}
    corrected = describe(completion_law)
    wrong_mean, wrong_variance = weighted_moments(
        G, W, completion_law, declared_probabilities={"a": F(1), "b": F(1)}
    )
    assert corrected["mean"] == "0" and corrected["variance"] == "9/4"
    assert wrong_mean == (F(9, 20),) and wrong_variance == F(9, 400)
    coverage = sum(
        (F(o["probability"]) for o in corrected["outcomes"] if abs(F(o["estimate"])) <= 1),
        F(0),
    )
    assert coverage == F(9, 10)
    trace = PopulationTrace(
        frozenset("abcd"),
        frozenset("abcd"),
        frozenset("abc"),
        frozenset("ab"),
        frozenset("ab"),
        {"a": "fast", "b": "fast", "c": "slow", "d": "slow"},
    )
    report = {
        "schema_version": "s02-completion-evidence-1.0.0",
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
        "result_class": "exact-finite-law-calculation-not-deployment-estimation",
        "source_fixtures": {
            "PR73": "be22d33427c8e4ff4abaec41467447482668e633:src/fzkml_transcript/fixtures.py",
            "fixture_version": "transcript-analytic-1",
            "PR124": "435561a614edc9e5092f8802b4d0e47d47c3de41:tests/test_s02_math.py",
        },
        "vectors": {k: [str(x) for x in v] for k, v in G.items()},
        "target_weights": {k: str(v) for k, v in W.items()},
        "target": "0",
        "estimator": "sum accepted w_i*g_i/p_i with fixed target weights and final inclusion p_i",
        "stage_embedding": (
            "Explicit synthetic coupling: both invited/selected; original law samples completion; "
            "all completed accepted/released. Declared coupling, not inferred from final marginals."
        ),
        "pair": pair,
        "completion_filter": {
            "correct_final_probability_weighting": corrected,
            "wrong_invitation_weighting": {
                "mean": str(wrong_mean[0]),
                "bias": str(wrong_mean[0]),
                "variance": str(wrong_variance),
            },
            "observed_unweighted_subset_mean_expectation": "9/10",
            "exact_probability_absolute_error_at_most1": {"correct": str(coverage), "wrong": "1"},
            "coverage_scope": "finite error event about known target0; not a confidence interval",
        },
        "resource_population_fixture": trace.summary(),
        "resource_scope": "realized synthetic counts, not deployment probability estimates",
        "amplification": amplification_status(fixed_cohort=True),
        "deployment_data_needed": [
            "invited/selected/completed/accepted/released unit logs",
            "conditional resource/deadline/proof-failure probabilities",
            "joint inclusion laws and adaptation across rounds",
            "positive inclusion support, target population and estimator coverage",
        ],
        "limitations": [
            "Equal marginals do not determine joint laws or stage decomposition.",
            "Inverse weighting can inflate variance; zero inclusion cannot be corrected.",
            "No DP amplification theorem or deployed fairness/coverage claim.",
        ],
        "budget": "one exact finite enumeration; CPU limit10s; no backend/network/GPU",
        "publication_approved": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("exclusive variance1; together variance0; completion-corrected mean0/variance9/4")


if __name__ == "__main__":
    main()
