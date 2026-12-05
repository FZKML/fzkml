"""FZK-R026 (#54): sensitivity of the released pilot-a1 integer function.

The table digests were printed by the Rust functions on `main` `ffebb22`
(`aggregation::local_update` and `round_even`, temporary probe test, not committed).
Reference calculation; independent mathematical review is pending.
"""

from __future__ import annotations

import copy
import unittest
from itertools import product
from typing import Any

from python.fzkml_math import pilot_sensitivity as ps
from python.fzkml_math.arithmetic import rounded

RUST_LOCAL_UPDATE_TABLE = "98bbcf9b7b733e0e4314fe144a8bd50ee42c41a9b5f1dbdc4be8b2299abf8fcf"
RUST_ROUND_EVEN_TABLE = "cb7dcdf2880e60d323203ec7122988bc02d38b727d5787f39888aaa5ac8c2f6c"
DEMO = ((16, 16), (-8, -16), (24, 8))


def record_for(w: int, update: int) -> tuple[int, int]:
    """Some valid record producing `update` at parent w."""
    for x, y in product(range(-32, 33), repeat=2):
        if ps.local_update(w, x, y) == update:
            return x, y
    raise AssertionError("unreachable update")


class RustAgreement(unittest.TestCase):
    def test_full_tables_match_rust(self) -> None:
        self.assertEqual(ps.table_digest(), RUST_LOCAL_UPDATE_TABLE)
        self.assertEqual(ps.rne_digest(), RUST_ROUND_EVEN_TABLE)
        function = ps.load_record()["released_function"]
        self.assertEqual(function["local_update_table_sha256"], RUST_LOCAL_UPDATE_TABLE)
        self.assertEqual(function["round_even_table_sha256"], RUST_ROUND_EVEN_TABLE)

    def test_demo_round_matches_rust_demo(self) -> None:
        # crates/fzkml-core/src/aggregation/demo.rs asserts model 9, sum 36, denominator 4.
        self.assertEqual(
            ps.release("v1-main", 8, (1, 2, 1), DEMO),
            {"weighted_sum": 36, "denominator": 4, "model": 9, "status": "released"},
        )
        self.assertEqual([ps.local_update(8, x, y) for x, y in DEMO], [10, 10, 6])

    def test_integer_rne_equals_exact_rational_rounding(self) -> None:
        # python/fzkml_math/arithmetic.py rounds the exact Fraction (ported reference).
        for d in range(1, 17):
            for n in range(-80 * d, 80 * d + 1):
                self.assertEqual(ps.rne(n, d), rounded(n, d), (n, d))

    def test_refusals(self) -> None:
        for args in ((33, 0, 0), (0, -33, 0), (0, 0, 40)):
            with self.assertRaisesRegex(ValueError, "local-input-range"):
                ps.local_update(*args)
        with self.assertRaisesRegex(ValueError, "unsupported-aggregation-model"):
            ps.decode((1, 5, 1), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, "unsupported-aggregation-model"):
            ps.decode((1, 1, 1), (0, 0, 81))


class ExactSensitivity(unittest.TestCase):
    rows: dict[tuple[int, tuple[int, ...]], dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = {
            (w, c): ps.sensitivity(w, c)
            for w in range(-32, 33)
            for c in product(range(1, 5), repeat=3)
        }

    def test_brute_force_without_monotonicity(self) -> None:
        # Every update of the replaced client, every update of the others; no extremes assumed.
        for w, weights in ((8, (1, 2, 1)), (0, (3, 1, 2)), (-32, (1, 1, 4)), (31, (2, 2, 1))):
            updates = ps.reachable(w)
            best_sum = best_model = 0
            for i in range(3):
                for rest in product(updates, repeat=2):
                    sums, models = [], []
                    for u in updates:
                        row = list(rest)
                        row.insert(i, u)
                        total, _, model = ps.decode(weights, tuple(row))
                        sums.append(total)
                        models.append(model)
                    best_sum = max(best_sum, max(sums) - min(sums))
                    best_model = max(best_model, max(models) - min(models))
            exact = self.rows[(w, weights)]
            self.assertEqual(
                (exact["weighted_sum"], exact["model"]), (best_sum, best_model), (w, weights)
            )

    def test_bounds_order_exact_lattice_declared(self) -> None:
        for (w, weights), row in self.rows.items():
            self.assertLessEqual(row["model"], row["model_lattice_bound"], (w, weights))
            self.assertLessEqual(
                row["model_lattice_bound"], row["declared_cap_bound"], (w, weights)
            )
            self.assertLessEqual(row["weighted_sum"], 4 * 160)

    def test_maximum_is_attained_by_concrete_records(self) -> None:
        for w, weights in ((8, (1, 2, 1)), (-32, (1, 1, 4))):
            row = self.rows[(w, weights)]
            i, rest = row["witness"]["client"], row["witness"]["rest"]
            updates = ps.reachable(w)
            others = [c for j, c in enumerate(weights) if j != i]
            a, b = next(
                (a, b) for a in updates for b in updates if others[0] * a + others[1] * b == rest
            )
            outputs = []
            for u in (updates[0], updates[-1]):
                ups = [a, b]
                ups.insert(i, u)
                records = tuple(record_for(w, v) for v in ups)
                outputs.append(ps.release("v1-main", w, weights, records))
            self.assertEqual(abs(outputs[1]["model"] - outputs[0]["model"]), row["model"])

    def test_add_remove_is_not_an_adjacency_of_this_function(self) -> None:
        with self.assertRaisesRegex(ValueError, "fixed-roster-no-add-remove"):
            ps.sensitivity(8, (1, 2, 1), "add-remove-zero-slot")

    def test_record_matches_recomputation(self) -> None:
        record = ps.load_record()
        self.assertEqual(record["results"], ps.summary())
        demo = {k: v for k, v in ps.sensitivity(8, (1, 2, 1)).items() if k != "witness"}
        self.assertEqual(record["demo_round"]["sensitivity"], demo)
        self.assertEqual(record["results"]["max_weighted_sum_sensitivity"]["weighted_sum"], 200)
        self.assertEqual(record["results"]["declared_cap_weighted_sum_bound"], 640)


class V2AbortIsDataDependent(unittest.TestCase):
    def test_neighbouring_records_split_release_and_abort(self) -> None:
        split = ps.abort_splits(-32, (1, 1, 1))
        assert split is not None
        updates = ps.reachable(-32)
        a, b = next((a, b) for a in updates for b in updates if a + b == split["rest"])
        outcomes = []
        for u in (updates[0], updates[-1]):
            records = tuple(record_for(-32, v) for v in (u, a, b))
            outcomes.append(ps.release("v2-pr244", -32, (1, 1, 1), records)["status"])
            self.assertEqual(ps.release("v1-main", -32, (1, 1, 1), records)["status"], "released")
        self.assertEqual(sorted(outcomes), ["aborted-out-of-range", "released"])

    def test_v2_released_sensitivity_brute_force(self) -> None:
        for w, weights in ((-32, (1, 1, 4)), (31, (2, 2, 1)), (0, (1, 2, 1))):
            updates = ps.reachable(w)
            best = 0
            for i in range(3):
                for rest in product(updates, repeat=2):
                    models = []
                    for u in updates:
                        row = list(rest)
                        row.insert(i, u)
                        model = ps.decode(weights, tuple(row))[2]
                        if -32 <= model <= 32:
                            models.append(model)
                    if models:
                        best = max(best, max(models) - min(models))
            self.assertEqual(ps.released_model_sensitivity_v2(w, weights), best, (w, weights))

    def test_no_split_away_from_the_range_edge(self) -> None:
        for w in range(-30, 31):
            for weights in product(range(1, 5), repeat=3):
                self.assertIsNone(ps.abort_splits(w, weights), (w, weights))


class ExtensionRule(unittest.TestCase):
    def test_changed_released_function_needs_its_own_record(self) -> None:
        record = ps.load_record()
        ps.require_compatible(record, copy.deepcopy(record["released_function"]))
        for key, value in (
            ("local_steps", 2),
            ("join", "three-organization"),
            ("compression", "top-k"),
            ("momentum", [0]),
            ("record_range", [-64, 64]),
            ("weight_range", [1, 8]),
        ):
            changed = dict(record["released_function"], **{key: value})
            with self.assertRaisesRegex(ValueError, f"sensitivity-extension-required: {key}"):
                ps.require_compatible(record, changed)
        extra = dict(record["released_function"], robust_estimator="median")
        with self.assertRaisesRegex(ValueError, "robust_estimator"):
            ps.require_compatible(record, extra)


if __name__ == "__main__":
    unittest.main()
