"""Lifecycle contract of the pilot-a1 artifacts (#193, #196). Synthetic runs only."""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import data_policy as dp
from python.fzkml_math import lifecycle as lc


class Lifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.contract = lc.load()
        self.policy = lc.policy(self.contract)

    def problems(self) -> list[str]:
        return lc.problems(self.contract, self.policy)

    def row(self, name: str) -> dict[str, Any]:
        value: dict[str, Any] = self.contract["artifacts"][name]
        return value

    def test_contract_agrees_with_the_draft_policy_and_the_runtime(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_every_policy_artifact_needs_a_row(self) -> None:
        del self.contract["artifacts"]["role-logs"]
        self.assertIn("role-logs: not-in-contract", self.problems())
        self.contract = lc.load()
        self.policy["artifacts"] = [a for a in self.policy["artifacts"] if a["id"] != "role-logs"]
        self.assertIn("role-logs: not-in-policy", self.problems())

    def test_accounting_history_can_never_become_deletable(self) -> None:
        procedure = {"precondition": "on request", "how": "by hand", "state": "manual"}
        kinds = lc.classes(self.contract, self.policy)
        for name in self.contract["artifacts"]:
            if kinds[name] not in lc.RETAINED:
                continue
            self.contract = lc.load()
            self.row(name)["delete"] = procedure
            self.assertEqual(
                self.problems(),
                [f"{name}: retained-class-is-deletable", f"{name}: deletion-breaks-verification"],
            )

    def test_mutations_are_refused(self) -> None:
        cases: list[tuple[str, dict[str, Any], str]] = [
            ("role-logs", {"readers": []}, "unknown-reader"),
            ("role-logs", {"readers": ["anyone"]}, "unknown-reader"),
            ("role-logs", {"copies": ["role-logs"]}, "unknown-copy"),
            ("role-logs", {"copies": ["a backup"]}, "unknown-copy"),
            ("role-logs", {"delete": None}, "deletable-class-without-procedure"),
            ("role-logs", {"effect_of_loss": "exposure-understated"}, "deletion-breaks-verif"),
            ("role-logs", {"effect_of_loss": "fine"}, "unknown-effect"),
            ("ledger-events", {"effect_of_loss": "none"}, "retained-without-reason"),
        ]
        for name, change, code in cases:
            self.contract = lc.load()
            self.row(name).update(change)
            self.assertTrue(any(p.startswith(f"{name}: {code}") for p in self.problems()), change)
        for key, value, code in (
            ("precondition", "", "deletion-without-precondition"),
            ("state", "soon", "unknown-deletion-state"),
            ("how", "fzkml-run forget-everything", "command-not-in-runtime"),
        ):
            self.contract = lc.load()
            self.row("recipient-private-packet")["delete"][key] = value
            self.assertEqual(self.problems(), [f"recipient-private-packet: {code}"])

    def test_a_pending_command_must_exist_once_it_is_called_implemented(self) -> None:
        self.row("client-retry-cache")["delete"]["state"] = "implemented"
        self.assertEqual(
            lc.problems(self.contract, self.policy, '"recipient-forget" => {}'),
            ["client-retry-cache: command-not-in-runtime"],
        )
        runtime = '"recipient-forget" => {} "client-forget" => {}'
        self.assertEqual(lc.problems(self.contract, self.policy, runtime), [])

    def test_sealed_packets_are_gone_only_when_both_copies_are(self) -> None:
        one = {"recipient-private-packet"}
        self.assertEqual(
            lc.remaining_copies(self.contract, one),
            {"recipient-private-packet": ["client-retry-cache"]},
        )
        self.assertEqual(lc.remaining_copies(self.contract, one | {"client-retry-cache"}), {})
        rows = lc.remaining_copies(self.contract, {"client-source-partition"})
        self.assertTrue(rows["client-source-partition"][0].startswith("external: "))

    def test_undecided_deletions_name_no_command(self) -> None:
        """Keys and interrupted copies have no accepted rule, so nothing may claim one."""
        kinds = lc.classes(self.contract, self.policy)
        undecided = {
            name
            for name, row in self.contract["artifacts"].items()
            if row["delete"] and row["delete"]["state"] == "undecided"
        }
        self.assertEqual(
            undecided,
            {
                "active-authority-key",
                "active-private-keys",
                "set-aside-authority-key",
                "interrupted-ledger-copy",
            },
        )
        for name in undecided:
            self.assertNotIn("fzkml-run", self.row(name)["delete"]["how"])
            self.assertIn(kinds[name], {"key-custody (DEC-5)", "not decided"})
        # `rotate_authority` keeps an abandoned key because another ledger may still use it.
        effect = self.row("set-aside-authority-key")["effect_of_loss"]
        self.assertEqual(effect, "ledger-cannot-continue")

    def test_deadlines_follow_the_policy_and_are_left_to_the_operator(self) -> None:
        for name, change, code in (
            ("terminal-deletable", {"days": 8}, "deadline-differs-from-policy"),
            ("operational-deletable", {"enforced_by": "runtime"}, "no-program-enforces-deadlines"),
        ):
            self.contract = lc.load()
            self.contract["deadlines"][name].update(change)
            self.assertEqual(self.problems(), [f"{name}: {code}"])
        self.contract = lc.load()
        del self.contract["deadlines"]["operational-deletable"]
        self.assertEqual(self.problems(), ["operational-deletable: deadline-missing"])

    def test_overdue_has_exact_limits(self) -> None:
        contract = lc.load()
        for kind, days in (("terminal-deletable", 7), ("operational-deletable", 30)):
            self.assertFalse(lc.overdue(contract, kind, days))
            self.assertTrue(lc.overdue(contract, kind, days + 0.01))
        for kind in ("receipt-evidence", "observation-permanent", "source-deletable"):
            self.assertFalse(lc.overdue(contract, kind, 10_000))

    def test_topics_and_fields_are_complete(self) -> None:
        self.contract["topics"].pop("deletion-requests")
        self.contract["fields"][0]["private_opening"] = None
        self.contract["fields"][2]["changes"] = "sometimes"
        self.assertEqual(
            self.problems(),
            ["field:snapshot: opening-incomplete", "field:schema: unknown-scope", "topics-differ"],
        )

    def test_nobody_approves_their_own_run_or_request(self) -> None:
        owner = self.contract["request_rules"]["approved_by"]
        self.assertTrue(lc.may_approve(self.contract, owner, "client-1", "operator"))
        self.assertFalse(lc.may_approve(self.contract, owner, owner, "operator"))
        self.assertFalse(lc.may_approve(self.contract, owner, "client-1", owner))
        self.assertFalse(lc.may_approve(self.contract, "client-2", "client-1", "operator"))
        second = copy.deepcopy(self.contract)
        second["request_rules"]["second_approver"] = "deputy"
        self.assertTrue(lc.may_approve(second, "deputy", "client-1", owner))
        # The owner operates the pilot runs, so today nobody can approve a request for them.
        operator = self.contract["request_rules"]["pilot_operator"]
        self.assertEqual(operator, owner)
        for approver in (owner, "client-1", "deputy"):
            self.assertFalse(lc.may_approve(self.contract, approver, "client-2", operator))

    def test_synthetic_deletion_follows_the_contract_and_keeps_the_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            dp.make_synthetic_run(root)
            before = {i["location"]: i for i in dp.inventory(root)}
            dp.execute(dp.load_policy(), root, Path(tmp) / "log.jsonl")
            after = {i["location"]: i for i in dp.inventory(root)}
        gone = {before[name]["artifact"] for name in set(before) - set(after)}
        self.assertLessEqual(
            {"client-source-partition", "client-snapshot-opening", "recipient-private-packet"}, gone
        )
        for name in gone:
            self.assertIsNotNone(self.row(name)["delete"], name)
        for location, item in before.items():
            if self.row(item["artifact"])["delete"] is None:
                self.assertEqual(after[location], item)

    def test_the_document_lists_every_artifact(self) -> None:
        text = (lc.ROOT / "docs/LIFECYCLE-PILOT-A1.md").read_text(encoding="utf-8")
        for name in self.contract["artifacts"]:
            self.assertIn(f"| `{name}` |", text)


if __name__ == "__main__":
    unittest.main()
