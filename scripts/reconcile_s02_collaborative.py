"""Reuse PR126 proofs/costs; collect only one missing trusted-prover RSS repeat."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from python.fzkml_math.collaborative import inspect_multiplier, public_transcript, sha, verify

ROOT = Path(__file__).resolve().parents[1]
PR126 = "45345c6b5b0d222fe43979b90eaa4a8edec651dc"
RAW_SHA = "208396ca57ed7661a18179b978eb76c3af79d7d90e435d393d5fc166322f58f8"


def trusted_repeat(tools: Path, binary: Path, source: Path, out: Path) -> dict[str, Any]:
    module = tools / "snarkjs/node_modules/snarkjs"
    if json.loads((module / "package.json").read_text())["version"] != "0.7.5":
        raise ValueError("requires-pinned-snarkjs0.7.5")
    vector = source / "test_vectors/Groth16/bn254/multiplier2"
    out.mkdir(parents=True, exist_ok=False)
    program = """const fs=require('fs'); const t=performance.now();
    const s=require(process.argv[1]); const loaded=performance.now();
    (async()=>{const begin=performance.now();const r=await s.groth16.prove(
      process.argv[2],process.argv[3],undefined,{singleThread:true});
      const proved=performance.now();
      fs.writeFileSync(process.argv[4],JSON.stringify(r.proof));
      fs.writeFileSync(process.argv[5],JSON.stringify(r.publicSignals));
      console.log(JSON.stringify({module_setup_seconds:(loaded-t)/1000,
        prove_api_seconds:(proved-begin)/1000,
        output_write_seconds:(performance.now()-proved)/1000}));
    })().catch(e=>{console.error(e);process.exit(1)});"""
    with tempfile.TemporaryDirectory() as tmp:
        rss = Path(tmp) / "rss.txt"
        timer = ["/usr/bin/time", "-l" if platform.system() == "Darwin" else "-v"]
        start = time.perf_counter()
        with rss.open("w") as stderr:
            process = subprocess.run(
                [
                    *timer,
                    "node",
                    "-e",
                    program,
                    str(module),
                    str(vector / "circuit.zkey"),
                    str(vector / "witness.wtns"),
                    str(out / "proof.json"),
                    str(out / "output.json"),
                ],
                stdout=subprocess.PIPE,
                stderr=stderr,
                text=True,
                timeout=30,
                env={**os.environ, "RAYON_NUM_THREADS": "1"},
                check=True,
            )
        wall = time.perf_counter() - start
        log = rss.read_text()
        pattern = (
            r"(\d+)\s+maximum resident set size"
            if platform.system() == "Darwin"
            else r"Maximum resident set size \(kbytes\): (\d+)"
        )
        match = re.search(pattern, log)
        if match is None:
            raise ValueError("trusted-rss-not-observed")
        memory = int(match[1]) * (1 if platform.system() == "Darwin" else 1024)
    phases = json.loads(process.stdout)
    started = time.perf_counter()
    accepted = verify(
        binary, out / "proof.json", vector / "verification_key.json", out / "output.json"
    )
    verification_seconds = time.perf_counter() - started
    assert accepted and json.loads((out / "output.json").read_text()) == ["33"]
    with tempfile.TemporaryDirectory() as tmp:
        wrong = Path(tmp) / "wrong.json"
        wrong.write_text('["34"]')
        assert not verify(binary, out / "proof.json", vector / "verification_key.json", wrong)
    return {
        "repetitions": 1,
        "reason": "only missing trusted-node peak RSS and phase boundaries",
        "backend": "snarkjs0.7.5 singleThread:true",
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
        "snarkjs_entrypoint_sha256": sha(module / "build/main.cjs"),
        "installed_npm_lock_sha256": sha(tools / "snarkjs/package-lock.json"),
        "phases": phases,
        "node_process_wall_seconds": wall,
        "node_process_max_rss_bytes": memory,
        "verification_seconds": verification_seconds,
        "verified": accepted,
        "wrong_output_rejected": True,
        "communication_bytes": 0,
        "communication_scope": "structural interworker zero; no network run",
        "rss_scope": "maximum of the single Node prover process; verifier/harness excluded",
        "proof_sha256": sha(out / "proof.json"),
        "output_sha256": sha(out / "output.json"),
        "public_transcript": public_transcript(out / "proof.json", out / "output.json"),
        "setup_scope": "import measured; ceremony unmeasured; key/witness loading inside prove API",
        "comparison_scope": "one diagnostic repeat; do not backfill old RSS/times or infer speedup",
    }


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trusted-repeat", action="store_true")
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    tools = args.tools.resolve()
    source, binary = tools / "co-snarks", tools / "co-runtime/co-circom"
    old = ROOT / "evidence/s02/m4-local-v1"
    raw = json.loads((old / "run.json").read_text())
    assert sha(old / "run.json") == RAW_SHA
    for path in (
        "python/fzkml_math/collaborative.py",
        "evidence/s02/m4-local-v1/proof-manifest.json",
    ):
        assert (
            subprocess.check_output(["git", "show", f"{PR126}:{path}"], cwd=ROOT)
            == (ROOT / path).read_bytes()
        )
    Draft202012Validator(
        json.loads((ROOT / "schemas/s02-protected-run-1.0.0.json").read_text())
    ).validate(raw)
    lock = json.loads((ROOT / "experiments/s02-protected/runtime-lock.json").read_text())
    assert sha(tools / "snarkjs/package-lock.json") == lock["npm_lock_sha256"]
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
        == lock["source_commit"]
    )
    for path, digest in lock["external_files"].items():
        assert sha(source / path) == digest
    archive = tools / "co-runtime/runtime.tar.gz"
    assert sha(archive) == lock["archives"][platform.system() + "-" + platform.machine()]["sha256"]
    with tarfile.open(archive) as tar:
        member = tar.extractfile("co-circom")
        assert member is not None and hashlib.sha256(member.read()).hexdigest() == sha(binary)
    assert sha(binary) == raw["software"]["coCircom_binary_sha256"]
    relation = inspect_multiplier(source)
    assert relation == raw["external_relation"]
    for path, digest in raw["digests"].items():
        content = subprocess.check_output(["git", "show", f"{PR126}:{path}"], cwd=ROOT)
        assert hashlib.sha256(content).hexdigest() == digest
    manifest = json.loads((old / "proof-manifest.json").read_text())
    vk = source / "test_vectors/Groth16/bn254/multiplier2/verification_key.json"
    assert sha(vk) == manifest["verification_key_sha256"]
    checks = []
    for row in manifest["proofs"]:
        proof, output = old / row["proof"], old / row["output"]
        assert sha(proof) == row["proof_sha256"] and sha(output) == row["output_sha256"]
        accepted = verify(binary, proof, vk, output)
        with tempfile.TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "wrong.json"
            wrong.write_text('["34"]')
            rejected = not verify(binary, proof, vk, wrong)
        assert accepted and rejected
        checks.append(
            {
                "run": row["run"],
                "accepted": accepted,
                "wrong_output_rejected": rejected,
                "proof_sha256": row["proof_sha256"],
                "output_sha256": row["output_sha256"],
            }
        )
    assert len(checks) == 9
    rows = []
    for row in raw["matched_workload"]["collaborative_proofs"]:
        online = row["proof_and_split_wall_seconds"] - row["split_seconds"]
        assert online > 0 and row["verified"] and row["tcp_payload_bytes"] == 2720
        rows.append(
            {
                "repetition": row["repetition"],
                "delay_per_relay_read_seconds": row["relay_delay_per_read_seconds"],
                "dealer_split_seconds_measured": row["split_seconds"],
                "online_after_split_seconds_derived": online,
                "verification_seconds_measured": row["verification_seconds"],
                "end_to_end_seconds_measured": row["end_to_end_seconds"],
                "communication_bytes_measured": row["tcp_payload_bytes"],
                "tcp_connections": row["tcp_connections"],
                "parties": row["parties"],
                "verified": row["verified"],
                "protocol_rounds": row["protocol_rounds"],
            }
        )
    report = {
        "schema_version": "s02-collaborative-evidence-1.0.0",
        "historical_pr_head": PR126,
        "historical_calculation_sha": raw["source_commit"],
        "historical_raw_sha256": RAW_SHA,
        "runner_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "tracked_dirty": bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT
            )
        ),
        "runner_sha256": sha(Path(__file__)),
        "hardware_now": platform.platform(),
        "historical_hardware": raw["hardware"],
        "statement": relation,
        "pinned_runtime_sha256": sha(binary),
        "verification_key_sha256": sha(vk),
        "zkey_sha256": sha(vk.parent / "circuit.zkey"),
        "reverification": checks,
        "retained_collaborative": rows,
        "retained_trusted": raw["matched_workload"]["trusted_prover"],
        "fresh_trusted_repeat": None,
        "phase_scope": {
            "ceremony_setup": "unmeasured; preexisting public test SRS/key, no ceremony assurance",
            "dealer_preprocessing": "historical split measured separately per repetition",
            "collaborative_online": "joint-wall-minus-split; includes process/IO/network waiting",
            "legacy_trusted": "invocation measured; module import and prove API not separated",
            "communication": "framed TCP bytes; no link headers, calibration or WAN RTT",
            "protocol_rounds_and_joint_memory": "unmeasured; connection/peak sums not equivalent",
        },
        "observer_model": raw["observer_model"],
        "negative_runs": raw["negative_runs"],
        "budget": "9 reverifications; optional1 tiny trusted proof; CPU10s/process; timeout30s",
        "limitations": raw["limitations"],
        "publication_approved": False,
    }
    if args.trusted_repeat:
        report["fresh_trusted_repeat"] = trusted_repeat(
            tools, binary, source, args.output.parent / "public"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("retained9 proofs reverified; 6 collaborative/3 trusted runs reconciled")


if __name__ == "__main__":
    main()
