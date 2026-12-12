"""Fail-closed inventory checks, not an independent cryptographic certification."""

from __future__ import annotations

from typing import Any

ROLES = frozenset(
    {"proof", "commitment", "signature", "credential", "transport", "setup", "artifact"}
)


def audit(configuration: dict[str, Any]) -> dict[str, Any]:
    rows = configuration["primitives"]
    ids = [r["role"] for r in rows]
    required = ROLES | {"transcript"} if "source_commit" in configuration else ROLES
    if len(set(ids)) != len(ids) or set(ids) != required:
        raise ValueError("incomplete-or-duplicate-stack-inventory")
    blockers = []
    for row in rows:
        status = row["quantum_status"]
        if status not in {"vulnerable", "unknown", "candidate", "not-applicable", "reviewed"}:
            raise ValueError("unknown-assumption-class")
        if not row["source"] or not row["assumption"] or not row["replacement"]:
            raise ValueError("missing-evidence-or-migration-plan")
        if status not in {"reviewed", "not-applicable"} or not row.get("review_evidence"):
            blockers.append(row["role"] + ":" + status)
    implemented = configuration["implemented"] is True
    approved = configuration["independent_review"] is True and bool(
        configuration.get("review_reference")
    )
    supported = not blockers and implemented and approved
    if configuration["claimed_full_stack_pq"] and not supported:
        raise ValueError("unsupported-full-stack-post-quantum-claim")
    return {
        "id": configuration["id"],
        "full_stack_pq_supported": supported,
        "blockers": blockers,
        "implemented": implemented,
        "performance_eligible": implemented and bool(configuration.get("measurement_receipt")),
        "review": "independent-review-required" if not approved else "recorded-review",
    }
