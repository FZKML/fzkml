"""The pipeline analysis reproduces from raw rows and refuses drift (#63, #84)."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from measure_round_cost import sha256_file  # noqa: E402

from experiments.s05_pipeline import ledger  # noqa: E402
from experiments.s05_pipeline.run import (  # noqa: E402
    CLIENTS,
    HERE,
    RECIPIENTS,
    SEALED_FRAME_BYTES,
    UNAVAILABLE,
    analyze,
    compare,
    sample,
)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record: dict[str, Any] = json.loads((HERE / "observed-v1.json").read_bytes())
        self.baseline = json.loads((HERE / "baseline-v1.json").read_bytes())

    def test_retained_analysis_reproduces_from_raw_rows(self) -> None:
        self.assertEqual(analyze(self.record["raw"]), self.record["analysis"])
        compare(self.baseline, self.record["analysis"])
        self.assertFalse(self.record["source_dirty"] or self.record["approved"])
        self.assertEqual(self.record["unavailable"], UNAVAILABLE)

    def test_key_loading_costs_more_than_proving_in_every_clean_round(self) -> None:
        for row in self.record["raw"]["clean"]:
            phases = row["phase_seconds"]
            load = sum(v for k, v in phases.items() if k.endswith(":load-parameters"))
            prove = sum(v for k, v in phases.items() if k.endswith(":prove"))
            self.assertGreater(load, 3 * prove)

    def test_calculated_ciphertext_is_never_reported_as_measured_traffic(self) -> None:
        traffic = self.record["analysis"]["communication"]
        self.assertEqual(
            traffic["calculated_sealed_packet_bytes"], CLIENTS * RECIPIENTS * SEALED_FRAME_BYTES
        )
        measured = [row["socket_bytes"] for row in self.record["raw"]["clean"]]
        self.assertEqual(traffic["measured_socket_bytes"]["max"], max(measured))
        self.assertGreater(min(measured), traffic["calculated_sealed_packet_bytes"])

    def test_failures_and_timeouts_stay_in_the_counts(self) -> None:
        raw = copy.deepcopy(self.record["raw"])
        raw["deadlines"][-1]["runs"][0]["outcome"] = "failed"
        changed = analyze(raw)
        self.assertEqual(changed["deadlines"][-1]["failed"], 1)
        self.assertEqual(
            changed["outcomes"]["failed"], self.record["analysis"]["outcomes"]["failed"] + 1
        )
        raw = copy.deepcopy(self.record["raw"])
        raw["clean"][0]["outcome"] = "timed-out"
        with self.assertRaisesRegex(ValueError, "clean-round"):
            analyze(raw)
        raw = copy.deepcopy(self.record["raw"])
        raw["crashed"][0]["authority_exit"] = None
        with self.assertRaisesRegex(ValueError, "crash-recovery"):
            analyze(raw)

    def test_size_drift_is_refused_and_time_is_only_advice(self) -> None:
        changed = copy.deepcopy(self.record["analysis"])
        changed["phases"]["prove"]["median"] *= 100
        self.assertGreater(compare(self.baseline, changed)["prove"], 99)
        for name in self.baseline["sizes"]:
            group, key = name.split("/")
            changed = copy.deepcopy(self.record["analysis"])
            value = changed[group][key]
            if isinstance(value, dict):
                value["median"] *= 1.06
            else:
                changed[group][key] = value * 1.06
            with self.subTest(name), self.assertRaisesRegex(ValueError, "size-drift"):
                compare(self.baseline, changed)

    def test_deadline_and_failure_are_recorded_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for name, body, deadline, outcome in (
                ("slow", "sleep 30", 0.2, "timed-out"),
                ("broken", "exit 1", 20.0, "failed"),
                ("silent", "exit 0", 20.0, "failed"),
            ):
                tool = Path(directory) / name
                tool.write_text(f"#!/bin/sh\n{body}\n")
                tool.chmod(0o700)
                row = sample({"run": tool, "verify": tool}, deadline)
                with self.subTest(name):
                    self.assertEqual(row["outcome"], outcome)
                    self.assertNotIn("phase_seconds", row)

    def test_ledger_counts_every_cost_once_and_explains_every_gap(self) -> None:
        record = json.loads((HERE / "cost-ledger-v1.json").read_bytes())
        runs, steps, result = ledger.load(), record["operator_steps"], record["ledger"]
        ledger.check(result, runs, steps)
        self.assertFalse(record["source_dirty"] or record["approved"])
        self.assertEqual(
            record["inputs"], {p: sha256_file(ledger.ROOT / p) for p in record["inputs"]}
        )
        gaps = [n for n, s in result["stages"].items() if s["basis"] == "not measured"]
        self.assertEqual(gaps, ["conversion"])

        def refuse(reason: str, change: Any) -> None:
            bad = copy.deepcopy(result)
            change(bad)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                ledger.check(bad, runs, steps)

        stages = "stages"
        refuse("counted-twice", lambda r: r["total_counts"].append("proof_generation"))
        refuse("unknown-parent", lambda r: r[stages]["publication"].update(within="nothing"))
        refuse(
            "unexplained-gap",
            lambda r: r[stages]["proof_generation"].update(wall_seconds=None, proof_bytes=None),
        )
        refuse("child-exceeds", lambda r: r[stages]["key_generation"].update(cpu_seconds=1e9))
        refuse("differs", lambda r: r["failures"].update({"timed-out": 0}))
        refuse(
            "differs",
            lambda r: r[stages]["conversion"].update(basis="fresh process", wall_seconds=0.0),
        )

    def test_receipt_verifier_peak_is_its_own(self) -> None:
        # The harness itself needs more than 15 MiB, which an inherited reading would show.
        for row in self.record["raw"]["clean"]:
            for reading in row["verifier"]:
                self.assertLess(reading["peak_rss_bytes"], 10 * 2**20)


if __name__ == "__main__":
    unittest.main()
