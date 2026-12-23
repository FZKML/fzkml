"""Scope-locked public review packet checks; conformance is not independent review."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import struct
import subprocess
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .research import write
from .validate import ROOT, load, public_tree, require

CANDIDATE = "b602197104d810bc1a41a2ea24085b25484272b7"
ORIGIN = "468ef1a36a0cc1af7926753a542b675b4aba8814"
DIRECTORY = ROOT / "reviews/fzk-r069-v2"
ARTIFACTS = {
    "Cargo.toml",
    "Cargo.lock",
    "uv.lock",
    "pyproject.toml",
    "rust-toolchain.toml",
    "tools-requirements.txt",
    "crates/fzkml-core/Cargo.toml",
    "specs/numeric-contract-v1.json",
    "specs/private-transition-v1.json",
    "specs/aggregation-v1.json",
    "crates/fzkml-core/src/lib.rs",
    "crates/fzkml-core/src/proof.rs",
    "crates/fzkml-core/src/private.rs",
    "crates/fzkml-core/src/private_transition/tests.rs",
    *{
        "crates/fzkml-core/src/aggregation/" + p + ".rs"
        for p in ["mod", "crypto", "roles", "durable", "tests", "demo"]
    },
    *{
        "crates/fzkml-core/src/bin/" + p + ".rs"
        for p in ["fzkml-contract", "fzkml-private", "fzkml-aggregate-demo"]
    },
    "reference/numeric.py",
    "reference/private_transcript.py",
    "assets/public/numeric-v1.json",
    "assets/public/private-transcript-v1.json",
    "scripts/conformance.py",
    "scripts/private_conformance.py",
    "scripts/profile_aggregation.py",
    "scripts/validate-aggregation",
    "scripts/install-rust-toolchain",
    "docs/PRIVATE-TRANSITION.md",
    "docs/PROTECTED-AGGREGATION.md",
    "docs/assurance.md",
    "specs/m0/security-v0.1.md",
    "compliance/rust-dependencies.json",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blob(commit: str, path: str, repo: Path = ROOT) -> bytes:
    require(bool(re.fullmatch("[a-f0-9]{40}", commit)), "immutable-review-commit")
    require(
        not Path(path).is_absolute()
        and ".." not in Path(path).parts
        and not {p.lower() for p in Path(path).parts} & {"private", "restricted", ".git"},
        "public-review-path",
    )
    mode = subprocess.check_output(["git", "ls-tree", commit, "--", path], cwd=repo)
    require(mode.startswith((b"100644 blob ", b"100755 blob ")), "review-artifact-regular-file")
    return subprocess.check_output(["git", "show", commit + ":" + path], cwd=repo)


def scope_digest(packet: dict[str, Any]) -> str:
    subset = {
        k: packet[k]
        for k in ["candidate_sha", "configuration", "arithmetic", "relations", "exclusions"]
    }
    return sha(json.dumps(subset, sort_keys=True, separators=(",", ":")).encode())


def verify(packet: dict[str, Any] | None = None, require_reviewed: bool = False) -> None:
    p = packet if packet is not None else load(DIRECTORY / "packet.json")
    public_tree(p)
    schema = load(DIRECTORY / "schema.json")
    Draft202012Validator.check_schema(schema)
    require(Draft202012Validator(schema).is_valid(p), "review-packet-schema")
    require(
        p["candidate_sha"] == CANDIDATE and p["scope_digest"] == scope_digest(p),
        "review-scope-drift",
    )
    require(
        {r["id"] for r in p["relations"]} == {"R-PUBLIC", "R-PRIVATE-SHA256", "R-PROTECTED-VSS"},
        "review-relations",
    )
    require(
        len(p["artifacts"]) == len(ARTIFACTS) and {a["path"] for a in p["artifacts"]} == ARTIFACTS,
        "review-artifact-coverage",
    )
    for a in p["artifacts"]:
        require(
            a["candidate_sha"] == CANDIDATE
            and sha(blob(CANDIDATE, a["path"])) == a["sha256"]
            and a["url"] == f"https://github.com/FZKML/fzkml/blob/{CANDIDATE}/{a['path']}",
            "review-artifact-drift",
        )
    origin = blob(ORIGIN, p["origin"]["packet"])
    require(
        p["origin"]["packet_source_sha"] == ORIGIN
        and sha(origin) == p["origin"]["sha256"]
        and json.loads(origin)["protocol_subject_commit"] == CANDIDATE,
        "PR133-review-origin",
    )
    checklist = load(DIRECTORY / "checklist.json")
    require(
        checklist["candidate_sha"] == CANDIDATE
        and checklist["scope_digest"] == p["scope_digest"]
        and checklist["review_status"] == "pending",
        "review-checklist-scope",
    )
    require(
        [c["id"] for c in checklist["items"]]
        == ["A01", "A02", "A03", "A04", "C01", "C02", "C03", "V01", "P01", "P02", "P03", "R01"],
        "review-checklist-coverage",
    )
    for c in checklist["items"]:
        require(
            c["candidate_sha"] == CANDIDATE
            and c["reviewer_disposition"] is None
            and not c["finding_ids"]
            and set(c["artifact_paths"]) <= ARTIFACTS,
            "draft-checklist-not-an-attestation",
        )
    for name in ["finding.template.json", "disposition.template.json"]:
        form = load(DIRECTORY / name)
        require(
            form["template_only"] is True
            and form["candidate_sha"] == CANDIDATE
            and form["reviewer"] is None,
            "blank-review-form",
        )
    require(not require_reviewed, "independent-review-pending")


def expected_smoke(data: bytes) -> None:
    r = json.loads(data)
    require(
        r["verified"] is True
        and r["fresh_allowed_proof_verified"] is True
        and r["wrong_expected_rejected"] is True
        and r["replay_rejected"] is True
        and r["proof_bytes"] == 128
        and r["envelope_bytes"] == 576
        and r["output"] == 9
        and r["public_field_count"] == 101
        and r["substitutions_rejected"] == 12
        and r["fuzz_cases"] == 256,
        "genuine-private-proof-required",
    )
    require(
        all(
            re.fullmatch("[a-f0-9]{64}", r[k]) and r[k] != "0" * 64
            for k in ["key_id", "parameters_id", "statement_digest"]
        ),
        "real-private-identities",
    )


def expected_aggregate(data: bytes) -> None:
    r = json.loads(data)
    require(
        r["reference_match"] is True
        and r["model"] == 9
        and r["accepted_clients"] == 3
        and r["recipients"] == 3
        and r["threshold"] == 2
        and r["observation"]["kind"] == "exposed-clean-sum",
        "actual-protected-fixture-required",
    )


def reproduce(output: Path) -> None:
    verify()
    require(not output.exists(), "new-reproduction-directory-required")
    previous = os.umask(0o077)
    output.mkdir(parents=True)
    try:
        source = output / "source"
        subprocess.run(
            ["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", str(ROOT), str(source)],
            check=True,
        )
        subprocess.run(
            ["git", "checkout", "--quiet", "--detach", CANDIDATE], cwd=source, check=True
        )
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=source, text=True
        ).strip()
        require(
            commit == CANDIDATE
            and not subprocess.check_output(["git", "status", "--porcelain"], cwd=source),
            "clean-pinned-review-source",
        )
        for a in load(DIRECTORY / "packet.json")["artifacts"]:
            require(
                sha((source / a["path"]).read_bytes()) == a["sha256"], "clean-repro-artifact-hash"
            )
        env = dict(
            os.environ,
            UV_PROJECT_ENVIRONMENT=str(output / "environment"),
            CARGO_BUILD_JOBS="2",
            RAYON_NUM_THREADS="2",
            OMP_NUM_THREADS="2",
            OPENBLAS_NUM_THREADS="2",
        )
        rust = subprocess.check_output(["rustc", "--version"], text=True).strip()
        uv = subprocess.check_output(["uv", "--version"], text=True).strip()
        # The tools that the pinned CANDIDATE commit itself requires, not today's pins.
        require(
            rust.split()[1] == "1.85.1"
            and uv.split()[1] == "0.9.11"
            and platform.python_version() == "3.11.14",
            "pinned-review-tools",
        )
        commands = [
            ["uv", "sync", "--locked"],
            ["cargo", "test", "--release", "--locked", "-p", "fzkml-core"],
            [
                "cargo",
                "build",
                "--release",
                "--locked",
                "-p",
                "fzkml-core",
                "--bin",
                "fzkml-contract",
                "--bin",
                "fzkml-private",
                "--bin",
                "fzkml-aggregate-demo",
            ],
            [
                "uv",
                "run",
                "--locked",
                "python",
                "scripts/conformance.py",
                "target/release/fzkml-contract",
            ],
            [
                "uv",
                "run",
                "--locked",
                "python",
                "scripts/private_conformance.py",
                "target/release/fzkml-private",
            ],
            ["target/release/fzkml-private", "smoke", "256"],
            ["target/release/fzkml-aggregate-demo", str(output / "synthetic-private.sqlite")],
        ]
        receipt: dict[str, Any] = {
            "version": 2,
            "candidate_sha": CANDIDATE,
            "scope_digest": scope_digest(load(DIRECTORY / "packet.json")),
            "classification": "functional-conformance-only; independent review pending",
            "review_status": "pending",
            "completed": False,
            "source_clean_before": True,
            "source_clean_after": None,
            "rust": rust,
            "uv": uv,
            "python": platform.python_version(),
            "driver_sha256": sha((ROOT / "src/fzkml_ci/review_packet.py").read_bytes()),
            "packet_sha256": sha((DIRECTORY / "packet.json").read_bytes()),
            "commands": [
                {
                    "argv": cmd,
                    "status": "not-run",
                    "exit_code": None,
                    "stdout_sha256": None,
                    "stderr_sha256": None,
                }
                for cmd in commands
            ],
            "edge_cases": [],
        }
        write(output / "receipt.json", receipt)
        try:
            for i, cmd in enumerate(commands):
                row = receipt["commands"][i]
                row["status"] = "running"
                write(output / "receipt.json", receipt)
                result = subprocess.run(
                    cmd,
                    cwd=source,
                    env=env,
                    capture_output=True,
                    timeout=900,
                    check=False,
                )
                require(
                    len(result.stdout) + len(result.stderr) < 2_000_000, "bounded-review-output"
                )
                (output / f"{i:02d}.stdout").write_bytes(result.stdout)
                (output / f"{i:02d}.stderr").write_bytes(result.stderr)
                row.update(
                    exit_code=result.returncode,
                    stdout_sha256=sha(result.stdout),
                    stderr_sha256=sha(result.stderr),
                    status="passed" if result.returncode == 0 else "failed",
                )
                require(result.returncode == 0, "review-reproduction-command-failed")
                if i == 5:
                    expected_smoke(result.stdout)
                if i == 6:
                    expected_aggregate(result.stdout)
                write(output / "receipt.json", receipt)
            binary = source / "target/release/fzkml-contract"
            for n, d, wanted in [(1, 2, "0"), (3, 2, "2"), (-3, 2, "-2")]:
                got = subprocess.run(
                    [str(binary), "round", str(n), str(d)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                require(got.returncode == 0 and got.stdout.strip() == wanted, "review-RNE-edge")
                receipt["edge_cases"].append(
                    {"case": f"RNE({n}/{d})", "exit_code": got.returncode, "output": wanted}
                )

            def batch(w: int) -> bytes:
                return (
                    b"FZKNUM01"
                    + struct.pack("<HHIq", 1, 3, 16, w)
                    + struct.pack("<qqI", 8, 32, 1) * 3
                )

            for w, expected_output in [(32, "34"), (34, None)]:
                got = subprocess.run(
                    [str(binary), "evaluate"],
                    input=batch(w).hex() + "\n",
                    capture_output=True,
                    text=True,
                    check=False,
                )
                require(
                    (got.returncode == 0 and got.stdout.strip() == expected_output)
                    if expected_output
                    else got.returncode != 0,
                    "review-successor-domain-edge",
                )
                receipt["edge_cases"].append(
                    {
                        "case": f"input-w{w}",
                        "exit_code": got.returncode,
                        "output": got.stdout.strip(),
                    }
                )
            receipt["source_clean_after"] = not bool(
                subprocess.check_output(["git", "status", "--porcelain"], cwd=source)
            )
            require(receipt["source_clean_after"], "candidate-source-mutated")
            receipt["completed"] = True
        finally:
            write(output / "receipt.json", receipt)
        print("Pinned reproduction passed functional checks. Independent review pending.")
    finally:
        os.umask(previous)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["verify", "reproduce"])
    parser.add_argument("--require-reviewed", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/review107")
    args = parser.parse_args()
    if args.command == "verify":
        verify(require_reviewed=args.require_reviewed)
        print("Packet scope/artifacts verified. Independent review pending; no reviewer appointed.")
    else:
        require(not args.require_reviewed, "review-status-cannot-be-completed-by-reproduction")
        reproduce(args.output.absolute())


if __name__ == "__main__":
    main()
