"""Digest inventory and independent, identity-constrained release verification."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from .inventory import generate
from .research import proof_results, write
from .s04 import proof_receipt
from .validate import ROOT, load, require, require_publication

REPOSITORY = "FZKML/fzkml"
WORKFLOW = "FZKML/fzkml/.github/workflows/release.yml"
FILES = {
    "libfzkml_core.rlib",
    "results.json",
    "proof-check.json",
    "dependencies.json",
    "REPRODUCE.md",
    "source.tar.gz",
}
MAX_FILE = 16 * 1024 * 1024
MAX_ARCHIVE = 32 * 1024 * 1024
LOCK_FILES = {"Cargo.lock", "uv.lock", "tools-requirements.txt"}


def sha(path: Path) -> str:
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1,
        "release-file-type",
    )
    require(path.stat().st_size <= MAX_FILE, "release-size-limit")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    require(len(data) <= MAX_FILE, "release-size-limit")
    if path.name == "libfzkml_core.rlib":
        require(b"fzkml_forbidden_" not in data.lower(), "release-binary-canary")
    return hashlib.sha256(data).hexdigest()


def source_archive(commit: str) -> bytes:
    """Obtain a bounded canonical tar from a locally available reviewed commit."""
    with subprocess.Popen(
        ["git", "archive", "--format=tar", commit],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as git:
        assert git.stdout is not None
        data = git.stdout.read(MAX_ARCHIVE + 1)
        if len(data) > MAX_ARCHIVE:
            git.kill()
        require(len(data) <= MAX_ARCHIVE and git.wait() == 0, "release-source-unavailable")
    return data


def verify_evidence(directory: Path, commit: str) -> None:
    results = load(directory / "results.json")
    proof_results(results)
    require_publication(results)
    require(
        all(row["provenance"]["source_commit"] == commit for row in results["results"]),
        "results-source-mismatch",
    )
    receipt = load(directory / "proof-check.json")
    proof_receipt(receipt, commit)
    require(
        results["schema_version"] == "1.1.0"
        and type(receipt["workflow_run"]) is int
        and receipt["workflow_run"] > 0,
        "release-hosted-proof-receipt-required",
    )

    with gzip.open(directory / "source.tar.gz", "rb") as stream:
        source = stream.read(MAX_ARCHIVE + 1)
    require(len(source) <= MAX_ARCHIVE, "release-expanded-archive-limit")
    require(source == source_archive(commit), "release-source-archive-mismatch")
    # Parse only the canonical local source bytes after comparison. Never extract the archive.
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:") as archive:

        def read_member(name: str) -> bytes:
            member = archive.getmember(name)
            require(member.isfile(), "release-source-member-type")
            stream = archive.extractfile(member)
            assert stream is not None
            with stream:
                return stream.read()

        archived_locks = {name: read_member(name) for name in LOCK_FILES}
        fixture_digest = (
            "sha256:" + hashlib.sha256(read_member("assets/public/numeric-v1.json")).hexdigest()
        )
        require(
            read_member("docs/REPRODUCE.md") == (directory / "REPRODUCE.md").read_bytes(),
            "release-reproduction-guide-mismatch",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "compliance").mkdir()
            for name, data in archived_locks.items():
                (root / name).write_bytes(data)
            for member in archive.getmembers():
                path = Path(member.name)
                require(not set(path.parts) & {"private", "restricted"}, "release-restricted-path")
                if path.parent == Path("compliance") and path.name.endswith("dependencies.json"):
                    (root / path).write_bytes(read_member(member.name))
            dependencies = load(directory / "dependencies.json")
            require(dependencies == generate(root), "release-dependency-inventory-mismatch")
        digests = {
            key: "sha256:" + hashlib.sha256(read_member(path)).hexdigest()
            for key, path in [
                ("contract_digest", "specs/numeric-contract-v1.json"),
                ("program_digest", "crates/fzkml-core/src/lib.rs"),
                ("circuit_digest", "crates/fzkml-core/src/proof.rs"),
            ]
        }
        require(
            all(receipt[k] == digest for k, digest in digests.items()), "release-relation-mismatch"
        )
    lock_digest = (
        "sha256:"
        + hashlib.sha256(archived_locks["Cargo.lock"] + archived_locks["uv.lock"]).hexdigest()
    )
    for row in results["results"]:
        provenance, scenario = row["provenance"], row["scenario"]
        require(
            provenance["execution_kind"] == "github-actions"
            and provenance["workflow_path"] == ".github/workflows/reports.yml"
            and provenance["workflow_run"] == receipt["workflow_run"]
            and provenance["dependency_digest"] == lock_digest,
            "release-proof-execution-mismatch",
        )
        require(
            scenario["backend"] == receipt["backend"]
            and all(
                scenario[key] == receipt[key]
                for key in ("program_digest", "circuit_digest", "parameters_digest", "key_digest")
            )
            and scenario["relation_version"] == "fzknum-1.0.0"
            and scenario["statement"] == "public-exact-linear-three-client",
            "release-proof-result-mismatch",
        )
        require(
            all(
                scenario[kind]["id"] == f"synthetic:s04-{kind}"
                and scenario[kind]["version"] == "numeric-v1"
                and scenario[kind]["digest"] == fixture_digest
                and scenario[kind]["license"] == "Apache-2.0"
                and scenario[kind]["publication"] == "permitted"
                for kind in ("model", "dataset")
            ),
            "release-fixture-provenance-mismatch",
        )


def inventory(directory: Path, commit: str, tag: str) -> dict[str, Any]:
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, "release-source-sha")
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) is not None, "release-tag")
    require({p.name for p in directory.iterdir()} == FILES, "release-file-set")
    files = {name: sha(directory / name) for name in sorted(FILES)}
    verify_evidence(directory, commit)
    return {
        "version": 2,
        "repository": REPOSITORY,
        "workflow": WORKFLOW,
        "commit": commit,
        "tag": tag,
        "status": "built-unattested",
        "files": files,
        "retention": {
            "location": f"https://github.com/{REPOSITORY}/releases/tag/{tag}",
            "policy": "Keep tagged evidence indefinitely; mirror before removal.",
        },
        "limitations": [
            "Provenance does not establish algorithmic security or performance.",
            "rlib is an experimental Rust library, not a protocol implementation.",
        ],
    }


def verify(directory: Path, commit: str, tag: str, attest: bool = True) -> None:
    manifest = load(directory / "manifest.json")
    require(
        set(manifest)
        == {
            "version",
            "repository",
            "workflow",
            "commit",
            "tag",
            "status",
            "files",
            "retention",
            "limitations",
        },
        "release-manifest-fields",
    )
    require(
        manifest["version"] == 2
        and manifest["repository"] == REPOSITORY
        and manifest["workflow"] == WORKFLOW
        and manifest["commit"] == commit
        and manifest["tag"] == tag
        and manifest["status"] == "built-unattested",
        "release-source-policy",
    )
    require(set(manifest["files"]) == FILES, "release-inventory")
    require(
        isinstance(manifest["limitations"], list)
        and bool(manifest["limitations"])
        and all(isinstance(note, str) and note.strip() for note in manifest["limitations"]),
        "release-limitations-required",
    )
    require(
        {p.name for p in directory.iterdir()} == FILES | {"manifest.json"}, "release-extra-file"
    )
    for name in FILES:
        require(sha(directory / name) == manifest["files"][name], "release-digest-mismatch")
    verify_evidence(directory, commit)
    if attest:
        # Caller supplies independently reviewed commit/tag; do not derive policy from the bundle.
        for name in ["manifest.json", "libfzkml_core.rlib"]:
            subprocess.run(
                [
                    "gh",
                    "attestation",
                    "verify",
                    str(directory / name),
                    "--repo",
                    REPOSITORY,
                    "--signer-workflow",
                    WORKFLOW,
                    "--source-digest",
                    commit,
                    "--source-ref",
                    f"refs/tags/{tag}",
                    "--deny-self-hosted-runners",
                ],
                check=True,
            )


def build(directory: Path, tag: str) -> None:
    require(not directory.exists(), "release-directory-must-be-new")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    require_publication(load(ROOT / "research" / "proof-results.json"))
    directory.mkdir(parents=True)
    for source, target in [
        ("target/release/libfzkml_core.rlib", "libfzkml_core.rlib"),
        ("research/proof-results.json", "results.json"),
        ("research/proof-check.json", "proof-check.json"),
        ("compliance/dependency-inventory.json", "dependencies.json"),
        ("docs/REPRODUCE.md", "REPRODUCE.md"),
    ]:
        shutil.copyfile(ROOT / source, directory / target)
    with (directory / "source.tar.gz").open("wb") as stream:
        subprocess.run(
            ["git", "archive", "--format=tar.gz", "HEAD"], cwd=ROOT, stdout=stream, check=True
        )
    write(directory / "manifest.json", inventory(directory, commit, tag))
    verify(directory, commit, tag, attest=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["build", "verify"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    try:
        if args.operation == "build":
            build(args.directory, args.tag)
        else:
            require(args.commit is not None, "expected-commit-required")
            require(re.fullmatch(r"[a-f0-9]{40}", args.commit) is not None, "expected-commit")
            require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.tag) is not None, "expected-tag")
            verify(args.directory, args.commit, args.tag)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        EOFError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ):
        print("release verification failed", file=sys.stderr)
        return 1
    print(
        "release built (unattested)" if args.operation == "build" else "release provenance verified"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
