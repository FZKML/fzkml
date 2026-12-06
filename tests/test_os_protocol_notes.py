"""OS-27 (#215) design note and OS-28 (#216) packet encoding: consistency checks."""

from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs/packet-encoding-v1.json"
NOTE = ROOT / "docs/OS-27-CONTEXT-STATE-V2.md"
MOD = ROOT / "crates/fzkml-core/src/aggregation/mod.rs"


def spec() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(SPEC.read_text(encoding="utf-8"))
    return value


def struct_fields(name: str) -> list[str]:
    text = MOD.read_text(encoding="utf-8")
    body = re.search(r"pub struct " + name + r" \{(.*?)\n\}", text, re.S)
    assert body is not None
    return re.findall(r"pub (\w+):", body.group(1))


class PacketEncodingSpecTests(unittest.TestCase):
    def test_frame_sizes_add_up_and_stay_under_the_limit(self) -> None:
        value = spec()
        plaintext = sum(f["bytes"] for f in value["payload"]["plaintext"])
        self.assertEqual(plaintext, value["payload"]["plaintext_bytes"])
        frame = {f["field"]: f["bytes"] for f in value["frame"]["fields"]}
        self.assertEqual(frame["ciphertext"], plaintext + 16)  # AEAD tag
        self.assertEqual(sum(frame.values()), value["frame"]["sealed_bytes"])
        self.assertLess(value["frame"]["sealed_bytes"], value["frame"]["size_limit_bytes"])

    def test_associated_data_binds_context_serial_body_and_recipient(self) -> None:
        self.assertEqual(
            spec()["associated_data"]["fields"],
            ["context_id", "serial", "contribution_body", "recipient_index"],
        )

    def test_holder_rule_excludes_coordinator_logs_and_receipts(self) -> None:
        holder = spec()["holder_rule"]
        self.assertEqual(
            set(holder), {"client", "addressed_recipient", "coordinator", "logs_and_receipts"}
        )
        self.assertIn("never holds", holder["coordinator"])

    def test_construction_is_implemented_not_confirmed(self) -> None:
        value = spec()
        self.assertEqual(value["status"], "implemented")
        self.assertIs(value["construction_proposed"]["confirmed_by_reviewer"], False)
        self.assertIs(value["implementation"]["reviewed"], False)

    def test_frame_constants_match_the_rust_implementation(self) -> None:
        wire = (ROOT / "crates/fzkml-core/src/aggregation/wire.rs").read_text(encoding="utf-8")
        value = spec()
        self.assertIn(f'const INFO: &[u8] = b"{value["construction_proposed"]["info"]}";', wire)
        self.assertIn("pub const PACKET_FRAME_LIMIT: usize = 256;", wire)
        self.assertEqual(value["frame"]["size_limit_bytes"], 256)
        self.assertIn('const AAD_DOMAIN: &str = "sealed-packet-aad-v1";', wire)
        for name in ("ChaCha20Poly1305", "HkdfSha256", "X25519HkdfSha256"):
            self.assertIn(name, wire)
        registry = json.loads((ROOT / "specs/rejection-codes-v1.json").read_text(encoding="utf-8"))
        listed = {entry["code"] for entry in registry["codes"]}
        for code in value["rust_api_proposed"]["error_codes"]:
            self.assertIn(code, listed)
            self.assertIn(f'"{code}"', wire)

    def test_packet_safeguard_doctests_present(self) -> None:
        roles = (ROOT / "crates/fzkml-core/src/aggregation/roles.rs").read_text(encoding="utf-8")
        head = roles.split("pub struct Packet {")[0]
        self.assertEqual(head.count("```compile_fail,E0277"), 2)
        self.assertNotRegex(head.split("/// Per-recipient private payload.")[1], r"derive\(.*Debug")


class ContextStateV2NoteTests(unittest.TestCase):
    def test_note_lists_every_current_field_or_marks_it_unchanged(self) -> None:
        note = NOTE.read_text(encoding="utf-8")
        for name in ("State", "Context"):
            with self.subTest(struct=name):
                missing = [f for f in struct_fields(name) if f"`{f}`" not in note]
                self.assertEqual(missing, [])

    def test_v1_specification_left_untouched(self) -> None:
        note = NOTE.read_text(encoding="utf-8")
        self.assertIn("byte-identical", note)
        # The v1 file keeps the digest the registry pinned before v2 (DEC-7).
        self.assertEqual(
            hashlib.sha256((ROOT / "specs/aggregation-v1.json").read_bytes()).hexdigest(),
            "7f0dd95e86275f3979ef72fd951d6aec77df366b76d6aa1af985b2d7a425a107",
        )
        self.assertTrue((ROOT / "specs/aggregation-v2.json").exists())

    def test_note_status_reports_implementation_without_claiming_review(self) -> None:
        status = NOTE.read_text(encoding="utf-8").split("\n\n")[1]
        self.assertTrue(status.startswith("Status: implemented as designed"))
        self.assertIn("Independent review: none.", status)
        self.assertIn("DEC-2", status)


if __name__ == "__main__":
    unittest.main()
