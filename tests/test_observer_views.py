"""S02-E1 pilot-a1 observer table and its check against a real fzkml-run round (OS-06).

The fixture ``tests/vectors/run/pilot-a1-demo-export-v1.json`` was exported by
``python -m fzkml_transcript.run_privacy export`` from ``scripts/demo-multiprocess`` on main
``ffebb22``. Set ``FZKML_RUN_DIR`` to a fresh demo directory to also run the full check
(packet canaries, publication bytes) against the files themselves.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import sqlite3
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fzkml_ci.publication import ROUND_POLICY_ID, check_round_policy, load_policy
from fzkml_transcript.release_identity import (
    OBSERVERS,
    ROW_CLASSES,
    RUNTIME_OBSERVERS,
    ReleaseIdentityError,
)
from fzkml_transcript.run_privacy import (
    FRAME_BYTES,
    RUNTIME_EXPORT_VERSION,
    Canary,
    _observations,
    bridge,
    check_run,
    encodings,
    export_run,
    load_table,
    packet_canaries,
    scan_canaries,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/vectors/run/pilot-a1-demo-export-v1.json"
RELEASE = "254eb849b055cb4d02875501c1f680591872906ef7d78ed0958da3684b310156"


def fixture() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(FIXTURE.read_text())
    return value


def registry_codes() -> set[str]:
    data = json.loads((ROOT / "specs/rejection-codes-v1.json").read_text())
    return {entry["code"] for entry in data["codes"]}


def expand(observer: str) -> list[str]:
    if observer.endswith("-j"):
        return [f"{observer[:-2]}-{i}" for i in (1, 2, 3)]
    return [observer]


class ObserverTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.table = load_table()

    def test_observers_match_release_identity_reference(self) -> None:
        ledger = {o["id"] for o in self.table["observers"] if o["ledger_rows"]}
        runtime = {o["id"] for o in self.table["observers"] if not o["ledger_rows"]}
        self.assertEqual(ledger, set(OBSERVERS))
        self.assertEqual(runtime, set(RUNTIME_OBSERVERS))

    def test_every_view_names_a_declared_observer_and_item(self) -> None:
        observers = {o["id"] for o in self.table["observers"]}
        items = {i["id"] for i in self.table["items"]}
        for view in self.table["views"]:
            self.assertLessEqual(set(expand(view["observer"])), observers, view)
            self.assertIn(view["item"], items, view)

    def test_view_classes_equal_reference_row_classes(self) -> None:
        checked = 0
        for view in self.table["views"]:
            for key in ("ledger_row", "runtime_row"):
                for kind in filter(None, view.get(key, "").split(", ")):
                    for observer in expand(view["observer"]):
                        spec = ROW_CLASSES[(observer, kind)]
                        self.assertTrue(view["class57"].startswith(spec.classification), view)
                        checked += 1
        self.assertGreaterEqual(checked, 15)

    def test_evidence_lines_exist_on_this_revision(self) -> None:
        for view in self.table["views"]:
            for part in view["evidence"].split("; "):
                path, _, lines = part.split(" ")[0].partition(":")
                self.assertTrue((ROOT / path).exists(), part)
                text = (ROOT / path).read_text().splitlines()
                for span in filter(None, lines.split(",")):
                    if not span[0].isdigit():
                        continue
                    last = int(span.split("-")[-1])
                    self.assertLessEqual(last, len(text), part)

    def test_public_column_equals_round_publication_allowlist(self) -> None:
        policy = load_policy(ROUND_POLICY_ID)
        check_round_policy(policy, self.table)
        public = {f["field"] for f in self.table["fields"] if f["public"] == "yes"}
        self.assertFalse(public & set(self.table["coordinator_view_only_fields"]))
        for field in ("weighted_sum", "aggregate_shares", "accepted_envelopes"):
            row = next(f for f in self.table["fields"] if f["field"] == field)
            self.assertEqual(row["public"], "no")

    def test_model_and_denominator_bound_the_weighted_sum(self) -> None:
        """Finding F5: ties-to-even model and denominator leave at most d + 1 sums."""

        def candidates(model: int, denominator: int) -> set[int]:
            span = range(model * denominator - denominator, model * denominator + denominator + 1)
            return {s for s in span if round(Fraction(s, denominator)) == model}

        self.assertEqual(candidates(9, 4), {35, 36, 37})
        for d in range(1, 17):
            sizes = {len(candidates(m, d)) for m in range(-80, 81)}
            self.assertLessEqual(max(sizes), d + 1)
            self.assertIn(d + 1 if d % 2 == 0 else d, sizes)


class BridgeTests(unittest.TestCase):
    def test_real_run_has_one_release_identity_everywhere(self) -> None:
        report = bridge(fixture())
        self.assertEqual(report.release_ids, [RELEASE])
        for name in (
            "python-release-id",
            "event-chain",
            "events",
            "certificate",
            "disclosure-slot",
            "publication-bytes-equal-outbox",
            "receipt",
            "coordinator-result",
            "log:authority",
            "log:coordinator",
        ):
            self.assertIn(name, report.checked)

    def test_redelivery_adds_no_new_accounted_event(self) -> None:
        export = fixture()
        report = bridge(export)
        self.assertEqual(report.redeliveries, 1)
        self.assertEqual(len(report.python_rows), 14)
        again = copy.deepcopy(export)
        again["attempts"].append([export["releases"][0]["round"], "ab" * 32, "redelivered"])
        repeat = bridge(again)
        self.assertEqual(repeat.redeliveries, 2)
        self.assertEqual(repeat.python_rows, report.python_rows)
        self.assertEqual(repeat.accountant_root, report.accountant_root)

    def test_success_round_accounts_every_declared_observer(self) -> None:
        report = bridge(fixture())
        unprotected = {o: s["unprotected_transcript"] for o, s in report.accountants.items()}
        self.assertEqual(set(unprotected), set(OBSERVERS) | set(RUNTIME_OBSERVERS))
        for observer in ("authority", "coordinator", "public", "auditor", "operator", "client-1"):
            self.assertTrue(unprotected[observer], observer)
        for recipient in ("recipient-1", "recipient-2", "recipient-3"):
            self.assertFalse(unprotected[recipient], recipient)

    def test_rust_ledger_rows_are_a_subset_and_gap_is_reported(self) -> None:
        report = bridge(fixture())
        self.assertEqual(
            report.rust_rows, [{"observer": "coordinator", "kind": "exposed-clean-sum"}]
        )
        self.assertEqual(len(report.rows_missing_in_rust), 13)

    def assert_code(self, export: dict[str, Any], code: str) -> None:
        with self.assertRaises(ReleaseIdentityError) as caught:
            bridge(export)
        self.assertEqual(caught.exception.code, code)

    def test_changed_publication_bytes_rejected(self) -> None:
        export = fixture()
        name = next(iter(export["publications"]))
        export["publications"][name]["sha256"] = "00" * 32
        self.assert_code(export, "release-certificate-mismatch")

    def test_changed_certificate_release_id_rejected(self) -> None:
        export = fixture()
        export["releases"][0]["certificate"]["release_id"] = [0] * 32
        self.assert_code(export, "release-identity-conflict")

    def test_second_release_id_for_same_parent_rejected(self) -> None:
        export = fixture()
        second = copy.deepcopy(export["releases"][0])
        second["release_id"] = "cd" * 32
        export["releases"].append(second)
        export["outbox"].append(dict(export["outbox"][0], release_id="cd" * 32))
        self.assert_code(export, "release-identity-conflict")

    def test_duplicate_release_event_rejected(self) -> None:
        export = fixture()
        export["events"] = [e for e in export["events"] if e["kind"] != "release-published"]
        self.assert_code(export, "release-identity-conflict")

    def test_edited_event_breaks_chain(self) -> None:
        export = fixture()
        export["events"][2]["subject"] = "03" * 32
        self.assert_code(export, "event-chain-broken")

    def test_unclassified_rust_observation_rejected(self) -> None:
        export = fixture()
        export["observations"][0]["kind"] = "noisy-sum"
        self.assert_code(export, "unclassified-observation")

    def test_unreplayable_attempt_rejected(self) -> None:
        export = fixture()
        export["attempts"].append([export["releases"][0]["round"], "ab" * 32, "aborted"])
        self.assert_code(export, "synthetic-reference-mismatch")

    def test_log_with_other_release_id_rejected(self) -> None:
        export = fixture()
        export["log_release_ids"]["coordinator"] = ["ef" * 32]
        self.assert_code(export, "release-identity-conflict")

    def test_every_code_is_registered(self) -> None:
        tree = ast.parse((ROOT / "src/fzkml_transcript/run_privacy.py").read_text())
        used = {
            node.args[-1].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ensure"
            and isinstance(node.args[-1], ast.Constant)
        }
        self.assertGreaterEqual(len(used), 7)
        self.assertLessEqual(used, registry_codes())


class RuntimeColumnsTests(unittest.TestCase):
    def test_runtime_export_does_not_read_the_observation_value(self) -> None:
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(
            "CREATE TABLE observations (round, observer, kind, release, ordinal, value, status)"
        )
        db.execute(
            "INSERT INTO observations VALUES (?,?,?,?,?,?,?)",
            (bytes(32), "coordinator", "exposed-clean-sum", bytes(32), 0, b"not JSON", "recorded"),
        )

        def authorize(
            code: int,
            table: str | None,
            column: str | None,
            _database: str | None,
            _context: str | None,
        ) -> int:
            if code == sqlite3.SQLITE_READ and (table, column) == ("observations", "value"):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        runtime, rows = _observations(db)
        self.assertTrue(runtime)
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            set(rows[0]), {"round", "observer", "kind", "release_id", "ordinal", "status"}
        )


class CanaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "run/logs").mkdir(parents=True)
        (self.out / "published").mkdir()
        self.share = bytes(range(200, 232))
        frame = b"FZKPKT01" + bytes(96) + b"\x01" + self.share + bytes(range(1, 33))
        self.assertEqual(len(frame), FRAME_BYTES)
        db = sqlite3.connect(self.out / "run/recipient-1.sqlite")
        db.execute("CREATE TABLE packets (context, serial, body, contribution, frame)")
        db.execute("INSERT INTO packets VALUES (?,?,?,?,?)", (b"", bytes(32), b"", b"", frame))
        db.commit()
        db.close()
        (self.out / "run/logs/coordinator.log").write_text('{"event":"listening"}\n')

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_share_held_only_by_its_recipient_is_not_a_finding(self) -> None:
        canaries = packet_canaries(self.out)
        self.assertEqual(len(canaries), 2)
        self.assertEqual(scan_canaries(self.out, canaries), [])

    def test_share_in_a_log_is_found_in_every_encoding(self) -> None:
        canaries = packet_canaries(self.out)
        original_read = Path.read_bytes
        log = self.out / "run/logs/coordinator.log"
        for form in encodings(self.share):
            # Inject a synthetic marker into the read path without writing it to the log.
            log_bytes = b'{"x":"' + form + b'"}\n'

            def read(path: Path, payload: bytes = log_bytes) -> bytes:
                return payload if path == log else original_read(path)

            with patch.object(Path, "read_bytes", read):
                findings = scan_canaries(self.out, canaries)
            self.assertEqual([f["file"] for f in findings], ["run/logs/coordinator.log"])

    def test_pretty_printed_array_in_publication_is_found(self) -> None:
        canaries = packet_canaries(self.out)
        text = json.dumps({"share": list(self.share)}, indent=2)
        (self.out / "published/x.publication.json").write_text(text)
        self.assertEqual(len(scan_canaries(self.out, canaries)), 1)

    def test_share_in_another_recipient_store_is_found(self) -> None:
        canaries = packet_canaries(self.out)
        (self.out / "run/recipient-2.sqlite").write_bytes(self.share)
        findings = scan_canaries(self.out, canaries)
        self.assertEqual([f["file"] for f in findings], ["run/recipient-2.sqlite"])

    def test_aggregate_share_allowed_in_coordinator_view_not_in_public(self) -> None:
        holders = frozenset({"coordinator-view", "recipient-1"})
        canary = Canary("aggregate-share:recipient-1", self.share, holders)
        (self.out / "receipt.json").write_text(json.dumps({"s": list(self.share)}))
        self.assertEqual(scan_canaries(self.out, [canary]), [])
        (self.out / "published/x.publication.json").write_text(self.share.hex())
        self.assertEqual(len(scan_canaries(self.out, [canary])), 1)
        (self.out / "run/recipient-2.sqlite").write_bytes(self.share)
        self.assertEqual(len(scan_canaries(self.out, [canary])), 2)

    def test_sealed_frame_belongs_to_its_sender_and_recipient_only(self) -> None:
        frame = frozenset({"recipient-1", "client-2"})
        canary = Canary("sealed-packet:run/recipient-1:02", self.share, frame)
        (self.out / "receipt.json").write_text(self.share.hex())
        for index in (1, 2):
            (self.out / f"run/client-retry/client-{index}").mkdir(parents=True)
            path = self.out / f"run/client-retry/client-{index}/material.json"
            path.write_text(self.share.hex())
        files = {f["file"] for f in scan_canaries(self.out, [canary])}
        self.assertEqual(files, {"receipt.json", "run/client-retry/client-1/material.json"})


@unittest.skipUnless(os.environ.get("FZKML_RUN_DIR"), "set FZKML_RUN_DIR to a demo directory")
class RealRunTests(unittest.TestCase):
    def test_real_run_directory(self) -> None:
        result = check_run(Path(os.environ["FZKML_RUN_DIR"]))
        self.assertEqual(result["canary_findings"], [])
        self.assertEqual(len(result["bridge"]["release_ids"]), 1)
        export = export_run(Path(os.environ["FZKML_RUN_DIR"]))
        if export["version"] != RUNTIME_EXPORT_VERSION:
            # A plain packet frame gives two canaries (share, blind); an HPKE-sealed
            # frame gives one. Nine packets plus four aggregate scalars either way.
            packets = packet_canaries(Path(os.environ["FZKML_RUN_DIR"]))
            sealed = all(c.name.startswith("sealed-packet:") for c in packets)
            self.assertGreaterEqual(result["canaries_checked"], 13 if sealed else 18)
            return
        self.assertEqual(len(export["observations"]), 14)
        self.assertEqual(
            result["bridge"]["stored_runtime_roots"],
            {row["id"]: row["accountant_root"] for row in export["rounds"]},
        )
        self.assertTrue(result["bridge"]["root_scope"].startswith("redacted-reference"))
        self.assertTrue(
            all("value" not in row and "sum" not in row for row in export["observations"])
        )
        self.assertTrue(result["operator_view_checked"])
        self.assertGreaterEqual(result["canaries_checked"], 13)
        self.assertGreaterEqual(result["bridge"]["redeliveries"], 1)
        with_redelivery = bridge(export)
        export["attempts"] = [row for row in export["attempts"] if row[2] != "redelivered"]
        without_redelivery = bridge(export)
        self.assertEqual(with_redelivery.accountant_root, without_redelivery.accountant_root)
        self.assertEqual(with_redelivery.rust_rows, without_redelivery.rust_rows)
        export["observations"][-1]["release_id"] = "ff" * 32
        with self.assertRaises(ReleaseIdentityError) as error:
            bridge(export)
        self.assertEqual(error.exception.code, "release-identity-conflict")


@unittest.skipUnless(os.environ.get("FZKML_ABORT_DIR"), "set FZKML_ABORT_DIR to the abort probe")
class RealAbortTests(unittest.TestCase):
    def test_abort_retains_prior_exposure_in_the_real_ledger(self) -> None:
        report = check_run(Path(os.environ["FZKML_ABORT_DIR"]))["bridge"]
        self.assertEqual(report["release_ids"], [])
        self.assertEqual(len(report["rust_rows"]), 12)
        self.assertEqual(sum(r["kind"] == "exposed-clean-sum" for r in report["rust_rows"]), 2)
        self.assertEqual(report["rust_rows"][-1]["kind"], "abort-public-reason")


if __name__ == "__main__":
    unittest.main()
