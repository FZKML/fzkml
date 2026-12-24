"""Known answers for the hash bodies of vector `specs/vectors/pilot-a1/positive-001` (#44).

A Python model recomputes, from the checked-in envelope and round files, the hash bodies a
second implementation must reproduce byte for byte: the signed contribution body, the
admission nullifier, the sealed-packet associated data of recipients 1-3 and recipient 1's
availability body. Each is SHA-256(domain || 0x00 || compact JSON) (`state_v2.rust_hash`)
over a tuple whose order is the Rust declaration order (`Contribution::body`,
`Credential`, `Contribution::nullifier` and `wire::associated_data`), not the alphabetical
key order of the vector files.

Rust `aggregation::admission_tests::vector_hash_bodies_known_answers` pins the same hex, and
the contribution body is the one `fzkml-verify contribution` reports for this envelope.
These are cross-language conformance pins, not a review. The HPKE ciphertext is not pinned:
its encapsulation is randomized.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from python.fzkml_math.state_v2 import rust_hash

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "specs/vectors/pilot-a1"

CONTRIBUTION_BODY = "b4c4886a3e4270b9790521f9fd0ecbceec1ca4a47cc4a749004f14eb25c10d2e"
NULLIFIER = "6a6962aaf1a6ac6c8d2a71ea4b588a57837712aca2edca6cb7229f868c6f51a2"
AAD = {
    1: "6af30b529b75e40b291beb43b17cf71faf988a1a1e7bb04c1852a52760f1fb7f",
    2: "cec0d0208436c5f83be17e56fb62f8633cb3e30c4ac7a557c99790572a3e4024",
    3: "cd5de2e672cefab6f3fd50b01bfb1d07fcfde22234dbee2676e9dab562e0877d",
}
AVAILABILITY_R1 = "a4b5194c9fee67f579c56930319636041a3eb06e25cbc19be0c312fee1fbd018"

# Field order of the Rust `Credential` struct (serde serializes declaration order).
CREDENTIAL_FIELDS = ("serial", "entity", "public_key", "first_round", "last_round", "signature")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def contribution_body(c: dict[str, Any]) -> bytes:
    """`hash("signed-contribution-v1", (context, credential, weight, output, coefficient,
    data, child_state, proof))`, the contribution signature excluded."""
    credential = {k: c["credential"][k] for k in CREDENTIAL_FIELDS}
    return rust_hash(
        "signed-contribution-v1",
        [
            c["context"],
            credential,
            c["weight"],
            c["output"],
            c["coefficient"],
            c["data"],
            c["child_state"],
            c["proof"],
        ],
    )


class PacketVectorTests(unittest.TestCase):
    envelope: dict[str, Any]
    context: dict[str, Any]
    contribution: dict[str, Any]
    body: bytes

    @classmethod
    def setUpClass(cls) -> None:
        cls.envelope = _read(VECTORS / "positive-001/envelope.json")
        cls.context = _read(VECTORS / "round.json")["context"]
        cls.contribution = cls.envelope["contribution"]
        cls.body = contribution_body(cls.contribution)

    def test_contribution_is_for_the_vector_round(self) -> None:
        self.assertEqual(bytes(self.contribution["context"]).hex(), self.envelope["context_id"])

    def test_contribution_body(self) -> None:
        self.assertEqual(self.body.hex(), CONTRIBUTION_BODY)

    def test_admission_nullifier(self) -> None:
        ctx = self.context
        serial = self.contribution["credential"]["serial"]
        value = [ctx["session"], ctx["round"], ctx["issuer"], serial]
        self.assertEqual(rust_hash("admission-nullifier-v1", value).hex(), NULLIFIER)

    def test_sealed_packet_associated_data(self) -> None:
        c = self.contribution
        for recipient, expected in AAD.items():
            value = [c["context"], c["credential"]["serial"], list(self.body), recipient]
            self.assertEqual(rust_hash("sealed-packet-aad-v1", value).hex(), expected)

    def test_availability_body(self) -> None:
        value = [self.contribution["context"], list(self.body), 1]
        self.assertEqual(rust_hash("recipient-availability-v1", value).hex(), AVAILABILITY_R1)

    def test_file_key_order_is_not_the_hash_order(self) -> None:
        # Negative control: the vector file stores keys sorted; hashing them in that order
        # gives another body, so the pin above depends on the declared field order.
        stored = self.contribution["credential"]
        self.assertEqual(list(stored), sorted(CREDENTIAL_FIELDS))
        self.assertNotEqual(list(stored), list(CREDENTIAL_FIELDS))
        c = self.contribution
        sorted_body = rust_hash(
            "signed-contribution-v1",
            [
                c["context"],
                stored,
                c["weight"],
                c["output"],
                c["coefficient"],
                c["data"],
                c["child_state"],
                c["proof"],
            ],
        )
        self.assertNotEqual(sorted_body.hex(), CONTRIBUTION_BODY)
        whole = json.loads(json.dumps(c, sort_keys=True))
        del whole["signature"]
        self.assertNotEqual(rust_hash("signed-contribution-v1", whole).hex(), CONTRIBUTION_BODY)


if __name__ == "__main__":
    unittest.main()
