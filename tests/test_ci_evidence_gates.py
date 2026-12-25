"""Adversarial coverage for the bounded CI evidence comparison and release gates."""

from __future__ import annotations

import copy
import json
import unittest
from typing import Any

from fzkml_ci.benchmark import compare
from fzkml_ci.evidence_gates import (
    FIXTURE,
    Lineage,
    benchmark_row,
    complete_arm,
    manuscript_coverage,
    matched_benchmark,
    numeric_trace,
    release_gate,
    render_portal,
    strength_gate,
)
from fzkml_ci.validate import ROOT, Invalid, load


class EvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = load(FIXTURE)

    def test_pairing_retains_timeout_or_missing_attempt(self) -> None:
        config = self.fixture["benchmark"]
        left = benchmark_row(config, 0)
        right = benchmark_row(config, 1)
        self.assertEqual(matched_benchmark(left, right, config["schedule"])["status"], "diagnostic")
        missing = copy.deepcopy(right)
        missing["repetitions"].pop()
        self.assertEqual(
            matched_benchmark(left, missing, config["schedule"])["status"], "inconclusive"
        )
        right["repetitions"][2]["timeout"] = True
        decision = matched_benchmark(left, right, config["schedule"])
        self.assertEqual(decision["status"], "inconclusive")
        self.assertNotIn("distributions", decision)

    def test_scope_and_setup_amortization_cannot_be_compared(self) -> None:
        config = self.fixture["benchmark"]
        left = benchmark_row(config, 0)
        right = benchmark_row(config, 1)
        right["scenario"]["statement"] = "different"
        self.assertEqual(matched_benchmark(left, right, config["schedule"])["status"], "unmatched")
        right = benchmark_row(config, 1)
        right["benchmark"]["setup_amortization"] = "100 repetitions"
        self.assertEqual(matched_benchmark(left, right, config["schedule"])["status"], "unmatched")

    def test_warm_versus_cold_and_exclusion_ledger(self) -> None:
        # #42/#116: warm-ups are part of the declared policy, excluded attempts must be
        # declared, and a retried attempt leaves the raw ledger incomplete.
        config = self.fixture["benchmark"]
        schedule = config["schedule"]
        left, right = benchmark_row(config, 0), benchmark_row(config, 1)
        decision = matched_benchmark(left, right, schedule)
        self.assertEqual([len(d["raw_seconds"]) for d in decision["distributions"]], [3, 3])
        right["benchmark"]["warmups"] = 0
        right["repetitions"][0]["excluded"] = False
        self.assertEqual(
            matched_benchmark(left, right, schedule),
            {"status": "unmatched", "reason": "unmatched-benchmark-policy"},
        )
        right = benchmark_row(config, 1)
        right["repetitions"][1]["excluded"] = True
        self.assertEqual(
            matched_benchmark(left, right, schedule),
            {"status": "inconclusive", "reason": "undeclared-exclusion"},
        )
        right = benchmark_row(config, 1)
        right["repetitions"][1]["attempt"] = 2
        self.assertEqual(
            matched_benchmark(left, right, schedule),
            {"status": "inconclusive", "reason": "raw-attempt-ledger-incomplete"},
        )

    def test_placeholder_hardware_values_are_unrecorded(self) -> None:
        config = self.fixture["benchmark"]
        for value in ["unknown", "any", "UNKNOWN"]:
            left, right = benchmark_row(config, 0), benchmark_row(config, 1)
            for row in (left, right):
                row["provenance"]["hardware"]["cpu"] = value
            with self.subTest(cpu=value):
                self.assertEqual(
                    matched_benchmark(left, right, config["schedule"]),
                    {"status": "unmatched", "reason": "unmatched-hardware-unrecorded"},
                )

    def test_unrecorded_hardware_on_both_sides_is_unmatched(self) -> None:
        config = self.fixture["benchmark"]
        left = benchmark_row(config, 0)
        right = benchmark_row(config, 1)
        for row in (left, right):
            row["provenance"]["hardware"].update(cpu="not-run", memory_bytes=0, os="not-run")
        decision = matched_benchmark(left, right, config["schedule"])
        self.assertEqual(
            decision, {"status": "unmatched", "reason": "unmatched-hardware-unrecorded"}
        )

    def test_direct_comparison_refuses_survivor_only_timing(self) -> None:
        config = self.fixture["benchmark"]
        left = benchmark_row(config, 0)
        for change in (
            dict(status="failed", quality="not-measured", measurements=[]),
            dict(status="failed", timeout=True, quality="not-measured", measurements=[]),
        ):
            right = benchmark_row(config, 1)
            right["repetitions"][-1].update(change)
            with self.assertRaisesRegex(Invalid, "benchmark-censored-repetitions"):
                compare(left, right)

    def test_schema_invalid_row_is_never_paired(self) -> None:
        config = self.fixture["benchmark"]
        left = benchmark_row(config, 0)
        right = benchmark_row(config, 1)
        right["repetitions"][-1].update(
            status="failed", timeout=True, quality="not-measured", measurements=[]
        )
        self.assertEqual(
            matched_benchmark(left, right, config["schedule"]),
            {"status": "inconclusive", "reason": "failed-or-censored-attempt"},
        )
        right["repetitions"][-1]["quality"] = "unknown"
        self.assertEqual(
            matched_benchmark(left, right, config["schedule"]),
            {"status": "inconclusive", "reason": "result-schema-invalid"},
        )

    def test_invalid_lineage_does_not_change_tip(self) -> None:
        config = self.fixture["lineage"]
        stream = Lineage(config)
        first, second = config["events"]
        stream.apply(first)
        state = stream.state()
        tip = stream.release("one", stream.tip, state)
        with self.assertRaisesRegex(Invalid, "duplicate-or-full-event"):
            stream.apply(first)
        with self.assertRaisesRegex(Invalid, "declared-unit-shift"):
            stream.apply(dict(second, unit="kWh"))
        with self.assertRaisesRegex(Invalid, "already-released-state"):
            stream.release("two", tip, stream.state())
        self.assertEqual((stream.tip, stream.state()), (tip, state))

    def test_memorization_and_unlicensed_checkpoint_are_rejected(self) -> None:
        config = self.fixture["release"]
        release_gate(config, {"Apache-2.0"})
        with self.assertRaisesRegex(Invalid, "synthetic-canary"):
            release_gate(dict(config, candidate=config["canary"].upper()), {"Apache-2.0"})
        config["assets"][1]["license"] = "unknown"
        with self.assertRaisesRegex(Invalid, "unknown-asset-license"):
            release_gate(config, {"Apache-2.0"})

    def test_seed_replay_and_selection_failures(self) -> None:
        config = self.fixture["outcomes"]
        self.assertEqual(numeric_trace(17, config), numeric_trace(17, config))
        self.assertNotEqual(numeric_trace(17, config, True), numeric_trace(17, config))
        seeds = config["seeds"]
        for missing in ("timed-out", "skipped", "canceled", "unsupported"):
            attempts = [{"seed": seed, "status": "completed"} for seed in seeds]
            attempts[-1]["status"] = missing
            self.assertEqual(complete_arm(attempts, seeds), "inconclusive")
            self.assertEqual(complete_arm(attempts[:-1], seeds), "inconclusive")

    def test_theorem_needs_bound_formal_evidence_and_portal_escapes_markup(self) -> None:
        claim = {
            "kind": "cryptographic-security",
            "status": "tested",
            "evidence_class": "unit-test",
            "formal_proof": {"artifact_ids": ["example"]},
        }
        with self.assertRaisesRegex(Invalid, "theorem-without-formal-evidence"):
            strength_gate(claim, [{"kind": "unit-test", "evidence_id": "example"}])
        page = render_portal(
            [
                {
                    "id": "FZK-EXAMPLE",
                    "status": "planned",
                    "class": "specification",
                    "statement": "<script>fixture</script>",
                    "sources": [],
                    "evidence": [
                        {"availability": "unavailable", "execution": {"outcome": "failed"}},
                    ],
                    "limitations": [],
                    "required_reviews": [],
                }
            ],
            "abc",
            [],
        )
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("unavailable", page)
        self.assertIn("failed", page)

    def test_portal_links_every_chapter_and_exercise_without_promoting_it(self) -> None:
        index = json.loads((ROOT / "docs/research/coverage.json").read_text())
        registry = json.loads((ROOT / "claims/registry.json").read_text())
        claims = {claim["id"] for claim in registry["claims"]}
        version = index["source_version"]
        rows = manuscript_coverage(index, version, claims)
        self.assertEqual(128, len(rows))
        page = render_portal([], "abc", [], rows)
        for item in index["items"]:
            self.assertIn(f"<td>{item['kind']} {item['number']}</td>", page)
        pending = sum(item["extraction_status"] == "pending-extraction" for item in index["items"])
        self.assertEqual(pending, page.count("<td>pending-extraction</td>"))
        self.assertIn("does not say that a chapter was reviewed or proved", page)
        # The pinned historical claim report renders without coverage and must not change.
        plain = render_portal([], "abc", [])
        self.assertIn("</ul><h2>Manuscript claim coverage</h2>", plain)
        self.assertNotIn("Chapter and exercise", plain)

        def changed(**values: object) -> dict[str, Any]:
            first = dict(index["items"][0], **values)
            return dict(index, items=[first, *index["items"][1:]])

        for value, code in (
            (dict(index, items=index["items"][1:]), "coverage-items"),
            (dict(index, items=[*index["items"], index["items"][0]]), "coverage-items"),
            (dict(index, source_version="other"), "coverage-source-version"),
            (changed(extraction_status="proved"), "coverage-status"),
            (changed(claim_ids=["FZK-UNKNOWN"]), "coverage-unknown-claim"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                manuscript_coverage(value, version, claims)


if __name__ == "__main__":
    unittest.main()
