"""Optional annotations preserve raw result statuses and refuse duplicated cost."""

import copy
import unittest
from typing import Any

from test_ci_research import proof_fixture

from fzkml_ci.publication import canonical_digest
from fzkml_ci.report_context import summarize
from fzkml_ci.validate import ROOT, Invalid, load


class ReportContextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bundle = proof_fixture()
        self.claims = load(ROOT / "claims/registry.json")
        run = self.bundle["results"][0]
        first = run["repetitions"][0]
        first["measurements"] = [{"phase": "setup", "quantity": "time", "unit": "s", "value": 7}]
        first["id"] = "first"
        second = copy.deepcopy(first)
        second["id"] = "second"
        run["repetitions"] = [first, second]
        self.context: dict[str, Any] = {
            "version": 1,
            "bundle_digest": canonical_digest(self.bundle),
            "runs": [
                {
                    "run_id": run["run_id"],
                    "observer": {
                        "status": "declared",
                        "audience": "local coordinator",
                        "scope": "synthetic test observation",
                    },
                    "uncertainty": {"status": "not-run", "reason": "fixture checks accounting"},
                    "events": [
                        {
                            "id": "setup",
                            "repetition": "first",
                            "measurement_index": 0,
                            "basis": "wall",
                            "reuse_of": None,
                        },
                        {
                            "id": "reuse",
                            "repetition": "second",
                            "measurement_index": 0,
                            "basis": "wall",
                            "reuse_of": "setup",
                        },
                    ],
                }
            ],
        }

    def test_local_reuse_is_retained_without_double_counting(self) -> None:
        (result,) = summarize(self.bundle, self.context, self.claims)
        self.assertEqual(
            result["event_costs_by_phase_and_unit"],
            [
                {
                    "phase": "setup",
                    "basis": "wall",
                    "quantity": "time",
                    "unit": "s",
                    "value": 7,
                    "repetition_status": "successful",
                    "excluded": False,
                }
            ],
        )
        self.assertEqual(result["reused_events"], [{"id": "reuse", "origin": "setup"}])

    def test_wrong_bundle_duplicate_and_cross_basis_reuse_are_refused(self) -> None:
        changed = dict(self.context, bundle_digest="sha256:" + "0" * 64)
        with self.assertRaisesRegex(Invalid, "report-context-bundle"):
            summarize(self.bundle, changed, self.claims)
        events = self.context["runs"][0]["events"]
        events[1]["basis"] = "cpu"
        with self.assertRaisesRegex(Invalid, "report-cost-reuse-reference"):
            summarize(self.bundle, self.context, self.claims)
        events[1].update(basis="wall", repetition="first")
        with self.assertRaisesRegex(Invalid, "report-cost-measurement-reference"):
            summarize(self.bundle, self.context, self.claims)

    def test_not_run_result_cannot_gain_an_uncertainty_estimate(self) -> None:
        bundle = load(ROOT / "examples/results.json")
        record = self.context["runs"][0]
        record.update(run_id=bundle["results"][0]["run_id"], events=[])
        self.context["bundle_digest"] = canonical_digest(bundle)
        for status in ("not-run", "failed", "unsupported", "inconclusive"):
            record["uncertainty"] = {"status": status, "reason": "synthetic fixture state"}
            (result,) = summarize(bundle, self.context, self.claims)
            self.assertEqual(result["outcome"]["status"], "not-run")
            self.assertEqual(result["uncertainty"]["status"], status)
        record["uncertainty"] = {
            "status": "estimated",
            "method": "synthetic invalid estimate",
            "unit": "s",
            "lower": 0,
            "upper": 1,
            "sample_count": 2,
        }
        with self.assertRaisesRegex(Invalid, "report-uncertainty-estimate"):
            summarize(bundle, self.context, self.claims)
