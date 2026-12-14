"""Validate the exact pilot review baseline without promoting a disposition."""

import unittest
from typing import Any

from fzkml_ci import pilot_review_packet as pilot
from fzkml_ci import review_packet as historical
from fzkml_ci.validate import Invalid, load


class PilotReviewPacketTests(unittest.TestCase):
    def test_pilot_successor_preserves_pending_status_and_the_exact_source(self) -> None:
        pilot.verify_pilot_packet()
        packet = load(pilot.PILOT_DIRECTORY / "packet.json")
        self.assertEqual(packet["historical_packet"]["candidate_sha"], historical.CANDIDATE)
        self.assertEqual(packet["functional_receipts"], [])
        for key, value in (
            ("candidate_sha", "f" * 40),
            ("review_status", "reviewed"),
            ("reviewer", "fictional reviewer"),
            ("artifacts", {}),
            ("configuration", dict(packet["configuration"], profile="protocol-v2")),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                pilot.verify_pilot_packet(dict(packet, **{key: value}))

    def test_open_obligations_and_artifact_digests_cannot_be_dropped(self) -> None:
        # #107: the packet must keep every open assumption and the exact artifact bytes.
        packet = load(pilot.PILOT_DIRECTORY / "packet.json")
        cases: list[tuple[str, Any, str]] = []
        for key in sorted(packet["open_obligations"]):
            fewer = {k: v for k, v in packet["open_obligations"].items() if k != key}
            cases.append((f"drop-{key}", {"open_obligations": fewer}, "pilot-review-obligations"))
            blank = dict(packet["open_obligations"], **{key: " "})
            cases.append((f"blank-{key}", {"open_obligations": blank}, "pilot-review-obligations"))
        path = sorted(packet["artifacts"])[0]
        cases.append(
            (
                "digest",
                {"artifacts": dict(packet["artifacts"], **{path: "0" * 64})},
                "pilot-review-artifacts",
            )
        )
        for name, change, code in cases:
            with self.subTest(case=name), self.assertRaisesRegex(Invalid, code):
                pilot.verify_pilot_packet(dict(packet, **change))
