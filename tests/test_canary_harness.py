"""CI-18 (#113): transcript-disclosure regression harness, unit and fixture checks.

The real-run harness runs in scripts/validate-aggregation against the built role
binaries. These tests pin its decision rules on synthetic inputs and recorded fixtures.
A byte scanner proves nothing about semantic leakage or computational privacy.
"""

from __future__ import annotations

import copy
import json
import struct
import unittest
from pathlib import Path
from typing import Any

import jsonschema

from fzkml_transcript import canary_harness as ch
from fzkml_transcript import run_privacy as rp

FIXTURES = Path(__file__).resolve().parent / "fixtures/canary_harness"
V1 = ch.ROOT / "specs/privacy/canary-harness-v1.json"  # the recorded fixtures follow v1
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
    known = ch.load_contract(V1)["known_findings"]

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
        unsupported = set(ch.load_contract(V1)["unsupported_on_main"])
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
            set(ch.load_contract(V1)["unsupported_on_main"]),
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


class RunDirectory(unittest.TestCase):
    """A minimal synthetic run directory with a canary side file."""

    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / "run"
        (self.run_dir / "run/output").mkdir(parents=True)
        self.release = {"weighted_sum": 7, "denominator": 4, "model": 2}
        inputs = [(11, -12), (-13, 14), (15, -16)]
        self.side: dict[str, Any] = {
            "version": rp.CANARY_VERSION,
            "rounds": [
                self.release
                | {
                    "clients": [
                        {
                            "index": i,
                            "x": x,
                            "y": y,
                            "text": [f"[{x},{y}]"],
                            "binary_hex": struct.pack("<qq", x, y).hex(),
                        }
                        for i, (x, y) in enumerate(inputs, start=1)
                    ],
                    "packets": [
                        {
                            "recipient": n % 3 + 1,
                            "serial": "ab" * 32,
                            "share_hex": bytes([n + 1] * 32).hex(),
                            "blind_hex": bytes([n + 101] * 32).hex(),
                        }
                        for n in range(9)
                    ],
                }
            ],
        }
        self.write_side()
        self.write("run/coordinator-result.json", self.release)
        self.write("demo-report.json", {"pids": {"authority": [1], "client-2#refused": [2]}})
        for name in ("authority.1", "client-2-refused.1"):
            for stream in ("stdout", "stderr"):
                (self.run_dir / f"run/output/{name}.{stream}").touch()

    def write(self, name: str, value: object) -> None:
        (self.run_dir / name).write_text(json.dumps(value), encoding="utf-8")

    def write_side(self) -> None:
        self.write(rp.CANARY_FILE, self.side)


class Planted(RunDirectory):
    """v2: client inputs, plaintext packet shares and role output (#52)."""

    def statuses(self) -> list[str]:
        checks = ch.planted_check(self.run_dir, rp.side_file_canaries(self.run_dir))
        return [
            checks[k]["status"] for k in ("canary-client-input", "canary-plaintext-packet-share")
        ]

    def test_complete_side_file_passes(self) -> None:
        self.assertEqual(self.statuses(), ["passed", "passed"])

    def test_a_release_of_other_inputs_fails(self) -> None:
        for key in self.release:
            self.write("run/coordinator-result.json", self.release | {key: 99})
            self.assertEqual(self.statuses(), ["failed", "passed"], key)

    def test_missing_canaries_fail(self) -> None:
        self.side["rounds"][0]["packets"].pop()
        self.write_side()
        self.assertEqual(self.statuses(), ["passed", "failed"])
        (self.run_dir / rp.CANARY_FILE).unlink()
        self.assertEqual(self.statuses(), ["failed", "failed"])

    def test_a_side_file_that_disagrees_with_itself_is_refused(self) -> None:
        self.side["rounds"][0]["clients"][0]["x"] = 12
        self.write_side()
        with self.assertRaisesRegex(ValueError, "frame-encoding"):
            rp.side_file_canaries(self.run_dir)
        self.side["version"] = "fzkml-client-input-canaries-v1"
        self.write_side()
        with self.assertRaisesRegex(ValueError, "unknown-run-artifact"):
            rp.side_file_canaries(self.run_dir)

    def test_inputs_and_plaintext_shares_have_no_holder(self) -> None:
        canaries = rp.side_file_canaries(self.run_dir)
        self.assertEqual(rp.scan_canaries(self.run_dir, canaries), [])  # side file skipped
        share = bytes([1] * 32)
        (self.run_dir / "authority").mkdir()
        for name, data, canary in (
            ("run/recipient-1.sqlite", b"x" + share, "plaintext-packet-share"),
            ("authority/ledger.sqlite", share.hex().encode(), "plaintext-packet-share"),
            ("run/output/authority.1.stderr", b"in [ 11, -12 ]", "client-input"),
            ("run/recipient-2.sqlite", struct.pack("<qq", -13, 14), "client-input"),
        ):
            path = self.run_dir / name
            path.write_bytes(data)
            hits = rp.scan_canaries(self.run_dir, canaries)
            self.assertEqual([h["file"] for h in hits], [name])
            self.assertTrue(hits[0]["canary"].startswith(canary), hits)
            path.write_bytes(b"")

    def test_every_process_needs_both_output_files(self) -> None:
        self.assertEqual(ch.output_check(self.run_dir)["status"], "passed")
        extra = self.run_dir / "run/output/unknown.1.stderr"
        extra.touch()
        self.assertEqual(ch.output_check(self.run_dir)["status"], "failed")
        extra.unlink()
        (self.run_dir / "run/output/authority.1.stderr").unlink()
        self.assertEqual(ch.output_check(self.run_dir)["status"], "failed")

    def leak(self, printed: dict[str, str]) -> str:
        """Outcome when each file in ``printed`` holds that text."""
        for place, text in printed.items():
            (self.run_dir / place).write_text(text, encoding="utf-8")
        outcome = ch.leak_check(self.run_dir, {"status": "passed", "detail": ""})["status"]
        for place in printed:
            (self.run_dir / place).write_text("", encoding="utf-8")
        return str(outcome)

    def test_leaks_are_expected_from_two_roles_and_nowhere_else(self) -> None:
        packets = self.side["rounds"][0]["packets"]
        for n, packet in enumerate(packets):  # client 1 dealt the first three
            packet["serial"] = f"{n // 3 + 201:02x}" * 32
        self.write_side()
        (self.run_dir / "setup/credentials").mkdir(parents=True)
        self.write("setup/credentials/client-1.json", {"serial": [201] * 32})
        shares = [
            {"recipient": i, "share": [i] * 31 + [9], "blind": [i] * 31 + [8]} for i in (1, 2)
        ]
        receipt = {"version": "fzkml-receipt-v1", "certificate": {"release_id": "cd" * 32}}
        self.write("receipt.json", receipt | {"shares": shares})
        coordinator, client = (f"run/output/{r}.1.stderr" for r in ("coordinator", "client-1"))
        aggregate = "".join(bytes(s["share"]).hex() + "\n" for s in shares)
        scalars = [p[k] for p in packets[:3] for k in ("share_hex", "blind_hex")]
        dealt = "\n".join(["[11,-12]", *scalars])
        good = {coordinator: aggregate, client: dealt}
        self.assertEqual(self.leak(good), "passed")
        for change in (
            {coordinator: ""},
            {client: ""},
            {client: "\n".join(scalars)},  # the input was not found
            {client: "[11,-12]"},  # no packet scalar was found
            {client: "\n".join(["[11,-12]", *scalars[1:]])},  # one is missing
            {client: dealt + packets[3]["share_hex"]},  # another client's packet
            {"run/output/authority.1.stdout": aggregate},
            {"run/output/authority.1.stderr": dealt},
        ):
            self.assertEqual(self.leak(good | change), "failed", change)
        failed = {"status": "failed", "detail": "exit 3"}
        self.assertEqual(ch.leak_check(self.run_dir, failed)["status"], "error")


class OtherRuns(RunDirectory):
    """The two-round and aborted runs must be complete, clean and classified."""

    def setUp(self) -> None:
        super().setUp()
        self.ok = {"status": "passed", "detail": ""}
        self.report: dict[str, object] = {
            "outcome": "aborted-without-disclosure",
            "rounds": [],
            "authority_fault_exit": None,
        }
        self.write("demo-report.json", self.report)

    def test_a_run_of_another_kind_does_not_pass(self) -> None:
        """An option that does not reach the demo gives a plain released round."""
        changes: list[dict[str, object]] = [
            {"outcome": "released"},
            {"rounds": [{}]},
            {"authority_fault_exit": 86},
        ]
        for change in changes:
            self.write("demo-report.json", self.report | change)
            self.assertEqual(self.outcome(), "failed", change)

    def outcome(self) -> str:
        return str(ch.other_check({"aborted": (self.run_dir, self.ok)})["status"])

    def test_clean_classified_run_passes(self) -> None:
        self.assertEqual(self.outcome(), "passed")
        self.assertEqual(ch.files_check(self.run_dir)["status"], "passed")

    def test_leak_unknown_file_missing_canaries_or_failure_do_not_pass(self) -> None:
        log = self.run_dir / "run/output/authority.1.stdout"
        log.write_bytes(bytes([1] * 32))
        self.assertEqual(self.outcome(), "failed")
        log.write_bytes(b"")
        stray = self.run_dir / "run/debug-dump.bin"
        stray.touch()
        self.assertEqual(self.outcome(), "failed")
        self.assertIn("run/debug-dump.bin", ch.files_check(self.run_dir)["detail"])
        stray.unlink()
        (self.run_dir / rp.CANARY_FILE).unlink()
        self.assertEqual(self.outcome(), "failed")
        self.ok = {"status": "failed", "detail": "exit 3"}
        self.assertEqual(self.outcome(), "error")
        self.assertEqual(ch.other_check({})["status"], "failed")


class History(RunDirectory):
    """Operator commands and the aborted round, without a runtime."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(setattr, ch, "all_canaries", ch.all_canaries)
        sealed = [
            rp.Canary(f"sealed-packet:{n}", bytes([200 + n] * 32), frozenset({"recipient-1"}))
            for n in range(18)
        ]
        ch.all_canaries = lambda run: sealed
        self.sealed = sealed

    def status(self) -> str:
        return str(ch.history_check(self.run_dir, ["status"])["status"])

    def test_clean_history_passes(self) -> None:
        self.write("run/output/operator-status.1.stdout", {"release": {"model": 2}})
        self.assertEqual(self.status(), "passed")

    def test_a_printed_canary_or_coordinator_field_fails(self) -> None:
        output = self.run_dir / "run/output/operator-events.1.stderr"
        output.write_bytes(b"x" + self.sealed[3].secret.hex().encode())
        self.assertEqual(self.status(), "failed")
        output.unlink()
        self.assertEqual(self.status(), "passed")
        self.write("run/output/operator-status.1.stdout", {"release": {"weighted_sum": 7}})
        self.assertEqual(self.status(), "failed")

    def test_a_missing_second_round_or_a_failed_step_does_not_pass(self) -> None:
        self.assertEqual(ch.history_check(self.run_dir, [])["status"], "failed")
        self.assertEqual(ch.history_check(self.run_dir, "restore: exit 3")["status"], "error")
        del self.sealed[9:]
        self.assertEqual(self.status(), "failed")


class Redaction(unittest.TestCase):
    def test_a_finding_names_the_canary_and_not_its_value(self) -> None:
        findings = ch.scan_streams({"stderr": b"share=" + SECRET.hex().encode()}, [CANARY])
        self.assertEqual(findings, [{"canary": CANARY.name, "file": "<stderr>"}])
        self.assertEqual(ch.redaction_check({"findings": findings}, [CANARY])["status"], "passed")

    def test_a_value_in_any_encoding_is_refused(self) -> None:
        for form in CANARY.patterns():
            shown = {"detail": form.decode("latin-1")}
            if form == SECRET:  # Raw bytes cannot appear in JSON text unescaped.
                continue
            self.assertEqual(ch.redaction_check(shown, [CANARY])["status"], "failed", form)
        self.assertEqual(ch.redaction_check({}, [])["status"], "failed")


class Contract(unittest.TestCase):
    def test_v2_has_no_unsupported_check_and_no_publication_exception(self) -> None:
        contract = ch.load_contract()
        self.assertEqual(contract["version"], "canary-harness-v2")
        self.assertEqual(contract["unsupported_on_main"], {})
        self.assertEqual({k["id"] for k in contract["known_findings"]}, {"F3", "F2-demo-stdout"})
        published = {
            "artifact": "outbox-publication",
            "audience": "public",
            "file": "published/x.publication.json",
            "coordinator_view_fields_present": [
                "certificate.weighted_sum",
                "released.weighted_sum",
            ],
        }
        new, _ = ch.field_check([published], contract["known_findings"])
        self.assertEqual(new, [published])  # F1 is fixed, so its return is a new finding

    def test_a_result_is_checked_against_its_own_schema(self) -> None:
        result = fixture("result-incomplete.json")
        result["schema_version"] = ch.RESULT_VERSION
        with self.assertRaises(jsonschema.ValidationError):
            ch.validate(result)  # a v1 contract inside a v2 result
        result["contract"]["version"] = "canary-harness-v2"
        ch.validate(result)
        result["schema_version"] = "canary-harness-result-9.0.0"
        with self.assertRaisesRegex(ValueError, "unknown-result-version"):
            ch.validate(result)

    def test_v1_contract_is_self_consistent(self) -> None:
        contract = ch.load_contract(V1)
        ids = {c["id"] for c in contract["checks"]}
        self.assertLessEqual(set(contract["unsupported_on_main"]), ids)
        self.assertLessEqual({k["check"] for k in contract["known_findings"]}, ids)
        self.assertTrue(any("semantic" in x for x in contract["limitations"]))
        for item in contract["unsupported_on_main"].values():
            self.assertTrue(item["reason"] and item["request"].startswith("S03"))


if __name__ == "__main__":
    unittest.main()
