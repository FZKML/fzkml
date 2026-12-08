"""OS-34 (#221): auditor guide commands and walkthrough record."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_auditor_guide import (  # noqa: E402
    GUIDE,
    RECORD,
    GuideError,
    check_guide,
    check_record,
    main,
    steps,
)

MAINTAINERS = (ROOT / "MAINTAINERS.md").read_text(encoding="utf-8")


def complete_record() -> dict[str, Any]:
    record: dict[str, Any] = json.loads(RECORD.read_text(encoding="utf-8"))
    record.update(
        status="complete",
        auditor={
            "name": "Synthetic Outside Auditor",
            "account": "synthetic-outside-auditor",
            "independence": "Not an author of the S01-S05 implementation sessions.",
        },
        revision="0" * 40,
        platform="synthetic",
        signature="synthetic commit",
    )
    for step in record["steps"]:
        step["exit_codes"] = [0]
    return record


def run_available(audit_dir: Path) -> list[int]:
    codes = []
    for step in steps(GUIDE.read_text(encoding="utf-8")):
        if not step.available:
            continue
        for command in step.commands:
            result = subprocess.run(
                ["bash", "-c", command],
                cwd=ROOT,
                env=dict(os.environ, AUDIT_DIR=str(audit_dir)),
                capture_output=True,
                text=True,
                timeout=900,
            )
            codes.append(result.returncode)
    return codes


class AuditorGuideTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = GUIDE.read_text(encoding="utf-8")

    def test_auditor_guide_commands_run_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            audit_dir = Path(temporary)
            self.assertEqual(set(run_available(audit_dir)), {0})
            report = json.loads((audit_dir / "reference.json").read_text(encoding="utf-8"))
            self.assertEqual(
                (report["weighted_sum"], report["denominator"], report["model"]), (36, 4, 9)
            )
            self.assertIs(report["reference_match"], True)
            # Step 4 built the bundle, and its last line asserted exit 3 for the substituted copy.
            self.assertTrue((audit_dir / "out/manifest.json").is_file())
            self.assertTrue((audit_dir / "out-substituted/receipt-projection.json").is_file())
            # Step 4 exports step 2's real receipt, not the synthetic stand-in fixture.
            projection = json.loads((audit_dir / "out/receipt-projection.json").read_text())
            receipt = json.loads((audit_dir / "receipt.json").read_text())
            self.assertEqual(
                projection["format"], "fzkml-round-projection-protocol-run-synthetic-inputs-v1"
            )
            self.assertEqual(
                projection["release_id"], bytes(receipt["certificate"]["release_id"]).hex()
            )
            self.assertIs(projection["synthetic"], True)

    def test_second_run_gives_same_verdicts(self) -> None:
        verdicts = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as temporary:
                audit_dir = Path(temporary)
                codes = run_available(audit_dir)
                report = json.loads((audit_dir / "reference.json").read_text(encoding="utf-8"))
                verdicts.append((codes, report["model"], report["reference_match"]))
        self.assertEqual(verdicts[0], verdicts[1])

    def test_checked_in_guide_and_record_are_consistent(self) -> None:
        found = check_guide(self.text)
        # OS-13 (#201) landed with this guide's steps 2 and 3 switched to `available`.
        self.assertEqual({s.plan_id for s in found if not s.available}, set())
        self.assertEqual(check_record(json.loads(RECORD.read_text()), MAINTAINERS), "pending")
        self.assertEqual(main([]), 0)

    def test_pending_step_flips_when_its_command_lands(self) -> None:
        # The guide as it stood before OS-13 (#201): steps 2 and 3 pending.
        text = self.text
        for head in ('./scripts/demo-multiprocess "$AUDIT_DIR/demo"', "python3 -c "):
            marked = "<!-- auditor-step: available -->\n```bash\n" + head
            self.assertIn(marked, text)
            text = text.replace(
                marked, "<!-- auditor-step: pending OS-13 (#201) -->\n```bash\n" + head
            )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            (root / "scripts/export-evidence").write_text("#!/bin/sh\n")
            binaries = root / "crates/fzkml-core/src/bin"
            binaries.mkdir(parents=True)
            (binaries / "fzkml-aggregate-demo.rs").write_text("fn main() {}\n")
            # OS-02 (#191) ships fzkml-verify with `contribution` only: still pending.
            (binaries / "fzkml-verify.rs").write_text('const SUB: &str = "contribution";\n')
            check_guide(text, root)
            # OS-13 (#201) adds the `receipt` subcommand and the demo: switch the guide.
            (binaries / "fzkml-verify.rs").write_text(
                'const SUB: [&str; 2] = ["contribution", "receipt"];'
            )
            (root / "scripts/demo-multiprocess").write_text("#!/bin/sh\n")
            with self.assertRaisesRegex(GuideError, "pending-step-now-available: OS-13"):
                check_guide(text, root)
            check_guide(self.text, root)

    def test_guide_without_three_unverifiable_properties_fails(self) -> None:
        for phrase in ("one trusted authority", "not a multiparty ceremony"):
            with self.subTest(phrase=phrase):
                with self.assertRaisesRegex(GuideError, "missing-unverifiable-property"):
                    check_guide(self.text.replace(phrase, "removed"))

    def test_unmarked_command_and_missing_operator_rule_fail(self) -> None:
        with self.assertRaisesRegex(GuideError, "without-step-marker"):
            check_guide(self.text + "\n```bash\nrm -rf out\n```\n")
        with self.assertRaisesRegex(GuideError, "operator-rule"):
            check_guide(self.text.replace("three distinct operators", "two operators"))

    def test_record_naming_session_author_as_auditor_fails(self) -> None:
        check_record(complete_record(), MAINTAINERS)
        for field, value in [
            ("account", "@guillaumelauzier"),
            ("name", "Session 03 reviewer"),
            ("account", "claude-s05"),
        ]:
            with self.subTest(value=value):
                record = complete_record()
                record["auditor"][field] = value
                with self.assertRaisesRegex(GuideError, "session-author-as-auditor"):
                    check_record(record, MAINTAINERS)

    def test_complete_record_requires_every_step_exit_code(self) -> None:
        record = complete_record()
        record["steps"][2]["exit_codes"] = None
        with self.assertRaisesRegex(GuideError, "record-step-exit-codes"):
            check_record(record, MAINTAINERS)
        record = copy.deepcopy(complete_record())
        record["unverifiable_properties"] = record["unverifiable_properties"][:2]
        with self.assertRaisesRegex(GuideError, "record-unverifiable-properties"):
            check_record(record, MAINTAINERS)


if __name__ == "__main__":
    unittest.main()
