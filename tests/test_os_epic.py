"""OS-26 (#214): coordination epic and ADR-003 decision checks, offline."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_os_epic import ADR, EPIC, EpicError, flatten_export, main, render, validate


def load_epic() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(EPIC.read_text(encoding="utf-8"))
    return value


def export_for(epic: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """A `--slurp`-shaped export: pages of issues, including one pull request."""
    issues: list[dict[str, Any]] = [
        {"number": row["issue"], "title": f"[{row['plan_id']}] title"}
        for row in epic["items"]
        if row["issue"] is not None
    ]
    issues.append({"number": 1, "title": "unrelated issue"})
    issues.append({"number": 2, "title": "[OS-99] a pull request", "pull_request": {}})
    return [issues[:10], issues[10:]]


class OsEpicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.epic = load_epic()
        self.adr = ADR.read_text(encoding="utf-8")

    def test_epic_lists_every_os_issue_once(self) -> None:
        rows = validate(self.epic, self.adr, flatten_export(export_for(self.epic)))
        self.assertEqual(len(rows), len(self.epic["items"]))
        self.assertEqual(len({r["plan_id"] for r in rows}), len(rows))

    def test_os_issue_missing_from_epic_fails(self) -> None:
        export = export_for(self.epic)
        export[0].append({"number": 500, "title": "[OS-37] newly filed"})
        with self.assertRaisesRegex(EpicError, "os-issue-missing-from-epic: OS-37"):
            validate(self.epic, self.adr, flatten_export(export))

    def test_os_issue_listed_twice_fails(self) -> None:
        epic = copy.deepcopy(self.epic)
        epic["items"].append(copy.deepcopy(epic["items"][0]))
        with self.assertRaisesRegex(EpicError, "os-issue-listed-twice"):
            validate(epic, self.adr)

    def test_os_issue_with_two_stages_fails(self) -> None:
        epic = copy.deepcopy(self.epic)
        epic["items"][0]["stage"] = [1, 3]
        with self.assertRaisesRegex(EpicError, "os-issue-with-two-stages"):
            validate(epic, self.adr)

    def test_stage_outside_1_to_5_fails(self) -> None:
        for stage in (0, 6, "2", True):
            with self.subTest(stage=stage):
                epic = copy.deepcopy(self.epic)
                epic["items"][0]["stage"] = stage
                with self.assertRaisesRegex(EpicError, "stage-outside-1-to-5"):
                    validate(epic, self.adr)

    def test_adr_without_recorded_decision_fails(self) -> None:
        text = self.adr.replace("Decision: undecided\n", "")
        with self.assertRaisesRegex(EpicError, "adr-without-recorded-decision"):
            validate(self.epic, text)
        with self.assertRaisesRegex(EpicError, "adr-decision-not-recognized"):
            validate(self.epic, self.adr.replace("Decision: undecided", "Decision: TBD"))

    def test_charter_row_must_match_adr(self) -> None:
        with self.assertRaisesRegex(EpicError, "epic-charter-row-differs-from-adr"):
            validate(self.epic, self.adr.replace("Decision: undecided", "Decision: in-scope"))

    def test_undecided_charter_keeps_stages_3_to_5_blocked(self) -> None:
        epic = copy.deepcopy(self.epic)
        row = next(r for r in epic["items"] if r["stage"] == 4)
        row["blocked"] = False
        with self.assertRaisesRegex(EpicError, "blocked-flag-differs-from-charter"):
            validate(epic, self.adr)
        epic = copy.deepcopy(self.epic)
        epic["charter"]["blocked_stages"] = [5]
        with self.assertRaisesRegex(EpicError, "undecided-charter-must-block-stages-3-to-5"):
            validate(epic, self.adr)

    def test_changed_issue_number_fails(self) -> None:
        export = export_for(self.epic)
        export[0][0]["number"] += 1000
        with self.assertRaisesRegex(EpicError, "epic-issue-number-differs"):
            validate(self.epic, self.adr, flatten_export(export))

    def test_checked_in_body_is_current_and_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            body = Path(temp) / "body.md"
            body.write_text(render(self.epic), encoding="utf-8")
            export = Path(temp) / "issues.json"
            export.write_text(json.dumps(export_for(self.epic)), encoding="utf-8")
            self.assertEqual(main([str(export), "--body", str(body)]), 0)
            self.assertEqual(main([]), 0)
            body.write_text("stale\n", encoding="utf-8")
            self.assertEqual(main(["--body", str(body)]), 1)
            self.assertEqual(main([str(Path(temp) / "missing.json")]), 2)


if __name__ == "__main__":
    unittest.main()
