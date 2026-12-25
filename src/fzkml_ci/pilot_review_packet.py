"""Verify the pending pilot-a1 review packets against their pinned sources.

v3 covers relation v1. v4 covers relation v2, which the runtime on main uses.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from .review_packet import CANDIDATE, ORIGIN, blob, sha
from .validate import ROOT, load, public_tree, require

PILOT_CANDIDATE = "69378c0797e6f249aaacdeede034381c8b14fa37"
PILOT_DIRECTORY = ROOT / "reviews/fzk-r069-v3"
PILOT_CONFIGURATION = {
    "profile": "pilot-a1",
    "relation": "protected-aggregation-v1-candidate",
    "receipt": "fzkml-receipt-v1",
    "setup": "operator-generated, one-host synthetic research",
    "role_boundary": "three training clients, three aggregation recipients, threshold two",
    "observer_evidence": "declared-view reference checker and synthetic fixture from PR #249",
    "excluded": (
        "protocol v2 drafts, independent disposition, field data, "
        "production availability and whole-stack privacy"
    ),
}
PILOT_ARTIFACTS = {
    "Cargo.lock",
    "rust-toolchain.toml",
    "specs/profiles/pilot-a1.json",
    "specs/aggregation-v1.json",
    "specs/run/receipt-v1.json",
    "crates/fzkml-core/src/aggregation/crypto.rs",
    "crates/fzkml-core/src/aggregation/durable.rs",
    "crates/fzkml-core/src/aggregation/keys.rs",
    "crates/fzkml-core/src/aggregation/receipt.rs",
    "crates/fzkml-core/src/aggregation/roles.rs",
    "crates/fzkml-run/src/transport.rs",
    "specs/privacy/observer-views-pilot-a1-v1.json",
    "specs/privacy/release-identity-v1.md",
}

CURRENT_CANDIDATE = "4d7fb55ca82ac1a9bb759664344aa2558548bf4a"
CURRENT_DIRECTORY = ROOT / "reviews/fzk-r069-v4"
PROFILE = "specs/profiles/pilot-a1.json"
OBLIGATIONS = "docs/research/security-obligations.json"
CURRENT_QUESTIONS = {
    "circuit-matches-arithmetic",
    "public-inputs-bind-context",
    "commitments-and-second-generator",
    "setup-and-key-identity",
    "shares-match-proved-payload",
    "roles-and-authentication",
    "one-release-under-crashes",
    "receipt-and-chain",
    "observer-views",
}


def verify_pilot_packet(packet: dict[str, Any] | None = None) -> None:
    value = packet if packet is not None else load(PILOT_DIRECTORY / "packet.json")
    public_tree(value)
    require(
        set(value)
        == {
            "version",
            "candidate_sha",
            "historical_packet",
            "configuration",
            "artifacts",
            "open_obligations",
            "review_status",
            "reviewer",
            "functional_receipts",
        }
        and value["version"] == 3
        and value["candidate_sha"] == PILOT_CANDIDATE
        and value["historical_packet"] == {"candidate_sha": CANDIDATE, "origin_sha": ORIGIN},
        "pilot-review-source",
    )
    require(value["configuration"] == PILOT_CONFIGURATION, "pilot-review-configuration")
    require(
        value["review_status"] == "pending"
        and value["reviewer"] is None
        and value["functional_receipts"] == [],
        "pilot-review-pending",
    )
    require(
        set(value["artifacts"]) == PILOT_ARTIFACTS
        and all(
            sha(blob(PILOT_CANDIDATE, path)) == expected
            for path, expected in value["artifacts"].items()
        ),
        "pilot-review-artifacts",
    )
    require(
        set(value["open_obligations"]) == {"arithmetic", "setup", "binding", "observer", "recovery"}
        and all(
            isinstance(item, str) and item.strip() for item in value["open_obligations"].values()
        ),
        "pilot-review-obligations",
    )


def verify_current_packet(packet: dict[str, Any] | None = None) -> None:
    """Check packet v4: exact source, answerable questions, and no claimed review."""
    value = packet if packet is not None else load(CURRENT_DIRECTORY / "packet.json")
    public_tree(value)
    require(
        set(value)
        == {
            "version",
            "candidate_sha",
            "previous_packet",
            "configuration",
            "artifacts",
            "review_questions",
            "hosted_runs",
            "review_status",
            "reviewer",
        }
        and value["version"] == 4
        and value["candidate_sha"] == CURRENT_CANDIDATE
        and value["previous_packet"]["candidate_sha"] == PILOT_CANDIDATE,
        "pilot-review-source",
    )
    require(
        value["review_status"] == "pending" and value["reviewer"] is None, "pilot-review-pending"
    )
    sources = {path: blob(CURRENT_CANDIDATE, path) for path in value["artifacts"]}
    require(
        bool(sources) and {path: sha(data) for path, data in sources.items()} == value["artifacts"],
        "pilot-review-artifacts",
    )
    profile = json.loads(sources[PROFILE])
    require(
        value["configuration"]["relation_id"] == profile["relation"]["relation_id"]
        and profile["relation"]["relation_file"] in sources,
        "pilot-review-configuration",
    )
    known = {item["id"] for item in json.loads(sources[OBLIGATIONS])["obligations"]}
    questions = value["review_questions"]
    require({item["id"] for item in questions} == CURRENT_QUESTIONS, "pilot-review-questions")
    for item in questions:
        require(
            set(item) == {"id", "obligations", "question", "start_at", "tests", "known_limit"}
            and set(item["obligations"]) <= known
            and all(item[key] for key in item),
            "pilot-review-questions",
        )
        # A reviewer starts from a function, not a line number, and it must exist there.
        for place in item["start_at"]:
            path, _, symbol = place.partition("::")
            require(
                bool(symbol) and path in sources and symbol in sources[path].decode(),
                "pilot-review-start",
            )
        require(set(item["tests"]) <= set(sources), "pilot-review-start")
    for run in value["hosted_runs"]:
        require(
            run["commit"] == CURRENT_CANDIDATE and run["conclusion"] == "success",
            "pilot-review-hosted-run",
        )


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    verify_pilot_packet()
    verify_current_packet()
    print("Pilot packets v3 and v4: source and artifacts verified. Independent review pending.")


if __name__ == "__main__":
    main()
