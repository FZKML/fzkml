"""Project the family matrix and scoped observations without promoting assurance."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from .validate import ROOT, Invalid, bounded_file, load, require

CATALOG = ROOT / "experiments/m0/scoped-capabilities-v1.json"
KINDS = {"reference", "genuine-proof", "derivation", "unit-test", "experiment"}
COMMIT = re.compile(r"[0-9a-f]{40}")
MATRIX_STATUSES = {"planned", "unsupported", "excluded"}
PROOF_COMMANDS = {"./scripts/assurance proof", "./scripts/s04-private", "./scripts/models"}
HISTORICAL_PROOF = (
    "https://github.com/FZKML/fzkml/blob/df5400cf68db736ec479b3ba2c9bb5bef609fa23/"
    "specifications/conformance/proof-observation-v1.json"
)


def report(matrix: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    require(set(catalog) == {"version", "main_commit", "profiles"}, "capability-catalog-fields")
    require(catalog["version"] == 1, "capability-version")
    revision = catalog["main_commit"]
    require(bool(COMMIT.fullmatch(revision)), "capability-main-revision")
    require(
        len({family["family"] for family in matrix["families"]}) == len(matrix["families"]) == 12
        and len(set(matrix["modes"])) == len(matrix["modes"]) == 6,
        "capability-matrix-coverage",
    )
    cells: list[dict[str, Any]] = []
    for family in matrix["families"]:
        require(set(family["assurance_modes"]) == set(matrix["modes"]), "capability-mode-coverage")
        for mode, availability in family["assurance_modes"].items():
            require(availability in MATRIX_STATUSES, "unscoped-assurance-promotion")
            cells.append(
                {
                    "family": family["family"],
                    "assurance_mode": mode,
                    "availability": availability,
                    "reference_only": False,
                    "genuine_proof_implemented": False,
                    "mathematically_derived": False,
                    "experimentally_tested": False,
                    "included_in_main": False,
                    "exercised_by_required_cpu_job": False,
                    "unproved_steps": family["unproved_steps"],
                    "security_assurance": "unverified",
                    "independent_review": "pending",
                    "scoped_profiles": [],
                }
            )
    families = {cell["family"] for cell in cells}
    identifiers: set[str] = set()
    profiles = []
    for profile in catalog["profiles"]:
        require(
            set(profile)
            == {
                "id",
                "family",
                "mode",
                "scope",
                "main",
                "execution",
                "required_ci",
                "unsupported",
                "payload",
            },
            "capability-profile-fields",
        )
        require(profile["id"] not in identifiers, "duplicate-capability-profile")
        identifiers.add(profile["id"])
        require(
            profile["family"] in families and bool(profile["scope"].strip()), "capability-scope"
        )
        require(bool(profile["unsupported"]), "capability-limitations-required")
        payload = profile["payload"]
        require(
            set(payload) == {"type", "initialization_and_model_binding"}
            and payload["type"] in {*matrix["payload_types"], "not-applicable"}
            and bool(payload["initialization_and_model_binding"].strip()),
            "capability-payload-binding",
        )
        main = profile["main"]
        if main is not None:
            require(
                set(main) == {"path", "commit"} and main["commit"] == revision,
                "capability-main-binding",
            )
            path = ROOT / main["path"]
            require(path.resolve().is_relative_to(ROOT), "capability-main-path")
            bounded_file(path)
        execution = profile["execution"]
        kinds: set[str] = set()
        for item in execution:
            require(
                set(item) == {"kind", "commit", "url", "result", "command"}
                and item["kind"] in KINDS,
                "capability-evidence-kind",
            )
            require(
                bool(COMMIT.fullmatch(item["commit"])) and bool(item["command"]),
                "capability-evidence-provenance",
            )
            require(
                item["url"].startswith("https://github.com/FZKML/fzkml/")
                and item["result"] in {"passed", "derived", "failed", "inconclusive"}
                and (item["kind"] == "derivation") == (item["result"] == "derived"),
                "capability-evidence-result",
            )
            if item["kind"] == "genuine-proof":
                require(
                    (
                        item["command"] in PROOF_COMMANDS
                        and item["commit"] == revision
                        and item["url"].startswith("https://github.com/FZKML/fzkml/actions/runs/")
                    )
                    or (
                        profile["id"] == "private-fixed16-v2"
                        and item["commit"] == "9af2c3d46af36e29766e24596b51c54a2fdcc3ba"
                        and item["url"] == HISTORICAL_PROOF
                    ),
                    "genuine-proof-execution-required",
                )
            if item["result"] in {"passed", "derived"}:
                kinds.add(item["kind"])
        ci = profile["required_ci"]
        if ci is not None:
            require(
                main is not None
                and set(ci)
                == {"source", "checkout", "job", "step", "run_id", "job_id", "conclusion"}
                and ci["source"] == ci["checkout"] == revision
                and ci["conclusion"] == "success"
                and all(type(ci[k]) is int and ci[k] > 0 for k in ("run_id", "job_id"))
                and bool(ci["job"])
                and bool(ci["step"]),
                "capability-ci-identity",
            )
            require(
                any(
                    item["commit"] == revision
                    and item["result"] == "passed"
                    and item["url"]
                    == (
                        f"https://github.com/FZKML/fzkml/actions/runs/{ci['run_id']}/job/{ci['job_id']}"
                    )
                    for item in execution
                ),
                "capability-ci-evidence-mismatch",
            )
        for cell in cells:
            if (cell["family"], cell["assurance_mode"]) == (profile["family"], profile["mode"]):
                cell["scoped_profiles"].append(profile["id"])
        profiles.append(
            {
                **profile,
                "reference_only": "reference" in kinds and "genuine-proof" not in kinds,
                "genuine_proof_implemented": "genuine-proof" in kinds,
                "mathematically_derived": "derivation" in kinds,
                "experimentally_tested": "experiment" in kinds,
                "included_in_main": main is not None,
                "exercised_by_required_cpu_job": ci is not None,
                "independent_review": "pending",
                "security_assurance": "unverified",
            }
        )
    return {
        "version": 1,
        "main_commit": revision,
        "family_modes": cells,
        "profiles": profiles,
        "limitations": [
            "Scoped evidence preserves each family’s planning status.",
            "Proof execution supports the named harness and relation. Security remains unverified.",
            "Required CPU jobs within the workflow are distinct from repository branch protection.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    args = parser.parse_args()
    try:
        result = report(load(ROOT / "experiments/m0/capabilities.json"), load(args.catalog))
    except (Invalid, OSError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"capability report rejected ({type(error).__name__})\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
