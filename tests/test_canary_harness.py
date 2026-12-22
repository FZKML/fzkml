"""CI-18 (#113): transcript-disclosure regression harness, unit and fixture checks.

The real-run harness runs in scripts/validate-aggregation against the built role
binaries. These tests pin its decision rules on synthetic inputs and recorded fixtures.
A byte scanner proves nothing about semantic leakage or computational privacy.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

import jsonschema

from fzkml_transcript import canary_harness as ch
from fzkml_transcript import run_privacy as rp

FIXTURES = Path(__file__).resolve().parent / "fixtures/canary_harness"
SECRET = bytes(range(32))
CANARY = rp.Canary("aggregate-share:recipient-1", SECRET, frozenset({"coordinator-view"}))


def fixture(name: str) -> dict:  # type: ignore[type-arg]
    value: dict = json.loads((FIXTURES / name).read_text(encoding="utf-8"))  # type: ignore[type-arg]
    return value


class Streams(unittest.TestCase):
    def test_every_encoding_in_a_stream_is_found(self) -> None:
        for form in rp.encodings(SECRET):
            hits = ch.scan_streams({"stderr": b"x " + form + b" y"}, [CANARY])
            self.assertEqual(hits, [{"canary": CANARY.name, "file": "<stderr>"}], form)

    def test_pretty_printed_array_is_found(self) -> None:
        pretty = json.dumps({"share": list(SECRET)}, indent=2).encode()
        self.assertTrue(ch.scan_streams({"stdout": pretty}, [CANARY]))

    def test_clean_stream_has_no_finding(self) -> None:
        self.assertEqual(ch.scan_streams({"stdout": b"released ok", "stderr": b""}, [CANARY]), [])


class Console(unittest.TestCase):
    def test_recorded_demo_console_prints_the_weighted_sum(self) -> None:
        stdout = (FIXTURES / "demo-stdout.txt").read_bytes()
        self.assertTrue(ch.console_sum(stdout, 36))
        self.assertFalse(ch.console_sum(stdout, 37))
        self.assertFalse(ch.console_sum(stdout, None))
        self.assertFalse(ch.console_sum(b"outcome released", 36))


class Fields(unittest.TestCase):
    known = ch.load_contract()["known_findings"]

    def row(self, artifact: str, audience: str, fields: list[str]) -> dict:  # type: ignore[type-arg]
        return {
            "artifact": artifact,
            "audience": audience,
            "file": f"{artifact}.json",
            "coordinator_view_fields_present": fields,
        }

    def test_pinned_findings_are_known_and_new_ones_fail(self) -> None:
        rows = [
            self.row("coordinator-result", "coordinator", ["weighted_sum"]),
            self.row(
                "outbox-publication",
                "public",
                ["certificate.weighted_sum", "released.weighted_sum"],
            ),
        ]
        new, seen = ch.field_check(rows, self.known)
        self.assertEqual((new, seen), ([], ["F1"]))
        leak = self.row("public-projection", "public", ["weighted_sum"])
        new, _ = ch.field_check([*rows, leak], self.known)
        self.assertEqual(new, [leak])
        operator = self.row("role-logs", "operator", ["weighted_sum"])
        new, _ = ch.field_check([operator], self.known)
        self.assertEqual(new, [operator])  # any non-coordinator audience counts
        wider = self.row("outbox-publication", "public", ["released.weighted_sum", "shares"])
        new, _ = ch.field_check([wider], self.known)
        self.assertEqual(new, [wider])  # a changed field set is not the pinned finding


class Mutation(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / "run"
        (self.run_dir / "run/logs").mkdir(parents=True)
        (self.run_dir / "run/logs/coordinator.log").write_text("ts role event\n")

    def test_planted_canary_is_found_in_file_and_stream(self) -> None:
        outcome = ch.mutation_detected(self.run_dir, [CANARY])
        self.assertEqual(outcome["status"], "passed", outcome)
        self.assertNotIn(SECRET.hex(), (self.run_dir / "run/logs/coordinator.log").read_text())

    def test_a_blind_file_scan_fails_the_check(self) -> None:
        from unittest import mock

        with mock.patch.object(rp, "scan_canaries", return_value=[]):
            self.assertEqual(ch.mutation_detected(self.run_dir, [CANARY])["status"], "failed")
        with mock.patch.object(ch, "scan_streams", return_value=[]):
            self.assertEqual(ch.mutation_detected(self.run_dir, [CANARY])["status"], "failed")

    def test_no_canary_is_an_error(self) -> None:
        self.assertEqual(ch.mutation_detected(self.run_dir, [])["status"], "error")


class Outcome(unittest.TestCase):
    def test_unsupported_skipped_and_error_are_never_passed(self) -> None:
        for status in ("unsupported", "skipped"):
            checks = {
                "a": {"status": "passed", "detail": ""},
                "b": {"status": status, "detail": ""},
            }
            self.assertEqual(ch.overall(checks), "incomplete")
        for status in ("failed", "error"):
            checks = {
                "a": {"status": "unsupported", "detail": ""},
                "b": {"status": status, "detail": ""},
            }
            self.assertEqual(ch.overall(checks), "failed")
        self.assertEqual(ch.overall({"a": {"status": "passed", "detail": ""}}), "passed")

    def test_exit_code_needs_explicit_allowance(self) -> None:
        result = fixture("result-incomplete.json")
        unsupported = set(ch.load_contract()["unsupported_on_main"])
        self.assertEqual(ch.exit_code(result, unsupported), 0)
        self.assertEqual(ch.exit_code(result, unsupported - {"role-stderr-captured"}), 5)
        failed = copy.deepcopy(result)
        failed["checks"]["canary-scan-artifacts"]["status"] = "failed"
        failed["outcome"] = ch.overall(failed["checks"])
        self.assertEqual(ch.exit_code(failed, unsupported), 4)


class Fixtures(unittest.TestCase):
    def test_recorded_result_is_valid(self) -> None:
        result = fixture("result-incomplete.json")
        ch.validate(result)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(
            {k for k, c in result["checks"].items() if c["status"] == "unsupported"},
            set(ch.load_contract()["unsupported_on_main"]),
        )
        self.assertEqual(result["checks"]["mutation-detected"]["status"], "passed")
        self.assertEqual(
            {k["id"] for k in result["known_findings"] if k["status"] == "present"},
            {"F1", "F3", "F2-demo-stdout"},
        )

    def test_unsupported_reported_as_passed_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "outcome-inconsistent-with-checks"):
            ch.validate(fixture("result-unsupported-reported-passed.json"))

    def test_schema_rejects_unknown_status_and_missing_limitations(self) -> None:
        result = fixture("result-incomplete.json")
        bad = copy.deepcopy(result)
        bad["checks"]["run-completed"]["status"] = "cancelled-but-ok"
        with self.assertRaises(jsonschema.ValidationError):
            ch.validate(bad)
        bad = copy.deepcopy(result)
        bad["limitations"] = []
        with self.assertRaises(jsonschema.ValidationError):
            ch.validate(bad)


class Contract(unittest.TestCase):
    def test_contract_is_self_consistent(self) -> None:
        contract = ch.load_contract()
        ids = {c["id"] for c in contract["checks"]}
        self.assertLessEqual(set(contract["unsupported_on_main"]), ids)
        self.assertLessEqual({k["check"] for k in contract["known_findings"]}, ids)
        self.assertTrue(any("semantic" in x for x in contract["limitations"]))
        for item in contract["unsupported_on_main"].values():
            self.assertTrue(item["reason"] and item["request"].startswith("S03"))


if __name__ == "__main__":
    unittest.main()
