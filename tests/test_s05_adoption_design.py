"""Exact offer-study inference, its negative controls and the unlaunched registration (#105)."""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import os
import random
import subprocess
import sys
import unittest
from collections.abc import Callable
from fractions import Fraction
from math import comb
from pathlib import Path
from typing import Any

from specifications.data_outcomes.randomization import (
    ALPHA,
    CONTROL,
    OFFERS,
    TREATED,
    Unit,
    analyze,
    blocks_needed,
    check_roster,
    interval,
    launch_blockers,
    p_value,
    power_curve,
    t_quantile,
)

ROOT = Path(__file__).resolve().parents[1]


def roster(rows: list[tuple[bool | None, bool | None, bool | None, bool | None]]) -> list[Unit]:
    """Each row gives two control outcomes, then two treated outcomes."""
    units = []
    for b, (c0, c1, t0, t1) in enumerate(rows):
        outcomes = {CONTROL: (c0, c1), OFFERS[1]: (False, False), TREATED: (t0, t1)}
        units += [
            Unit(f"authority-{b}-{offer}-{i}", f"block-{b}", offer, outcomes[offer][i])
            for offer in OFFERS
            for i in range(2)
        ]
    return units


class ExactTestTests(unittest.TestCase):
    def test_p_value_equals_enumeration_of_every_assignment(self) -> None:
        # Four fixed outcomes per block, unchanged by assignment under the null.
        outcomes = [(1, 0, 0, 0), (1, 1, 0, 0), (1, 1, 1, 0), (1, 1, 1, 1), (0, 0, 0, 0)]
        splits = list(itertools.combinations(range(4), 2))
        totals = [
            sum(row[i] for row, split in zip(outcomes, choice, strict=True) for i in split)
            for choice in itertools.product(splits, repeat=len(outcomes))
        ]
        blocks = [(4, 2, sum(row)) for row in outcomes]
        centre = Fraction(sum(sum(row) for row in outcomes), 2)
        for observed in set(totals):
            extreme = sum(abs(t - centre) >= abs(observed - centre) for t in totals)
            self.assertEqual(p_value(blocks, observed), Fraction(extreme, len(totals)))

    def test_size_never_exceeds_alpha_for_any_fixed_outcomes(self) -> None:
        for halves, wholes in itertools.product(range(9), range(6)):
            blocks = [(4, 2, 1)] * halves + [(4, 2, 2)] * wholes
            if not blocks:
                continue
            totals = range(halves + 2 * wholes + 1)
            size = Fraction(0)
            for observed in totals:
                ways = sum(
                    comb(halves, observed - w) * coefficient
                    for w, coefficient in enumerate(whole_ways(wholes))
                    if 0 <= observed - w <= halves
                )
                if ways and p_value(blocks, observed) <= ALPHA:
                    size += Fraction(ways, 2**halves * 6**wholes)
            self.assertLessEqual(size, ALPHA)

    def test_missing_outcomes_are_bounded_over_every_completion(self) -> None:
        generator = random.Random(7)
        for _ in range(25):
            rows: list[tuple[bool | None, ...]] = [
                tuple(generator.choice([True, False, False, None]) for _ in range(4))
                for _ in range(3)
            ]
            result = analyze(roster(rows))  # type: ignore[arg-type]
            holes = [(b, i) for b, row in enumerate(rows) for i, v in enumerate(row) if v is None]
            decisions, differences = set(), []
            for filling in itertools.product([False, True], repeat=len(holes)):
                full = [list(row) for row in rows]
                for (b, i), value in zip(holes, filling, strict=True):
                    full[b][i] = value
                one = analyze(roster([tuple(row) for row in full]))  # type: ignore[misc]
                decisions.add(one["decision"])
                differences.append(one["lowest_completion"]["difference"])
            self.assertEqual(result["lowest_completion"]["difference"], min(differences))
            self.assertEqual(result["highest_completion"]["difference"], max(differences))
            expected = decisions.pop() if len(decisions) == 1 else "inconclusive"
            self.assertEqual(result["decision"], expected)

    def test_strong_effect_is_found_and_lost_to_missing_outcomes(self) -> None:
        rows = [(False, False, True, True)] * 4
        self.assertEqual(analyze(roster(rows))["decision"], "supports-increase")  # type: ignore[arg-type]
        reverse = [(True, True, False, False)] * 4
        self.assertEqual(analyze(roster(reverse))["decision"], "supports-decrease")  # type: ignore[arg-type]
        holed = [(False, False, True, True)] * 2 + [(False, False, None, None)] * 2
        result = analyze(roster(holed))  # type: ignore[arg-type]
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(result["arms"][TREATED]["missing"], 4)
        self.assertEqual(result["arms"][TREATED]["assigned"], 8)

    def test_shared_authority_and_incomplete_blocks_are_refused(self) -> None:
        units = roster([(False, False, True, True)])
        shared = [*units[:-1], Unit(units[0].authority, "block-0", TREATED, True)]
        with self.assertRaisesRegex(ValueError, "shared-authority-is-one-unit"):
            check_roster(shared)
        with self.assertRaisesRegex(ValueError, "incomplete-block"):
            check_roster(units[:-1])
        with self.assertRaisesRegex(ValueError, "impossible-treated-total"):
            p_value([(4, 2, 0)], 1)


class PowerTests(unittest.TestCase):
    def test_curve_equals_enumeration_of_every_outcome(self) -> None:
        control, treated = 0.2, 0.7
        curve = power_curve(control, treated, 3)
        for count in (1, 2, 3):
            total = 0.0
            for values in itertools.product([0, 1], repeat=4 * count):
                rows = [values[4 * b : 4 * b + 4] for b in range(count)]
                chance = 1.0
                for row in rows:
                    for index, value in enumerate(row):
                        rate = control if index < 2 else treated
                        chance *= rate if value else 1 - rate
                p = p_value([(4, 2, sum(row)) for row in rows], sum(sum(r[2:]) for r in rows))
                total += chance * (p <= ALPHA)
            self.assertAlmostEqual(curve[count], total, places=12)

    def test_no_effect_keeps_the_nominal_size(self) -> None:
        self.assertLessEqual(max(power_curve(0.2, 0.2, 40)), 0.05)

    def test_required_blocks_must_hold_for_every_larger_count(self) -> None:
        self.assertEqual(blocks_needed([0, 0.1, 0.9, 0.7, 0.8, 0.9], 0.8), 4)
        self.assertIsNone(blocks_needed([0, 0.9, 0.1], 0.8))

    def test_t_quantile_and_interval(self) -> None:
        # Standard table values.
        for degrees, value in ((2, 4.30265), (10, 2.22814), (30, 2.04227), (120, 1.97993)):
            self.assertAlmostEqual(t_quantile(0.975, degrees), value, places=4)
        self.assertIsNone(interval([Fraction(1)] * 9))
        self.assertIsNone(interval([Fraction(0), Fraction(1)]))


class RegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registration: dict[str, Any] = json.loads(
            (ROOT / "specifications/data_outcomes/adoption-registration-v1.json").read_bytes()
        )

    def test_draft_names_every_blocker_and_no_institution(self) -> None:
        blockers = launch_blockers(self.registration)
        rows = [row["id"] for row in self.registration["launch_requirements"]]
        self.assertEqual(blockers, [*rows, "sample-size-decision"])
        self.assertEqual(self.registration["observed_institutions"], 0)

    def test_unsupported_launch_claims_are_refused(self) -> None:
        def reject(reason: str, change: Callable[[dict[str, Any]], None]) -> None:
            changed = copy.deepcopy(self.registration)
            change(changed)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                launch_blockers(changed)

        started = "study-started-with-unmet-requirements"
        reject(started, lambda r: r.update(recruitment_authorized=True))
        reject(started, lambda r: r.update(status="registered"))
        reject(started, lambda r: r.update(observed_institutions=1))
        reject(
            "requirement-and-evidence-disagree",
            lambda r: r["launch_requirements"][0].update(met=True),
        )
        reject(
            "registration-differs-from-analysis-code",
            lambda r: r["primary_analysis"].update(two_sided_alpha="1/10"),
        )


class RetainedRunTests(unittest.TestCase):
    def test_recovered_participation_sensitivity_still_reproduces(self) -> None:
        folder = ROOT / "experiments/s03_participation"
        output = subprocess.run(
            [sys.executable, str(folder / "simulate.py")],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": ".:src"},
            capture_output=True,
            check=True,
        ).stdout
        observed, retained = (
            json.loads(value) for value in (output, (folder / "simulation-v1.json").read_bytes())
        )
        for report in (observed, retained):
            del report["source_commit"], report["source_dirty"]
        self.assertEqual(observed, retained)

    def test_retained_run_matches_its_sources_and_plan(self) -> None:
        folder = ROOT / "experiments/s05_adoption_design"
        report = json.loads((folder / "observed-v1.json").read_bytes())
        self.assertFalse(report["source_dirty"] or report["approved"])
        self.assertEqual((report["observed_institutions"], report["claimed_effect"]), (0, None))
        self.assertEqual(report["plan"], json.loads((folder / "plan-v1.json").read_bytes()))
        for name, digest in report["source_files"].items():
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)
        self.assertTrue(all(report["checks"].values()))
        # Recompute the smallest exact sample size; the full table takes over a minute.
        row = report["sample_size"][2]
        curve = power_curve(0.2, 0.4, row["blocks"] + 4)
        self.assertEqual(blocks_needed(curve, 0.8), row["blocks"])
        self.assertAlmostEqual(curve[row["blocks"]], row["power"], places=12)


def whole_ways(count: int) -> list[int]:
    ways = [1]
    for _ in range(count):
        ways = [
            sum(ways[i - j] * w for j, w in enumerate((1, 4, 1)) if 0 <= i - j < len(ways))
            for i in range(len(ways) + 2)
        ]
    return ways


if __name__ == "__main__":
    unittest.main()
