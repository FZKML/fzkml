"""Tests for scripts/measure_round_cost.py and the committed round-cost record (#236)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import measure_round_cost as cost  # noqa: E402

RECORD = ROOT / "evidence/round-cost-pilot-a1-v2.json"
DOC = ROOT / "docs/ROUND-COST.md"


def table(record: dict[str, Any]) -> str:
    """The per-role table in docs/ROUND-COST.md: median (min-max) over completed runs."""

    def cell(metric: dict[str, float] | None, scale: float, digits: int) -> str:
        if metric is None:
            return "n/a"
        low, mid, high = (metric[k] / scale for k in ("min", "median", "max"))
        return f"{mid:.{digits}f} ({low:.{digits}f}-{high:.{digits}f})"

    lines = [
        "| role | lifetime s | prove s | seal ms | receive ms | peak RSS MiB | socket KiB |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for role, metrics in record["summary"]["roles"].items():
        lines.append(
            f"| {role} | {cell(metrics.get('wall_seconds'), 1, 3)} "
            f"| {cell(metrics.get('prove_seconds'), 1, 3)} "
            f"| {cell(metrics.get('packet_seal_seconds'), 1e-3, 3)} "
            f"| {cell(metrics.get('packet_receive_seconds'), 1e-3, 3)} "
            f"| {cell(metrics.get('peak_rss_bytes'), 1 << 20, 1)} "
            f"| {cell(metrics.get('socket_bytes'), 1 << 10, 1)} |"
        )
    return "\n".join(lines)


def report() -> dict[str, Any]:
    return {
        "per_process": [
            {
                "role": "authority",
                "wall_seconds": 4.0,
                "peak_rss_kb": 100,
                "socket_bytes_sent": 10,
                "socket_bytes_received": 20,
            },
            {
                "role": "authority",
                "wall_seconds": 1.0,
                "peak_rss_kb": 300,
                "socket_bytes_sent": 1,
                "socket_bytes_received": 2,
            },
            {
                "role": "client-1",
                "wall_seconds": 2.0,
                "peak_rss_kb": 50,
                "socket_bytes_sent": 5,
                "socket_bytes_received": 6,
            },
        ],
        "phase_seconds": {
            "client-1:prove": 1.5,
            "client-1:packet-seal": 0.003,
            "authority:reserve-to-finish": 0.25,
        },
    }


def run(wall: float, prove: float) -> dict[str, Any]:
    sample = {
        "wall_seconds": 0.1,
        "user_seconds": 0.05,
        "system_seconds": 0.01,
        "peak_rss_bytes": 1000,
    }
    return {
        "status": "completed",
        "round_wall_seconds": wall,
        "roles": {"client-1": {"processes": 1, "wall_seconds": wall, "prove_seconds": prove}},
        "processes": [
            {"role": "client-1", "wall_seconds": wall, "peak_rss_bytes": 500},
            {"role": "recipient-1", "wall_seconds": wall + 1, "peak_rss_bytes": 400},
            {"role": "coordinator", "wall_seconds": 9.0, "peak_rss_bytes": 9000},
        ],
        "proofs": [{"role": "client-1", "pid": 1, "seconds": prove}],
        "verifier": {"samples": [sample]},
        "demo_process": dict(sample, wall_seconds=wall),
    }


class ChildMemory(unittest.TestCase):
    def test_peak_is_the_childs_own_and_not_the_harness(self) -> None:
        held = bytearray(b"x") * (200 << 20)
        code, small = cost.timed(["sleep", "0.05"])
        self.assertEqual(code, 0)
        self.assertGreater(small["peak_rss_bytes"], 0)
        self.assertLess(small["peak_rss_bytes"], 50 << 20)
        self.assertEqual(len(held), 200 << 20)
        _, large = cost.timed([sys.executable, "-c", "x = bytearray(b'x') * (60 << 20)"])
        self.assertGreater(large["peak_rss_bytes"], 60 << 20)
        self.assertEqual(cost.timed(["false"])[0], 1)


class ByRoleTest(unittest.TestCase):
    def test_sums_lifetimes_and_keeps_largest_process(self) -> None:
        roles = cost.by_role(report())
        self.assertEqual(roles["authority"]["processes"], 2)
        self.assertEqual(roles["authority"]["wall_seconds"], 5.0)
        self.assertEqual(roles["authority"]["peak_rss_bytes"], 300 * 1024)
        self.assertEqual(roles["authority"]["socket_bytes"], 33)
        self.assertEqual(roles["authority"]["reserve_to_finish_seconds"], 0.25)
        self.assertNotIn("finish_to_publish_seconds", roles["authority"])
        self.assertEqual(roles["client-1"]["prove_seconds"], 1.5)
        self.assertEqual(roles["client-1"]["packet_seal_seconds"], 0.003)
        self.assertNotIn("packet_receive_seconds", roles["client-1"])
        self.assertNotIn("prove_seconds", roles["authority"])


class SummaryTest(unittest.TestCase):
    def test_failed_attempts_are_kept_out_of_the_spread(self) -> None:
        runs = [
            run(3.0, 1.0),
            {"status": "failed", "reason": "demo exit code"},
            run(5.0, 2.0),
            run(4.0, 3.0),
        ]
        summary = cost.summarize(runs)
        self.assertEqual(summary["completed_runs"], 3)
        self.assertEqual(summary["round_wall_seconds"], {"min": 3.0, "median": 4.0, "max": 5.0})
        self.assertEqual(summary["roles"]["client-1"]["prove_seconds"]["median"], 2.0)
        self.assertNotIn("processes", summary["roles"]["client-1"])
        self.assertEqual(summary["roles"]["verifier"]["peak_rss_bytes"]["max"], 1000.0)
        rows = summary["readiness_rows"]
        self.assertEqual(set(rows), {"client", "recipient", "verifier", "proof_generation"})
        self.assertEqual(rows["client"]["wall_seconds"], 4.0)
        self.assertEqual(rows["recipient"]["wall_seconds"], 5.0)
        self.assertEqual(rows["proof_generation"]["wall_seconds"], 2.0)
        self.assertEqual(rows["proof_generation"]["peak_rss_bytes"], 500)
        self.assertEqual(rows["proof_generation"]["samples"], 3)

    def test_proofs_are_read_per_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            metrics = Path(tmp) / "run" / "metrics"
            metrics.mkdir(parents=True)
            for name, role, pid, phases in (
                ("client-2-7.json", "client-2", 7, {"prove": 0.5}),
                ("client-2-8.json", "client-2", 8, {"prove": 0.25}),
                ("client-1-9.json", "client-1", 9, {}),
                ("authority-1.json", "authority", 1, {"reserve-to-finish": 1.0}),
            ):
                (metrics / name).write_text(
                    json.dumps({"role": role, "pid": pid, "phase_seconds": phases})
                )
            found = cost.proofs(Path(tmp))
        self.assertEqual(
            found,
            [
                {"role": "client-2", "pid": 7, "seconds": 0.5},
                {"role": "client-2", "pid": 8, "seconds": 0.25},
            ],
        )

    def test_no_completed_run(self) -> None:
        self.assertEqual(cost.summarize([{"status": "failed"}]), {"completed_runs": 0, "roles": {}})

    def test_fewer_than_three_runs_is_refused(self) -> None:
        with self.assertRaises(SystemExit):
            cost.main(["--runs", "2"])


def sealing(seal: float, status: str = "completed") -> dict[str, Any]:
    return {
        "status": status,
        "seal_seconds": {"median": seal},
        "open_seconds": {"median": seal / 2},
    }


class SealOpenTest(unittest.TestCase):
    def test_reads_the_one_prefixed_line(self) -> None:
        line = cost.SEAL_OPEN_PREFIX + json.dumps({"frame_bytes": 115})
        self.assertEqual(
            cost.seal_open_line(f"noise\n{line}\ntest result: ok"), {"frame_bytes": 115}
        )
        for output in ("no line", f"{line}\n{line}"):
            with self.assertRaises(ValueError):
                cost.seal_open_line(output)

    def test_summary_is_the_spread_of_per_run_medians(self) -> None:
        runs = [sealing(3.0), sealing(9.0, "failed"), sealing(1.0), sealing(2.0)]
        summary = cost.seal_open_summary(runs)
        self.assertEqual(summary["completed_runs"], 3)
        self.assertEqual(summary["seal_seconds"], {"min": 1.0, "median": 2.0, "max": 3.0})
        self.assertEqual(summary["open_seconds"]["max"], 1.5)
        self.assertEqual(cost.seal_open_summary([]), {"completed_runs": 0})


class RecordTest(unittest.TestCase):
    """The committed record is what #236 accepts; keep it consistent with itself."""

    def setUp(self) -> None:
        self.record = json.loads(RECORD.read_text())

    def test_at_least_three_completed_runs_of_one_pinned_build(self) -> None:
        record = self.record
        done = [a for a in record["attempts"] if a["status"] == "completed"]
        self.assertGreaterEqual(len(done), 3)
        self.assertEqual(record["summary"]["completed_runs"], len(done))
        self.assertRegex(record["source_sha"], r"^[0-9a-f]{40}$")
        self.assertFalse(record["source_dirty"])
        for name in ("fzkml-run", "fzkml-verify"):
            self.assertRegex(record["binaries"][name], r"^sha256:[0-9a-f]{64}$")

    def test_every_role_and_the_verifier_are_measured(self) -> None:
        roles = self.record["summary"]["roles"]
        for role in (*cost.ROLES, "verifier"):
            self.assertIn(role, roles)
        for client in ("client-1", "client-2", "client-3"):
            self.assertIn("prove_seconds", roles[client])
        rows = self.record["summary"]["readiness_rows"]
        for name in ("client", "recipient", "verifier", "proof_generation"):
            self.assertGreaterEqual(rows[name]["samples"], 3, name)
            self.assertGreater(rows[name]["wall_seconds"], 0, name)

    def test_packet_phases_are_measured(self) -> None:
        roles = self.record["summary"]["roles"]
        for client in ("client-1", "client-2", "client-3"):
            self.assertIn("packet_seal_seconds", roles[client])
        for recipient in ("recipient-1", "recipient-2", "recipient-3"):
            self.assertIn("packet_receive_seconds", roles[recipient])
        self.assertNotIn("client:packet-seal", self.record["unavailable_phases"])

    def test_seal_open_runs_are_recorded(self) -> None:
        sealing = self.record["seal_open"]
        self.assertEqual(sealing["command"], " ".join(cost.SEAL_OPEN_COMMAND))
        self.assertEqual(sealing["summary"], cost.seal_open_summary(sealing["runs"]))
        self.assertGreaterEqual(sealing["summary"]["completed_runs"], 3)
        for run in sealing["runs"]:
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["packets"], 9)
            self.assertEqual(run["frame_bytes"], 115)
            for key in ("seal_seconds", "open_seconds"):
                self.assertEqual(run[key]["samples"], 9 * run["repeats_per_packet"])
                self.assertLessEqual(run[key]["min"], run[key]["median"])

    def test_summary_recomputes_from_attempts(self) -> None:
        self.assertEqual(cost.summarize(self.record["attempts"]), self.record["summary"])

    def test_host_versions_and_unavailable_phases_are_stated(self) -> None:
        record = self.record
        for key in ("cpu_model", "logical_cpus", "memory_bytes", "kernel", "rustc", "python"):
            self.assertTrue(record["host"][key], key)
        self.assertEqual(record["unavailable_phases"], cost.UNAVAILABLE)
        self.assertTrue(record["limitations"])

    def test_doc_table_matches_record(self) -> None:
        self.assertIn(table(self.record), DOC.read_text())

    def test_harness_digest_names_the_measured_source(self) -> None:
        blob = subprocess.run(
            [
                "git",
                "-C",
                str(ROOT),
                "show",
                f"{self.record['source_sha']}:scripts/measure_round_cost.py",
            ],
            capture_output=True,
            check=False,
        )
        if blob.returncode != 0:
            self.skipTest("measured source commit not in this clone")
        self.assertEqual(
            self.record["harness"], "sha256:" + hashlib.sha256(blob.stdout).hexdigest()
        )

    def test_record_holds_no_ledger_or_receipt_content(self) -> None:
        for attempt in self.record["attempts"]:
            retained = attempt.get("retained_locally", {})
            for item in retained.values():
                self.assertEqual(set(item), {"path", "sha256", "bytes"})
                self.assertTrue(item["path"].startswith("<work>/"))


if __name__ == "__main__":
    unittest.main()
