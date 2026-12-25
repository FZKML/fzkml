"""Require author and coauthor DCO sign-offs for each new PR commit.

A two-parent merge commit whose tree is exactly the automatic merge of its
parents (git merge-tree, no conflicts) carries no content of its own, so it
needs no sign-off: GitHub's "Update branch" produces such commits. Every
commit it brings in is still checked, and a merge that resolves conflicts or
adds any change of its own must be signed off like any other commit.
"""

import argparse
import re
import subprocess
import sys


def identity(value: str) -> tuple[str, str]:
    match = re.fullmatch(r"\s*(\S(?:.*\S)?)\s+<([^\s<>]+@[^\s<>]+)>\s*", value)
    if not match:
        raise ValueError("invalid identity: " + value)
    return (match[1].strip().casefold(), match[2].casefold())


def check_message(author: str, message: str) -> None:
    trailers = subprocess.check_output(
        ["git", "interpret-trailers", "--parse"], input=message.encode()
    ).decode()
    signed = set()
    required = {identity(author)}
    for line in trailers.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.casefold() == "signed-off-by":
            signed.add(identity(value.strip()))
        if separator and key.casefold() == "co-authored-by":
            required.add(identity(value.strip()))
    missing = required - signed
    if missing:
        raise ValueError("missing Signed-off-by trailer for " + repr(sorted(missing)))


def automatic_merge(commit: str) -> bool:
    """True for a two-parent merge whose tree is the clean automatic merge of its parents."""
    parents = subprocess.check_output(["git", "show", "-s", "--format=%P", commit]).decode().split()
    if len(parents) != 2:
        return False
    merged = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--no-messages", parents[0], parents[1]],
        capture_output=True,
        text=True,
    )
    if merged.returncode != 0:
        return False
    tree = subprocess.check_output(["git", "rev-parse", commit + "^{tree}"]).decode().strip()
    return merged.stdout.split()[0] == tree


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="base commit SHA")
    parser.add_argument("head", help="head commit SHA")
    args = parser.parse_args()
    # Immutable IDs avoid option/ref ambiguity in untrusted inputs.
    for value in (args.base, args.head):
        if not re.fullmatch(r"[0-9a-f]{40,64}", value):
            parser.error("base and head must be full commit SHAs")
    commits = (
        subprocess.check_output(["git", "rev-list", args.base + ".." + args.head])
        .decode()
        .splitlines()
    )
    failures = []
    exempt = 0
    for commit in commits:
        author = (
            subprocess.check_output(["git", "show", "-s", "--format=%an <%ae>", commit])
            .decode()
            .strip()
        )
        message = subprocess.check_output(["git", "show", "-s", "--format=%B", commit]).decode()
        try:
            check_message(author, message)
        except ValueError as error:
            if automatic_merge(commit):
                exempt += 1
            else:
                failures.append(commit + ": " + str(error))
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(f"DCO trailers verified for {len(commits) - exempt} commit(s)")
    if exempt:
        print(f"{exempt} automatic merge commit(s) carry no content of their own")
    return 0


if __name__ == "__main__":
    sys.exit(main())
