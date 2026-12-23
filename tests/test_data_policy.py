"""OS-08 pilot data policy v0.1: digest, inventory and synthetic deletion exercise."""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import data_policy as dp

ROOT = Path(__file__).resolve().parents[1]
CODES = {c["code"] for c in dp.read_json(ROOT / "specs/rejection-codes-v1.json")["codes"]}


class Interrupted(Exception):
    pass


class DataPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.run_dir = self.base / "run"
        self.log = self.base / "deletion-log.jsonl"
        self.policy = dp.load_policy()
        dp.make_synthetic_run(self.run_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def assertCode(self, code: str, call: Any, *args: Any) -> None:
        self.assertIn(code, CODES)
        with self.assertRaises(ValueError) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), code)

    def test_policy_digest_is_stable_and_schema_valid(self) -> None:
        value = dp.policy_digest(self.policy)
        self.assertRegex(value, r"^[0-9a-f]{64}$")
        self.assertEqual(value, dp.policy_digest(copy.deepcopy(self.policy)))
        self.assertEqual(dp.read_json(dp.HISTORY_PATH)["versions"][self.policy["version"]], value)
        self.assertEqual(dp.check_history(self.policy, dp.read_json(dp.HISTORY_PATH)), "pinned")
        broken = copy.deepcopy(self.policy)
        broken["artifacts"][0]["retention_class"] = "forever"
        with self.assertRaises(ValueError):
            dp.policy_digest(broken)

    def test_inventory_covers_every_durable_ledger_table(self) -> None:
        source = re.sub(r"\s+", " ", dp.DURABLE_RS.read_text(encoding="utf-8"))
        for statement in dp.LEDGER_DDL:
            self.assertIn(statement, source)
        tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", source))
        self.assertEqual(tables, set(dp.LEDGER_TABLES.values()))
        listed = {a["id"] for a in self.policy["artifacts"]}
        self.assertLessEqual(set(dp.LEDGER_TABLES), listed)
        stored = {i["artifact"] for i in dp.inventory(self.run_dir)}
        self.assertEqual(stored, listed)

    def test_deletion_removes_source_rows_and_unreleased_shares(self) -> None:
        report = dp.execute(self.policy, self.run_dir, self.log)
        dp.validate_report(report)
        deleted = {i["location"] for i in report["deleted"]}
        self.assertIn("clients/client-1/partition.json", deleted)
        self.assertIn("recipients/recipient-2/packets-aborted.json", deleted)
        self.assertFalse(list(self.run_dir.glob("clients/*/*.json")))
        self.assertFalse(list(self.run_dir.glob("recipients/*/*.json")))
        retained = {i["artifact"] for i in report["retained"]}
        self.assertIn("ledger-observations", retained)
        self.assertIn("observer-journal", retained)
        self.assertTrue(report["retained_unchanged"])

    def test_deletion_cannot_remove_released_observation(self) -> None:
        rows = [i for i in dp.inventory(self.run_dir) if i["artifact"] == "ledger-observations"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertCode(
                "retained-artifact-deletion", dp.request_deletion, self.policy, self.run_dir, row
            )
        journal = {"artifact": "observer-journal", "location": "observer/journal.jsonl"}
        self.assertCode(
            "retained-artifact-deletion", dp.request_deletion, self.policy, self.run_dir, journal
        )
        dp.execute(self.policy, self.run_dir, self.log)
        connection = sqlite3.connect(self.run_dir / "ledger.sqlite")
        try:
            count = connection.execute("SELECT count(*) FROM observations").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 2)

    def test_open_round_payload_is_not_deletable(self) -> None:
        connection = sqlite3.connect(self.run_dir / "ledger.sqlite")
        try:
            connection.execute("UPDATE rounds SET phase='frozen' WHERE phase='aborted'")
            connection.commit()
        finally:
            connection.close()
        item = {
            "artifact": "recipient-private-packet",
            "location": "recipients/recipient-1/packets-aborted.json",
        }
        self.assertCode(
            "retained-artifact-deletion", dp.request_deletion, self.policy, self.run_dir, item
        )

    def test_skipped_round_payload_is_deletable_like_the_aborted_round_it_was(self) -> None:
        connection = sqlite3.connect(self.run_dir / "ledger.sqlite")
        try:
            connection.execute("UPDATE rounds SET phase='skipped' WHERE phase='aborted'")
            connection.commit()
        finally:
            connection.close()
        report = dp.execute(self.policy, self.run_dir, self.log)
        dp.validate_report(report)
        deleted = {i["location"] for i in report["deleted"]}
        self.assertIn("recipients/recipient-2/packets-aborted.json", deleted)
        self.assertTrue(report["retained_unchanged"])

    def test_policy_change_without_version_bump_rejected(self) -> None:
        history = dp.read_json(dp.HISTORY_PATH)
        changed = copy.deepcopy(self.policy)
        changed["purposes"].append("A silently added purpose.")
        self.assertCode("consent-policy-version", dp.check_history, changed, history)
        changed["version"] = "0.0.9"
        self.assertCode("consent-policy-version", dp.check_history, changed, history)
        changed["version"] = "0.4.0"
        self.assertEqual(dp.check_history(changed, history), "new-version")
        self.assertNotEqual(dp.policy_digest(changed), dp.policy_digest(self.policy))

    def test_next_version_is_a_draft_that_changes_nothing_bound(self) -> None:
        draft = dp.load_policy(ROOT / "specs/policy/draft/consent-policy-pilot-a1-0.4.0.json")
        history = dp.read_json(dp.HISTORY_PATH)
        # Not pinned: Rust and state_v2.py bind the highest version of the history file.
        self.assertEqual(dp.check_history(draft, history), "new-version")
        self.assertNotIn(draft["version"], history["versions"])
        # Existing artifacts keep their entry, and every period is decided.
        old = self.policy["artifacts"]
        self.assertEqual(draft["artifacts"][: len(old)], old)
        periods = [c["period"] for c in draft["retention_classes"]]
        self.assertFalse([p for p in periods if "PLACEHOLDER" in p])
        # The maintainer owns data rights, except for runs the maintainer operates (DEC-9 row 2).
        self.assertIn("does not operate", draft["data_rights_owner"])
        self.assertNotIn("PLACEHOLDER", json.dumps(draft))
        # A draft until it is adopted together with v3.
        self.assertEqual(draft["status"], "draft-synthetic-placeholder")
        added = {a["id"]: a["retention_class"] for a in draft["artifacts"][len(old) :]}
        self.assertEqual(added["client-retry-cache"], "terminal-deletable")
        self.assertEqual(added["recipient-forgotten-marker"], "observation-permanent")

    def test_interrupted_deletion_is_resumable_and_logged(self) -> None:
        calls = []

        def crash(step: dict[str, str]) -> None:
            calls.append(step["step"])
            if len(calls) == 3:
                raise Interrupted

        with self.assertRaises(Interrupted):
            dp.execute(self.policy, self.run_dir, self.log, fault=crash)
        partial = dp.read_log(self.log)
        self.assertEqual(sum(e["event"] == "done" for e in partial), 2)
        self.assertEqual(sum(e["event"] == "start" for e in partial), 3)
        report = dp.execute(self.policy, self.run_dir, self.log)
        entries = dp.read_log(self.log)
        events = [e["event"] for e in entries]
        self.assertIn("resumed", events)
        steps = entries[0]["plan"]
        done = [e["step"] for e in entries if e["event"] == "done"]
        self.assertEqual(sorted(done), sorted(s["step"] for s in steps))
        self.assertEqual(len(done), len(set(done)))
        self.assertEqual(report["log_entries"], len(entries))
        self.assertFalse(list(self.run_dir.glob("clients/*/*.json")))

    def test_exercise_script_writes_schema_valid_report(self) -> None:
        output = self.base / "report.json"
        result = subprocess.run(
            [sys.executable, "scripts/exercise_data_policy.py", "--output", str(output)],
            cwd=ROOT,
            env={"PYTHONPATH": ".:src"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        dp.validate_report(report)
        self.assertEqual(report["policy_digest"], dp.policy_digest(self.policy))


if __name__ == "__main__":
    unittest.main()
