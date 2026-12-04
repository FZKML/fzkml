"""Exact and approximate summary references (ported S02 slice, issue #197).

`SummaryTests` is copied unchanged from `tests/test_s02_data.py` at
codex/s02/exact-math-references aba28ea8009b72f88083c171c933ab4a80b28958.
Proof amortization over summaries remains not run.
"""

from __future__ import annotations

import itertools
import json
import tempfile
import unittest
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction as F
from pathlib import Path

from python.fzkml_math.data_lineage import digest
from python.fzkml_math.summary_cache import (
    FeatureModel,
    SummaryCache,
    approximation_bound,
    break_even,
    cache_key,
    direct,
    evaluate,
    examples,
    query_witness_key,
    stats,
)


class SummaryTests(unittest.TestCase):
    def test_full_data_matches_sufficient_statistics_and_approximation_bounds(self) -> None:
        model = FeatureModel()
        rows = examples(23)
        exact = stats(rows, model)
        approx = stats(rows, model, F(1, 2))
        self.assertEqual(len(exact), 7)
        for a, b in itertools.product((F(-2), F(0), F(1, 2), F(2)), repeat=2):
            theta = (a, b)
            full = direct(rows, theta, model)
            self.assertEqual(full, evaluate(exact, theta, model))
            reduced = evaluate(approx, theta, model)
            bound = approximation_bound(theta, model)
            self.assertLessEqual(abs(reduced["objective"] - full["objective"]), bound["objective"])
            for i in range(2):
                self.assertLessEqual(
                    abs(reduced["gradient"][i] - full["gradient"][i]), bound[f"gradient{i}"]
                )
        incomplete = dict(exact)
        del incomplete["q"]
        with self.assertRaises(ValueError):
            evaluate(incomplete, (F(0), F(0)), model)

    def test_context_cache_invalidation_and_witness_head_binding(self) -> None:
        m = FeatureModel()
        key = cache_key("data-1", m, "pre-1", "policy-1", "schema-1")
        variants = [
            cache_key("data-2", m, "pre-1", "policy-1", "schema-1"),
            cache_key("data-1", replace(m, gain=F(2)), "pre-1", "policy-1", "schema-1"),
            cache_key("data-1", m, "pre-2", "policy-1", "schema-1"),
            cache_key("data-1", m, "pre-1", "policy-2", "schema-1"),
            cache_key("data-1", m, "pre-1", "policy-1", "schema-2"),
        ]
        self.assertTrue(all(x != key for x in variants))
        self.assertNotEqual(
            query_witness_key(key, (F(0), F(0))), query_witness_key(key, (F(1), F(0)))
        )
        with self.assertRaises(FrozenInstanceError):
            m.gain = F(2)  # type: ignore[misc]
        with tempfile.TemporaryDirectory() as d:
            c = SummaryCache(Path(d))
            payload = stats(examples(4), m)
            c.put(key, payload)
            self.assertEqual(c.get(key), payload)
            for stale in variants:
                with self.assertRaises(FileNotFoundError):
                    c.get(stale)
            path = Path(d) / (key + ".json")
            record = json.loads(path.read_text())
            record["payload"]["t0"] = "123"
            path.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                c.get(key)

    def test_mean_regularization_and_self_hash_do_not_prove_cache_correctness(self) -> None:
        m = FeatureModel()
        rows = ((F(0), F(1)), (F(0), F(1)))
        summary = stats(rows, m)
        self.assertEqual(evaluate(summary, (F(1, 2), F(0)), m)["gradient"], (0, 0))
        self.assertNotEqual(evaluate(summary, (F(2, 3), F(0)), m)["gradient"], (0, 0))
        with tempfile.TemporaryDirectory() as d:
            key = cache_key("snapshot", m, "pre", "policy", "schema")
            cache = SummaryCache(Path(d))
            cache.put(key, summary)
            path = Path(d) / (key + ".json")
            record = json.loads(path.read_text())
            record["payload"]["t0"] = "999"
            record["payload_digest"] = digest("cache-payload", record["payload"])
            from python.fzkml_math.data_lineage import canonical

            path.write_bytes(canonical(record))
            self.assertNotEqual(
                evaluate(cache.get(key), (F(0), F(0)), m), direct(rows, (F(0), F(0)), m)
            )

    def test_summary_leakage_and_no_invented_amortization(self) -> None:
        s = stats(((F(1), F(-1)),), FeatureModel())
        self.assertEqual(F(s["t0"]), -1)  # clean sufficient stats reveal the one label
        self.assertEqual(break_even(3.0, 2.0, 1.0), 4)
        self.assertIsNone(break_even(3.0, 1.0, 2.0))
        with self.assertRaises(ValueError):
            break_even(-1.0, 2.0, 1.0)


if __name__ == "__main__":
    unittest.main()
