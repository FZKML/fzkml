"""Verify the pending pilot-a1 review packet against its pinned source."""

from __future__ import annotations

import argparse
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


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    verify_pilot_packet()
    print("Pilot packet source and artifacts verified. Independent review pending.")


if __name__ == "__main__":
    main()
