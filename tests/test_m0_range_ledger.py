"""Range ledgers, no-wrap thresholds and the Chapter 40 remainder counterexample (#26).

Every bound is derived here with integer interval arithmetic and compared with the
published tables: the M0 relation (`specs/m0/relation-v0.1.md`, equality residuals in
`docs/LANGUAGE-IMPLEMENTATION.md`) and the `fzknum-1.0.0` contract
(`specs/NUMERIC-CONTRACT.md`). An interval over independent operands contains every
permitted witness, so the bounds are proved for the whole domain, not sampled. No modulus
or security parameter enters a derivation; a prime is used only to show an alias.

These tests check arithmetic only. They are no evidence about a circuit, a proof system or
the source interpretation, which still needs independent review.
"""

from __future__ import annotations

import itertools
import json
import re
import unittest
from fractions import Fraction
from math import ceil, floor, log2
from pathlib import Path
from typing import NamedTuple

from python.fzkml_math.arithmetic import (
    lift_field,
    manuscript_step,
    no_wrap_residual,
    rounded,
    signed_field,
)

ROOT = Path(__file__).resolve().parents[1]
SCALE = 16
NORM_CAP = 2 * 48**2


class Interval(NamedTuple):
    """Closed integer interval; operands are treated as independent (sound, maybe loose)."""

    low: int
    high: int

    def plus(self, other: Interval) -> Interval:
        return Interval(self.low + other.low, self.high + other.high)

    def minus(self, other: Interval) -> Interval:
        return Interval(self.low - other.high, self.high - other.low)

    def times(self, other: Interval) -> Interval:
        ends = [a * b for a in self for b in other]
        return Interval(min(ends), max(ends))

    def shift(self, n: int) -> Interval:
        return Interval(self.low + n, self.high + n)

    def bound(self) -> int:
        return max(abs(self.low), abs(self.high))


def symmetric(n: int) -> Interval:
    return Interval(-n, n)


def constant(n: int) -> Interval:
    return Interval(n, n)


def half_up(n: int) -> int:
    """Nearest, ties toward positive infinity, straight from the definition."""
    return floor(Fraction(n, SCALE) + Fraction(1, 2))


def half_up_range(v: Interval) -> Interval:
    return Interval(half_up(v.low), half_up(v.high))  # half_up is monotone


def remainder_ok(value: int, q: int, r: int) -> bool:
    return 0 <= r < SCALE and value + 8 == SCALE * q + r


def table_after(path: str, heading: str) -> list[list[str]]:
    """Body rows of the first Markdown table below `heading`."""
    text = (ROOT / path).read_text(encoding="utf-8")
    lines = iter(text[text.index(heading) :].splitlines())
    rows = [
        [cell.strip() for cell in line.strip().strip("|").replace("\\|", "!").split("|")]
        for line in itertools.takewhile(
            lambda line: line.startswith("|"),
            itertools.dropwhile(lambda line: not line.startswith("|"), lines),
        )
    ]
    return rows[2:]


# M0 witness ranges, derived from the three input ranges in the order of the relation.
W = X = Y = symmetric(16)
PRODUCT = W.times(X)
A = PRODUCT.plus(PRODUCT)
Q = half_up_range(A)
E = Q.minus(Y)
H = E.times(X)
G = half_up_range(H)
W_NEXT = W.minus(G)
# W_next - W is -G by the update equation; subtracting the intervals would lose that.
DELTA = constant(0).minus(G)
SQUARE = Interval(0, DELTA.bound() ** 2)
NORM = SQUARE.plus(SQUARE)
SLACK = Interval(0, NORM_CAP)
R = Interval(0, SCALE - 1)
SIXTEEN = constant(SCALE)

# Every equality of the relation as `left side - right side`, over independent witnesses.
M0_RESIDUALS = {
    "A - W0*X0 - W1*X1": A.minus(PRODUCT).minus(PRODUCT),
    "A + 8 - 16*Q - r": A.shift(8).minus(SIXTEEN.times(Q)).minus(R),
    "E - Q + Y": E.minus(Q).plus(Y),
    "Hj - E*Xj": H.minus(E.times(X)),
    "Hj + 8 - 16*Gj - r": H.shift(8).minus(SIXTEEN.times(G)).minus(R),
    "W_next_j - Wj + Gj": W_NEXT.minus(W).plus(G),
    "delta_j - W_next_j + Wj": DELTA.minus(W_NEXT).plus(W),
    "square_j - delta_j²": SQUARE.minus(SQUARE),
    "n - delta_0² - delta_1²": NORM.minus(SQUARE).minus(SQUARE),
    "n + slack - 4608": NORM.plus(SLACK).shift(-NORM_CAP),
}


class ChapterFortyTests(unittest.TestCase):
    """Acceptance criterion 1: the remainder counterexample."""

    def setUp(self) -> None:
        source = json.loads((ROOT / "specifications/source-inputs-v1.json").read_text())
        self.vector = next(v for v in source["vectors"] if v["id"] == "chapter40-worked-step")
        self.w = tuple(self.vector["input"]["W"])
        self.x = tuple(self.vector["input"]["X"])
        self.y = self.vector["input"]["Y"]

    def model_from(self, q: int) -> list[int]:
        """The rest of the step for a claimed prediction `q`."""
        return [w - half_up((q - self.y) * x) for w, x in zip(self.w, self.x, strict=True)]

    def test_worked_step_matches_source_and_reference(self) -> None:
        fixture = self.vector["input"]
        self.assertEqual(
            (fixture["scale"], fixture["features"], fixture["learning_rate"], fixture["bias"]),
            (SCALE, 2, 1, False),
        )
        self.assertEqual(self.vector["rounding"], "nearest-ties-toward-positive-infinity")
        a = sum(w * x for w, x in zip(self.w, self.x, strict=True))
        q = half_up(a)
        gradients = [half_up((q - self.y) * x) for x in self.x]
        trace = {"A": a, "Q": q, "E": q - self.y, "G": gradients, "W_next": self.model_from(q)}
        self.assertEqual(trace, self.vector["expected_trace"])
        step = manuscript_step(self.w, self.x, self.y)
        self.assertEqual(
            (step.dot, step.prediction, step.residual, step.gradients, step.updated),
            (a, q, q - self.y, tuple(gradients), tuple(self.model_from(q))),
        )

    def test_without_the_remainder_range_another_model_satisfies_the_equation(self) -> None:
        a = self.vector["expected_trace"]["A"]
        accepted = [q for q in range(Q.low, Q.high + 1) if remainder_ok(a, q, a + 8 - SCALE * q)]
        self.assertEqual(accepted, [6])
        for q, r, model in [(7, -8, [5, 5]), (5, 24, [7, 4])]:
            with self.subTest(q=q, r=r):
                self.assertEqual(a + 8, SCALE * q + r)  # the equality alone holds
                self.assertFalse(remainder_ok(a, q, r))
                self.assertEqual(self.model_from(q), model)
                self.assertNotEqual(model, self.vector["expected_trace"]["W_next"])

    def test_remainder_boundaries_and_uniqueness_over_every_rescale_input(self) -> None:
        for value, q, r in [(7, 0, 15), (8, 1, 0)]:
            self.assertTrue(remainder_ok(value, q, r))
        for value, q, r in [(7, 1, -1), (8, 0, 16)]:
            self.assertEqual(value + 8, SCALE * q + r)
            self.assertFalse(remainder_ok(value, q, r))
        # A lies inside the range of H, so this covers both rescales of the relation.
        self.assertLessEqual(A.bound(), H.bound())
        for value in range(H.low, H.high + 1):
            q = half_up(value)
            solutions = [c for c in (q - 1, q, q + 1) if remainder_ok(value, c, value + 8 - 16 * c)]
            self.assertEqual(solutions, [q])
            self.assertEqual(rounded(value, SCALE, "nearest-positive"), q)


class RelationLedgerTests(unittest.TestCase):
    """Criteria 1 and 2 for the M0 relation."""

    def test_witness_ranges_equal_the_specified_contract(self) -> None:
        text = (ROOT / "specs/m0/relation-v0.1.md").read_text()
        contract = text[text.index("Range contract:") : text.index("Reject inputs outside")]
        specified = {
            name: int(bound)
            for names, bound in re.findall(r"`((?:\|\w+\|,?)+)<=(\d+)`", contract)
            for name in re.findall(r"\w+", names)
        }
        derived = {
            "Wj": W, "Xj": X, "Y": Y, "A": A, "Q": Q, "E": E,
            "Gj": G, "W_next_j": W_NEXT, "delta_j": DELTA,
        }  # fmt: skip
        self.assertEqual(specified, {name: v.bound() for name, v in derived.items()})
        self.assertIn(f"`2*{DELTA.bound()}^2`", text)

    def test_residual_table_is_complete_and_each_bound_is_sufficient(self) -> None:
        rows = table_after(
            "docs/LANGUAGE-IMPLEMENTATION.md",
            "## Arithmetic range check for the proposed relation",
        )
        published = {re.findall(r"`([^`]+)`", row[0])[0]: int(row[2]) for row in rows}
        self.assertEqual(set(published), set(M0_RESIDUALS))
        for equation, residual in M0_RESIDUALS.items():
            with self.subTest(equation=equation):
                self.assertLessEqual(residual.bound(), published[equation])
        intervals = {
            "Hj": H, "square_j": SQUARE, "n": NORM, "slack": SLACK, "r": R,
        }  # fmt: skip
        stated = re.findall(r"`(\w+) ∈ \[(-?\d+),(-?\d+)\]`", " ".join(row[1] for row in rows))
        self.assertEqual({name for name, _, _ in stated}, set(intervals))
        for name, low, high in stated:
            self.assertEqual(Interval(int(low), int(high)), intervals[name], name)

    def test_threshold_covers_every_equation_and_bit_check(self) -> None:
        values = [W, X, Y, A, Q, E, H, G, W_NEXT, DELTA, SQUARE, NORM, SLACK, R]
        width = max(ceil(log2(v.high - v.low + 1)) for v in values)
        self.assertEqual(width, 13)
        threshold = max(2 * (2**width - 1), *(r.bound() for r in M0_RESIDUALS.values()))
        self.assertEqual(threshold, 16382)
        text = (ROOT / "docs/LANGUAGE-IMPLEMENTATION.md").read_text()
        self.assertIn(f"any prime `p > {threshold}` suffices", text)
        # |residual| <= threshold < p and p | residual force residual = 0. The threshold
        # comes from the ranges alone; check the smallest admissible modulus in full.
        for residual in range(-threshold, threshold + 1):
            self.assertEqual(no_wrap_residual(residual, threshold + 1, threshold), residual == 0)
        with self.assertRaisesRegex(ValueError, "strict-residual-bound-required"):
            no_wrap_residual(0, threshold, threshold)
        # Each value's field encoding is unique at that modulus too.
        for v in (NORM, H, W_NEXT):
            for z in (v.low, v.high):
                encoded = signed_field(z, threshold + 1, v.bound())
                self.assertEqual(lift_field(encoded, threshold + 1, v.bound()), z)

    def test_range_checks_alone_do_not_stop_a_wrap_in_a_small_field(self) -> None:
        # Every witness is in range, yet the prediction has the wrong sign modulo 1031: a
        # modulus below the bound of one equation breaks the relation.
        a, q, r, p = A.high, Q.low, 1, 1031
        self.assertTrue(all(p % d for d in range(2, 33)))  # 1031 is prime
        self.assertTrue(0 <= r < SCALE)
        residual = a + 8 - SCALE * q - r
        self.assertEqual((residual, residual % p), (p, 0))
        self.assertNotEqual(q, half_up(a))
        self.assertLessEqual(p, M0_RESIDUALS["A + 8 - 16*Q - r"].bound())
        # The documented one-row example: residual 17 vanishes modulo 17.
        self.assertEqual((1 + 8 - SCALE * -1 - 8) % 17, 0)

    def test_corner_inputs_stay_inside_the_ledger(self) -> None:
        reached: dict[str, int] = dict.fromkeys("AQEG", 0)
        largest_norm = 0
        for w0, w1, x0, x1, y in itertools.product((-16, -1, 0, 1, 16), repeat=5):
            step = manuscript_step((w0, w1), (x0, x1), y)
            for name, value, limit in [
                ("A", step.dot, A), ("Q", step.prediction, Q), ("E", step.residual, E),
                *(("G", g, G) for g in step.gradients),
            ]:  # fmt: skip
                self.assertTrue(limit.low <= value <= limit.high)
                reached[name] = max(reached[name], abs(value))
            self.assertTrue(all(W_NEXT.low <= v <= W_NEXT.high for v in step.updated))
            largest_norm = max(largest_norm, sum(g * g for g in step.gradients))
        self.assertEqual(reached, {"A": 512, "Q": 32, "E": 48, "G": 48})
        # The norm cap is reached and, as |delta_j| <= 48, never exceeded: for in-domain
        # inputs the admission predicate cannot reject.
        self.assertEqual((largest_norm, NORM.high), (NORM_CAP, NORM_CAP))


class ExceptionalInputTests(unittest.TestCase):
    """Criterion 3 for the M0 reference; `fzknum` boundaries are in test_numeric_edges.py."""

    def test_signed_ties_follow_the_declared_rule(self) -> None:
        ties = (-24, -8, 8, 24)
        self.assertEqual([rounded(n, 16, "nearest-positive") for n in ties], [-1, 0, 1, 2])
        self.assertEqual([rounded(n, 16, "nearest-even") for n in ties], [-2, 0, 0, 2])

    def test_zero_negative_and_noninteger_denominators_rejected(self) -> None:
        bad: list[object] = [0, -1, -16, 16.0, Fraction(16), True, None]
        for d in bad:
            with self.subTest(d=d), self.assertRaisesRegex(ValueError, "positive-integer"):
                rounded(1, d)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "unsupported-rounding-profile"):
            rounded(1, 16, "toward-zero")  # type: ignore[arg-type]

    def test_out_of_domain_inputs_are_rejected_not_clipped(self) -> None:
        good: tuple[tuple[int, int], tuple[int, int], int] = ((16, -16), (-16, 16), 16)
        manuscript_step(*good)
        bad: list[object] = [17, -17, 1.0, float("nan"), float("inf"), True, Fraction(1), None]
        for value in bad:
            for w, x, y in [
                ((value, 0), (0, 0), 0),
                ((0, 0), (0, value), 0),
                ((0, 0), (0, 0), value),
            ]:
                with (
                    self.subTest(w=w, x=x, y=y),
                    self.assertRaisesRegex(ValueError, "manuscript-ch40-input-domain"),
                ):
                    manuscript_step(w, x, y)  # type: ignore[arg-type]
        for shape in [(), (1,), (1, 2, 3)]:
            with self.assertRaisesRegex(ValueError, "manuscript-ch40-input-domain"):
                manuscript_step(shape, (0, 0), 0)

    def test_field_encoding_boundaries(self) -> None:
        self.assertEqual([signed_field(z, 101, 50) for z in (-50, -1, 0, 50)], [51, 100, 0, 50])
        for value, modulus, bound in [(51, 101, 50), (-51, 101, 50), (0, 100, 50), (0, 101, -1)]:
            with self.assertRaisesRegex(ValueError, "bounded-signed-field-domain"):
                signed_field(value, modulus, bound)
        for residue in (-1, 101):
            with self.assertRaisesRegex(ValueError, "noncanonical-field-residue"):
                lift_field(residue, 101, 50)


class ScalarContractLedgerTests(unittest.TestCase):
    """The `fzknum-1.0.0` ledger, derived from the contract's ranges and formulas."""

    def test_ledger_equals_derivation(self) -> None:
        contract = json.loads((ROOT / "specs/numeric-contract-v1.json").read_text())
        value = Interval(*contract["input_integer_range"])
        count = Interval(*contract["client_count_range"])
        self.assertEqual((contract["scale"], contract["clients"]), (16, 3))

        def even(v: Interval, d: int) -> Interval:
            return Interval(rounded(v.low, d), rounded(v.high, d))  # rounding is monotone

        def three(v: Interval) -> Interval:
            return v.plus(v).plus(v)

        product = value.times(value)
        prediction = even(product, 16)
        residual = prediction.minus(value)
        scaled = residual.times(value)
        gradient = even(scaled, 16)
        step = even(gradient, 4)
        updated = value.minus(step)
        weighted = count.times(updated)
        # The aggregate is a rounded weighted mean, so it stays in the range of its inputs.
        derived = {
            "w,x,y": [value],
            "w*x": [product],
            "prediction": [prediction],
            "residual prediction-y": [residual],
            "residual*x": [scaled],
            "gradient": [gradient],
            "rounded gradient/4": [step],
            "local updated weight": [updated],
            "count*updated weight": [weighted],
            "sum numerator, sum counts": [three(weighted), three(count)],
            "aggregate": [updated],
        }
        rows = table_after("specs/NUMERIC-CONTRACT.md", "## Range ledger and no-wrap argument")
        ledger = {
            name: [Interval(int(a), int(b)) for a, b in re.findall(r"\[(-?\d+),(-?\d+)\]", cell)]
            for name, cell in rows
        }
        for name, intervals in derived.items():
            self.assertEqual(ledger.pop(name), intervals, name)
        self.assertEqual([*updated], contract["output_integer_range"])
        # The rest are the rounding gadget's own rows: every division's quotient fits.
        self.assertEqual(
            set(ledger), {"rounding gadget floor q", "r, d-1-r", "2r-d, comparison gap"}
        )
        quotient = ledger["rounding gadget floor q"][0]
        divisions = [(product, 16), (scaled, 16), (gradient, 4)]
        divisions += [(three(weighted), d) for d in range(3, 13)]
        for v, d in divisions:
            self.assertTrue(quotient.low <= v.low // d <= v.high // d <= quotient.high)
        doubled = [2 * r - d for d in range(1, 17) for r in range(d)]
        self.assertEqual(ledger["2r-d, comparison gap"][0], Interval(min(doubled), max(doubled)))


if __name__ == "__main__":
    unittest.main()
