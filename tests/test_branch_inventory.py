"""Branch content inventory: object ids decide presence, never commit ancestry."""

from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from fzkml_ci import branch_inventory as bi
from fzkml_ci.validate import ROOT, Invalid

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}
MISSING = "f" * 40


def git(repository: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repository), *args],
        env=GIT_ENV,
        capture_output=True,
        check=True,
        text=True,
    )
    return done.stdout.strip()


def commit(repository: Path, files: dict[str, str], message: str) -> str:
    git(repository, "rm", "-r", "-q", "-f", "--ignore-unmatch", ".")
    for path, text in files.items():
        target = repository / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        git(repository, "add", path)
    git(repository, "commit", "-q", "--allow-empty", "-m", message)
    return git(repository, "rev-parse", "HEAD")


def row(branch: str, head: str, **changes: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "branch": branch,
        "head_sha": head,
        "remote": "present",
        "prs": [],
        "issues": [],
        "recommendation": None,
        "decision": "undecided",
        "lands_by": None,
        "suggested_owner": None,
        "note": "",
    }
    entry.update(changes)
    return entry


def document(main: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": bi.SCHEMA,
        "main_revision": main,
        "recorded_on": "2026-12-04",
        "recorded_from": "synthetic test repository",
        "branches": rows,
    }


class BranchInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self._temporary.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        base = {"README.md": "readme\n", "src/core.py": "VALUE = 1\n"}
        self.old_main = commit(self.repo, base, "original history")
        self.main = commit(self.repo, {**base, "src/core.py": "VALUE = 2\n"}, "main moves on")
        # A session branch built on history that main no longer contains: an orphan
        # commit whose files equal main's, as after a history rewrite.
        git(self.repo, "checkout", "-q", "--orphan", "rewritten")
        self.rewritten = commit(
            self.repo, {"README.md": "readme\n", "src/core.py": "VALUE = 2\n"}, "rewritten"
        )
        self.session = commit(
            self.repo,
            {
                "README.md": "readme\n",
                "src/core.py": "VALUE = 3\n",
                "src/session_only.py": "ONLY = True\n",
            },
            "session work",
        )
        git(self.repo, "checkout", "-q", "--orphan", "stale")
        self.stale = commit(self.repo, base, "branch carrying an old main version")
        git(self.repo, "checkout", "-q", "main")

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def rows(self, rows: list[dict[str, Any]]) -> dict[str, bi.Row]:
        inventory = document(self.main, rows)
        bi.validate_inventory(inventory)
        return {r.branch: r for r in bi.inventory_rows(self.repo, inventory, self.main)}

    def run_cli(self, inventory: dict[str, Any], *extra: str) -> tuple[int, str, str]:
        path = Path(self._temporary.name) / "inventory.json"
        path.write_text(json.dumps(inventory))
        out, err = io.StringIO(), io.StringIO()
        args = ["branches", "--revision", self.main, "--inventory", str(path)]
        with redirect_stdout(out), redirect_stderr(err):
            code = bi.main([*args, "--repository", str(self.repo), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_identical_content_on_rewritten_history_is_reported_present(self) -> None:
        ancestor = subprocess.run(
            ["git", "-C", str(self.repo), "merge-base", "--is-ancestor", self.rewritten, self.main],
            env=GIT_ENV,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(ancestor.returncode, 0)
        result = self.rows([row("codex/rewritten", self.rewritten)])["codex/rewritten"]
        self.assertEqual(result.status, "content-on-main")
        self.assertEqual((result.absent, result.differing, result.superseded), ([], [], []))

    def test_file_only_on_session_branch_is_reported_absent(self) -> None:
        result = self.rows([row("codex/session", self.session)])["codex/session"]
        self.assertEqual(result.status, "content-not-on-main")
        self.assertEqual(result.absent, ["src/session_only.py"])
        self.assertEqual(result.differing, ["src/core.py"])
        self.assertEqual(result.superseded, [])

    def test_old_main_content_is_superseded_not_absent(self) -> None:
        result = self.rows([row("codex/stale", self.stale)])["codex/stale"]
        self.assertEqual(result.status, "superseded-on-main")
        self.assertEqual(result.superseded, ["src/core.py"])
        self.assertEqual((result.absent, result.differing), ([], []))

    def test_stacked_pr_base_not_main_is_flagged(self) -> None:
        rows = [
            row(
                "codex/base",
                self.rewritten,
                prs=[{"number": 7, "base": "main", "state": "merged"}],
            ),
            row(
                "codex/stacked",
                self.session,
                prs=[{"number": 9, "base": "codex/base", "state": "open"}],
                issues=[3, 5],
            ),
        ]
        results = self.rows(rows)
        self.assertEqual(results["codex/stacked"].stacked_prs, [9])
        self.assertEqual(results["codex/base"].stacked_prs, [])
        self.assertEqual(results["codex/base"].base_for, [9])
        code, out, _ = self.run_cli(document(self.main, rows))
        self.assertEqual(code, 0)
        stacked_line = next(line for line in out.splitlines() if "| codex/stacked |" in line)
        self.assertIn("yes: #9 -> codex/base", stacked_line)
        self.assertIn("#3, #5", stacked_line)
        base_line = next(line for line in out.splitlines() if "| codex/base |" in line)
        self.assertIn("| no |", base_line)

    def test_deleted_remote_and_recommendation_shown_beside_undecided_decision(self) -> None:
        advice = {"value": "retire", "reason": "content carried by codex/session"}
        rows = [
            row("codex/deleted", self.rewritten, remote="deleted", recommendation=advice),
            row("codex/session", self.session),
        ]
        results = self.rows(rows)
        self.assertEqual(results["codex/deleted"].remote, "deleted")
        self.assertEqual(results["codex/deleted"].decision, "undecided")
        code, out, _ = self.run_cli(document(self.main, rows))
        self.assertEqual(code, 0)
        line = next(line for line in out.splitlines() if "| codex/deleted |" in line)
        self.assertIn("| deleted |", line)
        self.assertIn("| retire | undecided |", line)
        code, out, _ = self.run_cli(document(self.main, rows), "--json")
        payload = {b["branch"]: b for b in json.loads(out)["branches"]}
        self.assertEqual(payload["codex/deleted"]["recommendation"], advice)
        self.assertIsNone(payload["codex/session"]["recommendation"])

    def test_missing_branch_head_is_visible_not_skipped(self) -> None:
        rows = [row("codex/gone", MISSING), row("codex/session", self.session)]
        results = self.rows(rows)
        self.assertEqual(results["codex/gone"].status, "missing-head")
        code, out, err = self.run_cli(document(self.main, rows))
        self.assertEqual((code, err), (0, ""))
        gone = next(line for line in out.splitlines() if "| codex/gone |" in line)
        self.assertIn("missing-head", gone)
        self.assertIn("missing-head: 1;", out)
        code, out, _ = self.run_cli(document(self.main, rows), "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(
            [(b["branch"], b["status"]) for b in payload["branches"]],
            [("codex/gone", "missing-head"), ("codex/session", "content-not-on-main")],
        )

    def test_command_reads_local_objects_only(self) -> None:
        calls: list[list[str]] = []
        real = subprocess.run

        def record(argv: list[str], **kwargs: Any) -> Any:
            calls.append(list(argv))
            self.assertEqual(kwargs["env"]["GIT_NO_LAZY_FETCH"], "1")
            return real(argv, **kwargs)

        with mock.patch("fzkml_ci.branch_inventory.subprocess.run", side_effect=record):
            self.rows([row("codex/session", self.session), row("codex/gone", MISSING)])
        self.assertTrue(calls)
        self.assertEqual({argv[3] for argv in calls}, {"rev-parse", "ls-tree", "rev-list"})

    def test_main_revision_must_match_and_resolve(self) -> None:
        rows = [row("codex/session", self.session)]
        code, _, err = self.run_cli(document(self.old_main, rows))
        self.assertEqual(code, 2)
        self.assertIn("revision-does-not-match-inventory", err)
        unavailable = document(MISSING, rows)
        with self.assertRaisesRegex(Invalid, "main-revision-not-available-locally"):
            bi.inventory_rows(self.repo, unavailable, MISSING)

    def test_decision_outside_allowed_set_rejects(self) -> None:
        for decision in ["merge", "Land", "", None, "decided"]:
            with self.assertRaisesRegex(Invalid, "decision-not-allowed"):
                bi.validate_inventory(
                    document(self.main, [row("codex/a", self.session, decision=decision)])
                )

    def test_land_decision_requires_lands_by_and_others_forbid_it(self) -> None:
        for lands_by in [None, "", "  "]:
            with self.assertRaisesRegex(Invalid, "land-decision-needs-lands-by"):
                bi.validate_inventory(
                    document(
                        self.main,
                        [row("codex/a", self.session, decision="land", lands_by=lands_by)],
                    )
                )
        for decision in ["undecided", "retire", "re-target-to-main", "keep-as-research-branch"]:
            with self.assertRaisesRegex(Invalid, "lands-by-only-for-land"):
                bi.validate_inventory(
                    document(
                        self.main, [row("codex/a", self.session, decision=decision, lands_by="S03")]
                    )
                )
        bi.validate_inventory(
            document(self.main, [row("codex/a", self.session, decision="land", lands_by="S03")])
        )

    def test_review_open_pr_recommendation_requires_an_open_pr(self) -> None:
        # #240: a snapshot whose PR has since merged or closed must be re-recorded,
        # not keep recommending review of a PR that no longer exists.
        review = {"value": "review-open-pr", "reason": "PR #9 is open against main"}
        for state in ["merged", "closed"]:
            pr = {"number": 9, "base": "main", "state": state}
            with (
                self.subTest(state=state),
                self.assertRaisesRegex(Invalid, "review-open-pr-needs-open-pr"),
            ):
                bi.validate_inventory(
                    document(
                        self.main,
                        [row("codex/a", self.session, prs=[pr], recommendation=review)],
                    )
                )
        with self.assertRaisesRegex(Invalid, "review-open-pr-needs-open-pr"):
            bi.validate_inventory(
                document(self.main, [row("codex/a", self.session, prs=[], recommendation=review)])
            )
        open_pr = {"number": 9, "base": "main", "state": "open"}
        bi.validate_inventory(
            document(
                self.main, [row("codex/a", self.session, prs=[open_pr], recommendation=review)]
            )
        )

    def test_malformed_inventory_rows_reject(self) -> None:
        good = document(self.main, [row("codex/a", self.session)])
        bi.validate_inventory(good)
        cases: list[tuple[str, Any]] = []

        def mutate(code: str, change: Any) -> None:
            bad = copy.deepcopy(good)
            change(bad)
            cases.append((code, bad))

        mutate("inventory-keys", lambda d: d.update(extra=1))
        mutate("inventory-schema", lambda d: d.update(schema="v0"))
        mutate("main-revision", lambda d: d.update(main_revision="HEAD"))
        mutate("branches-list", lambda d: d.update(branches=[]))
        mutate("branch-row-keys", lambda d: d["branches"][0].pop("note"))
        mutate("branch-name", lambda d: d["branches"][0].update(branch="main"))
        mutate("branch-name", lambda d: d["branches"][0].update(branch="codex/../x"))
        mutate("duplicate-branch", lambda d: d["branches"].append(copy.deepcopy(d["branches"][0])))
        mutate("head-sha", lambda d: d["branches"][0].update(head_sha=self.session.upper()))
        mutate(
            "pr-number",
            lambda d: d["branches"][0].update(
                prs=[{"number": True, "base": "main", "state": "open"}]
            ),
        )
        mutate(
            "pr-state",
            lambda d: d["branches"][0].update(
                prs=[{"number": 1, "base": "main", "state": "draft"}]
            ),
        )
        mutate(
            "pr-base-is-head",
            lambda d: d["branches"][0].update(
                prs=[{"number": 1, "base": "codex/a", "state": "open"}]
            ),
        )
        mutate("issues-sorted-unique", lambda d: d["branches"][0].update(issues=[5, 3]))
        mutate("issue-number", lambda d: d["branches"][0].update(issues=[0]))
        mutate("suggested-owner", lambda d: d["branches"][0].update(suggested_owner=""))
        mutate("remote-state", lambda d: d["branches"][0].update(remote="gone"))
        mutate(
            "recommendation",
            lambda d: d["branches"][0].update(recommendation={"value": "land", "reason": " "}),
        )
        mutate(
            "recommendation",
            lambda d: d["branches"][0].update(
                recommendation={"value": "merge-now", "reason": "not a recommendation value"}
            ),
        )
        mutate(
            "recommendation",
            lambda d: d["branches"][0].update(recommendation={"value": "retire"}),
        )

        def duplicate_pr(d: dict[str, Any]) -> None:
            pr = {"number": 4, "base": "main", "state": "open"}
            d["branches"].append(row("codex/b", self.session, prs=[pr]))
            d["branches"][0]["prs"] = [dict(pr)]

        mutate("duplicate-pr", duplicate_pr)
        for code, bad in cases:
            with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                bi.validate_inventory(bad)
        status, _, err = self.run_cli(cases[0][1])
        self.assertEqual((status, err.strip()), (2, "branch-inventory: inventory-keys"))

    def test_checked_in_inventory_is_valid_with_minimum_rows(self) -> None:
        inventory = bi.load_inventory(ROOT / "ci" / "branch-inventory-v1.json")
        names = {entry["branch"] for entry in inventory["branches"]}
        minimum = {
            "codex/s02/exact-math-references",
            "codex/s02/protected-experiments",
            "codex/language-contract-bindings",
            "codex/s03/authoritative-research-registry",
            "codex/s03/77-admission-fixtures",
            "codex/s01/117-s02-lineage",
            "codex/s04/model-capacity",
        }
        self.assertLessEqual(minimum, names)
        stacked_open = {
            pr["number"]
            for entry in inventory["branches"]
            for pr in entry["prs"]
            if pr["base"] != "main"
        }
        self.assertLessEqual({185, 181, 180, 179, 169, 168, 162, 160, 158}, stacked_open)
        # #240: the maintainer accepted the table on 2026-12-23. An open pull request that
        # closes with its branch is recorded as "retire".
        accepted = {"review-open-pr": "retire"}
        for entry in inventory["branches"]:
            with self.subTest(branch=entry["branch"]):
                self.assertIsNotNone(entry["recommendation"])
                self.assertIn(entry["remote"], bi.REMOTE_STATES)
                value = entry["recommendation"]["value"]
                self.assertEqual(entry["decision"], accepted.get(value, value))
        out = io.StringIO()
        with redirect_stdout(out):
            code = bi.main(["validate", "--inventory", str(ROOT / "ci/branch-inventory-v1.json")])
        self.assertEqual(
            (code, out.getvalue()), (0, f"branch inventory valid: {len(names)} branches\n")
        )

    def test_documented_table_matches_checked_in_inventory(self) -> None:
        # #240 step 3: branch, head, remote, PRs, recommendation and decision in the
        # table of docs/BRANCH-INVENTORY.md equal the JSON (status needs Git objects).
        inventory = bi.load_inventory(ROOT / "ci" / "branch-inventory-v1.json")
        text = (ROOT / "docs" / "BRANCH-INVENTORY.md").read_text(encoding="utf-8")
        self.assertIn(f"main {inventory['main_revision']}: ", text)
        documented = {}
        for line in text.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if line.startswith(("| codex/", "| claude/", "| cursor/", "| dependabot/")):
                documented[cells[0]] = cells
        self.assertEqual(set(documented), {e["branch"] for e in inventory["branches"]})
        for entry in inventory["branches"]:
            with self.subTest(branch=entry["branch"]):
                cells = documented[entry["branch"]]
                prs = ", ".join(f"#{pr['number']} {pr['state']}" for pr in entry["prs"]) or "-"
                recommendation = entry["recommendation"]["value"]
                self.assertEqual(
                    (cells[1], cells[2], cells[7], cells[11], cells[12]),
                    (
                        entry["head_sha"][:12],
                        entry["remote"],
                        prs,
                        recommendation,
                        entry["decision"],
                    ),
                )


if __name__ == "__main__":
    unittest.main()
