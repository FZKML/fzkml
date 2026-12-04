"""OS-33 (#220): model registry identifiers and promotion records, offline."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_promotion import PromotionError, admit_manifest, digest, main, validate  # noqa: E402

OTHER_RELEASE = "b2" * 32
SYNTHETIC_RELEASE = "a1" * 32
PILOT_RELEASE = "d5a5325675a0aa60502e020ba06cb4ca3e517eb6cf706b98d046a5ad6e7fd5fe"
EVIDENCE = "experiments/s03_paired_cell/cell-v1.json"
CANDIDATE = "s03-paired-cell-148.json"
REJECTED = "rejected: utility-below-declared-threshold"


class PromotionTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.specs = Path(temp.name) / "specs"
        self.promotions = Path(temp.name) / "promotions"
        shutil.copytree(ROOT / "specs/models", self.specs)
        shutil.copytree(ROOT / "promotions", self.promotions)
        self.evidence = Path(temp.name) / EVIDENCE
        self.evidence.parent.mkdir(parents=True)
        shutil.copy2(ROOT / EVIDENCE, self.evidence)

    def read(self, path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, path: Path, value: Any) -> None:
        path.write_text(json.dumps(value), encoding="utf-8")

    def log(self) -> list[dict[str, Any]]:
        text = (self.promotions / "promotion-log-v1.jsonl").read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line]

    def save_log(self, entries: list[dict[str, Any]]) -> None:
        (self.promotions / "promotion-log-v1.jsonl").write_text(
            "".join(json.dumps(e, sort_keys=True) + "\n" for e in entries), encoding="utf-8"
        )

    def check(self) -> dict[str, Any]:
        return validate(self.specs, self.promotions)

    def add_second_release(self, status: str = "released") -> dict[str, Any]:
        index = self.read(self.promotions / "releases-v1.json")
        index["releases"].append(
            {
                "release_id": OTHER_RELEASE,
                "model_id": "pilot-a1-scalar",
                "model_version": "1",
                "status": status,
                "round_started_at": "2026-12-05T10:00:00Z",
                "model": 10,
            }
        )
        self.write(self.promotions / "releases-v1.json", index)
        utility = {
            "version": 1,
            "synthetic": True,
            "release_id": OTHER_RELEASE,
            "metric": "held-out-squared-error",
            "value": "1/8",
        }
        self.write(self.promotions / "utility/round-2.json", utility)
        # A candidate is checked as the next entry, so appending another entry retires it.
        (self.promotions / "candidates" / CANDIDATE).unlink()
        first, last = self.log()[0], self.log()[-1]
        second = dict(
            first,
            sequence=last["sequence"] + 1,
            previous_entry_digest=digest(last),
            release_id=OTHER_RELEASE,
            utility_result="utility/round-2.json",
            utility_result_digest=digest(utility),
            supersedes=last["release_id"],
            recorded_at="2026-12-05T11:00:00Z",
        )
        return second

    def candidate(self) -> dict[str, Any]:
        return dict(self.read(self.promotions / "candidates" / CANDIDATE))

    def redigest_candidate(self, kind: str, value: dict[str, Any]) -> None:
        """Rewrite the candidate's utility or threshold file and its recorded digest."""
        entry = self.candidate()
        self.write(self.promotions / entry[kind], value)
        entry[kind + "_digest"] = digest(value)
        self.write(self.promotions / "candidates" / CANDIDATE, entry)

    def test_checked_in_synthetic_promotion_validates(self) -> None:
        result = validate(ROOT / "specs/models", ROOT / "promotions")
        self.assertEqual(result["promotions"], 1)
        self.assertEqual(result["promoted_release"], SYNTHETIC_RELEASE)
        self.assertEqual(result["candidates"], {CANDIDATE: REJECTED})
        self.assertEqual(main([str(ROOT / "specs/models"), str(ROOT / "promotions")]), 0)

    def test_registry_rejects_unregistered_optimizer_id(self) -> None:
        registry = self.read(self.specs / "model-registry-v1.json")
        registry["models"][0]["optimizer"] = "adam-v1"
        self.write(self.specs / "model-registry-v1.json", registry)
        with self.assertRaisesRegex(PromotionError, "unregistered-optimizer-id: adam-v1"):
            self.check()

    def test_initialization_digest_matches_declared_initial_state(self) -> None:
        state = self.read(self.specs / "initial-state-pilot-a1.json")
        state["model"] = 9
        self.write(self.specs / "initial-state-pilot-a1.json", state)
        with self.assertRaisesRegex(PromotionError, "initialization-digest-differs"):
            self.check()

    def test_manifest_with_unregistered_model_version_refused_at_start(self) -> None:
        registry = self.read(self.specs / "model-registry-v1.json")
        model = registry["models"][0]
        manifest = {
            "model_id": model["model_id"],
            "model_version": model["version"],
            "optimizer": model["optimizer"],
            "initialization_digest": model["initialization_digest"],
        }
        admit_manifest(manifest, registry, self.specs)
        for field, value, code in [
            ("model_version", "2", "manifest-unregistered-model-version"),
            ("optimizer", "adam-v1", "manifest-optimizer-differs"),
            ("initialization_digest", "sha256:" + "0" * 64, "manifest-initialization-digest"),
        ]:
            with self.subTest(field=field):
                with self.assertRaisesRegex(PromotionError, code):
                    admit_manifest(dict(manifest, **{field: value}), registry, self.specs)

    def test_evaluation_registry_is_checked_and_disjoint(self) -> None:
        self.assertEqual(self.check()["evaluation_models"], 1)
        path = self.specs / "evaluation-models-v1.json"
        evaluation = self.read(path)
        evaluation["models"][0]["initialization_digest"] = "sha256:" + "0" * 64
        self.write(path, evaluation)
        with self.assertRaisesRegex(PromotionError, "initialization-digest-differs"):
            self.check()
        registry = self.read(self.specs / "model-registry-v1.json")
        duplicate = dict(
            evaluation, optimizers=registry["optimizers"], models=[registry["models"][0]]
        )
        self.write(path, duplicate)
        with self.assertRaisesRegex(PromotionError, "registry-duplicate-model-version"):
            self.check()
        evaluation = json.loads((ROOT / "specs/models/evaluation-models-v1.json").read_text())
        evaluation["models"][0]["optimizer"] = "adam-v1"
        self.write(path, evaluation)
        with self.assertRaisesRegex(PromotionError, "unregistered-optimizer-id: adam-v1"):
            self.check()

    def test_evaluation_model_is_not_admitted_by_the_run_manifest(self) -> None:
        registry = self.read(self.specs / "model-registry-v1.json")
        model = self.read(self.specs / "evaluation-models-v1.json")["models"][0]
        manifest = {
            "model_id": model["model_id"],
            "model_version": model["version"],
            "optimizer": model["optimizer"],
            "initialization_digest": model["initialization_digest"],
        }
        with self.assertRaisesRegex(PromotionError, "manifest-unregistered-model-version"):
            admit_manifest(manifest, registry, self.specs)

    def test_measured_candidate_points_at_the_148_result(self) -> None:
        measured = self.candidate()
        first = self.log()[-1]
        self.assertEqual(
            (measured["release_id"], measured["supersedes"], measured["sequence"]),
            (PILOT_RELEASE, first["release_id"], first["sequence"] + 1),
        )
        self.assertEqual(measured["previous_entry_digest"], digest(first))
        utility = self.read(self.promotions / measured["utility_result"])
        evidence = self.read(self.evidence)
        self.assertEqual(utility["evidence"]["path"], EVIDENCE)
        self.assertEqual(utility["evidence"]["result_digest"], digest(evidence["result"]))
        self.assertEqual(utility["value"], evidence["result"]["utility"]["value"])
        self.assertEqual(
            float(Fraction(utility["value"])), evidence["result"]["arms"]["F"]["future_mean_mse"]
        )
        threshold = self.read(self.promotions / measured["threshold"])
        self.assertIs(threshold["placeholder"], False)
        self.assertEqual(threshold["bound"], "1/20")  # preregistration-v0.1: MSE <= 0.05
        self.assertLess(threshold["declared_at"], evidence["run"]["started_at"])

    def test_measured_candidate_rejected_under_preregistered_threshold(self) -> None:
        self.assertEqual(self.check()["candidates"], {CANDIDATE: REJECTED})
        self.assertEqual(self.check()["promoted_release"], SYNTHETIC_RELEASE)
        threshold = self.read(self.promotions / self.candidate()["threshold"])
        self.redigest_candidate("threshold", dict(threshold, bound="1/2"))
        self.assertEqual(self.check()["candidates"], {CANDIDATE: "promotable"})

    def test_measured_utility_must_match_its_evidence(self) -> None:
        utility_path = self.promotions / self.candidate()["utility_result"]
        utility = self.read(utility_path)
        self.redigest_candidate("utility_result", dict(utility, value="1/4"))
        with self.assertRaisesRegex(PromotionError, "utility-differs-from-evidence"):
            self.check()
        self.redigest_candidate("utility_result", utility)
        self.check()
        evidence = self.read(self.evidence)
        evidence["result"]["utility"]["value"] = "1/4"
        self.write(self.evidence, evidence)
        with self.assertRaisesRegex(PromotionError, "utility-evidence-digest-differs"):
            self.check()
        self.evidence.unlink()
        with self.assertRaisesRegex(PromotionError, "utility-evidence-missing"):
            self.check()

    def test_candidate_integrity_failure_is_an_error_not_a_verdict(self) -> None:
        threshold = self.read(self.promotions / self.candidate()["threshold"])
        started = self.read(self.evidence)["run"]["started_at"]
        self.redigest_candidate("threshold", dict(threshold, declared_at=started))
        with self.assertRaisesRegex(PromotionError, "threshold-not-declared-before-run"):
            self.check()
        path = self.promotions / "candidates" / CANDIDATE
        self.write(path, dict(self.read(ROOT / "promotions/candidates" / CANDIDATE), sequence=5))
        code = f"candidate {CANDIDATE}: promotion-log-sequence"
        with self.assertRaisesRegex(PromotionError, code):
            self.check()

    def test_promotion_without_utility_record_rejected(self) -> None:
        (self.promotions / "utility/synthetic-round-1.json").unlink()
        with self.assertRaisesRegex(PromotionError, "without-utility-record"):
            self.check()

    def test_promotion_threshold_edited_after_run_rejected(self) -> None:
        path = self.promotions / "thresholds/synthetic-round-1.json"
        threshold = self.read(path)
        threshold["bound"] = "1/3"
        self.write(path, threshold)
        with self.assertRaisesRegex(PromotionError, "threshold-edited-after-run"):
            self.check()

    def test_threshold_declared_after_round_start_rejected(self) -> None:
        path = self.promotions / "thresholds/synthetic-round-1.json"
        threshold = self.read(path)
        threshold["declared_at"] = "2026-12-04T10:30:00Z"
        self.write(path, threshold)
        entries = self.log()
        entries[0]["threshold_digest"] = digest(threshold)
        self.save_log(entries)
        with self.assertRaisesRegex(PromotionError, "threshold-not-declared-before-run"):
            self.check()

    def test_utility_below_threshold_rejected(self) -> None:
        path = self.promotions / "utility/synthetic-round-1.json"
        utility = self.read(path)
        utility["value"] = "3/4"
        self.write(path, utility)
        entries = self.log()
        entries[0]["utility_result_digest"] = digest(utility)
        self.save_log(entries)
        with self.assertRaisesRegex(PromotionError, "utility-below-declared-threshold"):
            self.check()

    def test_promotion_of_aborted_round_rejected(self) -> None:
        second = self.add_second_release(status="aborted")
        self.save_log([*self.log(), second])
        with self.assertRaisesRegex(PromotionError, "promotion-of-aborted-round-rejected"):
            self.check()

    def test_later_promotion_supersedes_and_keeps_earlier_record(self) -> None:
        first = self.log()[0]
        second = self.add_second_release()
        self.save_log([first, second])
        result = self.check()
        self.assertEqual((result["promotions"], result["promoted_release"]), (2, OTHER_RELEASE))
        self.save_log([second])  # earlier entry dropped: log is not append-only
        with self.assertRaisesRegex(PromotionError, "promotion-log-sequence"):
            self.check()
        tampered = dict(first, approver="someone else")
        self.save_log([tampered, second])
        with self.assertRaisesRegex(PromotionError, "not-append-only"):
            self.check()

    def test_rollback_to_earlier_release_rejected(self) -> None:
        first = self.log()[0]
        second = self.add_second_release()
        rollback = dict(
            first,
            sequence=2,
            previous_entry_digest=digest(second),
            supersedes=OTHER_RELEASE,
            recorded_at="2026-12-06T11:00:00Z",
        )
        self.save_log([first, second, rollback])
        with self.assertRaisesRegex(PromotionError, "promotion-rollback-rejected"):
            self.check()

    def test_promotion_log_reread_after_restart_yields_same_promoted_release(self) -> None:
        second = self.add_second_release()
        self.save_log([*self.log(), second])
        first_read = self.check()
        second_read = validate(Path(str(self.specs)), Path(str(self.promotions)))
        self.assertEqual(first_read, second_read)
        self.assertEqual(second_read["promoted_release"], OTHER_RELEASE)

    def test_cli_exit_codes(self) -> None:
        (self.promotions / "utility/synthetic-round-1.json").unlink()
        self.assertEqual(main([str(self.specs), str(self.promotions)]), 1)
        self.assertEqual(main([str(self.specs), str(self.promotions / "absent")]), 2)


if __name__ == "__main__":
    unittest.main()
