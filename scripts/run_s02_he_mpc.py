#!/usr/bin/env python3
"""Public synthetic HE/MPC arithmetic replay with explicit assurance and cost gaps."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
from pathlib import Path
from time import perf_counter
from typing import Any

from python.fzkml_math.collaborative import (
    inspect_multiplier,
    prove,
    public_transcript,
    sha,
    verify,
)
from scripts.run_s02_protected import he_repetition

ROOT = Path(__file__).resolve().parents[1]
LOCK = "experiments/s02-protected/runtime-lock.json"


def check_runtime(source: Path, binary: Path) -> dict[str, Any]:
    lock = json.loads((ROOT / LOCK).read_text())
    actual = subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != lock["source_commit"]:
        raise ValueError("external-source-mismatch")
    for name, digest in lock["external_files"].items():
        if sha(source / name) != digest:
            raise ValueError("external-fixture-or-source-mismatch:" + name)
    archive = ROOT / ".tools/co-runtime/runtime.tar.gz"
    key = platform.system() + "-" + platform.machine()
    if sha(archive) != lock["archives"][key]["sha256"]:
        raise ValueError("runtime-archive-mismatch")
    with tarfile.open(archive) as t:
        f = t.extractfile("co-circom")
        if f is None or hashlib.sha256(f.read()).hexdigest() != sha(binary):
            raise ValueError("runtime-binary-mismatch")
    if subprocess.check_output([str(binary), "--version"], text=True).strip() != "co-circom 0.10.0":
        raise ValueError("runtime-version-mismatch")
    return inspect_multiplier(source)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--repetitions", type=int, default=3, choices=(1, 2, 3))
    p.add_argument("--require-attestation", action="store_true")
    a = p.parse_args()
    out = a.output.resolve()
    if out.exists():
        p.error("fresh-output-directory-required")
    out.mkdir(parents=True)
    source = ROOT / ".tools/co-snarks"
    binary = ROOT / ".tools/co-runtime/co-circom"
    report: dict[str, Any] = {
        "version": "s02-he-mpc-comparison-1.0.0",
        "issue": "FZK-R044",
        "status": "running",
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        "digests": {
            n: sha(ROOT / n)
            for n in (
                LOCK,
                "python/fzkml_math/protected.py",
                "python/fzkml_math/collaborative.py",
                "scripts/run_s02_protected.py",
                "scripts/run_s02_he_mpc.py",
                "uv.lock",
            )
        },
        "runtime": {
            "python": platform.python_version(),
            "os": platform.system(),
            "machine": platform.machine(),
            "logical_cpus": os.cpu_count(),
            "processor": platform.processor(),
        },
        "workload": {
            "a": 3,
            "b": 11,
            "output": 33,
            "encoding": "exact integers; no wrap for this fixture",
            "scope": "original public synthetic replay, not real training or inference data",
        },
        "compatibility": {
            "MPC_evaluation_comparison": (
                "unsupported: supplied witness includes y; "
                "joint proof replay is not secure evaluation/opening"
            ),
            "numeric_fixture": "compatible: independently decoded actual R1CS/witness",
            "strict_HE_public_coefficient_binding": (
                "unsupported: MPC R1CS has no public coefficient input"
            ),
            "standalone_MPC_evaluate_and_open_API": (
                "unsupported: existing adapter jointly proves a supplied witness"
            ),
            "same_security_or_privacy_guarantee": False,
        },
        "attestation": {
            "status": "not-run",
            "reason": "no real enclave/quote chain/measurement binding/verifier/trust root",
            "setup_seconds": None,
            "computation_seconds": None,
            "communication_seconds": None,
            "output_recovery_seconds": None,
        },
        "observer_views": {
            "HE_client": (
                "knows a, full Paillier secret key, public b in synthetic "
                "fixture and decrypted y; can decrypt every ciphertext it "
                "sees"
            ),
            "HE_evaluator": (
                "knows b and ciphertexts Enc(a),Enc(a*b); no full-key access "
                "assumed; product plus nonzero operand determines other "
                "operand"
            ),
            "MPC_dealer_harness": (
                "knows entire public witness, all replicated shares/files and"
                " local plaintext traffic"
            ),
            "MPC_worker": (
                "two additive shares per private witness value; security "
                "conditional on <=1 passive corruption and authenticated "
                "private channels"
            ),
            "MPC_two_worker_coalition": "can reconstruct witness; exceeds declared threshold",
            "verifier": (
                "Groth16 proof, test verification key and public33; not "
                "authenticated original3/11 nor signed-range proof"
            ),
            "relay": (
                "sees raw framed TCP traffic; local transport is plain TCP, "
                "not authenticated/private channels"
            ),
            "setup": "pinned public test SRS/zkey, no ceremony or toxic-waste destruction verified",
        },
        "external": {},
        "he": [],
        "mpc": [],
        "public_proofs": [],
        "failures": [],
        "cost_scope": {
            "HE_phases": (
                "keygen/encryption/public-exponent evaluation/decryption "
                "timed separately by unchanged PR126 reference"
            ),
            "HE_communication": (
                "two ciphertext payloads calculated from modulus width; local"
                " simulated transfers, no network timing"
            ),
            "MPC_computation": (
                "joint proof computation includes communication waits; no "
                "pure compute duration isolated"
            ),
            "MPC_communication": (
                "measured framed loopback TCP bytes; no exclusive "
                "communication duration or protocol rounds measured"
            ),
            "MPC_output_recovery": (
                "timed read/parse of already-public output artifact, not an "
                "independently measured MPC opening protocol"
            ),
            "cold_totals": (
                "HE phase sum calculated; MPC wrapper wall measured; no "
                "normalized speedup ratio inferred"
            ),
        },
    }

    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(
        json.loads((ROOT / "schemas/s02-he-mpc-comparison-1.0.0.json").read_text())
    )

    def retain() -> None:
        validator.validate(report)
        (out / "run.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")

    retain()
    try:
        if a.require_attestation:
            report["status"] = "unsupported"
            raise ValueError("real-attestation-unavailable")
        available = binary.is_file() and source.is_dir()
        if available:
            report["external"] = check_runtime(source, binary) | {"binary_sha256": sha(binary)}
        else:
            report["external"] = {
                "status": "unsupported",
                "reason": "pinned external runtime/assets unavailable; run existing bootstrap",
            }
        for rep in range(a.repetitions):
            tick = perf_counter()
            he = he_repetition()
            he["measured_whole_repetition_including_negatives_seconds"] = perf_counter() - tick
            he.update(
                repetition=rep,
                excluded=False,
                communication_seconds=None,
                calculated_ciphertext_payload_bytes=2 * he["ciphertext_payload_bytes_each"],
                output_recovery_seconds=he["decryption_seconds"],
                cold_total_kind=(
                    "calculated sum of four measured operational phases; negatives excluded"
                ),
            )
            report["he"].append(he)
            retain()
            if not available:
                report["mpc"].append(
                    {
                        "repetition": rep,
                        "status": "unsupported",
                        "reason": "external runtime unavailable",
                    }
                )
                continue
            work = out / f"private-mpc-{rep}"
            tick = perf_counter()
            m = prove(source, binary, work, timeout=20)
            if not m["verified"]:
                report["mpc"].append(m | {"repetition": rep, "excluded": False})
                raise ValueError("real-MPC-proof-not-verified")
            recovery_start = perf_counter()
            recovered = json.loads((work / "public0.json").read_bytes())
            recovery = perf_counter() - recovery_start
            if recovered != ["33"]:
                raise ValueError("MPC-output-mismatch")
            wall = perf_counter() - tick
            public_transcript(work / "proof0.json", work / "public0.json")
            public = out / "public"
            public.mkdir(exist_ok=True)
            record: dict[str, Any] = {"repetition": rep}
            for kind, name in (("proof", "proof0.json"), ("output", "public0.json")):
                path = public / f"{rep}-{name}"
                shutil.copyfile(work / name, path)
                record[kind] = str(path.relative_to(out))
                record[kind + "_sha256"] = sha(path)
            report["public_proofs"].append(record)
            m.update(
                repetition=rep,
                excluded=False,
                measured_wrapper_wall_seconds=wall,
                artifact_read_parse_seconds=recovery,
                pure_computation_seconds=None,
                exclusive_communication_seconds=None,
                calculated_joint_wall_after_split_seconds=m["proof_and_split_wall_seconds"]
                - m["split_seconds"],
                joint_wall_scope=(
                    "residual includes computation, communication, "
                    "process/relay/IO overhead; not pure computation"
                ),
            )
            report["mpc"].append(m)
            retain()
        if available:
            wrong = out / "wrong-public.json"
            wrong.write_text('["34"]')
            accepted = verify(
                binary,
                out / "public/0-proof0.json",
                source / "test_vectors/Groth16/bn254/multiplier2/verification_key.json",
                wrong,
            )
            report["wrong_output_proof_accepted"] = accepted
            if accepted:
                raise ValueError("wrong-public-output-accepted")
        report["status"] = "completed"
    except Exception as e:
        if report["status"] != "unsupported":
            report["status"] = "failed"
        report["failures"].append({"kind": type(e).__name__, "message": str(e)[:300]})
    retain()
    print(report["status"] + ": " + str(out / "run.json"))
    return {"completed": 0, "unsupported": 2, "failed": 1}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
