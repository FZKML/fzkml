"""Check the byte-retained CI-22 replay imports without contacting GitHub."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "ci/ci22-replay-imports-v1.json"
REVISION = re.compile(r"[0-9a-f]{40}")


def git(checkout: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, check=False)
    if result.returncode:
        raise ValueError(f"{checkout}: git {' '.join(args)} failed")
    return result.stdout


def checkout_file(checkout: Path, relative: str) -> bytes:
    path = checkout / relative
    if not path.resolve().is_relative_to(checkout) or not path.is_file():
        raise ValueError(f"{path}: missing file or path outside checkout")
    return path.read_bytes()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_checkout(checkout: Path, revision: str) -> None:
    if not REVISION.fullmatch(revision):
        raise ValueError("source revision must be a full lowercase Git commit SHA")
    top = Path(git(checkout, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if top != checkout:
        raise ValueError(f"{checkout}: expected the source checkout root")
    head = git(checkout, "rev-parse", "HEAD").decode().strip()
    if head != revision:
        raise ValueError(f"{checkout}: expected source HEAD {revision}, found {head}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--source-checkout", type=Path)
    update = commands.add_parser("update")
    update.add_argument("--source-checkout", type=Path, required=True)
    update.add_argument("--revision", required=True)
    args = parser.parse_args()

    try:
        inventory = json.loads(INVENTORY.read_text())
        updating = args.command == "update"
        revision = args.revision if updating else inventory["source_commit"]
        source = args.source_checkout.resolve() if args.source_checkout else None
        if source is not None:
            verify_checkout(source, revision)

        errors = []
        for entry in inventory["files"]:
            destination = entry["destination"]
            try:
                expected = entry["sha256"]
                if source is not None:
                    source_path = entry["source"]
                    pinned = git(source, "show", f"{revision}:{source_path}")
                    if checkout_file(source, source_path) != pinned:
                        raise ValueError(
                            f"{source_path}: source working file differs from {revision}"
                        )
                    expected = sha256(pinned)
                    if not updating and expected != entry["sha256"]:
                        raise ValueError(f"{source_path}: source digest differs from inventory")
                actual = sha256(checkout_file(ROOT, destination))
                if actual != expected:
                    raise ValueError(
                        f"{destination}: SHA-256 mismatch (expected {expected}, got {actual})"
                    )
                if updating:
                    entry["sha256"] = expected
            except (OSError, ValueError) as error:
                errors.append(str(error))

        if errors:
            for message in errors:
                print(message, file=sys.stderr)
            return 1

        if updating:
            inventory["source_commit"] = revision
            with tempfile.TemporaryDirectory(dir=INVENTORY.parent) as directory:
                staged = Path(directory) / INVENTORY.name
                staged.write_text(json.dumps(inventory, indent=2) + "\n")
                staged.replace(INVENTORY)
        print(f"Verified {len(inventory['files'])} CI-22 imports at {revision}")
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
