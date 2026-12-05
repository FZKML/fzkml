"""Duplicate-bearing ideal join reference (ported S02 slice, issue #197).

`row` and `JoinTests` are copied unchanged from `tests/test_s02_data.py` at
codex/s02/exact-math-references aba28ea8009b72f88083c171c933ab4a80b28958.
This is a trusted plaintext ideal join, not a PSI or protected-join implementation.
"""

from __future__ import annotations

import itertools
import json
import unittest
from dataclasses import replace
from fractions import Fraction as F

from python.fzkml_math.data_lineage import ORGS, Row
from python.fzkml_math.join_reference import JoinPolicy, authorized_join, binary_correspondence


def row(i: int = 0, value: int = 1, org: str = ORGS[0], time: int = 2) -> Row:
    return Row(
        f"synthetic:event{i}",
        f"synthetic:p{i}",
        org,
        time,
        value,
        1,
        "cm",
        "holdout" if i == 3 else "train",
    )


class JoinTests(unittest.TestCase):
    def test_duplicate_multiplicity_caps_authorization_and_public_view(self) -> None:
        rows = tuple(
            replace(row(value=1, org=org), id=f"synthetic:{i}-{j}")
            for i, org in enumerate(ORGS)
            for j in range((2, 3, 1)[i])
        )
        policy = JoinPolicy()
        r = authorized_join(
            rows, policy, recipient="synthetic:trusted-operator", purpose=policy.purpose
        )
        self.assertEqual(r["privileged_synthetic_diagnostics"]["matched_pairs"]["synthetic:p0"], 6)
        self.assertEqual(r["privileged_synthetic_diagnostics"]["dropped_by_cap"], 4)
        public = authorized_join(rows, policy, recipient=policy.recipient, purpose=policy.purpose)
        self.assertNotIn("privileged_synthetic_diagnostics", public)
        self.assertNotIn("synthetic:p0", json.dumps(public))
        for kwargs in (
            {"recipient": "synthetic:intruder", "purpose": policy.purpose},
            {"recipient": policy.recipient, "purpose": "synthetic:other-purpose"},
        ):
            with self.assertRaises(ValueError):
                authorized_join(
                    rows, policy, recipient=kwargs["recipient"], purpose=kwargs["purpose"]
                )
        with self.assertRaises(ValueError):
            authorized_join(
                rows,
                policy,
                recipient=policy.recipient,
                purpose=policy.purpose,
                require_private_psi=True,
            )
        self.assertEqual(2 * 3, 6)

    def test_entity_sensitivity_attained_and_unrelated_entities_not_displaced(self) -> None:
        p = JoinPolicy()
        positive = tuple(
            replace(row(value=1, org=o), id=f"synthetic:positive-{i}-{j}")
            for i, o in enumerate(ORGS)
            for j in range((2, 1, 1)[i])
        )
        negative = tuple(replace(r, value=-1) for r in positive)

        def release(rows: tuple[Row, ...]) -> F:
            return F(
                authorized_join(rows, p, recipient=p.recipient, purpose=p.purpose)["public_output"][
                    "value"
                ]
            )

        self.assertEqual(abs(release(positive) - release(())), p.sensitivity("add-remove-entity"))
        self.assertEqual(
            abs(release(positive) - release(negative)), p.sensitivity("replace-entity")
        )
        other = tuple(replace(r, entity="synthetic:p1", id=r.id + "x", value=-1) for r in positive)
        self.assertEqual(
            release(positive + other) - release(other), p.sensitivity("add-remove-entity")
        )
        # Enumerate a bounded scalar slot universe independently of join implementation.
        for values in itertools.product(range(-3, 4), repeat=2):
            for changed in itertools.product(range(-3, 4), repeat=2):
                self.assertLessEqual(
                    abs(F(sum(values) - sum(changed), 8)), p.sensitivity("replace-entity")
                )

    def test_fixed_alias_map_caps_one_privacy_entity_across_aliases(self) -> None:
        p = JoinPolicy()
        base = tuple(
            replace(row(org=o), id=f"synthetic:base{i}-{j}")
            for i, o in enumerate(ORGS)
            for j in range((2, 1, 1)[i])
        )
        aliases = base + tuple(replace(r, id=r.id + "alias", entity="synthetic:p1") for r in base)
        unaligned = authorized_join(aliases, p, recipient=p.recipient, purpose=p.purpose)
        aligned = replace(
            p, entity_map=(("synthetic:p0", "synthetic:p0"), ("synthetic:p1", "synthetic:p0"))
        )
        result = authorized_join(aliases, aligned, recipient=p.recipient, purpose=p.purpose)
        self.assertGreater(
            F(unaligned["public_output"]["value"]), p.sensitivity("add-remove-entity")
        )
        self.assertEqual(
            F(result["public_output"]["value"]), aligned.sensitivity("add-remove-entity")
        )

    def test_missing_correspondence_and_private_denominator_counterexample(self) -> None:
        worlds = binary_correspondence()
        self.assertTrue(worlds["same_marginals"])
        self.assertNotEqual(worlds["equal_predictor"], worlds["opposite_predictor"])
        self.assertEqual(worlds["cross_world_prediction_error"], 1)
        missing = tuple(row(org=o) for o in ORGS[:2])
        p = JoinPolicy()
        result = authorized_join(missing, p, recipient=p.recipient, purpose=p.purpose)
        self.assertEqual(F(result["public_output"]["value"]), 0)
        # Variable-count average changes the function; fixed-denominator theorem does not transfer.
        self.assertGreater(abs(F(2) - F(2 - 2, 2)), F(2, 8))


if __name__ == "__main__":
    unittest.main()
