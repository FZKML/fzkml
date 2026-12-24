"""Digest inventory and independent, identity-constrained release verification."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from .inventory import generate
from .release_input import (
    REPOSITORY,
    check_lock,
    load_evidence,
    read_evidence,
    retrieve,
    verify_approval,
)
from .research import proof_results, write
from .s04 import proof_receipt
from .validate import (
    ROOT,
    Invalid,
    bounded_file,
    load,
    load_bytes,
    public_tree,
    require,
    require_publication,
)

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
PILOT_BINARIES = ("fzkml-run", "fzkml-verify")
PILOT_FILES = (FILES - {"libfzkml_core.rlib"}) | {
    "fzkml-pilot.tar.gz",
    "approved-evidence.zip",
}
PILOT_NOTICE_FILES = {"LICENSE", "THIRD-PARTY-NOTICES.txt"}
# The pilot binaries statically link the pinned toolchain's standard library.
RUST_STD_NOTICES = tuple(
    f"bindings/python/fzkml_native/licenses/rust-standard-library/{name}"
    for name in ("COPYRIGHT", "LICENSE-APACHE", "LICENSE-MIT")
)


def release_file(path: Path, *, built_binary: bool = False) -> bytes:
    require(
        not path.is_symlink() and path.is_file(),
        "release-file-type",
    )
    info = path.stat()
    if built_binary:
        # Cargo may hard-link its local output into target/release.
        require(info.st_mode & 0o111 != 0, "release-pilot-executable-mode")
    else:
        require(info.st_nlink == 1, "release-file-type")
    require(info.st_size <= MAX_FILE, "release-size-limit")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    require(len(data) <= MAX_FILE, "release-size-limit")
    if path.name in ("libfzkml_core.rlib", *PILOT_BINARIES):
        require(b"fzkml_forbidden_" not in data.lower(), "release-binary-canary")
    return data


def sha(path: Path) -> str:
    return hashlib.sha256(release_file(path)).hexdigest()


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
        results["schema_version"] in {"1.1.0", "1.2.0"}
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


def verify(
    directory: Path,
    commit: str,
    tag: str,
    attest: bool = True,
    evidence_lock: dict[str, Any] | None = None,
) -> None:
    manifest = load(directory / "manifest.json")
    if evidence_lock is not None:
        verify_pilot(directory, manifest, commit, tag, attest, evidence_lock)
        return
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


def check_checkout(commit: str) -> None:
    require(
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        == commit,
        "release-expected-source-checkout",
    )
    require(
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=ROOT).returncode == 0,
        "release-dirty-source-checkout",
    )


def notices() -> bytes:
    inventory = load(ROOT / "compliance/rust-dependencies.json")
    sections = [
        b"FZKML pilot binaries. Notices for the locked workspace Rust set.\n"
        b"This conservative inventory includes build and target-specific dependencies.\n"
    ]
    seen = set()
    for crate in sorted(inventory["dependencies"], key=lambda p: (p["name"], p["version"])):
        sections.append(
            f"\n{crate['name']} {crate['version']} | {crate['selected_license']}\n".encode()
        )
        require(bool(crate["license_files"]), "release-missing-crate-notice")
        for notice in sorted(crate["license_files"], key=lambda item: item["path"]):
            relative = Path(notice["path"])
            require(
                relative.is_relative_to("bindings/python/fzkml_native/licenses/rust")
                and ".." not in relative.parts,
                "release-notice-path",
            )
            content = bounded_file(ROOT / relative)
            require(
                hashlib.sha256(content).hexdigest() == notice["sha256"],
                "release-notice-digest",
            )
            if relative not in seen:
                sections.extend((f"{relative.as_posix()}\n".encode(), content, b"\n"))
                seen.add(relative)
    sections.append(b"\nRust standard library 1.85.1 | MIT OR Apache-2.0\n")
    for name in RUST_STD_NOTICES:
        sections.extend((f"{name}\n".encode(), bounded_file(ROOT / name), b"\n"))
    return b"".join(sections)


def recorded_outcomes(lock: dict[str, Any], proof: Any) -> list[dict[str, Any]]:
    """Outcomes of the locked reports run; retrieval checks its conclusion with GitHub.

    The reports job runs the checks below before it can upload the locked artifact, and
    ``verify_origin`` accepts only a run attempt that concluded successfully.
    """
    run = {"workflow_run": lock["run_id"], "run_attempt": lock["run_attempt"]}
    return [
        {"check": "./scripts/validate", "outcome": "success", **run},
        {
            "check": "genuine proof (proof-check.json)",
            "outcome": "success" if proof["verified"] is True else "failed",
            **run,
        },
    ]


def pack_pilot(path: Path, binaries: Path) -> None:
    assets = {
        "LICENSE": bounded_file(ROOT / "LICENSE"),
        "THIRD-PARTY-NOTICES.txt": notices(),
    }
    for name in PILOT_BINARIES:
        assets[name] = release_file(binaries / name, built_binary=True)
    with (
        path.open("xb") as output,
        gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0) as zipped,
    ):
        with tarfile.open(fileobj=zipped, mode="w|") as archive:
            for name, data in sorted(assets.items()):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                member.mode = 0o755 if name in PILOT_BINARIES else 0o644
                archive.addfile(member, io.BytesIO(data))


def verify_pilot_package(path: Path) -> None:
    with gzip.open(path, "rb") as stream:
        package = stream.read(MAX_ARCHIVE + 1)
    require(len(package) <= MAX_ARCHIVE, "release-pilot-expanded-limit")
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:") as archive:
        members = archive.getmembers()
        expected = set(PILOT_BINARIES) | PILOT_NOTICE_FILES
        require(
            len(members) == len(expected) and {member.name for member in members} == expected,
            "release-pilot-package-files",
        )
        for member in members:
            executable = member.name in PILOT_BINARIES
            require(
                member.isfile()
                and member.mode == (0o755 if executable else 0o644)
                and 0 < member.size <= MAX_FILE,
                "release-pilot-package-member",
            )
            member_stream = archive.extractfile(member)
            assert member_stream is not None
            with member_stream:
                data = member_stream.read()
            if executable:
                require(b"fzkml_forbidden_" not in data.lower(), "release-binary-canary")
            else:
                expected_notice = (
                    bounded_file(ROOT / "LICENSE") if member.name == "LICENSE" else notices()
                )
                require(data == expected_notice, "release-pilot-notices")


def build_environment() -> dict[str, Any]:
    def version(*command: str) -> str:
        return subprocess.check_output(command, cwd=ROOT, text=True, timeout=10).strip()

    return {
        "rustc": version("rustc", "--version", "--verbose"),
        "cargo": version("cargo", "--version"),
        "uv": version("uv", "--version"),
        "python": platform.python_version(),
        "os": platform.system(),
        "architecture": platform.machine(),
        "runner_image": os.environ.get("ImageVersion"),
    }


def verify_pilot(
    directory: Path,
    manifest: dict[str, Any],
    commit: str,
    tag: str,
    attest: bool,
    evidence_lock: dict[str, Any],
) -> None:
    check_lock(evidence_lock, commit)
    check_checkout(commit)
    public_tree(manifest)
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
            "approved_evidence",
            "build_environment",
            "test_outcomes",
        }
        and manifest["version"] == 4
        and manifest["repository"] == REPOSITORY
        and manifest["workflow"] == WORKFLOW
        and manifest["commit"] == commit
        and manifest["tag"] == tag
        and manifest["status"] == "built-unattested"
        and manifest["approved_evidence"] == evidence_lock,
        "release-pilot-manifest-identity",
    )
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) is not None, "release-tag")
    require(
        set(manifest["files"]) == PILOT_FILES
        and {path.name for path in directory.iterdir()} == PILOT_FILES | {"manifest.json"},
        "release-pilot-file-set",
    )
    for name in PILOT_FILES:
        require(sha(directory / name) == manifest["files"][name], "release-digest-mismatch")
    environment = manifest["build_environment"]
    require(
        isinstance(environment, dict)
        and set(environment)
        == {"rustc", "cargo", "uv", "python", "os", "architecture", "runner_image"}
        and all(
            isinstance(value, str) and 0 < len(value) <= 2048
            for key, value in environment.items()
            if key != "runner_image"
        )
        and (
            environment["runner_image"] is None
            or (
                isinstance(environment["runner_image"], str)
                and 0 < len(environment["runner_image"]) <= 128
            )
        )
        and (not attest or environment["runner_image"] is not None),
        "release-build-environment",
    )
    verify_pilot_package(directory / "fzkml-pilot.tar.gz")
    files = load_evidence(directory / "approved-evidence.zip", evidence_lock, commit)
    verify_approval(files, evidence_lock)
    require(
        manifest["test_outcomes"]
        == recorded_outcomes(evidence_lock, load_bytes(files["proof-check.json"])),
        "release-test-outcomes",
    )
    for name in ("results.json", "proof-check.json"):
        require(bounded_file(directory / name) == files[name], "release-packaged-evidence-differs")
    require(
        isinstance(manifest["limitations"], list)
        and bool(manifest["limitations"])
        and all(isinstance(note, str) and note.strip() for note in manifest["limitations"]),
        "release-limitations-required",
    )
    require(
        isinstance(manifest["retention"], dict)
        and set(manifest["retention"]) == {"location", "policy"}
        and manifest["retention"]["location"]
        == f"https://github.com/{REPOSITORY}/releases/tag/{tag}"
        and isinstance(manifest["retention"]["policy"], str)
        and bool(manifest["retention"]["policy"].strip()),
        "release-retention",
    )
    verify_evidence(directory, commit)
    if attest:
        for name in ("manifest.json", "fzkml-pilot.tar.gz"):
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
                timeout=60,
            )


def build(
    directory: Path,
    tag: str,
    commit: str,
    evidence_lock: dict[str, Any],
    archive: Path,
    binaries: Path,
) -> None:
    require(not directory.exists() and not directory.is_symlink(), "release-directory-must-be-new")
    check_lock(evidence_lock, commit)
    check_checkout(commit)
    archive_bytes = bounded_file(archive)
    files = read_evidence(archive_bytes, evidence_lock, commit)
    verify_approval(files, evidence_lock)
    with tempfile.TemporaryDirectory(dir=directory.parent) as staging:
        bundle = Path(staging) / "release"
        bundle.mkdir()
        pack_pilot(bundle / "fzkml-pilot.tar.gz", binaries)
        for name in ("results.json", "proof-check.json"):
            (bundle / name).write_bytes(files[name])
        for source, name in (
            ("compliance/dependency-inventory.json", "dependencies.json"),
            ("docs/REPRODUCE.md", "REPRODUCE.md"),
        ):
            (bundle / name).write_bytes(bounded_file(ROOT / source))
        (bundle / "approved-evidence.zip").write_bytes(archive_bytes)
        (bundle / "source.tar.gz").write_bytes(gzip.compress(source_archive(commit), mtime=0))
        manifest = {
            "version": 4,
            "repository": REPOSITORY,
            "workflow": WORKFLOW,
            "commit": commit,
            "tag": tag,
            "status": "built-unattested",
            "files": {name: sha(bundle / name) for name in sorted(PILOT_FILES)},
            "approved_evidence": evidence_lock,
            "build_environment": build_environment(),
            "test_outcomes": recorded_outcomes(
                evidence_lock, load_bytes(files["proof-check.json"])
            ),
            "retention": {
                "location": f"https://github.com/{REPOSITORY}/releases/tag/{tag}",
                "policy": "Retain the report archive and original attestations with the release.",
            },
            "limitations": [
                "Pilot binaries cover the declared synthetic configuration only.",
                "The upstream report covers public arithmetic. Protocol and production "
                "review are pending.",
                "Build bytes can depend on the pinned runner image and host linker.",
            ],
        }
        write(bundle / "manifest.json", manifest)
        verify_pilot(bundle, manifest, commit, tag, False, evidence_lock)
        require(
            not directory.exists() and not directory.is_symlink(), "release-directory-must-be-new"
        )
        bundle.rename(directory)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["build", "verify", "retrieve"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--tag")
    parser.add_argument("--evidence-lock", type=Path, required=True)
    parser.add_argument("--evidence-archive", type=Path)
    parser.add_argument("--binaries", type=Path, default=ROOT / "target/release")
    args = parser.parse_args()
    try:
        evidence_lock = load(args.evidence_lock)
        check_lock(evidence_lock, args.commit)
        if args.operation == "retrieve":
            check_checkout(args.commit)
            retrieve(evidence_lock, args.commit, args.directory)
        else:
            require(
                args.tag is not None
                and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.tag) is not None,
                "expected-tag",
            )
            if args.operation == "build":
                require(args.evidence_archive is not None, "release-evidence-archive-required")
                build(
                    args.directory,
                    args.tag,
                    args.commit,
                    evidence_lock,
                    args.evidence_archive,
                    args.binaries,
                )
            else:
                verify(args.directory, args.commit, args.tag, evidence_lock=evidence_lock)
    except Invalid as error:
        print(f"release verification failed: {error}", file=sys.stderr)
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        EOFError,
        tarfile.TarError,
        BadZipFile,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ):
        print("release verification failed", file=sys.stderr)
        return 1
    print(
        {
            "build": "release built (unattested)",
            "retrieve": "reviewed reports artifact retrieved",
            "verify": "release provenance verified",
        }[args.operation]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
