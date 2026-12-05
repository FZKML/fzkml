"""Readiness status report and the measured checklist entries (OS-25 #213, OS-30 #236)."""

from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from pilot_readiness import (  # noqa: E402
    BLOCKED_BY,
    FIELDS,
    OPERATOR_RULE,
    readiness_status,
    validate_pilot_readiness,
)

CHECKLIST = ROOT / "governance/pilot-readiness-v1.json"
THREAT = "conditional on at most one colluding recipient (synthetic test text)"


def complete(kind: str = "multi-institution") -> dict[str, Any]:
    """A synthetic complete checklist; no participant is named."""
    cost = {"wall_seconds": 1.5, "peak_rss_bytes": 1000, "repetitions": 3, "record": "x.json"}
    return {
        "version": 1,
        "id": "pilot-readiness-v1",
        "kind": kind,
        "operator_rule": OPERATOR_RULE,
        "institutions": [
            {
                "name": "Synthetic Institution A",
                "authorization": {"signed_by": "Synthetic", "date": "2026-12-04", "record": "s"},
            }
        ],
        "data": {"rights": "synthetic", "release_audience": "maintainers", "policy": "p.json"},
        "review": {"reviewer": "Synthetic Reviewer", "reviewed_commit": "0" * 40, "record": "r"},
        "profile": {"id": "protected-aggregation-v1-candidate", "label": "pilot-a1"},
        "threat_model": {"source": "specs/profiles/pilot-a1.json", "statement": THREAT},
        "incident": {"owner": "Synthetic Owner", "contact": "route A", "route": "runbook"},
        "resource_baseline": {
            row: dict(cost) for row in ("client", "recipient", "verifier", "proof_generation")
        },
        "rollback_plan": "Stop admission, keep the ledger read-only, restore from backup.",
        "operators": [{"id": f"op-{i}", "name": f"Operator {i}"} for i in range(5)],
        "coordinator": {"id": "coordinator", "operator": "op-0"},
        "training_clients": [
            {"id": f"client-{i}", "operator": "op-1", "key": f"ck-{i}"} for i in range(3)
        ],
        "recipients": [
            {"id": f"recipient-{i}", "operator": f"op-{i + 2}", "key": f"rk-{i}"} for i in range(3)
        ],
        "signature": {"maintainer": "Synthetic Maintainer", "date": "2026-12-04", "commit": "0"},
    }


class StatusTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "specifications").mkdir()
        shutil.copyfile(
            ROOT / "specifications/protocol-v1.json", self.root / "specifications/protocol-v1.json"
        )
        (self.root / "specs/profiles").mkdir(parents=True)
        (self.root / "specs/profiles/pilot-a1.json").write_text(
            json.dumps(
                {"registry_profile": "protected-aggregation-v1-candidate", "threat_model": THREAT}
            )
        )

    def test_complete_checklist_reports_complete(self) -> None:
        record = complete()
        self.assertEqual(validate_pilot_readiness(record, self.root)["pilot_readiness"], "complete")
        status = readiness_status(record, self.root)
        self.assertEqual(status["pilot_readiness"], "complete")
        self.assertEqual(status["missing"], {})
        self.assertEqual(status["errors"], [])

    def test_every_gap_is_listed_with_who_supplies_it(self) -> None:
        record = complete()
        record["review"]["reviewer"] = "TBD"
        record["recipients"][1]["operator"] = ""
        record["signature"]["date"] = None
        status = readiness_status(record, self.root)
        self.assertEqual(status["pilot_readiness"], "incomplete")
        self.assertEqual(
            {k: v["paths"] for k, v in status["missing"].items()},
            {
                "review": ["$.review.reviewer"],
                "recipients": ["$.recipients[1].operator"],
                "signature": ["$.signature.date"],
            },
        )
        self.assertIn("DEC-10", status["missing"]["review"]["blocked_by"])
        self.assertIn("DEC-6", status["missing"]["recipients"]["blocked_by"])

    def test_filled_entries_still_obey_their_rules(self) -> None:
        record = complete()
        record["resource_baseline"]["verifier"]["repetitions"] = 2
        record["threat_model"]["statement"] = "no collusion assumption at all"
        status = readiness_status(record, self.root)
        self.assertEqual(status["pilot_readiness"], "incomplete")
        self.assertEqual(status["missing"], {})
        self.assertEqual(
            status["errors"],
            ["cost-row-needs-three-repetitions: verifier", "threat-model-not-copied-from-profile"],
        )

    def test_status_never_says_complete_when_role_rules_fail(self) -> None:
        record = complete()
        record["recipients"][0]["key"] = record["training_clients"][0]["key"]
        status = readiness_status(record, self.root)
        self.assertEqual(status["pilot_readiness"], "incomplete")
        self.assertEqual(status["errors"], ["recipient-listed-as-training-client: recipient-0"])

    def test_every_top_level_entry_has_a_supplier(self) -> None:
        self.assertEqual(set(BLOCKED_BY) | {"version", "id", "operator_rule", "profile"}, FIELDS)


class CheckedInChecklistTest(unittest.TestCase):
    """The checked-in checklist holds measured facts only and stays incomplete."""

    def setUp(self) -> None:
        self.record = json.loads(CHECKLIST.read_text())
        self.status = readiness_status(self.record, ROOT)

    def test_incomplete_with_only_maintainer_entries_missing(self) -> None:
        self.assertEqual(self.status["pilot_readiness"], "incomplete")
        self.assertEqual(self.status["errors"], [])
        self.assertEqual(
            sorted(self.status["filled"]),
            ["operator_rule", "profile", "resource_baseline", "threat_model"],
        )
        for entry in self.status["missing"].values():
            self.assertTrue(entry["blocked_by"].startswith("maintainer"), entry)

    def test_cost_rows_equal_the_round_cost_record(self) -> None:
        for row, value in self.record["resource_baseline"].items():
            file, _, pointer = value["record"].partition("#")
            source: Any = json.loads((ROOT / file).read_text())
            for part in pointer.split("/")[1:]:
                source = source[part]
            self.assertAlmostEqual(value["wall_seconds"], source["wall_seconds"], places=6)
            self.assertEqual(value["peak_rss_bytes"], source["peak_rss_bytes"], row)
            self.assertEqual(
                value["repetitions"],
                json.loads((ROOT / file).read_text())["summary"]["completed_runs"],
            )

    def test_no_participant_or_signature_is_filled(self) -> None:
        empty = copy.deepcopy(self.record)
        for key in ("institutions", "review", "incident", "signature", "recipients"):
            self.assertIn(key, self.status["missing"])
        self.assertEqual(empty["kind"], "")


if __name__ == "__main__":
    unittest.main()
