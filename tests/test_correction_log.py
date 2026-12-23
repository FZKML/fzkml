"""Correction records on a synthetic run (OS-08, #196; S02-46)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import correction_log as cl
from python.fzkml_math.data_policy import execute, inventory, load_policy, make_synthetic_run

CODES = {
    c["code"]
    for c in json.loads(
        (Path(__file__).resolve().parents[1] / "specs/rejection-codes-v1.json").read_text("utf-8")
    )["codes"]
}
OWNER = frozenset({"synthetic-data-rights-owner"})


class CorrectionTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.log = Path(tmp.name) / "run", Path(tmp.name) / "corrections.jsonl"
        make_synthetic_run(self.root)
        self.document = load_policy()
        self.before = inventory(self.root)

    def item(self, artifact: str) -> dict[str, str]:
        return next(i for i in self.before if i["artifact"] == artifact)

    def correct(self, artifact: str = "run-report", **changes: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "item": self.item(artifact),
            "reason": "transcription-error",
            "replacement": {"wall_seconds": 12},
            "requested_by": "synthetic-operator",
            "authorized_by": "synthetic-data-rights-owner",
            "authorized": OWNER,
        }
        return cl.append(self.document, self.root, self.log, **arguments | changes)

    def assertCode(self, code: str, **changes: Any) -> None:
        self.assertIn(code, CODES)
        size = self.log.stat().st_size if self.log.exists() else 0
        with self.assertRaises(ValueError) as error:
            self.correct(**changes)
        self.assertEqual(str(error.exception), code)
        self.assertEqual(self.log.stat().st_size if self.log.exists() else 0, size)

    def test_correction_references_the_original_and_changes_nothing_else(self) -> None:
        record = self.correct()
        self.assertEqual(inventory(self.root), self.before)
        self.assertEqual(record["original_sha256"], self.item("run-report")["sha256"])
        self.assertEqual(cl.read(self.log), [record])
        self.assertIsNone(record["supersedes"])
        self.assertEqual(self.correct(), record)  # a repeated request adds nothing
        later = self.correct(replacement={"wall_seconds": 13})
        self.assertEqual(later["supersedes"], record["id"])
        records = cl.read(self.log)
        self.assertEqual(cl.current(records, record["location"]), later)
        self.assertEqual(records, [record, later])

    def test_nobody_is_authorized_until_the_owner_is_decided(self) -> None:
        self.assertEqual(self.document["data_rights_owner"], "PLACEHOLDER-DEC-9")
        self.assertCode("unauthorized-operator", authorized=frozenset())
        self.assertCode("unauthorized-operator", authorized_by="synthetic-operator")
        # The person who asks cannot approve, even when the list names them.
        self.assertCode("unauthorized-operator", requested_by="synthetic-data-rights-owner")

    def test_an_observation_can_only_gain_exposure(self) -> None:
        for artifact in ("ledger-observations", "observer-journal"):
            wider = {"additional_exposure": ["exposed-clean-sum"]}
            for changes in (
                {"replacement": {"kind": "none"}},
                {"replacement": wider},
                {"reason": "missing-exposure", "replacement": {"kind": "none"}},
                {"reason": "missing-exposure", "replacement": wider | {"kind": "none"}},
            ):
                self.assertCode("retained-artifact-deletion", artifact=artifact, **changes)
            record = self.correct(artifact, reason="missing-exposure", replacement=wider)
            self.assertEqual(record["artifact"], artifact)

    def test_changed_or_deleted_original_is_refused(self) -> None:
        item = self.item("run-report")
        self.assertCode("deletion-target-changed", item=item | {"sha256": "0" * 64})
        execute(self.document, self.root, self.log.with_name("deletion.jsonl"))
        self.assertCode("deletion-target-changed")
        self.assertCode("unexpected-argument", artifact="ledger-rounds", reason="tidy-up")

    def test_log_damage_is_refused_on_read_and_on_append(self) -> None:
        for n in range(3):
            self.correct(replacement={"wall_seconds": n})
        good = self.log.read_bytes()
        lines = good.splitlines(keepends=True)
        edited = json.loads(lines[1])
        edited["replacement"] = {"wall_seconds": 99}
        rewritten = edited | {"id": cl._identity(edited)}  # consistent alone, not in the chain
        for name, data in (
            ("rewritten", lines[0] + json.dumps(rewritten).encode() + b"\n" + lines[2]),
            ("edited", b"".join([lines[0], json.dumps(edited).encode() + b"\n", lines[2]])),
            ("reordered", b"".join([lines[1], lines[0], lines[2]])),
            ("gap", lines[0] + lines[2]),
            ("first missing", lines[1] + lines[2]),
            ("torn write", good[:-1]),
            ("torn line", good[:-20] + b"\n"),
        ):
            with self.subTest(name):
                self.log.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "event-chain-broken"):
                    cl.read(self.log)
                self.assertCode("event-chain-broken")
        # The stated limit: a removed tail still reads as an intact, shorter chain.
        self.log.write_bytes(lines[0])
        self.assertEqual(len(cl.read(self.log)), 1)


if __name__ == "__main__":
    unittest.main()
