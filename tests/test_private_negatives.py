"""Every negative test named in the private-transition matrix must exist (S01-079)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs/PRIVATE-TRANSITION-NEGATIVES.md"
STATUSES = {"covered", "no-counterexample", "missing"}
REFERENCE = re.compile(r"`([\w./-]+\.(?:rs|py))::(\w+|\"[^\"`]+\")`")


def rows(text: str) -> list[list[str]]:
    section = text.split("## Negative matrix", 1)[1].split("\n## ", 1)[0]
    table = [line for line in section.splitlines() if line.startswith("| ")]
    cells = [[c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]] for line in table]
    return [r for r in cells[1:] if not set("".join(r)) <= set("- ")]


def problems(text: str, root: Path) -> list[str]:
    found = []
    seen: set[str] = set()
    for row in rows(text):
        if len(row) != 7:
            found.append(f"row width {len(row)}: {row[:1]}")
            continue
        ident, _, tests, _, _, _, status = row
        if ident in seen:
            found.append(f"duplicate id {ident}")
        seen.add(ident)
        if status not in STATUSES:
            found.append(f"{ident}: status {status!r}")
        references = REFERENCE.findall(tests)
        if status != "missing" and not references:
            found.append(f"{ident}: no negative test named")
        if status == "missing" and references:
            found.append(f"{ident}: missing row names a test")
        found += [f"{ident}: {problem}" for problem in unresolved(references, root)]
    # The section on relation C names its tests in prose, by full path.
    after = text.split("## Negative matrix", 1)[1].split("\n## ", 1)[1]
    tests_named = [r for r in REFERENCE.findall(after) if r[0].startswith("crates/")]
    found += [f"relation C: {problem}" for problem in unresolved(tests_named, root)]
    return found


def unresolved(references: list[tuple[str, str]], root: Path) -> list[str]:
    found = []
    for path, name in references:
        source = root / path
        if not source.is_file():
            found.append(f"no file {path}")
            continue
        body = source.read_text(encoding="utf-8")
        if name.startswith('"'):
            ok = name in body
        elif path.endswith(".rs"):
            ok = re.search(rf"\bfn {name}\b", body) is not None
        else:
            ok = re.search(rf"\bdef {name}\(", body) is not None
        if not ok:
            found.append(f"{path}::{name} not found")
    return found


class NegativeMatrixTests(unittest.TestCase):
    def test_negative_matrix_names_resolve(self) -> None:
        text = MATRIX.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(rows(text)), 20)
        self.assertEqual(problems(text, ROOT), [])

    def test_review_is_stated_as_pending(self) -> None:
        text = MATRIX.read_text(encoding="utf-8")
        self.assertIn("pending", text)
        self.assertIn("#107", text)
        self.assertIn("DEC-10 is open", text)

    def test_checker_rejects_unknown_names_and_statuses(self) -> None:
        text = MATRIX.read_text(encoding="utf-8")
        renamed = text.replace(
            "::private_witness_values_are_not_public_inputs`",
            "::private_witness_values_are_not_public_inputs_renamed`",
        )
        self.assertNotEqual(renamed, text)
        self.assertTrue(any("not found" in p for p in problems(renamed, ROOT)))
        retagged = text.replace("| covered |", "| reviewed |", 1)
        self.assertTrue(any("status" in p for p in problems(retagged, ROOT)))
        mirror = text.replace("::mirror_without_a_fault_is", "::mirror_with_a_fault_is")
        self.assertNotEqual(mirror, text)
        self.assertTrue(any("relation C" in p for p in problems(mirror, ROOT)))
        code = text.replace('::"fresh-opening-reused"`', '::"fresh-opening-reuse-ok"`')
        self.assertTrue(any("not found" in p for p in problems(code, ROOT)))


if __name__ == "__main__":
    unittest.main()
