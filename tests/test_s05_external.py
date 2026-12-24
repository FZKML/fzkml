"""Externally blocked experiments stay unavailable, and host records compare only when matched."""

from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.s05_external.compare_hosts import compare  # noqa: E402

HERE = ROOT / "experiments/s05_external"


class ExternalTests(unittest.TestCase):
    def test_no_blocked_experiment_is_presented_as_available(self) -> None:
        document = json.loads((HERE / "requirements-v1.json").read_bytes())
        self.assertFalse(document["approved"])
        self.assertTrue((ROOT / document["authorization_template"]).is_file())
        self.assertEqual([e["issue"] for e in document["experiments"]], [87, 91, 95, 105, 106])
        for row in document["experiments"]:
            with self.subTest(row["issue"]):
                self.assertEqual((row["status"], row["authorized"]), ("blocked-external", False))
                self.assertFalse(row["budget"]["paid_compute"])
                self.assertEqual(row["hardware"]["gpus"], 0)
                for key in ("needs", "to_write", "failures", "evidence"):
                    self.assertTrue(row[key])
                self.assertLessEqual({"unit", "runs", "primary", "falsifier"}, set(row["analysis"]))
                for candidate in row["candidates"]:
                    self.assertTrue(candidate["license"] and candidate["source"])
                # Every command offered today names a file that exists.
                for command in row["commands_now"]:
                    for path in re.findall(r"\S+/\S+\.py", command):
                        self.assertTrue((ROOT / path).is_file(), path)

    def hosts(self) -> list[dict[str, Any]]:
        """The retained record, and a copy that stands in for a slower second machine."""
        path = ROOT / "experiments/s05_matched_arms/observed-v1.json"
        first = json.loads(path.read_bytes())
        second = copy.deepcopy(first)
        second["environment"]["cpu"] = "test double, not a machine"
        for row in second["analysis"]["seeds"]:
            for key in ("seconds_to_certified_useful", "censored_at_seconds"):
                row[key] = row[key] and 2 * row[key]
        for attempt in second["native"]["attempts"]:
            for item in attempt["rounds"]:
                item["released_at_seconds"] *= 2
        summary = second["analysis"]["seconds_to_certified_useful"]
        summary["median_of_reached"] *= 2
        summary["range_of_reached"] = [2 * t for t in summary["range_of_reached"]]
        return [first, second]

    def test_matched_hosts_keep_the_censored_seed(self) -> None:
        result = compare(self.hosts())
        self.assertEqual(result["median_ratio_to_first_host"], [1, 2])
        self.assertEqual((len(result["seeds"]), result["seeds_without_a_ratio"]), (10, 1))
        self.assertFalse(result["approved"])

    def test_unmatched_records_are_refused(self) -> None:
        def refuse(reason: str, change: Any) -> None:
            records = self.hosts()
            change(records)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                compare(records)

        refuse("two-hosts", lambda r: r.pop())
        refuse("same-host", lambda r: r[1].update(environment=r[0]["environment"]))
        refuse("partial-run", lambda r: r[1].update(profile="quick"))
        refuse("dirty-source", lambda r: r[1].update(source_dirty=True))
        refuse("unmatched-source_head", lambda r: r[1].update(source_head="0" * 40))
        refuse("unmatched-plan", lambda r: r[1].update(plan_sha256="0" * 64))
        refuse("missing-or-extra-seed", lambda r: r[1]["native"]["attempts"].pop(2))
        refuse(
            "protected-arm",
            lambda r: r[1]["native"]["attempts"][0]["rounds"][0].update(model=31),
        )
        refuse(
            "altered-analysis",
            lambda r: r[1]["analysis"]["seeds"][0].update(seconds_to_certified_useful=0.1),
        )


if __name__ == "__main__":
    unittest.main()
