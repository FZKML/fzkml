"""Issue-closure ledger checks, offline (S04)."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_closure_ledger as ledger


def load() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(ledger.LEDGER.read_text(encoding="utf-8"))
    return value


class ClosureLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = load()

    def detailed(self, status: str) -> dict[str, Any]:
        """A detailed row whose first criterion has the given status; the others are met."""
        owned = next(r for r in self.data["issues"] if r["owner"] == "S04")
        row: dict[str, Any] = copy.deepcopy(owned)
        for item in row["criteria"]:
            item["status"] = "met"
        row["criteria"][0]["status"] = status
        row.update(state="ready-for-closure", on_main="yes", receipts=["https://example.org/run"])
        return row

    def refused(self, row: dict[str, Any], message: str) -> None:
        with self.assertRaisesRegex(ledger.LedgerError, message):
            ledger.check_row(row)

    def test_checked_in_ledger_and_page_agree(self) -> None:
        ledger.check(self.data)
        self.assertEqual(ledger.PAGE.read_text(encoding="utf-8"), ledger.render(self.data))
        self.assertEqual(ledger.main([]), 0)

    def test_ready_row_needs_every_criterion_a_receipt_and_main(self) -> None:
        ledger.check_row(self.detailed("met"))
        for status in ("open", "person"):
            self.refused(self.detailed(status), "ready-with-unmet-criteria")
        self.refused(self.detailed("met") | {"on_main": "partly"}, "ready-with-unmet-criteria")
        self.refused(self.detailed("met") | {"receipts": []}, "ready-without-receipt")

    def test_waiting_row_must_name_what_is_unmet(self) -> None:
        row = self.detailed("met") | {"state": "awaiting-maintainer"}
        self.refused(row, "all-criteria-met-but-not-ready")

    def test_next_action_is_one_line(self) -> None:
        self.refused(self.detailed("met") | {"next_action": " "}, "next-action")
        self.refused(self.detailed("met") | {"next_action": "Do this\nand that"}, "next-action")

    def test_unknown_state_field_and_missing_path_are_refused(self) -> None:
        self.refused(self.detailed("met") | {"state": "done"}, "ledger-owner-or-state")
        self.refused(self.detailed("met") | {"approved": True}, "ledger-row-fields")
        self.refused(self.detailed("met") | {"paths": ["no/such/file"]}, "ledger-path-missing")
        self.refused(self.detailed("passed"), "criterion-status")

    def test_duplicate_or_unsorted_issue_is_refused(self) -> None:
        self.data["issues"].append(copy.deepcopy(self.data["issues"][0]))
        with self.assertRaisesRegex(ledger.LedgerError, "ledger-issues-sorted-unique"):
            ledger.check(self.data)

    def test_open_issue_export_must_match_the_rows(self) -> None:
        rows = ledger.check(self.data)
        issues = [{"number": row["issue"], "state": "open"} for row in rows]
        pull = {"number": 999999, "state": "open", "pull_request": {}}
        ledger.check_export(rows, [[*issues[:5], pull], issues[5:]])
        with self.assertRaisesRegex(ledger.LedgerError, r"missing=\[999998\]"):
            ledger.check_export(rows, [*issues, {"number": 999998, "state": "open"}])
        with self.assertRaisesRegex(ledger.LedgerError, rf"closed=\[{rows[0]['issue']}\]"):
            ledger.check_export(rows, issues[1:])

    def test_stale_page_and_unreadable_ledger_have_distinct_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "page.md"
            page.write_text("old\n", encoding="utf-8")
            with mock.patch.object(ledger, "PAGE", page):
                self.assertEqual(ledger.main([]), 1)
                self.assertEqual(ledger.main(["--write"]), 0)
                self.assertEqual(ledger.main([]), 0)
            with mock.patch.object(ledger, "LEDGER", page):
                self.assertEqual(ledger.main([]), 2)


if __name__ == "__main__":
    unittest.main()
