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

    def test_current_packet_names_the_runtime_relation_and_stays_pending(self) -> None:
        # #107: v4 pins relation v2, which the pilot runtime on main uses.
        pilot.verify_current_packet()
        packet = load(pilot.CURRENT_DIRECTORY / "packet.json")
        first = packet["review_questions"][0]
        run = packet["hosted_runs"][0]
        path = sorted(packet["artifacts"])[0]
        questions = packet["review_questions"][1:]
        cases: list[tuple[str, Any, str]] = [
            ("candidate_sha", "f" * 40, "pilot-review-source"),
            ("review_status", "reviewed", "pilot-review-pending"),
            ("reviewer", "fictional reviewer", "pilot-review-pending"),
            (
                "artifacts",
                dict(packet["artifacts"], **{path: "0" * 64}),
                "pilot-review-artifacts",
            ),
            (
                "configuration",
                dict(packet["configuration"], relation_id="0" * 64),
                "pilot-review-configuration",
            ),
            ("review_questions", questions, "pilot-review-questions"),
            (
                "review_questions",
                [dict(first, obligations=["M0-UNKNOWN"]), *questions],
                "pilot-review-questions",
            ),
            (
                "review_questions",
                [dict(first, start_at=["Cargo.lock::no such function"]), *questions],
                "pilot-review-start",
            ),
            ("hosted_runs", [dict(run, conclusion="skipped")], "pilot-review-hosted-run"),
            ("hosted_runs", [dict(run, commit="f" * 40)], "pilot-review-hosted-run"),
        ]
        for key, value, code in cases:
            with self.subTest(key=key, code=code), self.assertRaisesRegex(Invalid, code):
                pilot.verify_current_packet(dict(packet, **{key: value}))
