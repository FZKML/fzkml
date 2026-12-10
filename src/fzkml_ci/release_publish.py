"""Retry-safe publication of a verified release bundle; never overwrites a release.

The publish job holds ``contents: write`` and nothing else that matters. It does
not rebuild or re-attest: it checks that the downloaded bundle is the one the
build job verified (manifest digest handed over as a job output, every file
digest in that manifest), then reconciles with whatever GitHub already holds:

* no release for the tag: create a draft, upload every asset, check the hosted
  digests, then publish the draft;
* a draft holding a subset of identical assets (an earlier attempt stopped
  midway): upload only the missing assets, check, publish;
* a published release with exactly identical assets: succeed without writing;
* anything else (a different or extra asset, a published release missing an
  asset, an asset without a hosted digest): fail without writing.

``--dry-run`` takes the existing release state from a file (or ``none``) and
prints the plan; it makes no API call at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .release_input import REPOSITORY
from .research import write
from .validate import Invalid, bounded_file, load, require

TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
Gh = Callable[[list[str]], str]


def digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(bounded_file(path)).hexdigest()


def local_assets(directory: Path, manifest_sha256: str) -> dict[str, str]:
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", manifest_sha256) is not None, "release-handoff")
    names = {path.name for path in directory.iterdir()}
    require(
        "manifest.json" in names and all(not (directory / n).is_symlink() for n in names),
        "release-bundle-file-set",
    )
    require(digest(directory / "manifest.json") == manifest_sha256, "release-handoff-manifest")
    manifest = load(directory / "manifest.json")
    files = manifest.get("files") if isinstance(manifest, dict) else None
    require(
        isinstance(files, dict) and names == set(files) | {"manifest.json"},
        "release-bundle-file-set",
    )
    assert isinstance(files, dict)
    assets = {name: digest(directory / name) for name in sorted(names)}
    require(all(assets[n] == files[n] for n in files), "release-digest-mismatch")
    return assets


def plan(tag: str, assets: dict[str, str], existing: dict[str, Any] | None) -> dict[str, Any]:
    require(TAG.fullmatch(tag) is not None, "release-tag")
    if existing is None:
        return {"action": "create-draft-upload-publish", "upload": sorted(assets)}
    require(existing.get("tag_name") == tag, "release-existing-tag")
    hosted: dict[str, Any] = {}
    for asset in existing.get("assets", []):
        name = asset.get("name")
        require(isinstance(name, str) and name not in hosted, "release-existing-asset-name")
        hosted[name] = asset.get("digest")
    require(set(hosted) <= set(assets), "release-unexpected-asset")
    require(
        all(isinstance(value, str) for value in hosted.values()),
        "release-asset-digest-unavailable",
    )
    require(all(hosted[n] == assets[n] for n in hosted), "release-asset-digest-mismatch")
    missing = sorted(set(assets) - set(hosted))
    if existing.get("draft") is True:
        return {"action": "upload-missing-publish", "upload": missing}
    require(existing.get("draft") is False, "release-existing-state")
    # A published release is treated as immutable: never add, replace or delete assets.
    require(not missing, "release-published-incomplete")
    return {"action": "already-published-identical", "upload": []}


def run_gh(args: list[str]) -> str:
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True, timeout=300
    ).stdout


def find_release(tag: str, gh: Gh) -> dict[str, Any] | None:
    # The tags endpoint hides drafts, so list (drafts are visible with contents: write).
    for page in range(1, 11):
        releases = json.loads(gh(["api", f"repos/{REPOSITORY}/releases?per_page=100&page={page}"]))
        require(isinstance(releases, list), "release-listing")
        matches = [r for r in releases if isinstance(r, dict) and r.get("tag_name") == tag]
        require(len(matches) <= 1, "release-duplicate-tag")
        if matches:
            return dict(matches[0])
        if len(releases) < 100:
            return None
    raise Invalid("release-listing-too-long")


def publish(
    directory: Path,
    tag: str,
    manifest_sha256: str,
    title: str,
    notes: Path,
    gh: Gh = run_gh,
) -> dict[str, Any]:
    assets = local_assets(directory, manifest_sha256)
    existing = find_release(tag, gh)
    steps = plan(tag, assets, existing)
    if existing is None:
        gh(
            [
                "release",
                "create",
                tag,
                "--draft",
                "--verify-tag",
                "--title",
                title,
                "--notes-file",
                str(notes),
            ]
        )
    if steps["upload"]:
        gh(["release", "upload", tag, *[str(directory / name) for name in steps["upload"]]])
    if steps["action"] != "already-published-identical":
        staged = find_release(tag, gh)
        require(staged is not None and staged.get("draft") is True, "release-draft-missing")
        assert staged is not None
        require(plan(tag, assets, staged)["upload"] == [], "release-upload-incomplete")
        gh(["release", "edit", tag, "--draft=false"])
    final = find_release(tag, gh)
    require(
        final is not None and plan(tag, assets, final)["action"] == "already-published-identical",
        "release-final-state",
    )
    return {"version": 1, "tag": tag, "assets": assets, **steps}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a verified bundle; retry-safe.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--notes-file", type=Path, default=Path("docs/RELEASE-LIMITATIONS.md"))
    parser.add_argument("--dry-run", metavar="EXISTING_JSON_OR_none")
    parser.add_argument("--record", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.dry_run is not None:
            assets = local_assets(args.directory, args.manifest_sha256)
            existing = None if args.dry_run == "none" else load(Path(args.dry_run))
            record = {
                "version": 1,
                "tag": args.tag,
                "dry_run": True,
                "assets": assets,
                **plan(args.tag, assets, existing),
            }
        else:
            record = publish(
                args.directory,
                args.tag,
                args.manifest_sha256,
                f"{args.tag} (experimental)",
                args.notes_file,
            )
    except (Invalid, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"release publication refused: {error}", file=sys.stderr)
        return 1
    if args.record is not None:
        write(args.record, record)
    print(json.dumps(record, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
