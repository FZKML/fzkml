"""The assumption map must notice a changed runtime, record, test or profile (#55-#57, #59)."""

from __future__ import annotations

import copy
import json
import unittest
from typing import Any

from python.fzkml_math import assumption_map as am

DURABLE = "crates/fzkml-core/src/aggregation/durable.rs"


class AssumptionMap(unittest.TestCase):
    def setUp(self) -> None:
        self.document = am.load()

    def row(self, name: str) -> dict[str, Any]:
        return next(r for r in am.obligations(self.document) if r["id"] == name)

    def with_change(self, path: str, old: str, new: str) -> list[str]:
        """The problems reported when one source file is different."""
        self.assertIn(old, am.read(path))

        def read(name: str) -> str:
            text = am.read(name)
            return text.replace(old, new) if name == path else text

        return am.problems(self.document, read)

    def test_the_map_agrees_with_the_repository(self) -> None:
        self.assertEqual(am.problems(self.document), [])
        result = am.check()
        self.assertEqual(result["dp_mode"], "unsupported")
        self.assertEqual(sum(result["obligations"].values()), len(am.obligations(self.document)))

    def test_every_recorded_assumption_must_be_mapped(self) -> None:
        self.row("proof-soundness")["covers"].clear()
        self.assertEqual(
            am.problems(self.document), ["assumption-not-mapped: sensitivity:/assumptions/4"]
        )
        path = self.document["records"]["accounting"]
        record = json.loads(am.read(path))
        record["accounting_rules"].append("a new rule")
        self.document = am.load()
        found = am.problems(
            self.document, lambda p: json.dumps(record) if p == path else am.read(p)
        )
        self.assertEqual(found, ["assumption-not-mapped: accounting:/accounting_rules/6"])

    def test_a_removed_runtime_check_is_noticed(self) -> None:
        for path, line, name in (
            ("crates/fzkml-core/src/aggregation/crypto.rs", '"local-input-range"', "record-range"),
            (DURABLE, '"entity-contribution-quota"', "one-contribution-per-entity"),
            (DURABLE, "encoded_sum <= 160 *", "clean-sum-does-not-wrap"),
        ):
            self.assertEqual(
                self.with_change(path, line, "gone"), [f"{name}: runtime-line-not-found"]
            )

    def test_a_comment_is_not_enforcement(self) -> None:
        line = "encoded_sum <= 160 * u64::from(denominator),"
        self.assertEqual(
            self.with_change(DURABLE, "        " + line, "        // " + line),
            ["clean-sum-does-not-wrap: runtime-line-not-found"],
        )

    def test_a_removed_or_weakened_test_is_noticed(self) -> None:
        path = "crates/fzkml-core/src/aggregation/durable_tests.rs"
        name = "fn redelivery_adds_no_new_accounted_event()"
        self.assertEqual(
            self.with_change(path, name, "fn renamed()"), ["identical-redelivery: test-not-found"]
        )
        self.row("identical-redelivery")["tests"][0]["asserts"] = "not in the body"
        self.assertEqual(
            am.problems(self.document), ["identical-redelivery: test-does-not-assert-it"]
        )

    def test_a_new_noise_source_needs_a_new_map(self) -> None:
        found = self.with_change(DURABLE, "fn decode_sum(", "fn add_noise() {}\nfn decode_sum(")
        self.assertEqual(
            found,
            [
                f"{name}: feature-now-present"
                for name in (
                    "honest-entropy-source",
                    "independent-noise-shares",
                    "discrete-laplace-sampler",
                    "noisy-sum-modulus",
                    "one-honest-noise-share",
                )
            ],
        )

    def test_a_removed_contradiction_is_noticed(self) -> None:
        self.assertEqual(
            self.with_change(DURABLE, '"released-model-outside-parent-range"', '"clamped"'),
            ["abort-does-not-read-clean-data: contradicts-line-not-found"],
        )

    def test_deleting_observations_is_noticed(self) -> None:
        self.assertEqual(
            self.with_change(DURABLE, "DELETE FROM rejections", "DELETE FROM observations"),
            ["abort-keeps-its-record: feature-now-present"],
        )

    def test_a_changed_profile_value_is_noticed(self) -> None:
        path = "specs/profiles/pilot-a1.json"
        self.assertEqual(
            self.with_change(
                path, '"max_colluding_recipients": 1', '"max_colluding_recipients": 2'
            ),
            ["at-most-one-colluding-recipient: profile-value-differs"],
        )

    def test_evidence_must_fit_the_status(self) -> None:
        self.row("sum-sensitivity-200")["status"] = am.VERIFIED
        self.row("cohort-bound-to-the-round")["tests"] = []
        self.row("record-range")["runtime"][0]["file"] = (
            "crates/fzkml-core/src/aggregation/durable_tests.rs"
        )
        self.row("proof-soundness")["status"] = "proved"
        self.assertEqual(
            am.problems(self.document),
            [
                "record-range: runtime-evidence-is-a-test",
                "proof-soundness: unknown-status",
                "sum-sensitivity-200: evidence-missing",
                "sum-sensitivity-200: evidence-of-another-status",
                "cohort-bound-to-the-round: evidence-missing",
            ],
        )

    def test_dp_stays_unsupported_while_anything_is_open(self) -> None:
        profile: dict[str, Any] = {"privacy": {"DP": "unsupported"}}
        am.require_dp_unsupported(self.document, profile)
        admitted = {"privacy": {"DP": "discrete-laplace"}}
        for name in am.open_obligations(self.document):
            document = copy.deepcopy(self.document)
            for row in am.obligations(document):
                if row["id"] != name:
                    row["status"] = am.VERIFIED
            with self.assertRaisesRegex(ValueError, f"dp-mode-with-open-obligations: {name}$"):
                am.require_dp_unsupported(document, admitted)

    def test_the_document_lists_every_obligation_with_its_status(self) -> None:
        text = am.read("specs/privacy/assumption-map-pilot-a1-v1.md")
        for row in am.obligations(self.document):
            self.assertIn(f"| `{row['id']}` | {row['status']} |", text)
        self.assertEqual(text.count("| `"), len(am.obligations(self.document)))


if __name__ == "__main__":
    unittest.main()
