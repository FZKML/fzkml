"""Parts of the deletion scenarios that need no runtime (#196).

`scripts/validate-aggregation` runs the scenarios themselves on the built role binaries.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from python.fzkml_math import deletion_scenarios as ds
from python.fzkml_math.data_policy import LEDGER_DDL, load_policy
from python.fzkml_math.run_data_policy import LEDGER, run_inventory, uninventoried

RECOVERY = {
    "ledger.sqlite-wal": "receipt-evidence",
    "ledger.sqlite-shm": "receipt-evidence",
    "ledger.replaced-1700000000": "receipt-evidence",
    "ledger.replaced-1700000000-2-wal": "receipt-evidence",
    "ledger.replaced-1700000000-shm": "receipt-evidence",
    "ledger.sqlite.restoring": "not decided",
    "backup.sqlite.partial": "not decided",
    "backup.sqlite": "receipt-evidence",
}


class DeletionScenarios(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)

    def test_a_directory_with_files_is_refused_and_unchanged(self) -> None:
        kept = self.base / "somebody-elses-file"
        kept.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "empty-directory-required"):
            ds.run_scenarios(Path("fzkml-run"), Path("fzkml-verify"), self.base)
        self.assertEqual([p.name for p in self.base.iterdir()], [kept.name])

    def test_every_recovery_file_is_listed_with_its_class(self) -> None:
        ledger = self.base / LEDGER
        ledger.parent.mkdir()
        db = sqlite3.connect(ledger)
        for statement in LEDGER_DDL:
            db.execute(statement)
        db.close()
        for name in RECOVERY:
            (ledger.parent / name).write_bytes(b"")
        # Read before the inventory opens the ledger, which may replace the empty side files.
        rows = uninventoried(self.base, run_inventory(load_policy(), self.base))
        found = {Path(r["location"]).name: r["proposed_class"] for r in rows}
        self.assertEqual({k: found.get(k) for k in RECOVERY}, RECOVERY)

    def test_varying_times_are_removed_from_names(self) -> None:
        self.assertEqual(ds.kind("ledger.replaced-17-2-wal"), "ledger.replaced-<time>-wal")
        self.assertEqual(ds.kind("backup.sqlite.partial"), "backup.sqlite.partial")


if __name__ == "__main__":
    unittest.main()
