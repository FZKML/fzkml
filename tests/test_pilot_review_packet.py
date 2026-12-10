"""Validate the exact pilot review baseline without promoting a disposition."""

import unittest

from fzkml_ci import pilot_review_packet as pilot
from fzkml_ci import review_packet as historical
from fzkml_ci.validate import load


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
