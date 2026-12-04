"""Bounded exhaustive entity-neighbor checks and multiplicity/role counterexamples."""

from __future__ import annotations

import unittest
from dataclasses import replace
from fractions import Fraction as F

from python.fzkml_math.join_exhaustive import POLICY, experiment, join, rows_for


class ExhaustiveJoinTests(unittest.TestCase):
    def test_exhaustive_neighbors_and_histogram_counts(self) -> None:
        r = experiment()
        self.assertEqual(r["universe"]["states_per_context"], 343)
        self.assertEqual(r["universe"]["missing_organization_states_per_context"], 127)
        for c in r["checks"]:
            self.assertEqual(c["maximum_add_remove_difference"], "3/4")
            self.assertEqual(c["maximum_replacement_difference"], "3/2")
            self.assertEqual(sum(c["replacement_absolute_difference_histogram"].values()), 343**2)
            self.assertTrue(c["every_pair_within_bound"])
        self.assertEqual([m["output"] for m in r["multiplicity"]], ["3/8", "3/4", "3/4", "0"])
        self.assertEqual(r["multiplicity"][2]["discarded_join_combinations"], 4)
        self.assertEqual(r["alias_failure"]["split_privacy_unit_output"], "3/2")
        self.assertEqual(r["alias_failure"]["single_canonical_unit_output"], "3/4")
        self.assertTrue(r["missing_correspondence"]["same_marginals"])
        self.assertEqual(r["missing_correspondence"]["cross_world_prediction_error"], "1")

    def test_same_entity_cross_organizations_and_source_identity_rejection(self) -> None:
        rows = rows_for(((1,), (1,), (1,)))
        self.assertEqual(len({r.entity for r in rows}), 3)
        self.assertEqual(F(join(rows)["public_output"]["value"]), F(3, 8))
        self.assertNotIn("privileged_synthetic_diagnostics", join(rows))
        with self.assertRaises(ValueError):
            join(rows + (rows[0],))
        extra = replace(rows[0], id="synthetic:distinct-row")
        self.assertEqual(F(join(rows + (extra,))["public_output"]["value"]), F(3, 4))
        self.assertEqual(POLICY.sensitivity("replace-entity"), F(3, 2))


if __name__ == "__main__":
    unittest.main()
