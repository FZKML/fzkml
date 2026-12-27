"""Digest-bound public-synthetic policy enforcement, separate from scientific review.

The checked-in proposal has no human approval. Merely setting a record's boolean
does not authorize S04 publication. Policy approval is governed by protected source
review; this validator does not certify the honesty of a reviewer declaration.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .validate import (
    ARTIFACTS,
    ROOT,
    Invalid,
    bounded_file,
    load,
    public_tree,
    require,
    validate_bundle,
)


def canonical_digest(value: Any) -> str:
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    )


def policy_digest(policy: dict[str, Any]) -> str:
    return canonical_digest(
        {k: v for k, v in policy.items() if k not in {"status", "human_approval"}}
    )


FIXTURE_POLICY_ID = "s04-public-synthetic-v1"
ROUND_POLICY_ID = "accepted-round-v1"
POLICIES = {
    FIXTURE_POLICY_ID: "ci/publication-policy.json",
    ROUND_POLICY_ID: "ci/publication-policy-round-v1.json",
}
COMMON_FIELDS = {
    "version",
    "id",
    "status",
    "scope",
    "producer_files",
    "schemas",
    "allowed_outcomes",
    "limitations",
    "human_approval",
}
FIXTURE_FIELDS = COMMON_FIELDS | {"allowed_scenarios"}
ROUND_FIELDS = COMMON_FIELDS | {
    "observer_table",
    "public_fields",
    "forbidden_fields",
    "pending_producer_files",
}
# Under the DEC-9 recommendation these never leave the coordinator view (OS-32, #219).
ROUND_FORBIDDEN = {"weighted_sum", "aggregate_shares", "accepted_envelopes"}


def load_policy(policy_id: str, root: Path = ROOT) -> dict[str, Any]:
    require(policy_id in POLICIES, "publication-policy-unknown")
    policy: dict[str, Any] = load(root / POLICIES[policy_id])
    return policy


def check_policy_structure(
    policy: dict[str, Any],
    policy_id: str = FIXTURE_POLICY_ID,
    fields: set[str] | None = None,
) -> None:
    fields = FIXTURE_FIELDS if fields is None else fields
    public_tree(policy)
    require(set(policy) == fields, "publication-policy-fields")
    require(
        policy["version"] == 1 and policy["id"] == policy_id,
        "publication-policy-version",
    )


def check_policy(
    policy: dict[str, Any],
    root: Path = ROOT,
    policy_id: str = FIXTURE_POLICY_ID,
    fields: set[str] | None = None,
) -> dict[str, Any]:
    """Policy-only checks shared by the unprotected preflight and ``authorize``.

    Reads only checked-in files; needs no environment, secret or workflow context.
    Returns the human approval record. ``policy_id`` selects which policy this must be.
    """
    check_policy_structure(policy, policy_id, fields)
    approval = policy["human_approval"]
    require(
        policy["status"] == "approved" and isinstance(approval, dict),
        "publication-policy-human-review-pending",
    )
    require(
        set(approval) == {"reviewer", "date", "scope", "policy_digest", "evidence_url"},
        "publication-human-approval-fields",
    )
    require(
        all(isinstance(v, str) and bool(v.strip()) for v in approval.values()),
        "publication-review-identity",
    )
    require(approval["policy_digest"] == policy_digest(policy), "publication-policy-approval-drift")
    require(
        re.fullmatch(r"\d{4}-\d{2}-\d{2}", approval["date"]) is not None
        and approval["evidence_url"].startswith("https://github.com/FZKML/fzkml/"),
        "publication-review-evidence",
    )
    check_allowlists(policy, root)
    return dict(approval)


def check_allowlists(policy: dict[str, Any], root: Path = ROOT) -> None:
    for mapping in [policy["producer_files"], policy["schemas"]]:
        require(isinstance(mapping, dict) and 0 < len(mapping) <= 64, "publication-allowlist-size")
        for relative, expected in mapping.items():
            parts = Path(relative).parts
            require(
                not Path(relative).is_absolute()
                and ".." not in parts
                and (not relative.startswith(".") or relative.startswith(".github/workflows/")),
                "publication-allowlist-path",
            )
            path = root / relative
            require(
                not any((root / Path(*parts[:i])).is_symlink() for i in range(1, len(parts) + 1)),
                "publication-allowlist-symlink",
            )
            actual = "sha256:" + hashlib.sha256(bounded_file(path)).hexdigest()
            require(actual == expected, "publication-producer-or-schema-drift")


def preflight(policy: dict[str, Any] | None = None, root: Path = ROOT) -> None:
    """OS-23 (#211): decide before the protected environment is requested."""
    policy = load_policy(FIXTURE_POLICY_ID, root) if policy is None else policy
    check_policy(policy, root)


APPROVED = "approved"
AWAITING_HUMAN_REVIEW = "awaiting-human-review"


def preflight_outcome(policy: dict[str, Any] | None = None, root: Path = ROOT) -> str:
    """Classify the checked-in policy before any protected environment is requested.

    ``awaiting-human-review`` is returned only for the intended pending state: a
    structurally valid proposal with ``status == "proposed"``, a literal null
    ``human_approval`` and current producer and schema digests. It authorizes
    nothing: the caller must neither request the environment nor upload. Any
    other state is either a fully checked approval or an ``Invalid`` failure.
    """
    policy = load_policy(FIXTURE_POLICY_ID, root) if policy is None else policy
    check_policy_structure(policy)
    status, approval = policy["status"], policy["human_approval"]
    require(status in {"proposed", "approved"}, "publication-policy-status")
    if status == "proposed":
        require(approval is None, "publication-policy-status-approval-mismatch")
        require(
            isinstance(policy["limitations"], list)
            and bool(policy["limitations"])
            and all(isinstance(note, str) and note.strip() for note in policy["limitations"]),
            "publication-policy-limitations",
        )
        check_allowlists(policy, root)
        return AWAITING_HUMAN_REVIEW
    check_policy(policy, root)
    return APPROVED


def check_receipt(
    receipt: Any,
    results: Any,
    directory: Path,
    policy: dict[str, Any] | None = None,
    root: Path = ROOT,
) -> None:
    """Upload gate: the receipt binds the agreed outcome to these exact public files.

    Re-derives everything from the current approved policy, the workflow context
    and the bytes on disk; nothing in the receipt is trusted on its own.
    """
    policy = load_policy(FIXTURE_POLICY_ID, root) if policy is None else policy
    approval = check_policy(policy, root)
    run = os.environ.get("GITHUB_RUN_ID", "")
    require(run.isdigit() and int(run) > 0, "publication-real-workflow-required")
    require(
        isinstance(receipt, dict)
        and receipt.get("version") == 1
        and receipt.get("status") == "authorized-under-reviewed-policy"
        and receipt.get("automated_verifier") == "fzkml-s04-policy-v1"
        and receipt.get("policy_digest") == policy_digest(policy)
        and receipt.get("scope") == policy["scope"]
        and receipt.get("human_policy_approver") == approval["reviewer"]
        and receipt.get("human_policy_approval_date") == approval["date"]
        and receipt.get("approval_evidence") == approval["evidence_url"]
        and receipt.get("producer_digests") == policy["producer_files"]
        and receipt.get("schema_digests") == policy["schemas"],
        "publication-receipt-policy",
    )
    require(
        type(receipt.get("workflow_run")) is int
        and receipt["workflow_run"] == int(run)
        and receipt.get("source_commit") == os.environ.get("GITHUB_SHA"),
        "publication-receipt-run",
    )
    digests = receipt.get("artifact_digests")
    require(isinstance(digests, dict) and set(digests) == ARTIFACTS, "publication-receipt-files")
    assert isinstance(digests, dict)
    require(
        {p.name for p in directory.iterdir()} == ARTIFACTS
        and all(
            not (directory / name).is_symlink()
            and digests[name]
            == "sha256:" + hashlib.sha256(bounded_file(directory / name)).hexdigest()
            for name in ARTIFACTS
        ),
        "publication-receipt-artifact-digest",
    )
    require(
        isinstance(results, dict)
        and receipt.get("authorized_results_digest") == canonical_digest(results),
        "publication-receipt-results-digest",
    )
    rows = results.get("results")
    require(isinstance(rows, list) and 1 <= len(rows) <= 3, "publication-scoped-bundle-required")
    assert isinstance(rows, list)
    require(
        all(
            isinstance(row, dict)
            and row.get("outcome", {}).get("status") in policy["allowed_outcomes"]
            and row.get("scenario", {}).get("id") in policy["allowed_scenarios"]
            and row.get("publication_review")
            == {"approved": True, "review_id": f"public:{FIXTURE_POLICY_ID}"}
            for row in rows
        ),
        "publication-receipt-outcome",
    )


def authorize(
    bundle: dict[str, Any],
    claims: dict[str, Any],
    policy: dict[str, Any] | None = None,
    root: Path = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    policy = load_policy(FIXTURE_POLICY_ID, root) if policy is None else policy
    approval = check_policy(policy, root)
    require(
        os.environ.get("GITHUB_REPOSITORY") == "FZKML/fzkml"
        and os.environ.get("GITHUB_REF") == "refs/heads/main"
        and os.environ.get("S04_PUBLICATION_CONTEXT") == "protected-public-reports"
        and ".github/workflows/reports.yml@" in os.environ.get("GITHUB_WORKFLOW_REF", ""),
        "publication-trusted-source-required",
    )
    run = os.environ.get("GITHUB_RUN_ID", "")
    require(run.isdigit() and int(run) > 0, "publication-real-workflow-required")
    validate_bundle(bundle, claims)
    require(
        bundle["schema_version"] in {"1.1.0", "1.2.0"} and 1 <= len(bundle["results"]) <= 3,
        "publication-scoped-bundle-required",
    )
    require(
        {r["scenario"]["id"] for r in bundle["results"]} <= set(policy["allowed_scenarios"]),
        "publication-scenario-scope",
    )
    fixture_digest = (
        "sha256:" + hashlib.sha256(bounded_file(root / "assets/public/numeric-v1.json")).hexdigest()
    )
    for row in bundle["results"]:
        require(
            row["outcome"]["status"] in policy["allowed_outcomes"]
            and row["publication_review"]["approved"] is False,
            "publication-candidate-state",
        )
        require(
            row["provenance"].get("execution_kind") == "github-actions"
            and row["provenance"]["workflow_run"] == int(run)
            and row["provenance"]["source_commit"] == os.environ.get("GITHUB_SHA"),
            "publication-execution-identity",
        )
        require(
            row["scenario"]["statement"] == "public-exact-linear-three-client"
            and row["scenario"]["backend"] == "ark-groth16-0.5.0-bn254"
            and row["scenario"]["security_mode"] == "research",
            "publication-relation-scope",
        )
        require(
            all(
                row["scenario"][kind]["id"] == f"synthetic:s04-{kind}"
                and row["scenario"][kind]["license"] == "Apache-2.0"
                and row["scenario"][kind]["digest"] == fixture_digest
                for kind in ["model", "dataset"]
            ),
            "publication-input-scope",
        )
    approved = copy.deepcopy(bundle)
    for row in approved["results"]:
        row["publication_review"] = {
            "approved": True,
            "review_id": "public:s04-public-synthetic-v1",
        }
    receipt = {
        "version": 1,
        "status": "authorized-under-reviewed-policy",
        "policy_digest": policy_digest(policy),
        "human_policy_approver": approval["reviewer"],
        "human_policy_approval_date": approval["date"],
        "approval_evidence": approval["evidence_url"],
        "automated_verifier": "fzkml-s04-policy-v1",
        "workflow_run": int(run),
        "source_commit": os.environ["GITHUB_SHA"],
        "scope": policy["scope"],
        "candidate_digest": canonical_digest(bundle),
        "authorized_results_digest": canonical_digest(approved),
        "claims_digest": canonical_digest(claims),
        "producer_digests": policy["producer_files"],
        "schema_digests": policy["schemas"],
        "limitations": [
            "Policy authorization is not per-run human scientific review.",
            "No independent cryptographic, privacy or performance assurance is asserted.",
        ],
    }
    return approved, receipt


def observer_public_column(table: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Public/verifier column of the pilot observer table: (public fields, unresolved cells).

    Proposed table shape (S02-E1, `specs/privacy/observer-views-pilot-a1-v1.json`):
    {"fields": [{"field": name, "public": "yes" | "no" | "?"}, ...]}.
    """
    rows = table.get("fields")
    require(isinstance(rows, list) and bool(rows), "observer-table-fields")
    assert isinstance(rows, list)
    names = [row.get("field") for row in rows]
    require(
        all(isinstance(n, str) and n for n in names) and len(set(names)) == len(names),
        "observer-table-field-names",
    )
    require(all(row.get("public") in {"yes", "no", "?"} for row in rows), "observer-table-cell")
    public = {row["field"] for row in rows if row["public"] == "yes"}
    unresolved = {row["field"] for row in rows if row["public"] == "?"}
    return public, unresolved


def check_round_policy(policy: dict[str, Any], table: dict[str, Any]) -> None:
    """Structural checks of the accepted-round policy; approval is checked separately."""
    public_tree(policy)
    require(set(policy) == ROUND_FIELDS, "publication-policy-fields")
    require(
        policy["version"] == 1 and policy["id"] == ROUND_POLICY_ID, "publication-policy-version"
    )
    allowlist = policy["public_fields"]
    require(
        isinstance(allowlist, list) and len(set(allowlist)) == len(allowlist),
        "round-policy-allowlist",
    )
    require(not set(allowlist) & ROUND_FORBIDDEN, "round-policy-forbidden-field-allowlisted")
    require(set(policy["forbidden_fields"]) >= ROUND_FORBIDDEN, "round-policy-forbidden-list")
    public, unresolved = observer_public_column(table)
    require(set(allowlist) == public, "round-policy-allowlist-differs-from-observer-public-column")
    if policy["status"] == "approved":
        require(not unresolved, "round-policy-unresolved-observer-cell")
        require(not policy["pending_producer_files"], "round-policy-producer-pending")


def round_candidate(
    export: dict[str, Any], policy: dict[str, Any], table: dict[str, Any]
) -> dict[str, Any]:
    """Local export check under the round policy; the result is never approved."""
    check_round_policy(policy, table)
    require(isinstance(export, dict) and bool(export), "round-export-empty")
    require(not set(export) & ROUND_FORBIDDEN, "round-export-forbidden-field")
    require(set(export) <= set(policy["public_fields"]), "round-export-field-not-allowlisted")
    return {
        "policy": ROUND_POLICY_ID,
        "policy_digest": policy_digest(policy),
        "approved": False,
        "candidate_digest": canonical_digest(export),
        "fields": sorted(export),
    }


def authorize_round(
    export: dict[str, Any],
    policy: dict[str, Any],
    table: dict[str, Any],
    root: Path = ROOT,
) -> dict[str, Any]:
    """Publish only under an identified approver's signature over this policy's digest."""
    candidate = round_candidate(export, policy, table)
    approval = check_policy(policy, root, ROUND_POLICY_ID, ROUND_FIELDS)
    return dict(
        candidate,
        approved=True,
        human_policy_approver=approval["reviewer"],
        approval_evidence=approval["evidence_url"],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only publication policy checks.")
    parser.add_argument("operation", choices=["preflight", "preflight-outcome", "check-receipt"])
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--directory", type=Path, default=Path("dist"))
    parser.add_argument(
        "--receipt", type=Path, default=ROOT / "reports/s04-publication-receipt.json"
    )
    args = parser.parse_args(argv)
    try:
        if args.operation == "preflight":
            preflight()
        elif args.operation == "check-receipt":
            check_receipt(load(args.receipt), load(args.directory / "results.json"), args.directory)
        else:
            outcome = preflight_outcome()
            if args.github_output is not None:
                with args.github_output.open("a", encoding="utf-8") as stream:
                    stream.write(f"outcome={outcome}\n")
            if outcome == AWAITING_HUMAN_REVIEW:
                print(
                    "publication preflight outcome: awaiting-human-review "
                    "(valid proposed policy, current digests; no environment request or upload)"
                )
                return 0
    except Invalid as error:
        print(f"publication {args.operation} failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print(f"publication {args.operation} failed", file=sys.stderr)
        return 1
    print(
        {
            "preflight": "publication preflight passed: policy approved and digests current",
            "preflight-outcome": "publication preflight outcome: approved",
            "check-receipt": "publication receipt bound to the agreed outcome and public files",
        }[args.operation]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
