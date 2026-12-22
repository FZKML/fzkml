"""FZK-R029 (#57): complete observer-transcript accounting for pilot-a1.

Classification coverage of the #194 observer table and a charged fixed-cohort ledger
scenario under the target #55 design, on the existing durable ReferenceAccountant.
Reference calculation; nothing is integrated and independent review is pending.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

from fzkml_transcript.ledger import ReferenceAccountant
from python.fzkml_math import pilot_accounting as pa
from python.fzkml_math import pilot_mechanism as pm

CAP = F(1)


class Classification(unittest.TestCase):
    def test_every_readable_view_is_classified(self) -> None:
        pa.require_complete()
        self.assertEqual(set(pa.TABLE), pa.view_keys())

    def test_missing_or_stale_rows_are_refused(self) -> None:
        views = json.loads(pm.VIEWS_PATH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "views.json"
            extra = copy.deepcopy(views)
            extra["views"].append({"observer": "public", "item": "run-events", "access": "all"})
            path.write_text(json.dumps(extra), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unclassified-observation"):
                pa.require_complete(path)
            fewer = copy.deepcopy(views)
            fewer["views"] = [v for v in fewer["views"] if v["item"] != "timing"]
            path.write_text(json.dumps(fewer), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "stale-classification"):
                pa.require_complete(path)

    def test_today_agrees_with_the_observer_table(self) -> None:
        views = json.loads(pm.VIEWS_PATH.read_text(encoding="utf-8"))["views"]
        differs = set()
        for v in views:
            label = v.get("class57", "")
            if label.startswith(pa.CLASSES):
                cls = next(c for c in pa.CLASSES if label.startswith(c))
                if pa.TABLE[(v["observer"], v["item"])].today != cls:
                    differs.add((v["observer"], v["item"]))
        # Finding A4: the #194 row labels the share by its permit row; the share itself is
        # held under held-shares-and-aggregate-share, which the ledger classes as hidden.
        self.assertEqual(differs, set(pa.TABLE_CORRECTIONS))

    def test_clean_sum_observers_today(self) -> None:
        # Every observer the #55 record lists as seeing the clean S has an unprotected view.
        today = pa.no_unprotected_view("today")
        for observer in pm.exposed_observers():
            self.assertFalse(today[observer], observer)
        self.assertTrue(today["recipient-j"])

    def test_target_protects_only_public_and_clients(self) -> None:
        target = pa.no_unprotected_view("target")
        self.assertEqual(
            {o for o, ok in target.items() if ok}, {"client-j", "public", "recipient-j"}
        )
        # Finding A1: removing weighted_sum is not enough while shares reconstruct S.
        for observer in ("coordinator", "auditor"):
            self.assertEqual(
                pa.TABLE[(observer, "aggregate-share")].target, "explicitly-unprotected"
            )
        self.assertEqual(pa.TABLE[("public", "released-model")].target, "accounted-release")
        self.assertEqual(
            [k for k, e in pa.TABLE.items() if e.target == "accounted-release"],
            [("public", "released-model")],
        )


class Ledger(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def accountant(self, rounds: int = 2, create: bool = True) -> ReferenceAccountant:
        return ReferenceAccountant(
            self.dir / "public.jsonl", pa.policy("public", CAP, rounds), create=create
        )

    def test_scenario_charges_aborts_and_blocks_on_exhaustion(self) -> None:
        result = pa.scenario(self.dir)
        outcome = dict(result["steps"])
        self.assertTrue(all(v == "recorded" for k, v in outcome.items() if not k.startswith("r3")))
        self.assertEqual(
            outcome["r3 retry reservation"], "refused: privacy composition budget exhausted"
        )
        per_round = pa.contract(CAP).epsilon
        self.assertEqual(
            F(result["summary"]["epsilon"]), 2 * per_round
        )  # r2 aborted, still charged
        self.assertEqual(result["summary"]["events"], 7)

    def test_charge_is_the_unamplified_55_bound(self) -> None:
        mech = pa.contract(CAP)
        self.assertEqual(
            mech.epsilon, F(200 * (2**16 - pm.calibrate(200, CAP)), pm.calibrate(200, CAP))
        )
        self.assertLessEqual(mech.epsilon, CAP)
        pa.require_unamplified(mech, CAP)
        cheaper = dataclasses.replace(mech, epsilon=mech.epsilon / 2)
        with self.assertRaisesRegex(ValueError, "amplification-claim-not-supported"):
            pa.require_unamplified(cheaper, CAP)
        record = pa.policy("public", CAP, 2).record()
        self.assertEqual(record["amplification"], "none")
        self.assertEqual(record["fixed_cohort"], sorted(pa.COHORT))

    def test_retry_replays_and_application_reuse(self) -> None:
        acct = self.accountant()
        first = acct.authorize(pa.charge("r1", CAP))
        self.assertEqual(acct.authorize(pa.charge("r1", CAP)), first)  # same event: no new charge
        self.assertEqual(F(acct.summary()["epsilon"]), pa.contract(CAP).epsilon)
        reused = dataclasses.replace(
            pa.charge("r1", CAP), event_id="synthetic:r1:again", output_id="synthetic:r1:other"
        )
        with self.assertRaisesRegex(ValueError, "reused mechanism application"):
            acct.authorize(reused)

    def test_recovery_keeps_the_spent_budget(self) -> None:
        acct = self.accountant()
        acct.authorize(pa.charge("r1", CAP))
        acct.authorize(pa.charge("r2", CAP))
        reopened = self.accountant(create=False)
        self.assertEqual(F(reopened.summary()["epsilon"]), 2 * pa.contract(CAP).epsilon)
        with self.assertRaisesRegex(ValueError, "budget exhausted"):
            reopened.authorize(pa.charge("r3", CAP))
        with self.assertRaises(FileExistsError):
            self.accountant(create=True)  # never reinitialized over a spent journal
        with self.assertRaisesRegex(ValueError, "policy/observer mismatch"):
            self.accountant(rounds=5, create=False)  # a larger budget is a different policy

    def test_unprotected_observation_blocks_protected_release(self) -> None:
        acct = self.accountant(rounds=3)
        acct.authorize(pa.charge("r1", CAP))
        acct.authorize(pa.private_abort("r1"))
        with self.assertRaisesRegex(ValueError, "unprotected transcript blocks"):
            acct.authorize(pa.charge("r2", CAP))
        self.assertTrue(acct.summary()["unprotected_transcript"])

    def test_model_needs_its_charged_parent(self) -> None:
        acct = self.accountant()
        with self.assertRaisesRegex(ValueError, "unknown prior output"):
            acct.authorize(pa.model("r1"))
        acct.authorize(pa.charge("r1", CAP))
        acct.authorize(pa.model("r1"))
        changed = dataclasses.replace(pa.redelivery("r1", 1), payload_digest="0" * 64)
        with self.assertRaisesRegex(ValueError, "redelivery payload differs"):
            acct.authorize(changed)

    def test_withdrawn_entropy_blocks_the_contract(self) -> None:
        mech = pa.contract(CAP)
        assert mech.entropy_policy is not None
        policy = dataclasses.replace(mech.entropy_policy, retry_rule="retry-until-accepted")
        bad = dataclasses.replace(mech, entropy_policy=policy)
        with self.assertRaisesRegex(ValueError, "assumption unavailable"):
            bad.record()


class Record(unittest.TestCase):
    def test_record_matches_recomputation(self) -> None:
        record = pa.load_record()
        self.assertEqual(record["results"], pa.summary())
        self.assertEqual(record["classification"], pa.table_record())
        self.assertEqual(record["mechanism_version"], pm.VERSION)


if __name__ == "__main__":
    unittest.main()
