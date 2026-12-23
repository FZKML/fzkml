"""Verify the existing model manifest against the checkout and locked inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path
from typing import Any

from fzkml_ci.research import write
from fzkml_ci.validate import ROOT, load, require, validate_bundle

from . import experiment as ex


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def verify_source(provenance: dict[str, Any]) -> None:
    source = git("rev-parse", "HEAD").decode().strip()
    require(
        provenance["source_commit"] == source and provenance["source_dirty"] is False,
        "model-reproduction-source-identity",
    )
    for field, path in [
        ("fixture_digest", ex.FIXTURE),
        ("contract_digest", ex.CONTRACT),
        ("program_digest", ex.NATIVE),
    ]:
        recorded = hashlib.sha256(git("show", source + ":" + path)).hexdigest()
        require(
            provenance[field] == recorded == ex.file_hash(path),
            "model-reproduction-input-identity:" + field,
        )
    expected = hashlib.sha256(
        git("show", source + ":Cargo.lock") + git("show", source + ":uv.lock")
    ).hexdigest()
    actual = hashlib.sha256(
        (ROOT / "Cargo.lock").read_bytes() + (ROOT / "uv.lock").read_bytes()
    ).hexdigest()
    require(provenance["dependency_digest"] == expected == actual, "model-reproduction-locks")


def verify_run(manifest: dict[str, Any], results: dict[str, Any]) -> dict[str, Any]:
    require(
        manifest.get("status") == "completed" and manifest.get("mode") == "genuine-and-reference",
        "genuine-model-reproduction-required",
    )
    require(not git("status", "--porcelain"), "clean-model-reproduction-checkout-required")
    verify_source(manifest["provenance"])
    p = manifest["provenance"]
    require(
        p["python"] == platform.python_version() == "3.11.14"
        and p["rust"]
        == subprocess.check_output(["rustc", "--version"], text=True).split()[1]
        == "1.85.1"
        and p["uv"]
        == subprocess.check_output(["uv", "--version"], text=True).split()[1]
        == "0.13.17",
        "model-reproduction-pinned-tools",
    )
    # This validates every native receipt AND cryptographically reverifies its
    # canonical public proof/key bytes. A stored boolean/reference-only run fails.
    ex.validate_manifest(manifest)
    validate_bundle(results, load(ROOT / "claims/models-v1.json"))
    require(results == ex.scientific_results(manifest), "model-reproduction-result-manifest-drift")
    return {
        "version": 1,
        "status": "verified-functional-reproduction",
        "source_commit": p["source_commit"],
        "source_clean": True,
        "fixture": {
            "path": ex.FIXTURE,
            "version": load(ROOT / ex.FIXTURE)["version"],
            "sha256": p["fixture_digest"],
        },
        "contract_digest": p["contract_digest"],
        "program_digest": p["program_digest"],
        "dependency_digest": p["dependency_digest"],
        "semantic_outputs": [
            {
                "repetition": rep["index"],
                "proofs": [
                    {
                        k: proof[k]
                        for k in ["relation", "outputs", "proof_bytes", "negatives_rejected"]
                    }
                    for proof in rep["proofs"]["proofs"]
                ],
            }
            for rep in manifest["repetitions"]
        ],
        "proof_checks": (
            "actual canonical proof/VK re-verification using the existing native verifier"
        ),
        "comparison": (
            "exact semantic outputs and required negative results; "
            "random keys/proof bytes may differ"
        ),
        "publication_review": {"approved": False},
        "independent_review": "pending",
        "retention": (
            "local review bundle; protected release tag/archive "
            "and publication authorization pending"
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "reports/models/manifest.json")
    parser.add_argument("--results", type=Path, default=ROOT / "reports/models/results.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    receipt = verify_run(load(args.manifest), load(args.results))
    receipt["artifact_inventory"] = [
        {
            "file": path.name,
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in [args.manifest, args.results]
    ]
    if args.output:
        write(args.output, receipt)
    else:
        print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
