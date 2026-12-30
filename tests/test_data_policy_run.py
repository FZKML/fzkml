"""OS-08 data-policy exercise on real fzkml-run artifacts (#196).

The synthetic tree below uses the exact recipient-store DDL and WAL mode of
``crates/fzkml-core/src/aggregation/recipient_store.rs`` and the ledger DDL mirrored in
``data_policy.py``. Set ``FZKML_RUN_DIR`` (a ``scripts/demo-multiprocess`` output) and
``FZKML_RUNTIME`` and ``FZKML_VERIFY`` to run the exercise on a real run, including
``deleted_run_still_verifies_receipt``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from python.fzkml_math.data_policy import LEDGER_DDL, load_policy, request_deletion
from python.fzkml_math.run_data_policy import (
    exercise_run,
    frames_elsewhere,
    run_inventory,
    uninventoried,
)

RELEASED = bytes([0xA1]) * 32
OPEN = bytes([0xA2]) * 32
STORE_DDL = """PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS contexts (id BLOB PRIMARY KEY, context BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS packets (context BLOB NOT NULL, serial BLOB NOT NULL,
  body BLOB NOT NULL, contribution BLOB NOT NULL, frame BLOB NOT NULL,
  PRIMARY KEY(context,serial));"""


def make_run(out: Path) -> None:
    (out / "authority").mkdir(parents=True)
    (out / "run/logs").mkdir(parents=True)
    (out / "setup").mkdir()
    ledger = sqlite3.connect(out / "authority/ledger.sqlite")
    for statement in LEDGER_DDL:
        ledger.execute(statement)
    ledger.execute(
        "INSERT INTO rounds VALUES (?,?,?,?,?,?)", (RELEASED, b"{}", "released", None, None, None)
    )
    ledger.execute(
        "INSERT INTO rounds VALUES (?,?,?,?,?,?)", (OPEN, b"{}", "open", None, None, None)
    )
    ledger.execute(
        "INSERT INTO observations(round,observer,kind,release,ordinal,value) VALUES (?,?,?,?,?,?)",
        (
            RELEASED,
            "coordinator",
            "exposed-clean-sum",
            bytes([0xA0]) * 32,
            1,
            b'{"kind":"exposed-clean-sum"}',
        ),
    )
    ledger.commit()
    ledger.close()
    for r in (1, 2, 3):
        store = sqlite3.connect(out / f"run/recipient-{r}.sqlite")
        store.executescript(STORE_DDL)
        store.execute("INSERT INTO meta VALUES ('recipient', ?)", (bytes([r]),))
        for context in (RELEASED, OPEN):
            store.execute("INSERT INTO contexts VALUES (?,?)", (context, b"{}" * 40))
            for serial in (1, 2, 3):
                store.execute(
                    "INSERT INTO packets VALUES (?,?,?,?,?)",
                    (context, bytes([serial]) * 32, bytes(32), b"{}" * 200, bytes(115)),
                )
        store.commit()
        store.close()
    (out / "run/logs/authority.log").write_text('{"event":"listening"}\n')
    (out / "setup/verifying-key.bin").write_bytes(b"vk")
    (out / "setup/manifest.json").write_text("{}")


class RunDataPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "run-dir"
        make_run(self.out)
        self.document = load_policy()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_deletion_cannot_remove_released_observation(self) -> None:
        items = run_inventory(self.document, self.out)
        observation = next(i for i in items if i["artifact"] == "ledger-observations")
        with self.assertRaisesRegex(ValueError, "retained-artifact-deletion"):
            request_deletion(self.document, self.out, observation)

    def test_uninventoried_files_are_reported_with_open_decision(self) -> None:
        rows = uninventoried(self.out, run_inventory(self.document, self.out))
        locations = {r["location"]: r for r in rows}
        self.assertIn("run/logs/authority.log", locations)
        self.assertIn("setup/manifest.json", locations)
        self.assertNotIn("setup/verifying-key.bin", locations)
        self.assertTrue(all(r["decision"] == "open" for r in rows))


class ResidualFrameTests(unittest.TestCase):
    def test_copies_outside_the_recipient_stores_are_listed(self) -> None:
        markers = [bytes([n]) * 32 for n in (7, 8, 9)]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            cache = out / "run/client-retry/client-1/material.json"
            cache.parent.mkdir(parents=True)
            (out / "run/recipient-1.sqlite").write_bytes(b"".join(markers))
            self.assertEqual(frames_elsewhere(out, markers), {})
            cache.write_text(json.dumps({"frames": [list(markers[0]), list(markers[1])]}, indent=1))
            (out / "run/backup.bin").write_bytes(b"x" + markers[2] + markers[2])
            (out / "run/short.bin").write_bytes(markers[2][:-1])
            self.assertEqual(
                frames_elsewhere(out, [*markers, markers[0]]),
                {"run/client-retry/client-1/material.json": 2, "run/backup.bin": 1},
            )


@unittest.skipUnless(
    all(os.environ.get(name) for name in ("FZKML_RUN_DIR", "FZKML_RUNTIME", "FZKML_VERIFY")),
    "set FZKML_RUN_DIR, FZKML_RUNTIME and FZKML_VERIFY",
)
class RealRunDataPolicyTests(unittest.TestCase):
    def test_deleted_run_still_verifies_receipt(self) -> None:
        original = Path(os.environ["FZKML_RUN_DIR"])
        store = original / "run/recipient-1.sqlite"
        before = store.read_bytes()
        with tempfile.TemporaryDirectory() as work:
            report = exercise_run(
                load_policy(),
                original,
                Path(work),
                runtime=Path(os.environ["FZKML_RUNTIME"]),
                verifier=Path(os.environ["FZKML_VERIFY"]),
            )
        self.assertEqual(store.read_bytes(), before)
        self.assertEqual(report["unresolved"]["data_rights_owner"], "PLACEHOLDER-DEC-9")
        json.dumps(report)
        self.assertEqual(len(report["deleted"]), 3)
        self.assertEqual([row["rows"] for row in report["deleted"]], [3, 3, 3])
        self.assertTrue(all(row["tombstone"] for row in report["deleted"]))
        self.assertTrue(all(row["reopened_command_rows"] == 0 for row in report["deleted"]))
        self.assertEqual(
            sum("#forgotten/" in row["location"] for row in report["uninventoried"]), 3
        )
        self.assertEqual(report["packets_after"], 0)
        self.assertEqual(report["sealed_packet_byte_scan"]["present_before"], 18)
        self.assertEqual(report["sealed_packet_byte_scan"]["present_after"], 0)
        left = report["sealed_packet_byte_scan"]["still_in_other_files"]
        if report["client_copies"] == "not-supported-by-this-runtime":
            # recipient-forget does not reach the clients' retry caches: six slices each.
            self.assertEqual(
                left, {f"run/client-retry/client-{i}/material.json": 6 for i in (1, 2, 3)}
            )
        else:
            self.assertEqual([row["client"] for row in report["client_copies"]], [1, 2, 3])
            self.assertTrue(all(row["files"] >= 1 for row in report["client_copies"]))
            self.assertEqual(left, {})
        self.assertTrue(report["retained_unchanged"])
        results = report["receipt"]["results"]
        self.assertTrue(results)
        self.assertTrue(all(r["exit"] == 0 and r["accepted"] for r in results))


if __name__ == "__main__":
    unittest.main()
