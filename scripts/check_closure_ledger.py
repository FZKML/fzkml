"""Check the issue-closure ledger and render its summary (S04).

Offline: validates `governance/closure-ledger-v1.json` and `docs/CLOSURE-LEDGER.md`.
With an export from `gh api 'repos/FZKML/fzkml/issues?state=open&per_page=100' --paginate
--slurp`, it also requires every open issue to have exactly one row.
The ledger closes nothing: it records what is met, what is missing and who acts next.
Exit codes: 0 consistent, 1 inconsistent, 2 usage or input/output error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "governance/closure-ledger-v1.json"
PAGE = ROOT / "docs/CLOSURE-LEDGER.md"
STATES = (
    "ready-for-closure",
    "ready-for-implementation",
    "needs-integration",
    "awaiting-maintainer",
    "awaiting-independent-review",
    "awaiting-external-research",
)
OWNERS = {"S01", "S02", "S03", "S04", "S05", "unassigned"}
TOP = {"version", "main_revision", "recorded_on", "limitations", "issues"}
ROW = {"issue", "title", "owner", "state", "assessed_by", "on_main", "prs", "next_action"}
OWN = ROW | {"paths", "receipts", "criteria"}
CRITERION = {"text", "status", "evidence"}
SHA = re.compile(r"[0-9a-f]{40}")


class LedgerError(ValueError):
    pass


def require(ok: bool, message: str) -> None:
    if not ok:
        raise LedgerError(message)


def text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def check_row(row: Any, root: Path = ROOT) -> None:
    require(isinstance(row, dict) and type(row.get("issue")) is int, "ledger-row")
    name = f"#{row['issue']}"
    detailed = row.get("owner") == "S04"
    require(set(row) == (OWN if detailed else ROW), f"ledger-row-fields: {name}")
    require(row["owner"] in OWNERS and row["state"] in STATES, f"ledger-owner-or-state: {name}")
    require(text(row["title"]) and text(row["assessed_by"]), f"ledger-text: {name}")
    require(row["on_main"] in {"yes", "partly", "no"}, f"ledger-on-main: {name}")
    require(all(type(n) is int and n > 0 for n in row["prs"]), f"ledger-prs: {name}")
    # One precise next action: a single line, not a list of wishes.
    require(text(row["next_action"]) and "\n" not in row["next_action"], f"next-action: {name}")
    if not detailed:
        return
    require(bool(row["criteria"]), f"ledger-criteria: {name}")
    for item in row["criteria"]:
        require(isinstance(item, dict) and set(item) == CRITERION, f"criterion-fields: {name}")
        require(text(item["text"]) and text(item["evidence"]), f"criterion-text: {name}")
        require(item["status"] in {"met", "open", "person"}, f"criterion-status: {name}")
    for path in row["paths"]:
        require((root / path).exists(), f"ledger-path-missing: {name} {path}")
    unmet = [c for c in row["criteria"] if c["status"] != "met"]
    # Ready means every criterion is met on main, and nothing else may be called ready.
    if row["state"] == "ready-for-closure":
        require(not unmet and row["on_main"] == "yes", f"ready-with-unmet-criteria: {name}")
        require(bool(row["receipts"]), f"ready-without-receipt: {name}")
    else:
        require(bool(unmet), f"all-criteria-met-but-not-ready: {name}")


def check(ledger: Any, root: Path = ROOT) -> list[dict[str, Any]]:
    require(isinstance(ledger, dict) and set(ledger) == TOP, "ledger-fields")
    require(ledger["version"] == 1, "ledger-version")
    require(SHA.fullmatch(ledger["main_revision"]) is not None, "ledger-main-revision")
    require(all(map(text, ledger["limitations"])), "ledger-limitations")
    rows: list[dict[str, Any]] = ledger["issues"]
    for row in rows:
        check_row(row, root)
    numbers = [row["issue"] for row in rows]
    require(numbers == sorted(set(numbers)), "ledger-issues-sorted-unique")
    return rows


def check_export(rows: list[dict[str, Any]], export: Any) -> None:
    require(isinstance(export, list), "export-not-a-list")
    issues = [i for e in export for i in (e if isinstance(e, list) else [e])]
    found = {i["number"] for i in issues if "pull_request" not in i and i["state"] == "open"}
    listed = {row["issue"] for row in rows}
    require(
        found == listed,
        f"open-issues-differ: missing={sorted(found - listed)} closed={sorted(listed - found)}",
    )


def cell(value: str) -> str:
    return value.replace("|", "\\|")


def render(ledger: dict[str, Any]) -> str:
    rows = ledger["issues"]
    counts = Counter(row["state"] for row in rows)
    lines = [
        "# Issue-closure ledger",
        "",
        "Generated from `governance/closure-ledger-v1.json` by "
        "`scripts/check_closure_ledger.py --write`.",
        f"Assessed at main `{ledger['main_revision']}` on {ledger['recorded_on']}. "
        f"{len(rows)} open issues.",
        "",
        *(f"- {item}" for item in ledger["limitations"]),
        "",
        "| State | Issues |",
        "| --- | ---: |",
        *(f"| {state} | {counts[state]} |" for state in STATES),
        "",
        "## Next action for each issue",
        "",
        "| Issue | Owner | State | Criteria met | Next action |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        items = row.get("criteria")
        met = f"{sum(c['status'] == 'met' for c in items)} of {len(items)}" if items else "owner"
        lines.append(
            f"| #{row['issue']} {cell(row['title'])} | {row['owner']} | {row['state']} "
            f"| {met} | {cell(row['next_action'])} |"
        )
    lines += ["", "## Criteria not met in S04 issues", ""]
    for row in rows:
        for item in row.get("criteria", []):
            if item["status"] != "met":
                who = "a person" if item["status"] == "person" else "engineering"
                lines.append(
                    f"- **#{row['issue']}**, needs {who}: {item['text']} {item['evidence']}"
                )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate the summary page")
    parser.add_argument("export", nargs="?", type=Path, help="saved open-issue export (JSON)")
    args = parser.parse_args(argv)
    try:
        ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        rows = check(ledger)
        if args.export is not None:
            check_export(rows, json.loads(args.export.read_text(encoding="utf-8")))
        if args.write:
            PAGE.write_text(render(ledger), encoding="utf-8")
        require(PAGE.read_text(encoding="utf-8") == render(ledger), "ledger-page-stale: --write")
        counts = Counter(row["state"] for row in rows)
        print(json.dumps({"issues": len(rows), **{s: counts[s] for s in STATES}}))
        return 0
    except LedgerError as error:
        print(f"closure ledger: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"closure ledger: unreadable input ({type(error).__name__})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
