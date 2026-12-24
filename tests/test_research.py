import json
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_research import check_report, input_digest, report, validate  # noqa: E402
from research_fixtures import canonical_bytes, default_entities, generate, split  # noqa: E402


class FixtureTests(unittest.TestCase):
    def test_stable_public_bytes_and_seed_separation(self) -> None:
        expected = (ROOT / "assets/public/synthetic-cross-silo-v1.json").read_bytes()
        self.assertEqual(canonical_bytes(generate()), expected)
        self.assertNotEqual(canonical_bytes(generate(0)), canonical_bytes(generate(1)))

    def test_entity_time_and_duplicate_separation(self) -> None:
        data = generate()
        parts = split(data["records"], *default_entities())
        self.assertEqual([len(parts[k]) for k in ("train", "evaluation", "excluded")], [32, 16, 52])
        self.assertTrue(
            all(r["event_time"] <= 4 and r["label_available_at"] <= 4 for r in parts["train"])
        )
        self.assertTrue(all(r["event_time"] > 4 for r in parts["evaluation"]))
        for field in ("entity_id", "duplicate_group"):
            self.assertFalse(
                {r[field] for r in parts["train"]} & {r[field] for r in parts["evaluation"]}
            )
        self.assertEqual(
            len(parts["train"]) + len(parts["evaluation"]) + len(parts["excluded"]),
            len(data["records"]),
        )

    def test_future_label_never_enters_training(self) -> None:
        rows = generate()["records"]
        target = next(
            r for r in rows if r["entity_id"] == "synthetic:s0-e1" and r["event_time"] == 2
        )
        target["label_available_at"] = 9
        parts = split(rows, *default_entities())
        self.assertNotIn(target["record_id"], {r["record_id"] for r in parts["train"]})

    def test_entity_overlap_fails(self) -> None:
        train, evaluation = default_entities()
        with self.assertRaisesRegex(ValueError, "entity policy overlaps"):
            split(generate()["records"], train, evaluation | train)

    def test_conflicting_duplicate_payload_fails(self) -> None:
        rows = generate()["records"]
        duplicate = next(r for r in rows if r["record_id"].endswith("v0-b"))
        duplicate["target"] += 1
        with self.assertRaisesRegex(ValueError, "duplicate-group"):
            split(rows, *default_entities())

    def test_duplicate_id_and_bad_seed_fail(self) -> None:
        rows = generate()["records"]
        with self.assertRaisesRegex(ValueError, "duplicate record ID"):
            split(rows + [rows[0]], *default_entities())
        for seed in (-1, 2**32, True):
            with self.assertRaises(ValueError):
                generate(seed)


class ResearchMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for directory in (
            "docs/research",
            "claims",
            "specs",
            "experiments/m0",
            "assets/public",
            "tests",
        ):
            shutil.copytree(ROOT / directory, self.root / directory)
        # The versioned evidence manifest now also covers S03 contracts. Include
        # its actual public inputs before applying metadata mutations below.
        manifest = json.loads((ROOT / "docs/research/evidence-manifest.json").read_text())
        for artifact in manifest["artifacts"]:
            target = self.root / artifact["path"]
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / artifact["path"], target)

    def mutate(self, path: str, change: Callable[[Any], object]) -> None:
        file = self.root / path
        value = json.loads(file.read_text())
        change(value)
        file.write_text(json.dumps(value))

    def test_coverage_and_evidence_are_not_confused(self) -> None:
        result = validate(self.root)
        self.assertEqual((result["chapters"], result["exercises"]), (80, 48))
        self.assertEqual(
            result["claims"], len(json.loads((ROOT / "claims/registry.json").read_text())["claims"])
        )
        for name in (
            "empirical_evidence",
            "externally_reviewed",
            "formal_artifacts_with_declared_assumptions",
        ):
            self.assertEqual(result[name], 0)

    def test_checked_in_coverage_report_matches_generator(self) -> None:
        # OS-22 (#210): the committed report is exactly what the generator writes.
        check_report(ROOT, validate(ROOT))

    def test_one_count_changed_in_report_is_rejected(self) -> None:
        summary = validate(self.root)
        path = self.root / "docs/research/coverage-report.md"
        path.write_text(report(summary, input_digest(self.root), "uncommitted", "2026-12-04"))
        check_report(self.root, summary)
        text = path.read_text()
        path.write_text(text.replace("| claims | 23 |", "| claims | 24 |"))
        with self.assertRaisesRegex(ValueError, "claims: report 24, generator 23"):
            check_report(self.root, summary)
        path.write_text(text.replace("| claims | 23 |\n", ""))
        with self.assertRaisesRegex(ValueError, "claims: report missing"):
            check_report(self.root, summary)

    def test_report_input_change_without_regeneration_is_rejected(self) -> None:
        summary = validate(self.root)
        path = self.root / "docs/research/coverage-report.md"
        path.write_text(report(summary, input_digest(self.root), "uncommitted", "2026-12-04"))
        registry = self.root / "claims/registry.json"
        registry.write_text(registry.read_text() + "\n")
        # Counts are unchanged, but the bound input content is not.
        with self.assertRaisesRegex(ValueError, "Input digest"):
            check_report(self.root, summary)

    def test_report_header_names_input_revision(self) -> None:
        text = (ROOT / "docs/research/coverage-report.md").read_text()
        self.assertRegex(text, r"Input revision: `([a-f0-9]{40}|uncommitted)`\.")
        self.assertRegex(text, r"Generated on: \d{4}-\d{2}-\d{2}\.")
        self.assertIn(f"Input digest: `{input_digest(ROOT)}`.", text)
        summary = validate(self.root)
        path = self.root / "docs/research/coverage-report.md"
        stripped = report(summary, input_digest(self.root), "uncommitted", "2026-12-04")
        path.write_text(stripped.replace("Input revision: `uncommitted`.\n", ""))
        with self.assertRaisesRegex(ValueError, "input revision"):
            check_report(self.root, summary)

    def test_every_step_the_argument_leaves_unproved_has_an_obligation(self) -> None:
        # #23: the final paragraph of the argument names the steps that need later theorems.
        text = " ".join((ROOT / "specs/m0/security-v0.1.md").read_text().split())
        sentence = text[text.index("Adaptive corruption,") :].split("require later")[0]
        ledger = json.loads((ROOT / "docs/research/security-obligations.json").read_text())
        ids = {item["id"] for item in ledger["obligations"]}
        steps = {
            "Adaptive corruption": "M0-ADAPTIVE",
            "simulation extraction under concurrency": "M0-EXTRACTION",
            "recursive depth": "M0-RECURSION",
            "refresh/erasures": "M0-REFRESH",
            "aggregation witness availability": "M0-AGGREGATE",
            "full observer-transcript privacy": "M0-DP",
        }
        named = [step.strip() for step in sentence.replace(" and ", ", ").split(",")]
        self.assertEqual({step for step in named if step}, set(steps))
        self.assertLessEqual(set(steps.values()), ids)

    def test_assurance_statement_is_bound_to_registry_and_specifications(self) -> None:
        statement = self.root / "docs/assurance.md"
        original = statement.read_text()
        validate(self.root)
        manifest = self.root / "docs/research/evidence-manifest.json"
        manifest.unlink()  # The checksum guard would otherwise report first.
        for old, new, code in [
            ("| implementation test | tested |", "| implementation test | proved |", "registry"),
            ("`61fc98b1", "`71fc98b1", "another specification version"),
        ]:
            with self.subTest(new=new):
                self.assertIn(old, original)
                statement.write_text(original.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, code):
                    validate(self.root)

    def test_first_release_set_is_proposed_until_a_maintainer_confirms_it(self) -> None:
        path = "claims/first-release-v1.json"
        record = json.loads((ROOT / path).read_text())
        registry = json.loads((ROOT / "claims/registry.json").read_text())
        self.assertEqual(record["claims"], [claim["id"] for claim in registry["claims"]])
        self.mutate(path, lambda value: value.update(status="confirmed"))
        with self.assertRaisesRegex(ValueError, "recorded maintainer confirmation"):
            validate(self.root)

    def test_missing_chapter_is_not_covered(self) -> None:
        self.mutate("docs/research/coverage.json", lambda d: d["items"].pop(0))
        with self.assertRaisesRegex(ValueError, "chapter coverage"):
            validate(self.root)

    def test_dangling_claim_fails(self) -> None:
        self.mutate(
            "docs/research/coverage.json", lambda d: d["items"][0]["claim_ids"].append("unknown")
        )
        with self.assertRaisesRegex(ValueError, "dangling coverage claim"):
            validate(self.root)

    def test_wrong_source_version_fails(self) -> None:
        self.mutate("docs/research/coverage.json", lambda d: d.update(source_version="other"))
        with self.assertRaisesRegex(ValueError, "source version mismatch"):
            validate(self.root)

    def test_unimplemented_status_cannot_be_promoted(self) -> None:
        self.mutate("claims/registry.json", lambda d: d["claims"][0].update(status="tested"))
        with self.assertRaisesRegex(ValueError, "unimplemented claim promoted"):
            validate(self.root)

    def test_unit_test_is_not_formal_proof(self) -> None:
        def promote(d: Any) -> None:
            eid = d["claims"][0]["evidence_ids"][0]
            d["evidence"][0]["kind"] = "unit-test"
            d["claims"][0]["formal_proof"]["artifact_ids"] = [eid]

        self.mutate("claims/registry.json", promote)
        with self.assertRaisesRegex(ValueError, "wrong special evidence kind"):
            validate(self.root)

    def test_equation_payload_cannot_be_invented(self) -> None:
        self.mutate(
            "docs/research/source-index.json",
            lambda d: d["equations"][0].update(source_review="verified"),
        )
        with self.assertRaisesRegex(ValueError, "authorized inspected artifact"):
            validate(self.root)

    def test_missing_assurance_cell_fails(self) -> None:
        self.mutate(
            "experiments/m0/capabilities.json",
            lambda d: d["families"][0]["assurance_modes"].pop("inference-proof"),
        )
        with self.assertRaisesRegex(ValueError, "assurance mode gap"):
            validate(self.root)


if __name__ == "__main__":
    unittest.main()
