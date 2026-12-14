"""#101 retained-set membership, model removal boundary and cached-copy lifecycle.

Exercises `specifications.data_outcomes.reference.removal` and `check_lifecycle` on main,
which have no test on main (the S03 tests in PR #128/#139 landed on a session branch).
Public synthetic rows only; exact fractions; no erasure or proof claim.
"""

from __future__ import annotations

import copy
import unittest
from fractions import Fraction as F
from typing import Any

from specifications.data_outcomes.reference import (
    Row,
    check_lifecycle,
    digest,
    removal,
    solve,
    statistics,
)

ROWS = (
    Row("a", (F(1), F(0)), F(1)),
    Row("b", (F(0), F(1)), F(2)),
    Row("c", (F(1), F(1)), F(3)),
)
ALL = {"a", "b", "c"}


def predictions(rows: tuple[Row, ...], model: tuple[F, F]) -> tuple[F, ...]:
    return tuple(r.x[0] * model[0] + r.x[1] * model[1] for r in rows)


class RetainedSetMembership(unittest.TestCase):
    def test_retained_set_is_complement_and_commitment_binds_it(self) -> None:
        result = removal(ROWS, {"c"}, ALL, F(1))
        self.assertEqual(result["retained"], ("a", "b"))
        expected = digest([(r.identity, [str(v) for v in r.x], str(r.y)) for r in ROWS[:2]])
        self.assertEqual(result["dataset_commitment"], expected)
        full = digest([(r.identity, [str(v) for v in r.x], str(r.y)) for r in ROWS])
        self.assertNotEqual(result["dataset_commitment"], full)

    def test_unauthorized_or_unknown_ids_are_refused(self) -> None:
        for remove, authorized in (({"c"}, {"a", "b"}), ({"z"}, ALL | {"z"}), ({"c"}, ALL | {"z"})):
            with self.subTest(remove=remove, authorized=authorized):
                with self.assertRaisesRegex(ValueError, "unauthorized-retained-set"):
                    removal(ROWS, remove, authorized, F(1))


class ModelRemovalBoundary(unittest.TestCase):
    def test_new_model_equals_retraining_not_the_stale_model(self) -> None:
        result = removal(ROWS, {"c"}, ALL, F(1))
        retrained = solve(*statistics(ROWS[:2], F(1)))
        self.assertEqual(result["old"], (F(7, 8), F(11, 8)))
        self.assertEqual(result["new"], retrained)
        self.assertEqual(result["new"], (F(1, 2), F(1)))
        self.assertNotEqual(result["new"], result["old"])
        base = predictions(ROWS[:2], retrained)
        stale = predictions(ROWS[:2], result["old"])

        def mse(p: tuple[F, ...]) -> F:
            return sum(((x - y) ** 2 for x, y in zip(p, base, strict=True)), F(0)) / 2

        self.assertEqual(mse(predictions(ROWS[:2], result["new"])), 0)
        self.assertEqual(mse(stale), F(9, 64))
        self.assertEqual(result["parameter_change_squared"], F(9, 32))
        self.assertEqual(result["old_candidate_residual_bound_squared"], F(9, 8))
        self.assertEqual(result["new_residual_squared"], 0)

    def test_empty_and_total_removal_boundaries(self) -> None:
        none = removal(ROWS, set(), ALL, F(1))
        self.assertEqual(none["new"], none["old"])
        self.assertEqual(none["parameter_change_squared"], 0)
        everything = removal(ROWS, set(ALL), ALL, F(1))
        # Only the fixed regularizer remains: lambda*I with zero right-hand side.
        self.assertEqual(everything["matrix"], ((F(1), F(0)), (F(0), F(1))))
        self.assertEqual(everything["new"], (F(0), F(0)))
        self.assertEqual(everything["retained"], ())


TRUSTED: dict[str, Any] = {
    "parent_model": "synthetic-parent",
    "expected_retained_model": "synthetic-retained",
    "known_artifacts": ["source", "downstream-cache", "checkpoint"],
    "prior_releases": ["synthetic-release-0"],
    "privacy_spent_before": "1/4",
}
RECORD: dict[str, Any] = {
    "claim_scope": "current-model-and-known-inventory-only",
    "parent_model": "synthetic-parent",
    "new_model": "synthetic-retained",
    "known_artifacts": ["source", "downstream-cache", "checkpoint"],
    "artifact_actions": {
        "source": "removed",
        "downstream-cache": "quarantined-not-erased",
        "checkpoint": "removed",
    },
    "prior_releases": ["synthetic-release-0"],
    "retained_release_history": ["synthetic-release-0"],
    "privacy_spent_after": "1/4",
    "unobserved_copy_status": "unknown",
    "certificate_kind": "transparent-reference-not-cryptographic-proof",
}


class CachedDownstreamCopy(unittest.TestCase):
    def test_declared_cache_action_is_accepted(self) -> None:
        check_lifecycle(copy.deepcopy(RECORD), TRUSTED)

    def test_omitted_cache_is_refused_even_when_record_is_self_consistent(self) -> None:
        bad = copy.deepcopy(RECORD)
        bad["known_artifacts"].remove("downstream-cache")
        del bad["artifact_actions"]["downstream-cache"]
        with self.assertRaisesRegex(ValueError, "omitted-known-artifact"):
            check_lifecycle(bad, TRUSTED)

    def test_stale_model_erasure_overclaim_and_refund_are_refused(self) -> None:
        for field, value, reason in (
            ("new_model", "synthetic-parent", "old-or-unbound-model"),
            ("claim_scope", "all-copies-erased", "full-erasure-unsupported"),
            ("unobserved_copy_status", "erased", "unobserved-copy-or-proof-overclaim"),
            ("privacy_spent_after", "0", "disclosure-history-or-accounting-refund"),
        ):
            with self.subTest(field=field):
                bad = copy.deepcopy(RECORD)
                bad[field] = value
                with self.assertRaisesRegex(ValueError, reason):
                    check_lifecycle(bad, TRUSTED)
        bad = copy.deepcopy(RECORD)
        bad["artifact_actions"]["downstream-cache"] = "purged-somehow"
        with self.assertRaisesRegex(ValueError, "unknown-lifecycle-action"):
            check_lifecycle(bad, TRUSTED)


if __name__ == "__main__":
    unittest.main()
