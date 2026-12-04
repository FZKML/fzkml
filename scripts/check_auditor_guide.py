"""Check the pilot-a1 auditor guide and walkthrough record (OS-34, #221).

The guide's fenced commands carry a marker: `available` steps run on `main` and are
executed verbatim by tests/test_auditor_guide.py; `pending` steps name the issue
that adds their command, and this check fails once that command exists so the
guide is re-checked instead of going stale.
Exit codes: 0 consistent, 1 inconsistent, 2 usage or input/output error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/AUDITOR-GUIDE-PILOT-A1.md"
RECORD = ROOT / "evidence/auditor-walkthrough-v1.json"
OPERATOR_RULE = (
    "Local synthetic round: roles may be co-located on one host and no independence is "
    "claimed. Any multi-institution run: three distinct operators, none of which operates "
    "a training client or the coordinator. A recipient is always a separate role with its "
    "own key and is never identified with a training client."
)
# Each unverifiable property is identified by a phrase that must appear in its section.
UNVERIFIABLE = {
    "history from one trusted authority": "one trusted authority",
    "operator-run setup, not a ceremony": "not a multiparty ceremony",
    "input truthfulness is outside the relation": "truthfulness are not proved",
    "one shared Rust core": "share one Rust implementation",
}
STEP = re.compile(
    r"<!-- auditor-step: (available|pending (OS-\d{2}) \(#(\d+)\)) -->\n```bash\n(.*?)```",
    re.S,
)
SESSION_NAME = re.compile(r"\b(S0\d|session 0\d|claude|codex)\b", re.IGNORECASE)


class GuideError(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise GuideError(message)


@dataclass(frozen=True)
class Step:
    available: bool
    plan_id: str | None
    commands: tuple[str, ...]


def steps(text: str) -> list[Step]:
    found = [
        Step(
            available=m.group(1) == "available",
            plan_id=m.group(2),
            commands=tuple(line for line in m.group(4).splitlines() if line.strip()),
        )
        for m in STEP.finditer(text)
    ]
    require(text.count("```bash") == len(found), "guide-command-without-step-marker")
    require(any(s.available for s in found), "guide-without-available-step")
    return found


def section(text: str, heading: str) -> str:
    match = re.search(r"^## " + re.escape(heading) + r"\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    require(match is not None, "guide-section-missing: " + heading)
    assert match is not None
    return match.group(1)


def executables(command: str) -> list[str]:
    """Source files whose presence makes a command runnable on `main`."""
    paths = []
    for binary in re.findall(r"(?:--bin |target/release/)([\w-]+)", command):
        paths.append(f"crates/fzkml-core/src/bin/{binary}.rs")
    paths += re.findall(r"\./(scripts/[\w./-]+)", command)
    return paths


def subcommands(command: str) -> list[tuple[str, str]]:
    """(binary source, subcommand) pairs: `target/release/fzkml-verify receipt ...`."""
    return [
        (f"crates/fzkml-core/src/bin/{binary}.rs", sub)
        for binary, sub in re.findall(r"target/release/([\w-]+) ([a-z][\w-]*)", command)
    ]


def runnable(step: Step, root: Path) -> bool:
    """Every executable exists and each named subcommand appears in its binary's source."""
    paths = [p for c in step.commands for p in executables(c)]
    if not all((root / p).exists() for p in paths):
        return False
    return all(
        f'"{sub}"' in (root / source).read_text(encoding="utf-8")
        for c in step.commands
        for source, sub in subcommands(c)
    )


def check_guide(text: str, root: Path = ROOT) -> list[Step]:
    found = steps(text)
    unverifiable = section(text, "Not established by verification")
    missing = [name for name, phrase in UNVERIFIABLE.items() if phrase not in unverifiable]
    require(not missing, "guide-missing-unverifiable-property: " + ", ".join(missing))
    require(OPERATOR_RULE in " ".join(text.split()), "guide-operator-rule-not-quoted")
    codes = section(text, "Exit codes")
    require(all(f"`{c}`" in codes for c in ("0", "3", "2")), "guide-exit-code-convention")
    for step in found:
        paths = [p for c in step.commands for p in executables(c)]
        require(bool(paths), "guide-step-without-executable")
        if step.available:
            require(runnable(step, root), "available-step-command-missing: " + ", ".join(paths))
        else:
            require(
                not runnable(step, root),
                f"pending-step-now-available: {step.plan_id}; switch the marker and re-check",
            )
    return found


def maintainer_accounts(text: str) -> set[str]:
    return {account.lower() for account in re.findall(r"\[@([\w-]+)\]", text)}


def check_record(record: dict[str, Any], maintainers: str) -> str:
    require(
        record.get("version") == 1 and record.get("id") == "auditor-walkthrough-v1",
        "record-version",
    )
    require(
        set(record["unverifiable_properties"]) == set(UNVERIFIABLE),
        "record-unverifiable-properties",
    )
    status = str(record["status"])
    require(status in {"pending", "complete"}, "record-status")
    if status == "pending":
        return status
    auditor = record["auditor"]
    require(isinstance(auditor, dict), "record-without-auditor")
    for field in ("name", "account", "independence"):
        require(
            isinstance(auditor.get(field), str) and bool(auditor[field].strip()),
            "record-auditor-field: " + field,
        )
    require(
        auditor["account"].lstrip("@").lower() not in maintainer_accounts(maintainers)
        and not SESSION_NAME.search(auditor["name"])
        and not SESSION_NAME.search(auditor["account"]),
        "record-naming-session-author-as-auditor",
    )
    for field in ("revision", "platform", "signature"):
        require(bool(record.get(field)), "record-field-missing: " + field)
    require(
        all(isinstance(s["exit_codes"], list) and s["exit_codes"] for s in record["steps"]),
        "record-step-exit-codes",
    )
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guide", type=Path, default=GUIDE)
    parser.add_argument("--record", type=Path, default=RECORD)
    args = parser.parse_args(argv)
    try:
        text = args.guide.read_text(encoding="utf-8")
        record = json.loads(args.record.read_text(encoding="utf-8"))
        maintainers = (ROOT / "MAINTAINERS.md").read_text(encoding="utf-8")
    except (OSError, json.JSONDecodeError) as error:
        print("auditor guide input error: " + str(error), file=sys.stderr)
        return 2
    try:
        found = check_guide(text)
        status = check_record(record, maintainers)
    except (GuideError, KeyError, TypeError) as error:
        print("auditor guide check failed: " + str(error), file=sys.stderr)
        return 1
    pending = sorted({s.plan_id for s in found if s.plan_id})
    print(json.dumps({"record": status, "steps": len(found), "pending_on": pending}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
