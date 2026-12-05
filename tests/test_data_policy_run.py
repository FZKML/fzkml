"""OS-08 data-policy exercise on real fzkml-run artifacts (#196).

The synthetic tree below uses the exact recipient-store DDL and WAL mode of
``crates/fzkml-core/src/aggregation/recipient_store.rs`` and the ledger DDL mirrored in
``data_policy.py``. Set ``FZKML_RUN_DIR`` (a ``scripts/demo-multiprocess`` output) and
``FZKML_VERIFY`` (a ``fzkml-verify`` binary) to run the exercise on a real run, including
``deleted_run_still_verifies_receipt``.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from python.fzkml_math.data_policy import LEDGER_DDL, load_policy, request_deletion
from python.fzkml_math.run_data_policy import (
    exercise_run,
    forget_terminal,
    packet_secrets,
    purge,
    read_log,
    residue,
    run_inventory,
    terminal_contexts,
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


def frame(seed: int) -> bytes:
    share = hashlib.sha256(b"share" + bytes([seed % 256, seed // 256])).digest()
    blind = hashlib.sha256(b"blind" + bytes([seed % 256, seed // 256])).digest()
    return b"FZKPKT01" + bytes(96) + b"\x01" + share + blind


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
        "INSERT INTO observations VALUES (?,?)", (RELEASED, b'{"kind":"exposed-clean-sum"}')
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
                seed = r * 100 + serial + (50 if context == OPEN else 0)
                store.execute(
                    "INSERT INTO packets VALUES (?,?,?,?,?)",
                    (context, bytes([serial]) * 32, bytes(32), b"{}" * 200, frame(seed)),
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

    def test_forget_sql_leaves_deleted_share_bytes_until_purge(self) -> None:
        secrets = packet_secrets(self.out, terminal_contexts(self.out))
        self.assertEqual(len(secrets), 18)
        self.assertEqual(residue(self.out, secrets), 18)
        forget_terminal(self.out, Path(self.tmp.name) / "log.jsonl")
        self.assertGreater(residue(self.out, secrets), 0)
        purge(self.out)
        self.assertEqual(residue(self.out, secrets), 0)

    def test_deletion_removes_only_terminal_round_packets(self) -> None:
        done = forget_terminal(self.out, Path(self.tmp.name) / "log.jsonl")
        self.assertEqual([d["rows"] for d in done], [3, 3, 3])
        kept = {
            i["location"].split("#packets/")[1].split("/")[0]
            for i in run_inventory(self.document, self.out)
            if i["artifact"] == "recipient-private-packet"
        }
        self.assertEqual(kept, {OPEN.hex()})

    def test_interrupted_deletion_is_resumable_and_logged(self) -> None:
        log = Path(self.tmp.name) / "log.jsonl"

        def crash(store: str) -> None:
            if store.endswith("recipient-2.sqlite"):
                raise RuntimeError("interrupted")

        with self.assertRaises(RuntimeError):
            forget_terminal(self.out, log, crash)
        done = forget_terminal(self.out, log)
        events = [e["event"] for e in read_log(log)]
        self.assertEqual(events[0], "planned")
        self.assertIn("resumed", events)
        self.assertEqual(sorted(d["store"] for d in done)[-1], "run/recipient-3.sqlite")
        self.assertEqual(len(done), 3)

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

    def test_exercise_reports_unresolved_policy_decisions_and_keeps_original(self) -> None:
        before = (self.out / "run/recipient-1.sqlite").read_bytes()
        work = Path(self.tmp.name) / "work"
        work.mkdir()
        report = exercise_run(self.document, self.out, work)
        self.assertEqual((self.out / "run/recipient-1.sqlite").read_bytes(), before)
        self.assertEqual(report["unresolved"]["data_rights_owner"], "PLACEHOLDER-DEC-9")
        self.assertTrue(
            all("PLACEHOLDER-DEC-9" in p for p in report["unresolved"]["retention_periods"])
        )
        self.assertEqual(report["packets_before"] - report["packets_after"], 9)
        self.assertEqual(report["deleted_secret_bytes"]["present_after_purge"], 0)
        self.assertTrue(report["retained_unchanged"])
        self.assertIn("ledger-observations", report["retained_refused"])
        self.assertEqual(report["receipt"], "not-run")


@unittest.skipUnless(
    os.environ.get("FZKML_RUN_DIR") and os.environ.get("FZKML_VERIFY"),
    "set FZKML_RUN_DIR and FZKML_VERIFY",
)
class RealRunDataPolicyTests(unittest.TestCase):
    def test_deleted_run_still_verifies_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            report = exercise_run(
                load_policy(),
                Path(os.environ["FZKML_RUN_DIR"]),
                Path(work),
                Path(os.environ["FZKML_VERIFY"]),
            )
        json.dumps(report)
        self.assertGreater(len(report["deleted"]), 0)
        self.assertEqual(report["packets_after"], 0)
        self.assertEqual(report["deleted_secret_bytes"]["present_after_purge"], 0)
        self.assertTrue(report["retained_unchanged"])
        results = report["receipt"]["results"]
        self.assertTrue(results)
        self.assertTrue(all(r["exit"] == 0 and r["accepted"] for r in results))


if __name__ == "__main__":
    unittest.main()
