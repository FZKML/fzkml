"""Current-runtime observer table and coalition knowledge (FZK-R024, #52)."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from itertools import product
from pathlib import Path

from fzkml_transcript import run_observers as ro
from fzkml_transcript.release_identity import ReleaseIdentityError

TABLE = ro.load_table()


class Files(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def add(self, *names: str) -> None:
        for name in names:
            path = self.out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def test_each_file_gets_its_row(self) -> None:
        rows = {
            "ab" * 32 + ".json": "receipt",
            "anchors.json": "setup-public",
            "authority/ledger.sqlite-wal": "authority-ledger",
            "published/" + "ab" * 32 + ".publication.json": "outbox-publication",
            "run/client-retry/client-2/material.json": "client-retry",
            "run-2/output/coordinator.1.stderr": "role-output",
            "run/metrics/authority-7.tmp": "role-metrics",
            "run/recipient-3.sqlite": "recipient-store",
        }
        self.add(*rows)
        self.assertEqual(ro.classify(self.out, TABLE), rows)

    def test_an_unlisted_file_is_refused(self) -> None:
        for name in ("run/dump.bin", "run/logs/deep/x.log", "ab.json", "run/recipient-4.sqlite"):
            with self.subTest(name):
                self.add(name)
                with self.assertRaises(ReleaseIdentityError) as error:
                    ro.classify(self.out, TABLE)
                self.assertEqual(error.exception.code, "unknown-run-artifact")
                self.assertIn(name, error.exception.__notes__[0])
                (self.out / name).unlink()

    def test_two_rows_for_one_file_are_refused(self) -> None:
        self.add("anchors.json")
        table = json.loads(json.dumps(TABLE))
        table["artifacts"][0]["paths"].append("anchors.json")
        with self.assertRaises(ReleaseIdentityError):
            ro.classify(self.out, table)


class Provers(unittest.TestCase):
    def test_three_prover_types_have_distinct_views_and_an_assumption(self) -> None:
        modes = {m["id"]: m for m in TABLE["provers"]["modes"]}
        self.assertEqual(
            set(modes), {"trusted-cluster", "outsourced-prover", "collaborative-prover"}
        )
        pairs = {(m["witness_view"]["one prover"], m["assumption"]) for m in modes.values()}
        self.assertEqual(len(pairs), 3)
        for mode in modes.values():
            self.assertTrue(
                set(mode["assumption"].split(" or ")) <= {"trust", "cryptographic", "attestation"}
            )
            self.assertEqual(mode["witness_view"]["all provers together"], "full")

    def test_declared_witness_is_the_rust_witness(self) -> None:
        source = (ro.ROOT / "crates/fzkml-core/src/aggregation/crypto.rs").read_text("utf-8")
        body = source.split("pub struct Witness {", 1)[1].split("}", 1)[0]
        fields = re.findall(r"(\w+):", body)
        self.assertEqual(fields, TABLE["provers"]["witness"])


class Coalitions(unittest.TestCase):
    def test_table_is_the_derived_result(self) -> None:
        for target, minimal in TABLE["coalitions"]["minimal"].items():
            self.assertEqual(ro.minimal_coalitions(target), minimal, target)

    def test_required_observers(self) -> None:
        """The six observers S02-E1 names."""
        for roles, expected in (
            (("public",), []),
            (("coordinator",), ["S"]),
            (("recipient-1",), []),
            (("coordinator", "recipient-1"), ["S"]),
            (("client-1",), ["u1"]),
            (("operator",), []),
            (("recipient-1", "recipient-3"), ["S", "u1", "u2", "u3"]),
            (("coordinator", "client-1", "client-3"), ["S", "u1", "u2", "u3"]),
            (("coordinator", "client-1", "recipient-2"), ["S", "u1"]),
        ):
            self.assertEqual(ro.learned(roles), expected, roles)

    def test_forms_agree_with_a_search_over_concrete_sharings(self) -> None:
        """No linear algebra: a coalition learns S or u_i when all sharings that agree with
        its view agree on it. ``box`` holds differences of two sharings. It has to reach 4 for
        the updates: with S, client 1 and recipient 2 known, u3 = 4 r2 stays free."""
        box = list(product(*[range(-4, 5)] * 3, *[range(-2, 3)] * 3))

        def value(form: ro.Form, x: tuple[int, ...]) -> int:
            return sum(int(a) * b for a, b in zip(form, x, strict=True))

        targets = {"S": ro.weighted_sum()} | {f"u{i}": ro.update(i) for i in (1, 2, 3)}
        for roles in (
            ("coordinator",),
            ("recipient-1",),
            ("coordinator", "recipient-1"),
            ("coordinator", "client-1", "recipient-2"),
            ("recipient-1", "recipient-2"),
            ("coordinator", "client-1", "client-3"),
        ):
            forms = [f for role in roles for f in ro.held(role)]
            hidden = [x for x in box if all(value(f, x) == 0 for f in forms)]
            fixed = [n for n, t in targets.items() if all(value(t, x) == 0 for x in hidden)]
            self.assertEqual(ro.learned(roles), fixed, roles)

    def test_unknown_role_is_refused(self) -> None:
        with self.assertRaises(ReleaseIdentityError):
            ro.held("recipient-4")


if __name__ == "__main__":
    unittest.main()
