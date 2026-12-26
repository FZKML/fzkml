"""The recorded S02 data run (#20, #97-#102)."""

from __future__ import annotations

import copy
import importlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from jsonschema import Draft202012Validator, ValidationError

from python.fzkml_math import data_run
from specifications.data_outcomes import reference as removal

# By name: a static import would give mypy two names for this script once scripts/ is on its path.
cli: Any = importlib.import_module("scripts.run_s02_data")


class DataRunTests(unittest.TestCase):
    value: dict[str, Any]
    schema: Any

    @classmethod
    def setUpClass(cls) -> None:
        cls.value = cli.record(2)
        cls.schema = Draft202012Validator(json.loads(cli.SCHEMA.read_text("utf-8")))

    def of(self, claim: str) -> dict[str, Any]:
        found: dict[str, Any] = self.value["studies"][claim]["measurements"]
        return found

    def test_run_passes_and_every_refusal_was_executed(self) -> None:
        self.assertEqual(self.value["status"], "passed", self.value["failures"])
        counts = {k: len(v["refusals"]) for k, v in self.value["studies"].items()}
        self.assertEqual(sum(counts.values()), 27)
        for study in self.value["studies"].values():
            for name, seconds in study["raw_seconds"].items():
                expected = 2 * 7 if "reused" in name else 2
                self.assertEqual(len(seconds), expected, name)

    def test_fixtures_and_lineage(self) -> None:
        found = self.of("FZK-R005")
        self.assertEqual(found["assets_without_every_permission"], [])
        self.assertEqual(found["shared_entities"], 0)
        self.assertLess(found["latest_training_label"], found["earliest_evaluation_event"])
        self.assertEqual(sum(found["split"].values()), found["records"])
        found = self.of("FZK-R059")
        self.assertEqual(len(found["identity_changes_with"]), 4)
        self.assertEqual(found["accepted_records"] + found["excluded_records"], 12)
        self.assertEqual(found["excluded_as_future_at_cutoff_4"], 3)
        self.assertEqual(found["claim_without_inventory"], "selection-membership-only")

    def test_join_stream_and_deletion(self) -> None:
        found = self.of("FZK-R060")
        self.assertEqual(found["entity_sensitivity"]["add-remove-entity"], "3/4")
        self.assertEqual(found["cases"]["duplicates"]["error_from_cap"], "3/2")
        self.assertEqual(found["one_person_counted_as_two"], {"output": "9/8", "merged": "3/4"})
        self.assertNotIn(
            "privileged_synthetic_diagnostics", found["visible_to"]["synthetic:analyst"]
        )
        found = self.of("FZK-R061")
        self.assertTrue(found["replay_changes_nothing"] and found["release_redelivery_identical"])
        effect = found["effects_of_one_deletion"]
        self.assertEqual(effect["snapshots_still_stored"], 2)  # deletion is not erasure
        self.assertEqual(effect["ledger_events_after"], effect["ledger_events_before"] + 1)
        found = self.of("FZK-R063")
        self.assertEqual(found["new_model_error_against_retraining"], "0")
        self.assertEqual(found["old_model_error_against_retraining"], "9/64")
        self.assertEqual(
            found["downstream_cache"],
            {"new_snapshot_misses_the_cache": True, "old_summary_still_readable": True},
        )

    def test_summaries_and_valuation(self) -> None:
        found = self.of("FZK-R062")
        for row in found["by_records"].values():
            self.assertTrue(row["exact_matches_full_data"] and row["approximation_within_bound"])
            self.assertLess(row["bytes_scanned_summary"], row["bytes_scanned_full"])
        self.assertTrue(found["summary_privacy"]["two_summaries_reveal_a_record"])
        self.assertEqual(found["reuse_opportunities"], 7)
        found = self.of("FZK-R064")
        self.assertEqual(found["replication_gain"], "1/6")
        self.assertTrue(found["payout_reveals_private_utility"])
        # By hand: A and B gain 1/6 of the false 1/6 each, and C loses 1/3 of it.
        self.assertEqual(found["collusion"]["change"], {"A": "1/36", "B": "1/36", "C": "-1/18"})
        self.assertTrue(found["collusion"]["total_unchanged"])
        self.assertEqual(found["payments_executed"], 0)
        # Criterion 2 of #102: recipients, credentials and each observer are stated.
        text = (cli.ROOT / "experiments/s02-data-run/README.md").read_text("utf-8")
        self.assertEqual(len(found["reward_views"]), 7)
        for name, view in found["reward_views"].items():
            self.assertIn(f"| {name} | {view} |", text)

    def test_a_missing_refusal_fails_the_run(self) -> None:
        rows = data_run.refusals(
            {
                "accepted": ("must-refuse", lambda: None),
                "other reason": ("must-refuse", lambda: int("x")),
            }
        )
        self.assertEqual([r["ok"] for r in rows], [False, False])
        broken = {"FZK-R005": {"refusals": rows}}
        self.assertEqual(len(data_run.failures(broken)), 2)
        with mock.patch.object(removal, "check_lifecycle", lambda *a: None):
            failed = cli.record(1)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(len(failed["failures"]), 4)

    def test_schema_refuses_overclaims_and_hidden_failures(self) -> None:
        for path, new in (
            (("assurance", "differential_privacy"), True),
            (("assurance", "private_join"), True),
            (("assurance", "proof"), "verified"),
            (("assurance", "independent_review"), "done"),
            (("dataset", "origin"), "real"),
            (("failures",), ["hidden"]),
            (("studies", "FZK-R059", "not_measured"), {}),
            (("studies", "FZK-R059", "raw_seconds", "verify"), []),
            (("studies", "FZK-R059", "refusals", 0, "ok"), False),
            (("extra",), 1),
        ):
            with self.subTest(path):
                value = copy.deepcopy(self.value)
                target: Any = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = new
                with self.assertRaises(ValidationError):
                    self.schema.validate(value)

    def test_command_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "run.json"
            with mock.patch("builtins.print"):
                self.assertEqual(cli.main(["--repeats", "1", "--output", str(output)]), 0)
                self.assertEqual(json.loads(output.read_text())["status"], "passed")
                with self.assertRaises(FileExistsError):
                    cli.main(["--repeats", "1", "--output", str(output)])
                with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                    cli.main(["--repeats", "0", "--output", str(output)])


if __name__ == "__main__":
    unittest.main()
