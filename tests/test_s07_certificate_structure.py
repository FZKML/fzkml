"""Certificate structure and public-scope cases retained from PR #156."""

from __future__ import annotations

import copy
import unittest

from python.fzkml_math.certificate_structure import (
    certificate,
    check_certificate_structure,
    context,
)


class CertificateStructureTests(unittest.TestCase):
    def test_certificate_state_roster_weights_and_availability(self) -> None:
        tree = certificate()
        self.assertEqual(check_certificate_structure(tree, context())["sum"], 10)
        for field in ("parent", "key", "optimizer_state", "accepted_root"):
            bad = copy.deepcopy(tree)
            bad["children"][0]["children"][0]["context"][field] = "wrong"
            with self.assertRaises(ValueError):
                check_certificate_structure(bad, context())
        for mutation in ("weight", "availability", "duplicate", "omitted", "sum", "order"):
            bad = copy.deepcopy(tree)
            leaf = bad["children"][0]["children"][0]
            if mutation == "weight":
                leaf["weight"] = 2
            elif mutation == "availability":
                leaf["available"] = False
            elif mutation == "duplicate":
                bad["children"][0]["children"][1] = copy.deepcopy(leaf)
            elif mutation == "omitted":
                bad["children"].pop()
                bad["sum"], bad["weight"] = 3, 2
            elif mutation == "sum":
                bad["sum"] = 11
            else:
                bad["children"].reverse()
            with self.assertRaises(ValueError):
                check_certificate_structure(bad, context())

    def test_certificate_preserves_history_and_public_scope(self) -> None:
        expected, tree = context(), certificate()
        original = copy.deepcopy(tree)
        result = check_certificate_structure(tree, expected)
        self.assertEqual(
            (result["sum"], result["weight"], result["depth"], result["leaves"]), (10, 4, 2, 4)
        )
        self.assertEqual(tree, original)
        self.assertEqual(result["proof_backend"], "not-integrated")
        self.assertEqual(result["zero_knowledge"], "not-established")
        for field in expected:
            if field == "roster":
                continue  # Existing duplicate/omission/weight/order fixtures cover roster policy.
            bad = copy.deepcopy(tree)
            bad["children"][1]["children"][1]["context"][field] = "changed"
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "disconnected-state"),
            ):
                check_certificate_structure(bad, expected)
