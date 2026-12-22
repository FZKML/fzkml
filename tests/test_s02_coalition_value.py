from __future__ import annotations

import json
import unittest

from scripts.s02_coalition_value import FIXTURE, compare


class CoalitionValueTests(unittest.TestCase):
    def test_single_change_and_conservation(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        report = compare(fixture)
        self.assertEqual(report["observed_change"], {"A": "1/36", "B": "1/36", "C": "-1/18"})
        self.assertEqual(report["after"], {"A": "13/36", "B": "13/36", "C": "5/18"})
        self.assertEqual(report["net_change"], "0")
        old, new = report["original_utility"], report["altered_utility"]
        self.assertEqual([key for key in old if old[key] != new[key]], ["AB"])

    def test_control_and_rejected_reports(self) -> None:
        fixture = json.loads(FIXTURE.read_text())
        zero = compare(fixture | {"reported_utility": "2/3"})
        self.assertEqual(zero["observed_change"], dict.fromkeys("ABC", "0"))
        for mutation, message in (
            ({"reported_coalition": "AC"}, "coalition-label-mismatch"),
            ({"reported_utility": "11/10"}, "utility-out-of-domain"),
            ({"reported_utility": 0.9}, "exact-utility-string-required"),
            ({"declared_coalition": "ABC"}, "intermediate-coalition-required"),
        ):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, message):
                compare(fixture | mutation)
