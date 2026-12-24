"""OS-02: every rejection code used by the pilot-a1 Rust path is in the one registry.

#243: run-level codes (`crates/fzkml-run`) are in the same registry; the former request
file `specs/run/rejection-codes-request-v1.json` is gone.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "specs/rejection-codes-v1.json"
SOURCES = [
    *sorted((ROOT / "crates/fzkml-core/src/aggregation").glob("*.rs")),
    *sorted((ROOT / "crates/fzkml-verifier/src").glob("*.rs")),
    ROOT / "crates/fzkml-core/src/bin/fzkml-aggregate-demo.rs",
    ROOT / "crates/fzkml-core/src/bin/fzkml-keys.rs",
    ROOT / "crates/fzkml-core/src/bin/fzkml-verify.rs",
]
RUN_SOURCES = sorted((ROOT / "crates/fzkml-run/src").glob("*.rs"))
REQUEST_FILE = ROOT / "specs/run/rejection-codes-request-v1.json"
LITERAL = re.compile(r'^"([a-z0-9]+(?:-[a-z0-9]+)*)"$')


def call_arguments(text: str, start: int) -> list[str]:
    """Top-level arguments of the call whose `(` is at `start`; strings kept verbatim."""
    depth, current, out, i = 0, "", [], start
    while i < len(text):
        char = text[i]
        if char == '"':
            end = text.index('"', i + 1)
            while text[end - 1] == "\\":
                end = text.index('"', end + 1)
            current += text[i : end + 1]
            i = end + 1
            continue
        if char in "([{":
            depth += 1
            if depth > 1:
                current += char
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                out.append(current.strip())
                return out
            current += char
        elif char == "," and depth == 1:
            out.append(current.strip())
            current = ""
        elif depth >= 1:
            current += char
        i += 1
    raise ValueError("unbalanced call")


def used_codes(text: str) -> set[str]:
    text = text.split("#[cfg(test)]")[0]
    codes = set(re.findall(r'ContractError\("([a-z0-9-]+)"\)', text))
    # A refusal sent to a peer as a transport frame (`Message::Rejected { code: .. }`).
    codes |= set(re.findall(r'\bcode: "([a-z0-9-]+)"\.into\(\)', text))
    for match in re.finditer(r"\bensure\(", text):
        arguments = [a for a in call_arguments(text, match.end() - 1) if a]
        literal = LITERAL.match(arguments[-1])
        if literal:
            codes.add(literal[1])
    return codes


def registry() -> Any:
    return json.loads(REGISTRY.read_text())


class RejectionCodeRegistryTests(unittest.TestCase):
    def test_registry_is_well_formed_and_unique(self) -> None:
        data = registry()
        codes = data["codes"]
        names = [entry["code"] for entry in codes]
        self.assertEqual(len(names), len(set(names)))
        for entry in codes:
            self.assertEqual(set(entry), {"code", "scope", "description"})
            self.assertRegex(entry["code"], LITERAL.pattern[2:-2])
            self.assertTrue(entry["description"])
        self.assertEqual(set(data["verifier_exit_convention"]), {"0", "2", "3", "other"})

    def test_every_code_used_in_aggregation_is_listed(self) -> None:
        listed = {entry["code"] for entry in registry()["codes"]}
        used: set[str] = set()
        for path in SOURCES:
            if path.name != "tests.rs":
                used |= used_codes(path.read_text())
        self.assertGreater(len(used), 80)
        self.assertEqual(sorted(used - listed), [])

    def test_every_code_used_in_run_crate_is_listed(self) -> None:
        listed = {entry["code"] for entry in registry()["codes"]}
        used: set[str] = set()
        for path in RUN_SOURCES:
            used |= used_codes(path.read_text())
        self.assertGreater(len(used), 70)
        self.assertIn("hello-required", used)
        self.assertEqual(sorted(used - listed), [])
        # `transport::intern` maps unknown peer text to this code without echoing it.
        transport = (ROOT / "crates/fzkml-run/src/transport.rs").read_text()
        self.assertIn('    "unknown-code"\n}', transport)
        self.assertIn("unknown-code", listed)

    def test_run_codes_have_one_registry(self) -> None:
        self.assertFalse(REQUEST_FILE.exists())
        schema = json.loads((ROOT / "specs/run/run-api-v1.json").read_text())
        self.assertEqual(schema["rejection_registry"], "specs/rejection-codes-v1.json")
        listed = {entry["code"] for entry in registry()["codes"]}
        enum = set(schema["$defs"]["rejection_code"]["enum"])
        self.assertEqual(sorted(enum - listed), [])
        transport = (ROOT / "crates/fzkml-run/src/transport.rs").read_text()
        self.assertIn('include_str!("../../../specs/rejection-codes-v1.json")', transport)
        self.assertNotIn("rejection-codes-request", transport)

    def test_extractor_finds_multiline_ensure_and_ignores_other_strings(self) -> None:
        text = (
            'ensure(\n    a == "x",\n    "first-code",\n)?;\nhash("domain-label", &v);\n'
            'ensure(ok, "second-code")?;\nlet e = ContractError("third-code");\n'
        )
        self.assertEqual(used_codes(text), {"first-code", "second-code", "third-code"})
        frame = 'Message::Rejected {\n    code: "fourth-code".into(),\n}'
        self.assertEqual(used_codes(frame), {"fourth-code"})

    def test_unlisted_code_is_detected(self) -> None:
        listed = {entry["code"] for entry in registry()["codes"]}
        self.assertNotIn("made-up-code", listed)
        self.assertEqual(used_codes('ensure(x, "made-up-code")?;') - listed, {"made-up-code"})


if __name__ == "__main__":
    unittest.main()
