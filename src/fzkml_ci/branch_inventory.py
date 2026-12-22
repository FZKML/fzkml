"""Offline branch content inventory: compare blob digests, not commit ancestry.

Main history was rewritten (docs/CI-INTEGRATION-AUDIT.md), so "is the branch an
ancestor of main" says nothing about whether its files reached main. This module
compares every file of each pinned branch head with the pinned main tree by Git
object id (``git ls-tree -r``). It only reads the local object database: it never
fetches, never resolves a branch name against a remote, and never changes a
branch, pull request or issue. A head that is not available locally is reported
as ``missing-head``; it is never skipped. Decisions are recorded by the
maintainer in the inventory file and are only echoed here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .validate import Invalid, load, require

SCHEMA = "fzkml-branch-inventory-v1"
DECISIONS = ("undecided", "land", "re-target-to-main", "retire", "keep-as-research-branch")
PR_STATES = ("open", "closed", "merged")
REMOTE_STATES = ("present", "deleted")
# S04's recommendation, recorded beside and never in place of the maintainer's decision.
RECOMMENDATIONS = (
    "retire",
    "review-open-pr",
    "land",
    "keep-as-research-branch",
    "maintainer-decides",
)
RECOMMENDATION_KEYS = frozenset({"value", "reason"})
MAIN = "main"
MAX_BRANCHES = 500
MAX_PRS = 50
MAX_ISSUES = 100
SHA = re.compile(r"[0-9a-f]{40}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
TOP_KEYS = frozenset({"schema", "main_revision", "recorded_on", "recorded_from", "branches"})
ROW_KEYS = frozenset(
    {
        "branch",
        "head_sha",
        "remote",
        "prs",
        "issues",
        "recommendation",
        "decision",
        "lands_by",
        "suggested_owner",
        "note",
    }
)
PR_KEYS = frozenset({"number", "base", "state"})
# Read-only plumbing only. Lazy fetching from a promisor remote is disabled so a
# partial clone reports a missing object instead of reaching the network.
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}

Tree = dict[str, tuple[str, str, str]]


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _branch_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and BRANCH.fullmatch(value) is not None
        and ".." not in value
        and "//" not in value
        and not value.endswith(("/", ".", ".lock"))
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_inventory(document: Any) -> None:
    """Fail closed with a stable code; the maintainer-owned decision is checked, never set."""
    require(isinstance(document, dict) and set(document) == TOP_KEYS, "inventory-keys")
    require(document["schema"] == SCHEMA, "inventory-schema")
    require(isinstance(document["main_revision"], str), "main-revision")
    require(SHA.fullmatch(document["main_revision"]) is not None, "main-revision")
    recorded_on = document["recorded_on"]
    require(isinstance(recorded_on, str) and DATE.fullmatch(recorded_on) is not None, "recorded-on")
    require(_text(document["recorded_from"]), "recorded-from")
    rows = document["branches"]
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_BRANCHES, "branches-list")
    branches: set[str] = set()
    pr_numbers: set[int] = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == ROW_KEYS, "branch-row-keys")
        require(_branch_name(row["branch"]) and row["branch"] != MAIN, "branch-name")
        require(row["branch"] not in branches, "duplicate-branch")
        branches.add(row["branch"])
        head = row["head_sha"]
        require(isinstance(head, str) and SHA.fullmatch(head) is not None, "head-sha")
        require(row["remote"] in REMOTE_STATES, "remote-state")
        prs = row["prs"]
        require(isinstance(prs, list) and len(prs) <= MAX_PRS, "prs-list")
        for pr in prs:
            require(isinstance(pr, dict) and set(pr) == PR_KEYS, "pr-keys")
            require(_positive_int(pr["number"]), "pr-number")
            require(pr["number"] not in pr_numbers, "duplicate-pr")
            pr_numbers.add(pr["number"])
            require(_branch_name(pr["base"]), "pr-base")
            require(pr["base"] != row["branch"], "pr-base-is-head")
            require(pr["state"] in PR_STATES, "pr-state")
        issues = row["issues"]
        require(isinstance(issues, list) and len(issues) <= MAX_ISSUES, "issues-list")
        require(all(_positive_int(issue) for issue in issues), "issue-number")
        require(issues == sorted(set(issues)), "issues-sorted-unique")
        recommendation = row["recommendation"]
        require(
            recommendation is None
            or (
                isinstance(recommendation, dict)
                and set(recommendation) == RECOMMENDATION_KEYS
                and recommendation["value"] in RECOMMENDATIONS
                and _text(recommendation["reason"])
            ),
            "recommendation",
        )
        # A stale snapshot must not keep asking for review of a PR that already closed.
        if recommendation is not None and recommendation["value"] == "review-open-pr":
            require(any(pr["state"] == "open" for pr in prs), "review-open-pr-needs-open-pr")
        require(row["decision"] in DECISIONS, "decision-not-allowed")
        if row["decision"] == "land":
            require(_text(row["lands_by"]), "land-decision-needs-lands-by")
        else:
            require(row["lands_by"] is None, "lands-by-only-for-land")
        owner = row["suggested_owner"]
        require(owner is None or _text(owner), "suggested-owner")
        require(isinstance(row["note"], str), "note")


def load_inventory(path: Path) -> dict[str, Any]:
    document = load(path)
    validate_inventory(document)
    result: dict[str, Any] = document
    return result


def _git(repository: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        check=False,
        timeout=120,
    )


def has_commit(repository: Path, sha: str) -> bool:
    found = _git(repository, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
    return found.returncode == 0 and found.stdout.strip().decode() == sha


def tree(repository: Path, sha: str) -> Tree | None:
    """Map path -> (mode, type, object id) for every entry of the commit's tree."""
    listed = _git(repository, "ls-tree", "-r", "-z", "--full-tree", sha)
    if listed.returncode != 0:
        return None
    entries: Tree = {}
    for record in listed.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, oid = meta.decode().split(" ")
        entries[os.fsdecode(raw_path)] = (mode, kind, oid)
    return entries


@dataclass
class Row:
    branch: str
    head_sha: str
    status: str
    remote: str = "present"
    absent: list[str] = field(default_factory=list)
    differing: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    prs: list[dict[str, Any]] = field(default_factory=list)
    stacked_prs: list[int] = field(default_factory=list)
    base_for: list[int] = field(default_factory=list)
    issues: list[int] = field(default_factory=list)
    recommendation: dict[str, str] | None = None
    decision: str = "undecided"
    lands_by: str | None = None
    suggested_owner: str | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "branch": self.branch,
            "head_sha": self.head_sha,
            "status": self.status,
            "remote": self.remote,
            "absent_from_main": self.absent,
            "differing_from_main": self.differing,
            "superseded_on_main": self.superseded,
            "prs": self.prs,
            "stacked_prs": self.stacked_prs,
            "base_for_prs": self.base_for,
            "issues": self.issues,
            "recommendation": self.recommendation,
            "decision": self.decision,
            "lands_by": self.lands_by,
            "suggested_owner": self.suggested_owner,
            "note": self.note,
        }


def history_objects(repository: Path, sha: str) -> set[str] | None:
    """Every object id reachable from ``sha``: content that was on main at any time."""
    listed = _git(repository, "rev-list", "--objects", sha)
    if listed.returncode != 0:
        return None
    return {line.split(b" ", 1)[0].decode() for line in listed.stdout.splitlines() if line}


def compare(main: Tree, history: set[str], head: Tree) -> tuple[list[str], list[str], list[str]]:
    """Split branch paths that are not identical on main into absent, differing and superseded.

    A path is superseded when the branch's exact object is reachable from main's
    history (it landed once and was later changed, moved or deleted on main), so
    it carries no content that main never had.
    """
    absent: list[str] = []
    differing: list[str] = []
    superseded: list[str] = []
    for path in sorted(head):
        entry = head[path]
        if main.get(path) == entry:
            continue
        if entry[2] in history:
            superseded.append(path)
        elif path in main:
            differing.append(path)
        else:
            absent.append(path)
    return absent, differing, superseded


def inventory_rows(repository: Path, document: dict[str, Any], revision: str) -> list[Row]:
    require(SHA.fullmatch(revision) is not None, "revision-format")
    require(revision == document["main_revision"], "revision-does-not-match-inventory")
    main_tree = tree(repository, revision) if has_commit(repository, revision) else None
    history = history_objects(repository, revision) if main_tree is not None else None
    if main_tree is None or history is None:
        raise Invalid("main-revision-not-available-locally")
    base_for: dict[str, list[int]] = {}
    for row in document["branches"]:
        for pr in row["prs"]:
            base_for.setdefault(pr["base"], []).append(pr["number"])
    rows = []
    for entry in document["branches"]:
        head = (
            tree(repository, entry["head_sha"])
            if has_commit(repository, entry["head_sha"])
            else None
        )
        absent, differing, superseded = (
            compare(main_tree, history, head) if head is not None else ([], [], [])
        )
        if head is None:
            status = "missing-head"
        elif absent or differing:
            status = "content-not-on-main"
        elif superseded:
            status = "superseded-on-main"
        else:
            status = "content-on-main"
        rows.append(
            Row(
                branch=entry["branch"],
                head_sha=entry["head_sha"],
                status=status,
                remote=entry["remote"],
                absent=absent,
                differing=differing,
                superseded=superseded,
                prs=[dict(pr) for pr in entry["prs"]],
                stacked_prs=[pr["number"] for pr in entry["prs"] if pr["base"] != MAIN],
                base_for=sorted(base_for.get(entry["branch"], [])),
                issues=list(entry["issues"]),
                recommendation=entry["recommendation"],
                decision=entry["decision"],
                lands_by=entry["lands_by"],
                suggested_owner=entry["suggested_owner"],
                note=entry["note"],
            )
        )
    return rows


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ") or "-"


def render_table(rows: list[Row], revision: str) -> str:
    def count(paths: list[str], status: str) -> str:
        return "?" if status == "missing-head" else str(len(paths))

    lines = [
        f"main {revision}: {len(rows)} branches, content compared by Git object id",
        "",
        "| branch | head | remote | status | absent | differing | superseded | PRs "
        "| base not main | base for | issues | S04 recommendation | decision | lands by "
        "| suggested owner |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | --- | --- | --- | --- | --- | --- "
        "| --- | --- |",
    ]
    for row in rows:
        prs = ", ".join(f"#{pr['number']} {pr['state']}" for pr in row.prs)
        stacked = ", ".join(
            f"#{pr['number']} -> {pr['base']}" for pr in row.prs if pr["base"] != MAIN
        )
        cells = [
            row.branch,
            row.head_sha[:12],
            row.remote,
            row.status,
            count(row.absent, row.status),
            count(row.differing, row.status),
            count(row.superseded, row.status),
            prs,
            f"yes: {stacked}" if stacked else "no",
            ", ".join(f"#{number}" for number in row.base_for),
            ", ".join(f"#{issue}" for issue in row.issues),
            row.recommendation["value"] if row.recommendation else "",
            row.decision,
            row.lands_by or "",
            row.suggested_owner or "",
        ]
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    missing = sum(row.status == "missing-head" for row in rows)
    lines += [
        "",
        f"missing-head: {missing}; decisions undecided: "
        f"{sum(row.decision == 'undecided' for row in rows)}",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m fzkml_ci.branch_inventory")
    commands = parser.add_subparsers(dest="command", required=True)
    branches = commands.add_parser("branches", help="compare pinned branch heads with main")
    branches.add_argument("--revision", required=True, help="pinned main commit (40 hex)")
    branches.add_argument("--inventory", type=Path, required=True)
    branches.add_argument("--repository", type=Path, default=Path("."))
    branches.add_argument("--json", action="store_true", help="emit JSON with every path")
    check = commands.add_parser("validate", help="validate the inventory file only")
    check.add_argument("--inventory", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        document = load_inventory(args.inventory)
        if args.command == "validate":
            print(f"branch inventory valid: {len(document['branches'])} branches")
            return 0
        rows = inventory_rows(args.repository, document, args.revision)
    except Invalid as error:
        print(f"branch-inventory: {error}", file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        print("branch-inventory: malformed-input-or-repository", file=sys.stderr)
        return 2
    if args.json:
        payload = {
            "schema": SCHEMA,
            "main_revision": args.revision,
            "comparison": "git ls-tree -r mode and object id per path; superseded means the "
            "branch object is reachable from main history",
            "branches": [row.as_dict() for row in rows],
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        sys.stdout.write(render_table(rows, args.revision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
