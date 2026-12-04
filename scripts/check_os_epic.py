"""Check the operating-system coordination epic (OS-26, #214) against an issue export.

Offline: validates `governance/os-epic-v1.json`, the ADR-003 decision line and the
rendered epic body. With an export from
`gh api 'repos/FZKML/fzkml/issues?state=all&per_page=100' --paginate --slurp`,
it also checks that every `[OS-nn]` issue appears in the epic exactly once.
Exit codes: 0 consistent, 1 inconsistent, 2 usage or input/output error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EPIC = ROOT / "governance/os-epic-v1.json"
ADR = ROOT / "docs/ADR-003-RUNTIME-SCOPE.md"
BODY = ROOT / "governance/os-epic-v1.md"
DECISIONS = {"in-scope", "downstream", "deferred", "undecided"}
TITLE = re.compile(r"^\[(OS-\d{2})\]")
PLAN_ID = re.compile(r"^OS-\d{2}$")


class EpicError(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise EpicError(message)


def flatten_export(value: Any) -> list[dict[str, Any]]:
    """Accept a flat issue list or the array of pages that `--slurp` writes."""
    require(isinstance(value, list), "export-not-a-list")
    issues: list[dict[str, Any]] = []
    for entry in value:
        pages = entry if isinstance(entry, list) else [entry]
        for issue in pages:
            require(isinstance(issue, dict) and "number" in issue, "export-entry-not-an-issue")
            if "pull_request" not in issue:
                issues.append(issue)
    return issues


def os_issues(issues: list[dict[str, Any]]) -> dict[str, int]:
    found: dict[str, int] = {}
    for issue in issues:
        match = TITLE.match(str(issue.get("title", "")))
        if match:
            require(match.group(1) not in found, "export-duplicate-plan-id: " + match.group(1))
            found[match.group(1)] = int(issue["number"])
    return found


def adr_decision(text: str) -> str:
    lines = [line for line in text.splitlines() if line.startswith("Decision:")]
    require(len(lines) == 1, "adr-without-recorded-decision")
    decision = lines[0].removeprefix("Decision:").strip()
    require(decision in DECISIONS, "adr-decision-not-recognized: " + decision)
    return decision


def stage_of(row: dict[str, Any]) -> int:
    stage = row.get("stage")
    require(not isinstance(stage, list), "os-issue-with-two-stages: " + str(row.get("plan_id")))
    require(
        type(stage) is int and 1 <= stage <= 5,
        "stage-outside-1-to-5: " + str(row.get("plan_id")),
    )
    assert isinstance(stage, int)
    return stage


def validate(
    epic: dict[str, Any], adr_text: str, issues: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    require(epic.get("version") == 1 and epic.get("id") == "os-epic-v1", "epic-version")
    decision = adr_decision(adr_text)
    charter = epic["charter"]
    require(charter["status"] == decision, "epic-charter-row-differs-from-adr")
    blocked_stages = set(charter["blocked_stages"])
    if decision in {"undecided", "deferred"}:
        require(blocked_stages == {3, 4, 5}, "undecided-charter-must-block-stages-3-to-5")
    require(set(epic["stages"]) == {"1", "2", "3", "4", "5"}, "epic-stage-list")
    rows = epic["items"]
    plan_ids = [row.get("plan_id") for row in rows]
    require(len(plan_ids) == len(set(plan_ids)), "os-issue-listed-twice")
    numbers = [row["issue"] for row in rows if row.get("issue") is not None]
    require(len(numbers) == len(set(numbers)), "issue-number-listed-twice")
    for row in rows:
        require(
            isinstance(row.get("plan_id"), str) and bool(PLAN_ID.match(row["plan_id"])),
            "plan-id-format",
        )
        stage = stage_of(row)
        for field in ("owner", "entry", "exit"):
            require(
                isinstance(row.get(field), str) and bool(row[field].strip()),
                f"epic-row-missing-{field}: {row['plan_id']}",
            )
        require(
            row.get("blocked") is (stage in blocked_stages),
            "blocked-flag-differs-from-charter: " + row["plan_id"],
        )
    for extension in epic.get("extensions", []):
        stage_of(extension)
    if issues is not None:
        exported = os_issues(issues)
        listed = {row["plan_id"]: row.get("issue") for row in rows}
        missing = sorted(set(exported) - set(listed))
        require(not missing, "os-issue-missing-from-epic: " + ", ".join(missing))
        for plan_id, number in exported.items():
            require(
                listed[plan_id] == number,
                f"epic-issue-number-differs: {plan_id} epic={listed[plan_id]} export={number}",
            )
        unfiled = sorted(p for p, n in listed.items() if n is not None and p not in exported)
        require(not unfiled, "epic-row-without-exported-issue: " + ", ".join(unfiled))
    return sorted(rows, key=lambda row: (row["stage"], row["plan_id"]))


def render(epic: dict[str, Any]) -> str:
    lines = [
        "# Operating-system coordination epic (OS-26)",
        "",
        "Generated from `governance/os-epic-v1.json` by `scripts/check_os_epic.py --write`.",
        f"Charter decision {epic['charter']['decision']}: **{epic['charter']['status']}** "
        f"(`{epic['charter']['adr']}`). Blocked stages: "
        + ", ".join(str(s) for s in epic["charter"]["blocked_stages"])
        + ".",
        "",
        "## Stages",
        "",
        "| Stage | Name | Exit |",
        "| --- | --- | --- |",
    ]
    for key in sorted(epic["stages"]):
        stage = epic["stages"][key]
        lines.append(f"| {key} | {stage['name']} | {stage['exit']} |")
    lines += [
        "",
        "## Items",
        "",
        "| Stage | Plan ID | Issue | Owner | Entry | Exit | Blocked |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in sorted(epic["items"], key=lambda r: (r["stage"], r["plan_id"])):
        issue = f"#{row['issue']}" if row["issue"] is not None else "not filed"
        lines.append(
            f"| {row['stage']} | {row['plan_id']} | {issue} | {row['owner']} | {row['entry']} "
            f"| {row['exit']} | {'yes' if row['blocked'] else 'no'} |"
        )
    lines += [
        "",
        "## Extensions",
        "",
        "| Stage | ID | Parent | Owner | Subject |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ext in sorted(epic["extensions"], key=lambda r: (r["stage"], r["plan_id"])):
        parent = f"#{ext['parent']}" if ext["parent"] is not None else "none recorded"
        lines.append(
            f"| {ext['stage']} | {ext['plan_id']} | {parent} | {ext['owner']} | {ext['subject']} |"
        )
    lines += [
        "",
        "## Maintainer decisions",
        "",
        "| ID | Subject | Owner | Status |",
        "| --- | --- | --- | --- |",
    ]
    for dec in epic["decisions"]:
        lines.append(f"| {dec['id']} | {dec['subject']} | {dec['owner']} | {dec['status']} |")
    lines += ["", "## Limitations", ""] + [f"- {text}" for text in epic["limitations"]]
    return "\n".join(lines) + "\n"


def stage_table(rows: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"{row['stage']}  {row['plan_id']}  "
        f"{'#' + str(row['issue']) if row['issue'] is not None else 'not-filed':>9}  "
        f"{'blocked' if row['blocked'] else 'open'}"
        for row in rows
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", nargs="?", type=Path, help="saved issue export (JSON)")
    parser.add_argument("--epic", type=Path, default=EPIC)
    parser.add_argument("--adr", type=Path, default=ADR)
    parser.add_argument("--body", type=Path, default=BODY)
    parser.add_argument("--write", action="store_true", help="regenerate the epic body")
    args = parser.parse_args(argv)
    try:
        epic = json.loads(args.epic.read_text(encoding="utf-8"))
        adr_text = args.adr.read_text(encoding="utf-8")
        issues = None
        if args.export is not None:
            issues = flatten_export(json.loads(args.export.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as error:
        print("os-epic input error: " + str(error), file=sys.stderr)
        return 2
    try:
        rows = validate(epic, adr_text, issues)
        body = render(epic)
        if args.write:
            args.body.write_text(body, encoding="utf-8")
        else:
            require(args.body.read_text(encoding="utf-8") == body, "epic-body-out-of-date")
    except (EpicError, KeyError, TypeError) as error:
        print("os-epic check failed: " + str(error), file=sys.stderr)
        return 1
    except OSError as error:
        print("os-epic input error: " + str(error), file=sys.stderr)
        return 2
    print(stage_table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
