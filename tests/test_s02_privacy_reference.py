from __future__ import annotations

import json
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from unittest.mock import patch

from fzkml_protocol.geometric import Geometric
from fzkml_protocol.integer import FixedSlotQuery, Vector
from fzkml_transcript.entropy import EntropyPolicy
from python.fzkml_math.distributions import conditioned, hockey_stick, postprocess
from python.fzkml_math.privacy_reference import ObserverReference, ReleaseProfile

COHORT = ("synthetic:c0", "synthetic:c1", "synthetic:c2", "synthetic:c3")
ROWS: tuple[Vector, ...] = ((0, 0),) * 4
NEIGHBOR: tuple[Vector, ...] = ((4, 0), *ROWS[1:])
PROFILE = ReleaseProfile(COHORT, "add-remove-zero-slot", Geometric(1, 2, 5))
ENTROPY = EntropyPolicy("synthetic:independent-ranks", True, True, True, True, True)


def independent_law(offset: int) -> dict[Vector, F]:
    weights = [16, 8, 4, 2, 1]
    ranks = [i for i, weight in enumerate(weights) for _ in range(weight)]
    counts = Counter((a - b + 2) % 5 - 2 for a, b in product(ranks, repeat=2))
    return {
        ((x + offset + 2) % 5 - 2, y): F(nx * ny, 31**4)
        for (x, nx), (y, ny) in product(counts.items(), repeat=2)
    }


class PrivacyReferenceTests(unittest.TestCase):
    def test_actual_integer_query_bound_and_mutations(self) -> None:
        query = FixedSlotQuery()
        positive = ((48, 48), *ROWS[1:])
        negative = ((-48, -48), *ROWS[1:])
        self.assertEqual(query.evaluate(positive), (12, 12))
        self.assertEqual(sum(map(abs, query.evaluate(positive))), PROFILE.sensitivity)
        self.assertEqual(
            sum(
                abs(a - b)
                for a, b in zip(query.evaluate(positive), query.evaluate(negative), strict=True)
            ),
            replace(PROFILE, adjacency="replace-slot").sensitivity,
        )
        self.assertEqual(query.evaluate(((2**31 - 1, -(2**31) + 1), *ROWS[1:])), (12, -12))
        with self.assertRaisesRegex(ValueError, "integer-range"):
            query.evaluate(((-(2**31), 0), *ROWS[1:]))
        with self.assertRaisesRegex(ValueError, "unsupported-query-profile"):
            FixedSlotQuery(cap=49)
        # With an unrounded numerator of -6, the declared tie is -1; RNE gives -2.
        self.assertEqual(query.evaluate(((-6, 0), *ROWS[1:])), (-1, 0))
        self.assertEqual(round(F(-6, 4)), -2)
        self.assertEqual(round(F(48 % 5, 4)), 1)
        self.assertEqual((12 + 2) % 5 - 2, 2)
        self.assertGreater(48 - (48 - 48) // 2, 48 // 2)

    def test_joint_finite_law_and_selective_abort(self) -> None:
        left, right = (PROFILE.exact_output_law(r) for r in (ROWS, NEIGHBOR))
        self.assertEqual(left, independent_law(0))
        self.assertEqual(right, independent_law(1))
        self.assertEqual(len(left), 25)
        self.assertEqual(max(left[v] / right[v] for v in left), F(11, 6))
        self.assertEqual(hockey_stick(left, right, F(2)), 0)
        self.assertEqual(hockey_stick(right, left, F(2)), 0)
        noise = {i: sum((p for (x, _), p in left.items() if x == i), F(0)) for i in range(-2, 3)}
        shifted = postprocess(noise, lambda v: (v + 3) % 5 - 2)
        self.assertEqual(
            hockey_stick(
                postprocess(noise, lambda v: max(-1, v)),
                postprocess(shifted, lambda v: max(-1, v)),
                F(2),
            ),
            0,
        )
        # Retrying secret Z until nonnegative is a different law. At y=0 the
        # neighbor centered at 1 has no mass, even with any finite ratio bound.
        biased = conditioned(noise, lambda v: v >= 0)
        self.assertEqual(
            hockey_stick(biased, postprocess(biased, lambda v: (v + 3) % 5 - 2), F(2)), F(11, 21)
        )
        # Capping exact uniform generation and falling back to zero also changes the law.
        capped = {v: p / 2 + F(v == 0, 2) for v, p in noise.items()}
        self.assertEqual(capped[0], F(21, 31))
        self.assertGreater(
            hockey_stick(capped, postprocess(capped, lambda v: (v + 3) % 5 - 2), F(2)), 0
        )

    def test_reused_noise_changes_joint_support(self) -> None:
        left = PROFILE.exact_output_law(ROWS)
        reused_left = {(v, v): p for v, p in left.items()}
        reused_right = {(v, ((v[0] + 3) % 5 - 2, v[1])): p for v, p in left.items()}
        self.assertTrue(reused_left.keys().isdisjoint(reused_right.keys()))
        self.assertEqual(hockey_stick(reused_left, reused_right, F(4)), 1)

    def test_release_inventory_entropy_budget_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal"
            with self.assertRaisesRegex(ValueError, "entropy"):
                ObserverReference(
                    path,
                    PROFILE,
                    "synthetic:public",
                    replace(ENTROPY, inclusion_independent_of_noise=False),
                    2,
                )
            ref = ObserverReference(path, PROFILE, "synthetic:public", ENTROPY, 2)
            with patch.object(Geometric, "sample", side_effect=[0, 0, 1, 4]) as sample:
                with patch.object(ref, "_profile", replace(PROFILE, noise=Geometric(2, 3, 5))):
                    with self.assertRaisesRegex(ValueError, "profile changed"):
                        ref.release(
                            "synthetic:changed",
                            ROWS,
                            cohort=COHORT,
                            entropy_instance="synthetic:e0",
                        )
                with self.assertRaisesRegex(ValueError, "cohort"):
                    ref.release(
                        "synthetic:wrong",
                        ROWS,
                        cohort=COHORT[::-1],
                        entropy_instance="synthetic:e0",
                    )
                out = ref.release(
                    "synthetic:a", ROWS, cohort=COHORT, entropy_instance="synthetic:e0"
                )
                self.assertEqual(out, (0, 0))
                self.assertEqual(ref.redeliver("synthetic:a", "synthetic:retry"), out)
                with self.assertRaisesRegex(ValueError, "reuse"):
                    ref.release(
                        "synthetic:b", NEIGHBOR, cohort=COHORT, entropy_instance="synthetic:e0"
                    )
                self.assertEqual(
                    ref.release(
                        "synthetic:b", NEIGHBOR, cohort=COHORT, entropy_instance="synthetic:e1"
                    ),
                    (2, -1),
                )
                with self.assertRaisesRegex(ValueError, "budget"):
                    ref.release("synthetic:c", ROWS, cohort=COHORT, entropy_instance="synthetic:e2")
                self.assertEqual(sample.call_count, 4)
            self.assertEqual(ref.summary()["epsilon"], "48")
            self.assertEqual(ref.summary()["delta"], "0")
            journal = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(
                [r["observation"]["classification"] for r in journal[1:]],
                ["accounted-release", "post-processing", "accounted-release"],
            )
            with self.assertRaises(FileExistsError):
                ObserverReference(path, PROFILE, "synthetic:public", ENTROPY, 2)
            failed = ObserverReference(
                Path(tmp) / "failed", PROFILE, "synthetic:public", ENTROPY, 2
            )
            with patch.object(Geometric, "sample", side_effect=OSError("entropy failed")) as sample:
                with self.assertRaises(OSError):
                    failed.release(
                        "synthetic:a", ROWS, cohort=COHORT, entropy_instance="synthetic:e0"
                    )
                with self.assertRaisesRegex(ValueError, "stopped"):
                    failed.release(
                        "synthetic:b", ROWS, cohort=COHORT, entropy_instance="synthetic:e1"
                    )
                self.assertEqual(sample.call_count, 1)
            self.assertEqual(failed.summary()["epsilon"], "24")
            self.assertTrue(failed.summary()["unprotected_transcript"])


if __name__ == "__main__":
    unittest.main()
