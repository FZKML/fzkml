"""Tag-source check for release.yml: the tag commit must be on the protected default branch.

Runs on the tag checkout before any lock, artifact or attestation is touched. It
needs full history: a shallow clone cannot prove ancestry, so it is refused by
name instead of being treated as "not an ancestor" or silently deepened.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .research import write
from .validate import ROOT, Invalid, require

TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
DEFAULT_BRANCH_REF = "refs/remotes/origin/main"


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, timeout=60, check=False
    )


def check_tag_source(
    repo: Path, tag: str, commit: str, default_branch_ref: str = DEFAULT_BRANCH_REF
) -> dict[str, Any]:
    require(TAG.fullmatch(tag) is not None, "release-tag")
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "release-source-sha")
    require(default_branch_ref.startswith("refs/"), "release-default-branch-ref")
    shallow = git(repo, "rev-parse", "--is-shallow-repository")
    require(shallow.returncode == 0, "release-not-a-repository")
    require(shallow.stdout.strip() == "false", "release-shallow-history")
    tagged = git(repo, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    require(tagged.returncode == 0, "release-tag-missing")
    require(tagged.stdout.strip() == commit, "release-tag-commit-mismatch")
    head = git(repo, "rev-parse", "HEAD")
    require(
        head.returncode == 0 and head.stdout.strip() == commit, "release-expected-source-checkout"
    )
    tip = git(repo, "rev-parse", "--verify", "--quiet", f"{default_branch_ref}^{{commit}}")
    require(tip.returncode == 0, "release-default-branch-missing")
    ancestor = git(repo, "merge-base", "--is-ancestor", commit, tip.stdout.strip())
    # 1 means "not an ancestor", which includes unrelated histories; other codes are errors.
    require(ancestor.returncode in {0, 1}, "release-ancestry-undetermined")
    require(ancestor.returncode == 0, "release-tag-not-on-default-branch")
    behind = git(repo, "rev-list", "--count", f"{commit}..{tip.stdout.strip()}")
    require(behind.returncode == 0, "release-ancestry-undetermined")
    return {
        "version": 1,
        "tag": tag,
        "commit": commit,
        "default_branch_ref": default_branch_ref,
        "default_branch_tip": tip.stdout.strip(),
        "tag_at_tip": tip.stdout.strip() == commit,
        "commits_behind_tip": int(behind.stdout.strip()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Require the tag commit on the default branch.")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--default-branch-ref", default=DEFAULT_BRANCH_REF)
    parser.add_argument("--repository", type=Path, default=ROOT)
    parser.add_argument("--record", type=Path)
    args = parser.parse_args(argv)
    try:
        record = check_tag_source(args.repository, args.tag, args.commit, args.default_branch_ref)
    except (Invalid, OSError, subprocess.TimeoutExpired) as error:
        print(f"release source check failed: {error}", file=sys.stderr)
        return 1
    if args.record is not None:
        write(args.record, record)
    print(
        f"release source accepted: {record['tag']} at {record['commit']}, "
        f"{record['commits_behind_tip']} commit(s) behind {record['default_branch_ref']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
