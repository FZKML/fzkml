"""FZK-R026 (#54): sensitivity of the released pilot-a1 integer function.

`crates/fzkml-core/tests/sensitivity_tables.rs` checks the same table digests against the
Rust functions `aggregation::local_update` and `round_even`. The table of `decode_sum` is
checked in `aggregation/durable_tests.rs`, and complete rounds in `tests/aggregate_decoding.rs`.
Reference calculation; independent mathematical review is pending.
"""

from __future__ import annotations

import copy
import unittest
from collections import Counter
from fractions import Fraction
from itertools import product
from typing import Any
from unittest.mock import patch

from fzkml_protocol.geometric import Geometric, tuple_centered
from python.fzkml_math import pilot_sensitivity as ps
from python.fzkml_math.arithmetic import rounded
from python.fzkml_math.distributions import cyclic_geometric, hockey_stick

RUST_LOCAL_UPDATE_TABLE = "98bbcf9b7b733e0e4314fe144a8bd50ee42c41a9b5f1dbdc4be8b2299abf8fcf"
RUST_ROUND_EVEN_TABLE = "cb7dcdf2880e60d323203ec7122988bc02d38b727d5787f39888aaa5ac8c2f6c"
RUST_DECODE_TABLE = "ed41f37c9c7d5fb1641ed8b48d06a7694a936f330161d0c91fbcf929078af552"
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
        self.assertEqual(ps.decode_digest(), RUST_DECODE_TABLE)
        self.assertEqual(function["decode_table_sha256"], RUST_DECODE_TABLE)

    def test_offset_decoding_is_the_weighted_sum(self) -> None:
        for weights in product(range(1, 5), repeat=3):
            for updates in product((-80, -34, -1, 0, 17, 80), repeat=3):
                encoded = sum(c * (u + 80) for c, u in zip(weights, updates, strict=True))
                self.assertEqual(ps.decode_encoded(weights, encoded), ps.decode(weights, updates))
        for outside in (-1, 641):
            with self.assertRaisesRegex(ValueError, "aggregate-range-overflow"):
                ps.decode_encoded((1, 2, 1), outside)

    def test_runtime_rounds_reach_the_bound(self) -> None:
        # The Rust test runs these rounds with real proofs and compares the same fields.
        record = ps.load_record()
        rounds = record["runtime_rounds"]
        for row in rounds:
            records = tuple((x, y) for x, y in row["records"])
            result = ps.release("v2-pr244", row["parent"], tuple(row["weights"]), records)
            self.assertEqual({k: row[k] for k in result}, result, row["name"])
        for a, b, clients in ((0, 1, [2]), (2, 3, [2])):
            pairs = zip(rounds[a]["records"], rounds[b]["records"], strict=True)
            self.assertEqual([i for i, (p, q) in enumerate(pairs) if p != q], clients)
        largest = record["results"]
        self.assertEqual(
            rounds[1]["weighted_sum"] - rounds[0]["weighted_sum"],
            largest["max_weighted_sum_sensitivity"]["weighted_sum"],
        )
        self.assertEqual(
            rounds[1]["model"] - rounds[0]["model"],
            largest["max_model_sensitivity_v2_both_released"]["model"],
        )
        self.assertEqual([r["status"] for r in rounds[2:]], ["released", "aborted-out-of-range"])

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


class PilotFoldedMechanism(unittest.TestCase):
    """#55: the fixed-cohort pilot model with one separately noised public output.

    Canonne, Kamath and Steinke (2020), Supplement Lemma 29 and Definition 28:
    https://proceedings.neurips.cc/paper/2020/file/b53b3a3d6ab90ce0268229151c9bde11-Supplemental.pdf#page=27
    With adjacency replacing one of three fixed client records and public w=8 and
    weights (1,2,1), the total RNE model query has integer sensitivity 16. Independent
    discrete Laplace noise at scale 1/ln(2) gives epsilon=16*ln(2), delta=0 before
    folding. Centering modulo 5 is deterministic post-processing. Exact geometric
    residues with weights (16,8,4,2,1) are the folds of geometric draws on the
    nonnegative integers. Subtracting two independent residues yields folded,
    rather than tail-truncated, two-sided noise.

    The observer receives one centered residue. The theorem requires independent
    exact draws and no accompanying data-dependent clean output, release gate,
    retries or timing disclosure. The real pilot publisher has no noise step.
    """

    def test_exhaustive_public_draws_match_the_exact_law_on_the_pilot_query(self) -> None:
        mechanism = Geometric(1, 2, 5)
        self.assertEqual(mechanism.weights(), (16, 8, 4, 2, 1))
        self.assertEqual(ps.sensitivity(8, (1, 2, 1))["model"], 16)
        self.assertIsNone(ps.abort_splits(8, (1, 2, 1)))
        neighbour = (DEMO[0], (0, 0), DEMO[2])
        models = [ps.release("v2-pr244", 8, (1, 2, 1), data)["model"] for data in (DEMO, neighbour)]
        self.assertEqual(models, [9, 8])

        conformance: Counter[int] = Counter()
        for first, second in product(range(31), repeat=2):
            with patch(
                "fzkml_protocol.geometric.secrets.randbelow", side_effect=(first, second)
            ) as source:
                conformance[mechanism.sample()] += 1
            self.assertEqual([call.args for call in source.call_args_list], [(31,), (31,)])
        matched = {r: Fraction(mass, 31**2) for r, mass in conformance.items()}
        reference = cyclic_geometric(1, 2, 5)
        self.assertEqual(matched, reference)
        self.assertEqual(matched, dict(enumerate(mechanism.pmf())))

        def shifted(model: int) -> dict[int, Fraction]:
            return {
                tuple_centered((model + noise, 0), 5)[0]: mass for noise, mass in matched.items()
            }

        left, right = shifted(9), shifted(8)
        self.assertEqual(left.keys(), {-2, -1, 0, 1, 2})
        self.assertEqual(max(left[outcome] / right[outcome] for outcome in left), Fraction(11, 6))
        self.assertEqual(hockey_stick(left, right, Fraction(2**16)), 0)
        self.assertEqual(hockey_stick(right, left, Fraction(2**16)), 0)
        self.assertEqual(shifted(-1), shifted(4))

    def test_truncation_mutation_and_wide_integer_boundary(self) -> None:
        # Truncating the unwrapped law to {0,1} creates neighbor-dependent support.
        left = {-1: Fraction(2, 3), 0: Fraction(1, 3)}
        right = {-2: Fraction(2, 3), -1: Fraction(1, 3)}
        self.assertGreater(hockey_stick(left, right, Fraction(2**16)), 0)
        self.assertEqual(hockey_stick(right, left, Fraction(2**16)), Fraction(2, 3))

        large = Geometric(255, 256, 257)
        denominator = sum(large.weights())
        self.assertGreater(denominator.bit_length(), 64)
        with patch("fzkml_protocol.geometric.secrets.randbelow", side_effect=(denominator - 1, 0)):
            self.assertEqual(large.sample(), 256)
        with patch("fzkml_protocol.geometric.secrets.randbelow", return_value=denominator):
            with self.assertRaisesRegex(ValueError, "^uniform-source-contract$"):
                large.sample()
        with self.assertRaisesRegex(ValueError, "^unsupported-finite-mechanism$"):
            Geometric(1, 2, 256)
        with self.assertRaisesRegex(ValueError, "^division-range$"):
            ps.rne((1 << 20) + 1, 4)


class ClosedForm(unittest.TestCase):
    """The width without enumeration; derivation in `reviews/fzk-r026/README.md`."""

    @staticmethod
    def width(parent: int) -> Fraction:
        a = abs(parent)
        return Fraction(32) if a <= 8 else a + 16 + Fraction(64, a)

    def test_enumeration_stays_within_the_rounding_allowance(self) -> None:
        for w in range(-32, 33):
            updates = ps.reachable(w)
            exact = updates[-1] - updates[0]
            self.assertLessEqual(abs(exact - self.width(w)), Fraction(7, 4), w)
        # No rounding step is inexact at the two extreme points of the worst parents.
        self.assertEqual(self.width(-32), 50)
        self.assertEqual(max(self.width(w) for w in range(-32, 33)) * 4, 200)

    def test_quadratic_without_rounding(self) -> None:
        # u - w = (x*y - w*x*x/16) / 64 on every point where nothing is rounded.
        checked = 0
        for w, x, y in product((-32, -16, 0, 16, 32), range(-32, 33, 8), range(-32, 33, 8)):
            exact = Fraction(x * y) / 64 - Fraction(w * x * x, 16 * 64)
            if exact.denominator == 1:
                self.assertEqual(ps.local_update(w, x, y) - w, exact)
                checked += 1
        self.assertGreater(checked, 100)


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
        # #57: this public status is an output of the exact runtime policy.
        # No subsequent noise on the model can change its disjoint supports.
        status_law = [{outcome: Fraction(1)} for outcome in outcomes]
        self.assertEqual(hockey_stick(status_law[0], status_law[1], Fraction(2**16)), 1)
        self.assertEqual(hockey_stick(status_law[1], status_law[0], Fraction(2**16)), 1)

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
            ("local_update_table_sha256", "0" * 64),
            ("round_even_table_sha256", "0" * 64),
            ("decode_table_sha256", "0" * 64),
        ):
            changed = dict(record["released_function"], **{key: value})
            with self.assertRaisesRegex(ValueError, f"sensitivity-extension-required: {key}"):
                ps.require_compatible(record, changed)
        extra = dict(record["released_function"], robust_estimator="median")
        with self.assertRaisesRegex(ValueError, "robust_estimator"):
            ps.require_compatible(record, extra)


if __name__ == "__main__":
    unittest.main()
