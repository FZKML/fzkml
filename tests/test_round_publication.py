"""OS-32 (#219): digest-bound publication policy for accepted-round evidence."""

from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fzkml_ci.export import FORBIDDEN_FIELDS, PROJECTION_FIELDS
from fzkml_ci.publication import (
    FIXTURE_POLICY_ID,
    ROUND_POLICY_ID,
    authorize,
    authorize_round,
    check_allowlists,
    load_policy,
    policy_digest,
    round_candidate,
)
from fzkml_ci.validate import ROOT, Invalid


def table(**cells: str) -> dict[str, Any]:
    """Synthetic observer table in the proposed S02-E1 shape (DEC-9 recommendation)."""
    values = {field: "yes" for field in sorted(PROJECTION_FIELDS)}
    values.update({"weighted_sum": "no", "aggregate_shares": "no", "accepted_envelopes": "no"})
    values.update(cells)
    return {"fields": [{"field": k, "public": v} for k, v in values.items()]}


def approve(policy: dict[str, Any], digest: str | None = None) -> dict[str, Any]:
    approved = copy.deepcopy(policy)
    approved["status"] = "approved"
    approved["pending_producer_files"] = []
    approved["human_approval"] = {
        "reviewer": "synthetic-test-approver",
        "date": "2026-12-04",
        "scope": "Unit test fixture only",
        "policy_digest": digest or policy_digest(approved),
        "evidence_url": "https://github.com/FZKML/fzkml/issues/219",
    }
    return approved


EXPORT = {
    "model_id": "synthetic:pilot-a1-linear-model",
    "release_id": "a1" * 32,
    "roots": {"accepted_root": "b2" * 32},
}


class RoundPublicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = load_policy(ROUND_POLICY_ID)

    def test_checked_in_round_policy_is_proposed_and_digest_bound(self) -> None:
        self.assertEqual(self.policy["status"], "proposed")
        self.assertIsNone(self.policy["human_approval"])
        check_allowlists(self.policy, ROOT)
        receipt = round_candidate(EXPORT, self.policy, table())
        self.assertFalse(receipt["approved"])
        self.assertEqual(receipt["policy_digest"], policy_digest(self.policy))

    def test_round_policy_allowlist_equals_observer_public_column(self) -> None:
        with self.assertRaisesRegex(Invalid, "allowlist-differs-from-observer-public-column"):
            round_candidate(EXPORT, self.policy, table(roots="no"))
        with self.assertRaisesRegex(Invalid, "allowlist-differs-from-observer-public-column"):
            round_candidate(EXPORT, self.policy, table(context_id="yes"))

    def test_unresolved_question_cell_blocks_approved_status(self) -> None:
        unresolved = table(timing="?")
        round_candidate(EXPORT, self.policy, unresolved)  # proposed: recorded, not blocking
        with self.assertRaisesRegex(Invalid, "round-policy-unresolved-observer-cell"):
            round_candidate(EXPORT, approve(self.policy), unresolved)

    def test_round_policy_null_approval_raises_human_review_pending(self) -> None:
        with self.assertRaisesRegex(Invalid, "publication-policy-human-review-pending"):
            authorize_round(EXPORT, self.policy, table())

    def test_pending_producer_files_block_approved_status(self) -> None:
        approved = approve(self.policy)
        approved["pending_producer_files"] = ["specs/run/receipt-v1.json"]
        with self.assertRaisesRegex(Invalid, "round-policy-producer-pending"):
            round_candidate(EXPORT, approved, table())

    def test_approval_for_fixture_policy_digest_rejected_for_round_policy(self) -> None:
        fixture_digest = policy_digest(load_policy(FIXTURE_POLICY_ID))
        borrowed = approve(self.policy, digest=fixture_digest)
        with self.assertRaisesRegex(Invalid, "publication-policy-approval-drift"):
            authorize_round(EXPORT, borrowed, table())

    def test_weighted_sum_share_or_envelope_field_rejected(self) -> None:
        for field in ("weighted_sum", "aggregate_shares", "accepted_envelopes"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(Invalid, "round-export-forbidden-field"):
                    round_candidate(dict(EXPORT, **{field: 1}), self.policy, table())
                widened = copy.deepcopy(self.policy)
                widened["public_fields"].append(field)
                with self.assertRaisesRegex(Invalid, "forbidden-field-allowlisted"):
                    round_candidate(EXPORT, widened, table(**{field: "yes"}))
        with self.assertRaisesRegex(Invalid, "round-export-field-not-allowlisted"):
            round_candidate(dict(EXPORT, context_id="00"), self.policy, table())

    def test_round_producer_drift_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "producer.py").write_text("# synthetic producer\n")
            (root / "schema.json").write_text("{}\n")

            def checksum(name: str) -> str:
                return "sha256:" + hashlib.sha256((root / name).read_bytes()).hexdigest()

            policy = copy.deepcopy(self.policy)
            policy["producer_files"] = {"producer.py": checksum("producer.py")}
            policy["schemas"] = {"schema.json": checksum("schema.json")}
            approved = approve(policy)
            receipt = authorize_round(EXPORT, approved, table(), root)
            self.assertTrue(receipt["approved"])
            self.assertEqual(receipt["human_policy_approver"], "synthetic-test-approver")
            (root / "producer.py").write_text("# changed unreviewed producer\n")
            with self.assertRaisesRegex(Invalid, "publication-producer-or-schema-drift"):
                authorize_round(EXPORT, approved, table(), root)

    def test_fixture_policy_behaviour_unchanged(self) -> None:
        fixture = load_policy(FIXTURE_POLICY_ID)
        self.assertEqual(fixture["status"], "proposed")
        check_allowlists(fixture, ROOT)
        with self.assertRaisesRegex(Invalid, "human-review-pending"):
            authorize({}, {}, fixture)
        with self.assertRaisesRegex(Invalid, "publication-policy-fields"):
            authorize({}, {}, self.policy)
        with self.assertRaisesRegex(Invalid, "publication-policy-fields"):
            authorize_round(EXPORT, fixture, table())

    def test_policy_check_is_stateless_across_reruns(self) -> None:
        first = round_candidate(EXPORT, self.policy, table())
        second = round_candidate(EXPORT, load_policy(ROUND_POLICY_ID), table())
        self.assertEqual(first, second)

    def test_round_policy_matches_exporter_projection(self) -> None:
        # OS-24 (#212) exporter and this policy must name one allowlist and forbid its fields.
        self.assertEqual(set(self.policy["public_fields"]), set(PROJECTION_FIELDS))
        self.assertTrue(set(self.policy["forbidden_fields"]) >= set(FORBIDDEN_FIELDS))

    def test_pending_producers_move_to_digests_once_on_main(self) -> None:
        # A producer listed as pending must not exist yet; once it lands it is bound by
        # digest, so the policy never names a file that a reviewer cannot pin.
        for relative in self.policy["pending_producer_files"]:
            with self.subTest(pending=relative):
                self.assertFalse((ROOT / relative).exists())
        bound = set(self.policy["producer_files"]) | set(self.policy["schemas"])
        for relative in (
            "specs/run/receipt-v1.json",
            "crates/fzkml-core/src/bin/fzkml-verify.rs",
            "crates/fzkml-core/src/aggregation/receipt.rs",
        ):
            with self.subTest(bound=relative):
                self.assertIn(relative, bound)


if __name__ == "__main__":
    unittest.main()
