"""Candidate Context/State v3 model and its synthetic vector (#193). NOT ACTIVATED.

The Rust side reads the same vector in `aggregation/context_v3_tests.rs`.
"""

from __future__ import annotations

import copy
import json
import unittest
from typing import Any

from python.fzkml_math import context_v3 as v3
from python.fzkml_math import state_v2 as v2
from python.fzkml_math import state_v3 as s02

CODES = {
    c["code"]
    for c in json.loads((v2.ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))[
        "codes"
    ]
}


class ContextStateV3Tests(unittest.TestCase):
    vector: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.vector = json.loads(v3.VECTOR_PATH.read_text(encoding="utf-8"))

    def context(self, name: str) -> dict[str, Any]:
        rows: dict[str, dict[str, Any]] = {
            row["name"]: row["context"] for row in self.vector["contexts"]
        }
        return copy.deepcopy(rows[name])

    def test_checked_in_vector_is_reproduced(self) -> None:
        self.assertEqual(v3.VECTOR_PATH.read_text(encoding="utf-8"), v3.render())

    def test_context_is_s02s_context_plus_the_correction_field(self) -> None:
        """S02's golden contexts with `corrects: null` added are this candidate's bytes."""
        path = v2.ROOT / "tests/vectors/synthetic/data-binding-v3-candidate.json"
        for row in json.loads(path.read_text(encoding="utf-8"))["contexts"]:
            value = json.loads(row["encoded"])
            ours = {k: value.get(k) for k in v3.CONTEXT_FIELDS}
            ours_without = {k: v for k, v in ours.items() if k != "corrects"}
            self.assertIsNone(ours["corrects"])
            self.assertEqual(s02.encode_context(ours_without), row["encoded"])
            self.assertEqual(v2.compact(ours_without).decode(), row["encoded"])

    def test_a_correction_may_follow_a_skipped_round(self) -> None:
        context = self.context("correcting-after-skip")
        self.assertEqual(context["supersedes"], context["parent_release"])
        self.assertNotEqual(context["supersedes"], context["corrects"])
        v3.context_id(context, v3.PROFILE)
        context["corrects"] = context["supersedes"]
        with self.assertRaisesRegex(ValueError, "supersedes-lineage-mismatch"):
            v3.context_id(context, v3.PROFILE)

    def test_zero_snapshot_after_a_skipped_genesis_round_is_accepted(self) -> None:
        context = self.context("after-skipped-genesis-round")
        self.assertEqual(context["parent"]["sequence"], 1)
        self.assertEqual(context["parent"]["snapshot"], v3.ZERO)
        v3.context_id(context, v3.PROFILE)
        context["parent"] |= {"sequence": 0, "snapshot": [9] * 32}
        with self.assertRaisesRegex(ValueError, "data-binding-mismatch"):
            s02.state_id(context["parent"])

    def test_every_field_is_substituted_and_changes_the_identity_or_is_refused(self) -> None:
        rows = self.vector["substitutions"]
        expected = {f for f in v3.CONTEXT_FIELDS if f != "parent"}
        expected |= {f"parent.{f}" for f in v3.STATE_FIELDS}
        self.assertEqual({row["path"] for row in rows}, expected)
        ids = [row["id"] for row in rows if "id" in row]
        ids += [row["context_id"] for row in self.vector["contexts"]]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertLessEqual({row["code"] for row in rows if "code" in row}, CODES)

    def test_v2_and_v3_objects_are_refused_across_versions(self) -> None:
        state = v2.state(8)
        with self.assertRaisesRegex(ValueError, "unsupported-complete-state"):
            s02.state_id(state)
        genesis = self.context("genesis")
        with self.assertRaisesRegex(ValueError, "unsupported-complete-state"):
            v2.state_id(genesis["parent"])
        with self.assertRaisesRegex(ValueError, "unsupported-aggregation-model"):
            v2.context_id(genesis)
        # The same fields under the other version number are refused as well.
        with self.assertRaisesRegex(ValueError, "unsupported-complete-state"):
            v2.state_id(genesis["parent"] | {"version": 2})
        with self.assertRaisesRegex(ValueError, "unsupported-complete-state"):
            s02.state_id(state | {"version": 3})

    def test_roster_root_changes_with_scope_order_weight_and_commitment(self) -> None:
        context = self.context("second")
        commitments = next(
            row["commitments"] for row in self.vector["contexts"] if row["name"] == "second"
        )
        root = v3.roster_root(context, commitments)
        self.assertEqual(list(root), context["client_snapshot_root"])
        changed = [
            v3.roster_root(context | {"round": 2}, commitments),
            v3.roster_root(context | {"session": [9] * 32}, commitments),
            v3.roster_root(context | {"issuer": [9] * 32}, commitments),
            v3.roster_root(context | {"weights": [2, 1, 1]}, commitments),
            v3.roster_root(context, [commitments[1], commitments[0], commitments[2]]),
            v3.roster_root(context, [*commitments[:2], "00" * 32]),
        ]
        self.assertEqual(len({root, *changed}), 7)


if __name__ == "__main__":
    unittest.main()
