"""Consume one reviewed, immutable public-reports artifact for a release."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from .publication import (
    FIXTURE_POLICY_ID,
    canonical_digest,
    check_policy,
    load_policy,
    policy_digest,
)
from .s04 import proof_receipt
from .validate import (
    ARTIFACTS,
    ROOT,
    Invalid,
    bounded_file,
    load,
    load_bytes,
    require,
    validate_bundle,
)

REPOSITORY = "FZKML/fzkml"
REPORT_WORKFLOW = ".github/workflows/reports.yml"
EVIDENCE_FILES = {"results.json", "proof-check.json", "s04-publication-receipt.json"}
PRODUCER_PATHS = {
    "results.json": "dist/results.json",
    "proof-check.json": "research/proof-check.json",
    "s04-publication-receipt.json": "reports/s04-publication-receipt.json",
}
LOCK_FIELDS = {
    "version",
    "repository",
    "source_commit",
    "workflow",
    "run_id",
    "run_attempt",
    "artifact_id",
    "archive_sha256",
    "policy_digest",
}


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def check_lock(lock: Any, commit: str) -> None:
    require(isinstance(lock, dict) and set(lock) == LOCK_FIELDS, "release-evidence-lock-fields")
    require(
        type(lock["version"]) is int
        and lock["version"] == 1
        and lock["repository"] == REPOSITORY
        and lock["workflow"] == REPORT_WORKFLOW,
        "release-evidence-producer",
    )
    require(
        re.fullmatch(r"[0-9a-f]{40}", commit) is not None and lock["source_commit"] == commit,
        "release-evidence-source",
    )
    require(
        all(
            type(lock[key]) is int and 0 < lock[key] < 2**63
            for key in ("run_id", "run_attempt", "artifact_id")
        ),
        "release-evidence-run-identity",
    )
    require(
        all(
            isinstance(lock[key], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", lock[key])
            for key in ("archive_sha256", "policy_digest")
        ),
        "release-evidence-digests",
    )


def read_evidence(archive: bytes, lock: dict[str, Any], commit: str) -> dict[str, bytes]:
    check_lock(lock, commit)
    require(digest(archive) == lock["archive_sha256"], "release-evidence-archive-digest")
    # Read only an exact, flat set of regular members. Nothing is extracted by path.
    with ZipFile(io.BytesIO(archive)) as zipped:
        members = zipped.infolist()
        require(
            len(members) == len(EVIDENCE_FILES) and {p.filename for p in members} == EVIDENCE_FILES,
            "release-evidence-file-set",
        )
        files: dict[str, bytes] = {}
        for member in members:
            require(
                stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG)
                and not (member.flag_bits & 1)
                and 0 < member.file_size <= 1_000_000,
                "release-evidence-member-type-or-size",
            )
            with zipped.open(member) as stream:
                content = stream.read(1_000_001)
            require(len(content) == member.file_size, "release-evidence-member-size")
            files[member.filename] = content
    return files


def verify_approval(files: dict[str, bytes], lock: dict[str, Any], root: Path = ROOT) -> None:
    policy = load_policy(FIXTURE_POLICY_ID, root)
    approval = check_policy(policy, root)
    require(policy_digest(policy) == lock["policy_digest"], "release-evidence-policy-digest")
    proof = load_bytes(files["proof-check.json"])
    proof_receipt(proof, lock["source_commit"])
    require(proof["workflow_run"] == lock["run_id"], "release-evidence-proof-run")
    receipt = load_bytes(files["s04-publication-receipt.json"])
    require(
        isinstance(receipt, dict)
        and receipt.get("version") == 1
        and receipt.get("status") == "authorized-under-reviewed-policy"
        and receipt.get("automated_verifier") == "fzkml-s04-policy-v1"
        and receipt.get("policy_digest") == lock["policy_digest"]
        and receipt.get("source_commit") == lock["source_commit"]
        and type(receipt.get("workflow_run")) is int
        and receipt["workflow_run"] == lock["run_id"]
        and receipt.get("scope") == policy["scope"]
        and receipt.get("human_policy_approver") == approval["reviewer"]
        and receipt.get("human_policy_approval_date") == approval["date"]
        and receipt.get("approval_evidence") == approval["evidence_url"]
        and receipt.get("producer_digests") == policy["producer_files"]
        and receipt.get("schema_digests") == policy["schemas"],
        "release-evidence-approval-receipt",
    )
    results = load_bytes(files["results.json"])
    claims = load(root / "claims/registry.json")
    validate_bundle(results, claims)
    require(
        all(
            row["publication_review"]["approved"] is True
            and row["publication_review"]["review_id"] == f"public:{FIXTURE_POLICY_ID}"
            and row["scenario"]["id"] in policy["allowed_scenarios"]
            for row in results["results"]
        ),
        "release-evidence-approval-scope",
    )
    files_in_receipt = receipt.get("artifact_digests")
    require(
        isinstance(files_in_receipt, dict)
        and set(files_in_receipt) == ARTIFACTS
        and files_in_receipt["results.json"] == digest(files["results.json"])
        and receipt.get("authorized_results_digest") == canonical_digest(results)
        and receipt.get("claims_digest") == canonical_digest(claims),
        "release-evidence-receipt-digest",
    )


def verify_origin(run: dict[str, Any], artifact: dict[str, Any], lock: dict[str, Any]) -> None:
    require(
        run["repository"]["full_name"] == REPOSITORY
        and run["head_repository"]["full_name"] == REPOSITORY
        and run["head_sha"] == lock["source_commit"]
        and run["head_branch"] == "main"
        and run["path"] == REPORT_WORKFLOW
        and run["event"] in {"push", "workflow_dispatch"}
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and type(run["id"]) is int
        and run["id"] == lock["run_id"]
        and type(run["run_attempt"]) is int
        and run["run_attempt"] == lock["run_attempt"],
        "release-evidence-workflow-run",
    )
    source = artifact["workflow_run"]
    require(
        type(artifact["id"]) is int
        and artifact["id"] == lock["artifact_id"]
        and artifact["name"] == f"release-input-{lock['source_commit']}-a{lock['run_attempt']}"
        and artifact["expired"] is False
        and artifact["digest"] == lock["archive_sha256"]
        and type(artifact["size_in_bytes"]) is int
        and 0 < artifact["size_in_bytes"] <= 1_000_000
        and source["id"] == lock["run_id"]
        and source["head_sha"] == lock["source_commit"]
        and source["head_branch"] == "main"
        and source["repository_id"] == source["head_repository_id"] == run["repository"]["id"],
        "release-evidence-artifact-identity",
    )


def retrieve(lock: dict[str, Any], commit: str, destination: Path, root: Path = ROOT) -> None:
    check_lock(lock, commit)

    def get(endpoint: str) -> bytes:
        return subprocess.check_output(
            ["gh", "api", "--hostname", "github.com", f"repos/{REPOSITORY}/actions/{endpoint}"],
            timeout=60,
        )

    run = json.loads(get(f"runs/{lock['run_id']}/attempts/{lock['run_attempt']}"))
    artifact = json.loads(get(f"artifacts/{lock['artifact_id']}"))
    verify_origin(run, artifact, lock)
    archive = get(f"artifacts/{lock['artifact_id']}/zip")
    require(len(archive) <= 1_000_000, "release-evidence-archive-size")
    try:
        files = read_evidence(archive, lock, commit)
    except BadZipFile as error:
        raise ValueError("release-evidence-archive-invalid") from error
    verify_approval(files, lock, root)
    with destination.open("xb") as stream:
        stream.write(archive)


def load_evidence(path: Path, lock: dict[str, Any], commit: str) -> dict[str, bytes]:
    return read_evidence(bounded_file(path), lock, commit)


def stage(destination: Path, commit: str, run_id: int, root: Path = ROOT) -> None:
    """Producer side: copy exactly the three approved files into a new directory.

    The same approval check the consumer applies runs first, so a run without a real
    human policy approval cannot stage a release input.
    """
    require(not destination.exists() and not destination.is_symlink(), "release-input-exists")
    files = {name: bounded_file(root / path) for name, path in PRODUCER_PATHS.items()}
    require(set(files) == EVIDENCE_FILES, "release-evidence-file-set")
    policy = load_policy(FIXTURE_POLICY_ID, root)
    verify_approval(
        files,
        {"source_commit": commit, "run_id": run_id, "policy_digest": policy_digest(policy)},
        root,
    )
    destination.mkdir()
    for name, data in files.items():
        (destination / name).write_bytes(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage the reports artifact a release consumes")
    parser.add_argument("operation", choices=["stage"])
    parser.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        stage(args.destination, os.environ["GITHUB_SHA"], int(os.environ["GITHUB_RUN_ID"]))
    except (Invalid, KeyError, OSError, ValueError) as error:
        code = str(error) if isinstance(error, Invalid) else "release-input-unavailable"
        print(f"release input failed: {code}", file=sys.stderr)
        return 1
    print("release input staged: " + ", ".join(sorted(EVIDENCE_FILES)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
