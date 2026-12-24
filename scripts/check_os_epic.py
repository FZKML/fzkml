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
# Issues are titled "[OS-nn] ..." or "OS-nn · ...".
TITLE = re.compile(r"^(?:\[(OS-\d{2})\]|(OS-\d{2}) \u00b7 )")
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


def os_issues(issues: list[dict[str, Any]]) -> dict[str, list[int]]:
    """Plan ID to every exported issue number that carries it, in export order."""
    found: dict[str, list[int]] = {}
    for issue in issues:
        match = TITLE.match(str(issue.get("title", "")))
        if match:
            found.setdefault(match.group(1) or match.group(2), []).append(int(issue["number"]))
    return found


def also_tracks(row: dict[str, Any]) -> list[int]:
    """Further issues a row tracks under the same plan ID (for example a closed split)."""
    entries = row.get("also_tracks", [])
    require(isinstance(entries, list), "also-tracks-not-a-list: " + str(row.get("plan_id")))
    numbers: list[int] = []
    for entry in entries:
        require(
            isinstance(entry, dict)
            and type(entry.get("issue")) is int
            and isinstance(entry.get("note"), str)
            and bool(entry["note"].strip()),
            "also-tracks-entry-malformed: " + str(row.get("plan_id")),
        )
        numbers.append(entry["issue"])
    return numbers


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
    for key, entry in epic["stages"].items():
        require(
            type(entry.get("exit_met")) is bool and bool(str(entry.get("exit_evidence", ""))),
            "stage-without-exit-state: " + key,
        )
    rows = epic["items"]
    plan_ids = [row.get("plan_id") for row in rows]
    require(len(plan_ids) == len(set(plan_ids)), "os-issue-listed-twice")
    numbers = [row["issue"] for row in rows if row.get("issue") is not None]
    numbers += [number for row in rows for number in also_tracks(row)]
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
        filed = row.get("issue") is not None
        require(
            row.get("state") in ({"open", "closed"} if filed else {"not-filed"}),
            "epic-row-state: " + row["plan_id"],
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
        extra = {row["plan_id"]: set(also_tracks(row)) for row in rows}
        missing = sorted(set(exported) - set(listed))
        require(not missing, "os-issue-missing-from-epic: " + ", ".join(missing))
        for plan_id, found in exported.items():
            require(
                listed[plan_id] in found,
                f"epic-issue-number-differs: {plan_id} epic={listed[plan_id]} "
                f"export={','.join(str(n) for n in found)}",
            )
            others = sorted(set(found) - {listed[plan_id]})
            require(
                set(others) == extra[plan_id],
                f"export-duplicate-plan-id: {plan_id} untracked="
                + ",".join(str(n) for n in sorted(set(others) - extra[plan_id]))
                + " stale="
                + ",".join(str(n) for n in sorted(extra[plan_id] - set(others))),
            )
        # The recorded state must be GitHub's; an export without states checks only the rows.
        actual = {issue["number"]: issue["state"] for issue in issues if "state" in issue}
        differ = [r["plan_id"] for r in rows if actual.get(r["issue"], r["state"]) != r["state"]]
        require(not differ, "epic-issue-state-differs: " + ", ".join(differ))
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
        + (", ".join(str(s) for s in epic["charter"]["blocked_stages"]) or "none")
        + ".",
        f"Issue and exit states observed at `{epic['observed']['revision']}` "
        f"on {epic['observed']['date']}.",
        "",
        "## Stages",
        "",
        "| Stage | Name | Exit | Exit met | Evidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key in sorted(epic["stages"]):
        stage = epic["stages"][key]
        met = "yes" if stage["exit_met"] else "no"
        lines.append(
            f"| {key} | {stage['name']} | {stage['exit']} | {met} | {stage['exit_evidence']} |"
        )
    lines += [
        "",
        "## Items",
        "",
        "| Stage | Plan ID | Issue | State | Owner | Entry | Exit | Blocked |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in sorted(epic["items"], key=lambda r: (r["stage"], r["plan_id"])):
        issue = f"#{row['issue']}" if row["issue"] is not None else "not filed"
        lines.append(
            f"| {row['stage']} | {row['plan_id']} | {issue} | {row['state']} | {row['owner']} "
            f"| {row['entry']} | {row['exit']} | {'yes' if row['blocked'] else 'no'} |"
        )
    for row in sorted(epic["items"], key=lambda r: (r["stage"], r["plan_id"])):
        for entry in row.get("also_tracks", []):
            head = f"{row['plan_id']} (#{row['issue']}) also tracks #{entry['issue']}."
            lines += ["", f"{head} {entry['note']}"]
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
        f"{'blocked' if row['blocked'] else row['state']}"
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
