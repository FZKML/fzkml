"""Joined reference for noise, entropy bindings, accounting and aborts (#55, #56, #57)."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from fractions import Fraction
from itertools import product
from pathlib import Path

from python.fzkml_math import pilot_accounting as pa
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_release_plan as rp
from python.fzkml_math import pilot_sensitivity as ps

ROOT = Path(__file__).resolve().parents[1]
CAP = Fraction(1)
SMALL = pm.Mechanism(3, 4, 41)


def seed(n: int) -> bytes:
    return bytes([n]) * 32


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class EntropyJournalTests(Scratch):
    def journal(self, create: bool = False) -> rp.EntropyJournal:
        return rp.EntropyJournal(self.dir / "entropy.jsonl", pa.POLICY, create=create)

    def bind(self, **changes: str) -> None:
        base = {
            "release": "r1",
            "context": "c1",
            "contributor": "authority",
            "instance": "e1",
            "seed_tag": rp.seed_tag(seed(1)),
        }
        self.journal().bind(**base | changes)

    def test_reuse_is_refused_after_a_restart(self) -> None:
        self.journal(create=True)
        self.bind()
        self.bind()  # an identical repeat changes nothing
        self.assertEqual(len(self.journal().rows()), 1)
        fresh = {"instance": "e2", "seed_tag": rp.seed_tag(seed(2))}
        for changes, message in (
            ({"context": "c2"}, "cannot change"),
            ({"instance": "e2"}, "cannot change"),
            ({"seed_tag": rp.seed_tag(seed(2))}, "cannot change"),
            ({"contributor": "client-1", "context": "c2"} | fresh, "cannot change"),
            ({"release": "r2", "seed_tag": rp.seed_tag(seed(2))}, "instance reused"),
            ({"release": "r2", "instance": "e2"}, "seed reused"),
            ({"contributor": "client-1", "instance": "e2"}, "seed reused"),
            ({"release": "r2", "instance": "e2", "seed_tag": "short"}, "seed tag"),
            ({"release": ""}, "required"),
        ):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, message):
                self.bind(**changes)
        self.assertEqual(len(self.journal().rows()), 1)
        self.bind(release="r2", **fresh)
        self.assertEqual(self.journal().contributors("r2"), {"authority"})

    def test_damage_and_reset_are_refused(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.journal()  # recovery never starts an empty journal
        self.journal(create=True)
        for n in (1, 2, 3):
            self.bind(release=f"r{n}", instance=f"e{n}", seed_tag=rp.seed_tag(seed(n)))
        with self.assertRaises(FileExistsError):
            self.journal(create=True)
        path = self.dir / "entropy.jsonl"
        good = path.read_bytes()
        lines = good.splitlines(keepends=True)
        for name, data in {
            "edited": good.replace(b'"e2"', b'"e9"'),
            "row removed": lines[0] + lines[2],
            "reordered": lines[1] + lines[0] + lines[2],
            "torn": good[:-5],
        }.items():
            with self.subTest(name):
                path.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "entropy journal"):
                    self.journal()

    def test_seed_tag_and_policy(self) -> None:
        for bad in (b"", seed(1)[:31], "0" * 32):
            with self.assertRaisesRegex(ValueError, "32-byte"):
                rp.seed_tag(bad)  # type: ignore[arg-type]
        self.assertNotIn(seed(1).hex(), rp.seed_tag(seed(1)))
        from python.fzkml_math.pilot_entropy import violated

        with self.assertRaisesRegex(ValueError, "unavailable"):
            rp.EntropyJournal(
                self.dir / "x", violated(pa.POLICY, "hidden_from_observer"), create=True
            )
        self.assertFalse((self.dir / "x").exists())


class RoundBookTests(Scratch):
    def book(
        self, create: bool = False, who: frozenset[str] = frozenset({"authority"})
    ) -> rp.RoundBook:
        return rp.RoundBook(self.dir, CAP, 2, who, create=create)

    def test_six_observers_have_separate_journals(self) -> None:
        book = self.book(create=True)
        self.assertEqual(len(rp.OBSERVERS), 6)
        self.assertEqual(book.protected(), ["public", "honest-client", "recipient"])
        book.reserve("r1", "c1", {"authority": seed(1)})
        book.release("r1")
        charge = pa.contract(CAP).epsilon
        for name, spent in book.spent().items():
            summary = book.journals[name].summary()
            self.assertEqual(spent, charge if name in book.protected() else 0)
            self.assertEqual(summary["unprotected_transcript"], name not in book.protected())
            self.assertEqual(summary["observer"], "synthetic:" + name)

    def test_aborts_and_missing_noise_keep_their_charge(self) -> None:
        who = frozenset({"client-1", "client-2"})
        book = self.book(create=True, who=who)
        book.reserve("r1", "c1", {"client-1": seed(1)})  # client-2 dropped out
        with self.assertRaisesRegex(ValueError, "noise share missing"):
            book.release("r1")
        book.abort("r1")
        with self.assertRaises(ValueError):
            book.release("r1")
        book = self.book(who=who)  # restart
        book.reserve("r2", "c2", {"client-1": seed(2), "client-2": seed(3)})
        book.abort("r2")
        with self.assertRaisesRegex(ValueError, "aborted reservation"):
            book.release("r2")
        self.assertEqual(book.spent()["public"], 2 * pa.contract(CAP).epsilon)
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            book.reserve("r3", "c3", {"client-1": seed(4), "client-2": seed(5)})
        self.assertEqual(book.entropy.contributors("r3"), frozenset())

    def test_seed_reuse_leaves_a_charge_and_no_release(self) -> None:
        book = self.book(create=True)
        book.reserve("r1", "c1", {"authority": seed(1)})
        book.release("r1")
        with self.assertRaisesRegex(ValueError, "released round cannot abort"):
            book.abort("r1")
        with self.assertRaisesRegex(ValueError, "seed reused"):
            book.reserve("r2", "c2", {"authority": seed(1)})
        self.assertEqual(book.spent()["public"], 2 * pa.contract(CAP).epsilon)
        with self.assertRaisesRegex(ValueError, "noise share missing"):
            book.release("r2")

    def test_crash_after_a_partial_charge_resumes_once(self) -> None:
        book = self.book(create=True)
        book.journals["public"].authorize(pa.charge("r1", CAP))  # crash: others not charged
        book = self.book()
        for _ in range(2):
            book.reserve("r1", "c1", {"authority": seed(1)})
            book.release("r1")
        self.assertEqual({book.spent()[n] for n in book.protected()}, {pa.contract(CAP).epsilon})

    def test_no_contributor_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "contributor"):
            self.book(create=True, who=frozenset())


class LawTests(unittest.TestCase):
    def test_abort_after_seeing_noise_needs_every_charge(self) -> None:
        one = SMALL.exp_epsilon(2)

        def accept(r: int) -> bool:
            return r == -15 or r >= 1

        for attempts in (1, 2, 3):
            laws = [rp.abort_and_retry_law(SMALL, s, accept, attempts) for s in (0, 2)]
            self.assertTrue(all(sum(law.values()) == 1 for law in laws))
            ratio = rp.max_ratio(*laws)
            assert ratio is not None
            self.assertLessEqual(ratio, one**attempts)
            # One charge is enough for one attempt and too little for more.
            self.assertEqual(ratio > one, attempts > 1)

    def test_two_releases_about_the_same_record_need_two_charges(self) -> None:
        """The second round starts from the first released model, as a real chain does."""
        one = SMALL.exp_epsilon(1)
        joint = []
        for changed in (0, 1):  # the same client's record moves both weighted sums by one
            law: dict[tuple[int, int], Fraction] = {}
            for first, p in SMALL.output_law(changed).items():
                for second, q in SMALL.output_law(changed + first % 3).items():
                    law[first, second] = p * q
            self.assertEqual(sum(law.values()), 1)
            joint.append(law)
        ratio = rp.max_ratio(*joint)
        assert ratio is not None
        self.assertGreater(ratio, one)
        self.assertLessEqual(ratio, one**2)

    def test_two_releases_with_the_same_noise_have_no_bound(self) -> None:
        noise = SMALL.output_law(0)
        # The sums are (0, 0) or (0, 1). The difference of the two outputs tells which.
        same = {(r, r): p for r, p in noise.items()}
        moved = {(r, SMALL.center(r + 1)): p for r, p in noise.items()}
        self.assertIsNone(rp.max_ratio(same, moved))

    def test_law_matches_every_pair_of_draws(self) -> None:
        mech = pm.Mechanism(1, 2, 7)
        law = mech.output_law(1)
        brute: dict[tuple[int, int | None], Fraction] = {}
        for first, second in product(law, repeat=2):
            key: tuple[int, int | None] = (
                (0, first) if first >= 2 else (1, second) if second >= 2 else (2, None)
            )
            brute[key] = brute.get(key, Fraction(0)) + law[first] * law[second]
        self.assertEqual(rp.abort_and_retry_law(mech, 1, lambda r: r >= 2, 2), brute)
        with self.assertRaises(ValueError):
            rp.abort_and_retry_law(mech, 1, lambda r: True, 0)

    def test_changing_public_cohort_costs_only_the_rounds_with_the_client(self) -> None:
        cohorts = [frozenset("abc"), frozenset("abd"), frozenset("acd")]
        seen = rp.rounds_seen(cohorts)
        self.assertEqual(seen, {"a": 3, "b": 2, "c": 2, "d": 2})
        mech = pm.Mechanism(1, 2, 5)
        base = [0, 1, -1]  # weighted sum of each round without the changed record
        for client, count in seen.items():
            changed = [s + (1 if client in c else 0) for s, c in zip(base, cohorts, strict=True)]
            laws = [[mech.output_law(s) for s in sums] for sums in (base, changed)]
            joint = [
                {
                    key: law[0][key[0]] * law[1][key[1]] * law[2][key[2]]
                    for key in product(range(-2, 3), repeat=3)
                }
                for law in laws
            ]
            ratio = rp.max_ratio(*joint)
            assert ratio is not None
            self.assertGreater(ratio, 1)
            self.assertLessEqual(ratio, mech.exp_epsilon(1) ** count)
            self.assertLessEqual(count, len(cohorts))  # charging everyone is never too low

    def test_cohort_chosen_from_private_data_has_no_bound(self) -> None:
        # The client joins only if its value is positive; the public roster then reveals it.
        laws = [{("a", "b", "c") if x > 0 else ("a", "b"): Fraction(1)} for x in (1, -1)]
        self.assertIsNone(rp.max_ratio(*laws))

    def test_entity_at_several_clients(self) -> None:
        self.assertEqual([rp.entity_sensitivity(n) for n in (1, 2, 3)], [200, 400, 600])
        self.assertEqual(rp.entity_sensitivity(1), pa.sensitivity())
        low, high = min(ps.reachable(-32)), max(ps.reachable(-32))
        sums = [ps.decode((4, 4, 4), (u, u, u))[0] for u in (low, high)]
        self.assertEqual(sums[1] - sums[0], 600)
        for bad in (0, 4):
            with self.assertRaises(ValueError):
                rp.entity_sensitivity(bad)

    def test_wrapping_modulus_is_refused_at_release(self) -> None:
        wrapping = pm.Mechanism(1, 2, 817)
        self.assertEqual(wrapping.center(408 + 1), -408)
        with self.assertRaisesRegex(ValueError, "modulus-wrap-bound"):
            pm.release(wrapping, 0, (1, 1, 1), ((0, 0),) * 3)


class PacketTests(unittest.TestCase):
    def test_packet_table_matches_the_calculation(self) -> None:
        text = (ROOT / "docs/DP-DECISION-PACKET.md").read_text("utf-8")
        rows = re.findall(
            r"^\| (\d+) \| (\d+) \| ([\d/]+) \| (\d+) \| ([\d.]+) \| (\d+) \|$", text, re.M
        )
        self.assertEqual(len(rows), 9)
        for total, rounds, per_round, sigma, unchanged, clients in rows:
            row = rp.budget_row(Fraction(total), int(rounds))
            self.assertEqual(
                [row[k] for k in ("per_round", "sigma_sum", "clients_for_half_unit")],
                [per_round, int(sigma), int(clients)],
            )
            self.assertEqual(row["within_half_unit"], float(unchanged))
            self.assertEqual(row["wraps_below_2^-64"], (total, rounds) != ("1", "10"))

    def test_every_accounting_rule_names_tests_that_exist(self) -> None:
        text = (ROOT / "docs/DP-DECISION-PACKET.md").read_text("utf-8")
        section = text.split("## Accounting rules and their tests")[1].split("\n## ")[0]
        rows = re.findall(r"^\| ([A-Z][^|]+) \| ((?:`[\w.]+`(?:, )?)+) \|$", section, re.M)
        self.assertEqual(len(rows), 10)
        for rule, names in rows:
            for name in re.findall(r"`([\w.]+)`", names):
                file, test = name.split(".")
                source = (ROOT / f"tests/{file}.py").read_text("utf-8")
                self.assertIn(f"def {test}(self)", source, rule)

    def test_receipt_request_names_the_current_files_and_no_dp(self) -> None:
        path = ROOT / "specs/privacy/receipt-privacy-statement-request-v1.json"
        request = json.loads(path.read_text("utf-8"))
        self.assertEqual(request["value"]["label"], "no-dp")
        for name, file in request["files"].items():
            digest = hashlib.sha256((ROOT / file).read_bytes()).hexdigest()
            self.assertEqual(request["value"][name]["sha256"], digest)
            self.assertEqual(Path(file).stem, request["value"][name]["id"])

    def test_gaussian_crossover(self) -> None:
        for total, first in ((1, 14), (4, 16), (16, 21)):
            better = [
                rp.gaussian_sigma(total, n, 1e-6) < rp.budget_row(Fraction(total), n)["sigma_sum"]
                for n in (first - 1, first)
            ]
            self.assertEqual(better, [False, True], total)

    def test_unsupported_claims_match_the_accounting_table(self) -> None:
        text = (ROOT / "specs/privacy/unsupported-claims-v1.md").read_text("utf-8")
        ids = re.findall(r"^\| (U\d+) \|", text, re.M)
        self.assertEqual(ids, [f"U{n}" for n in range(1, len(ids) + 1)])
        clean = {o for (o, i), e in pa.TABLE.items() if i == "aggregate-share" and e.today == pa.U}
        self.assertEqual(clean, {"coordinator", "authority", "auditor"})  # U3
        self.assertEqual(json.loads(json.dumps(pa.summary()["counts"]["today"]))[pa.A], 0)  # U1


if __name__ == "__main__":
    unittest.main()
