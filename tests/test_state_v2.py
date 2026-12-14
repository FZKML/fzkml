"""Independent Python model of Context/State v2 identity against Rust known answers (#193).

Known answers were printed by the Rust code of PR #244 (head 83deb2a, `State::new(m).id()`,
`synthetic_fixture_digests()`, `pilot_consent_policy_digest()`) and taken from its frozen
vector `specs/vectors/pilot-a1/round.json` + `positive-001/envelope.json` (`context_id`).
#296 pins consent policy 0.3.0: the policy digest, State ids and `State::new(0)` JSON were
printed again by `State::new(m)` on that branch; the frozen vector keeps policy 0.2.0.
They are reference values, not review. Codes are asserted by value; the three v2 codes that
`specs/rejection-codes-v1.json` on main does not yet list are the ones #244 registers.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math import data_binding as db
from python.fzkml_math import state_v2 as v2
from python.fzkml_math.data_lineage import Policy, snapshot, synthetic_parts
from python.fzkml_math.data_policy import load_policy, policy_digest

ROOT = Path(__file__).resolve().parents[1]
CODES = {
    c["code"]
    for c in json.loads((ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))[
        "codes"
    ]
}
REGISTERED_BY_244 = {
    "unregistered-model",
    "initialization-digest-mismatch",
    "parent-release-mismatch",
}

RUST_PREPROCESSING = "c99e42d966131885d57481ef92fcc335bc8a25e2039b6a7f4d71c84b28dffbf3"
RUST_SNAPSHOT = "3ab7121771b91a3a8e0d2dfd3dc9d9096f7845396dd9c283afdd7da84a9f82f1"
RUST_POLICY = "3db65f5c0fa19a56b4c10cf55c386b2b329a4a284088ecf296fc0523fd4a831e"
# Consent policy 0.2.0, still pinned: the frozen pilot-a1 vectors were made under it (#296).
VECTOR_POLICY = "89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7"
RUST_STATE_IDS = {
    0: "646eb7ab8b822165ffcd9e67b66f089dd0421d49b1d848c73fc7d93d85cf6b99",
    9: "75aeb35319d388b505e28325e4c193b429915d32e7bfde2679431411d8596b30",
    -32: "79f346d097af49d30dc41a828edfa9a03e9b489e8fb460376b3882436fd3b0fe",
    8: "dc10cd2773c5dd59569472e5bc5ba0c082cd75fbca211f2a64e5ac77b730fd79",
}
# Rust `State::new(0)` serialized by serde_json (PR #244 probe).
RUST_STATE_0_JSON = (
    '{"version":2,"sequence":0,"model_id":"pilot-a1-scalar","model_version":"1","model":0,'
    '"optimizer":"sgd-rne-v1","momentum":null,"error_feedback":null,"preprocessing":[201,158,'
    "66,217,102,19,24,133,213,116,129,239,146,252,195,53,188,138,37,226,3,155,106,127,77,113,"
    '200,75,40,223,251,243],"initialization":[32,50,25,94,79,214,175,41,159,94,202,233,31,174,'
    "2,118,216,254,162,104,65,70,243,17,114,142,245,122,17,210,225,112],"
    '"local_steps":1,"policy":[61,182,95,92,15,161,154,86,180,193,12,245,92,56,107,43,50,'
    '154,74,40,64,136,236,242,150,252,5,35,253,74,131,30],"snapshot":[58,183,18,23,113,185,'
    "26,58,142,13,45,253,61,201,217,9,111,120,69,57,109,217,194,131,175,221,125,168,74,159,130,"
    '241],"value_kind":"full-state"}'
)
# Context of PR #244 `specs/vectors/pilot-a1/round.json` (ids hex-encoded here).
VECTOR_CONTEXT_ID = "664f5906edd390c81568af14a6e9bdfd2d487b7cc58b5c8df2230cc573c3a9bc"
VECTOR_CONTEXT: dict[str, Any] = {
    "version": 2,
    "profile_digest": "66be16a24a95a7ad3799d0f5e41dd0b429833663f63c36c346072f80149fea87",
    "relation_id": "215c455bd9a1fa20c6873698a4edcbcc48fe747879bff5d158f026265a4dd83f",
    "key_epoch": 3,
    "session": "08" * 32,
    "round": 0,
    "clients": ["01" * 32, "02" * 32, "03" * 32],
    "weights": [1, 2, 1],
    "recipients": [
        "b43e52bfbe37a91e0b7cd966afad1c3fd46a439303b1fb8d3cd7351dc293c534",
        "f6640956ff290fba3f6e4f3a1436d9d6b35387fb6f18cd7ffd737535652cc529",
        "560fefea10876fdd946077a5a3dec906c4bfe3acde61ae9ebb48abffa44e1745",
    ],
    "recipient_encryption_keys": [
        "0b6c1e8726af747359bad785888264b97e470337b882402a650bf309c20c3926",
        "9ff3d3e32266fb7c6f11025794879de6bcae4de35bd03cb667dd27c48117a512",
        "10d97fb899ea90d6cc0db16ac1a2091cf728171dfa19b37fba82f2e94560c255",
    ],
    "issuer": "10ff04d6e82e890753167f8f96245b29e2021c9e2b1fef3dc3e75c6a086be4d2",
    "authority": "48e6624fa84ec84164ac8de6730200050c3cd3debe80b1d0dfb1d45badcaacc4",
    "proof_key": "e187f719f7f2592a48b9c4b1f17fa213c14179ab7dabf2b3411b2afdebb68e84",
    "dimensions": 1,
    "encoding": "dense-rne-offset80-v1",
    "max_corrupt_recipients": 1,
    "max_unavailable_recipients": 1,
    "max_contributions_per_entity": 1,
    "supersedes": None,
    "expires_at": 4294967295,
    "parent_release": None,
}


def ids(value: Any) -> Any:
    """Hex ids to the byte arrays serde writes for `[u8; 32]`."""
    if isinstance(value, str) and len(value) == 64:
        return list(bytes.fromhex(value))
    if isinstance(value, list):
        return [ids(v) for v in value]
    return value


def vector_context() -> dict[str, Any]:
    context = {k: ids(v) for k, v in VECTOR_CONTEXT.items()}
    context["parent"] = v2.state(8)
    context["parent"]["policy"] = ids(VECTOR_POLICY)
    return context


class StateV2KnownAnswers(unittest.TestCase):
    def assertCode(self, code: str, call: Any, *args: Any) -> None:
        self.assertIn(code, CODES | REGISTERED_BY_244)
        with self.assertRaises(ValueError) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), code)

    def test_fixture_and_policy_digests_match_rust(self) -> None:
        preprocessing, snapshot_digest = v2.synthetic_fixture_digests()
        self.assertEqual(preprocessing.hex(), RUST_PREPROCESSING)
        self.assertEqual(snapshot_digest.hex(), RUST_SNAPSHOT)
        version, digest = v2.latest_policy_digest()
        self.assertEqual((version, digest.hex()), ("0.3.0", RUST_POLICY))

    def test_policy_chain_document_to_state(self) -> None:
        # consent-policy document -> policy_digest -> history entry -> State.policy
        document_digest = policy_digest(load_policy())
        self.assertEqual(document_digest, RUST_POLICY)
        self.assertEqual(bytes(v2.state(0)["policy"]).hex(), document_digest)

    def test_state_ids_match_rust(self) -> None:
        for model, expected in RUST_STATE_IDS.items():
            self.assertEqual(v2.state_id(v2.state(model)), expected)
        self.assertEqual(v2.compact(v2.state(0)).decode(), RUST_STATE_0_JSON)

    def test_context_id_matches_rust_vector(self) -> None:
        self.assertEqual(v2.context_id(vector_context()), VECTOR_CONTEXT_ID)
        shuffled = dict(reversed(list(vector_context().items())))
        self.assertEqual(v2.context_id(shuffled), VECTOR_CONTEXT_ID)

    def test_every_bound_field_changes_state_and_context_id(self) -> None:
        base_state = v2.state_id(v2.state(8))
        other = bytes(range(32))
        for field in ("preprocessing", "policy", "snapshot"):
            changed = v2.state(8)
            changed[field] = list(other)
            self.assertNotEqual(v2.state_id(changed), base_state, field)
            context = vector_context()
            context["parent"] = changed
            self.assertNotEqual(v2.context_id(context), VECTOR_CONTEXT_ID, field)
        context = vector_context()
        context["supersedes"] = list(other)
        self.assertNotEqual(v2.context_id(context), VECTOR_CONTEXT_ID)

    def test_refusals_use_rust_codes(self) -> None:
        state = v2.state(8)
        wrong_init = copy.deepcopy(state)
        wrong_init["initialization"] = [2] * 32
        self.assertCode("initialization-digest-mismatch", v2.state_id, wrong_init)
        unregistered = copy.deepcopy(state)
        unregistered["model_version"] = "2"
        self.assertCode("unregistered-model", v2.state_id, unregistered)
        for key, value in (("model", 33), ("version", 1), ("local_steps", 2), ("momentum", [0])):
            bad = copy.deepcopy(state)
            bad[key] = value
            self.assertCode("unsupported-complete-state", v2.state_id, bad)
        reordered = dict(reversed(list(state.items())))
        self.assertCode("unsupported-complete-state", v2.state_id, reordered)
        self.assertCode("unregistered-model", lambda: v2.state(8, model_version="2"))
        context = vector_context()
        context["parent_release"] = [7] * 32
        self.assertCode("parent-release-mismatch", v2.context_id, context)


class BindingAgainstV2(unittest.TestCase):
    """What a v2 State proves of the data-binding-1.0.0 binding (#193)."""

    def setUp(self) -> None:
        self.policy = Policy()
        self.snapshots = [snapshot((part,), self.policy) for part in synthetic_parts()]
        self.salts = [bytes([index]) * 32 for index in (1, 2, 3)]
        self.binding = self.make_binding(db.rust_state(8), load_policy())
        self.rows = {
            r["item"].split(" ")[0]: r for r in v2.binding_report(self.binding, v2.state(8))
        }

    def make_binding(self, state: dict[str, Any], consent: dict[str, Any]) -> dict[str, Any]:
        return db.make_binding(self.snapshots, self.salts, self.policy, consent, state)

    def test_report_separates_verified_from_synthetic_and_absent(self) -> None:
        status = {k: r["status"] for k, r in self.rows.items()}
        self.assertEqual(
            status,
            {
                "snapshot_commitment": v2.SYNTHETIC,
                "schema_digest": v2.ABSENT,
                "preprocessing_digest": v2.SYNTHETIC,
                "consent_policy_digest": v2.VERIFIED,
                # A binding built from a v1 input must retain the v1 state ID.
                "model_state_id": v2.DIFFERENT,
            },
        )

    def test_binding_with_v2_state_id_is_verified(self) -> None:
        state = v2.state(8)
        binding = self.make_binding(state, load_policy())
        self.assertEqual(binding["model_state_id"], v2.state_id(state))
        rows = {r["item"]: r["status"] for r in v2.binding_report(binding, state)}
        self.assertEqual(rows["model_state_id"], v2.VERIFIED)
        self.assertNotEqual(binding["model_state_id"], self.binding["model_state_id"])

    def test_historical_policy_is_supported_and_substitution_is_refused(self) -> None:
        old = load_policy(v2.ROOT / "specs/policy/consent-policy-pilot-a1-0.1.0.json")
        state = v2.state(8, policy=bytes.fromhex(policy_digest(old)))
        bound = self.make_binding(state, old)
        self.assertEqual(bound["model_state_id"], v2.state_id(state))
        with self.assertRaisesRegex(ValueError, "^data-binding-mismatch$"):
            self.make_binding(state, load_policy())

    def test_real_preprocessing_digest_would_be_reported_bound(self) -> None:
        digest = bytes.fromhex(self.binding["preprocessing_digest"])
        rows = {
            r["item"]: r["status"]
            for r in v2.binding_report(self.binding, v2.state(8, preprocessing=digest))
        }
        self.assertEqual(rows["preprocessing_digest"], v2.VERIFIED)

    def test_other_policy_is_not_verified(self) -> None:
        rows = {
            r["item"]: r["status"]
            for r in v2.binding_report(self.binding, v2.state(8, policy=bytes(32)))
        }
        self.assertEqual(rows["consent_policy_digest"], v2.DIFFERENT)


@unittest.skipUnless(
    os.environ.get("FZKML_RUN_DIR") and os.environ.get("FZKML_VERIFY"),
    "set FZKML_RUN_DIR and FZKML_VERIFY for the real synthetic v2 receipt",
)
class RuntimeBindingTests(unittest.TestCase):
    def test_real_receipt_ids_and_policy_substitution(self) -> None:
        out = Path(os.environ["FZKML_RUN_DIR"])
        verify = os.environ["FZKML_VERIFY"]
        receipt_path = out / "receipt.json"
        receipt = json.loads(receipt_path.read_text())
        context, cert = receipt["context"], receipt["certificate"]
        parent = context["parent"]
        self.assertEqual(v2.state_id(parent), bytes(cert["parent"]).hex())
        self.assertEqual(v2.context_id(context), bytes(cert["context"]).hex())
        policy = Policy()
        binding = db.make_binding(
            [snapshot((part,), policy) for part in synthetic_parts()],
            [bytes([index]) * 32 for index in (1, 2, 3)],
            policy,
            load_policy(),
            parent,
        )
        self.assertEqual(binding["model_state_id"], bytes(cert["parent"]).hex())
        command = [verify, "receipt"]
        anchors = ["--trust", str(out / "anchors.json")]
        original = subprocess.run([*command, str(receipt_path), *anchors], capture_output=True)
        self.assertEqual(original.returncode, 0)
        parent["policy"][0] ^= 1
        self.assertNotEqual(v2.context_id(context), bytes(cert["context"]).hex())
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "policy-substitution.json"
            path.write_text(json.dumps(receipt))
            changed = subprocess.run([*command, str(path), *anchors], capture_output=True)
        self.assertEqual(changed.returncode, 3)
        result = json.loads((changed.stdout or changed.stderr).splitlines()[-1])
        self.assertEqual(result.get("code"), "release-certificate-mismatch")


if __name__ == "__main__":
    unittest.main()
