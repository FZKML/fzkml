"""Bounded reconciliation of existing references; no proving or deployed scheduler."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import platform
import resource
import signal
import subprocess
import time
import tomllib
from fractions import Fraction as F
from pathlib import Path
from typing import Any, Literal

from fzkml_research.compression import (
    CompressionChain,
    Compressor,
    dense_bound_from_projection,
    encode,
    kernel_vector,
    norm_squared,
    replacement_l2_bound,
)
from python.fzkml_math.pq_audit import audit
from python.fzkml_math.progress import capacity, miss_probability, pipeline
from python.fzkml_math.toy_generation import control, denoise, verify_control, verify_denoising

ROOT = Path(__file__).resolve().parents[1]
BASE = "7dc673aa3519bb2b82020fa189e7b85656e54d98"
COMPRESSION_SHA = "4d7316609ac2197e8a96f084b3f9efcf2d051d02c9b899528fc90b66f5f77fbe"
SOURCES = {
    "Groth16": "https://eprint.iacr.org/2016/260",
    "Shor": "https://arxiv.org/abs/quant-ph/9508027v2",
    "BN254": "https://docs.rs/ark-bn254/0.5.0/ark_bn254/",
    "BabyJubJub": "https://github.com/arkworks-rs/algebra/tree/v0.5.0/curves/ed_on_bn254",
    "Ed25519": "https://www.rfc-editor.org/rfc/rfc8032",
    "SHA256": "https://csrc.nist.gov/pubs/fips/180-4/upd1/final",
    "Paillier": "https://doi.org/10.1007/3-540-48910-X_16",
    "MLDSA": "https://csrc.nist.gov/pubs/fips/204/final",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def toy() -> dict[str, Any]:
    exact, fixed, run = denoise(), denoise(scale=16), control()
    verify_denoising(exact)
    verify_denoising(fixed, scale=16)
    verify_control(run)
    gain = F(7, 5) * F(73, 60) * F(17, 16)
    assert gain == F(8687, 4800)
    initial = (F(1, 2), F(-1, 2), F(1), F(-1))
    assert list(map(F, exact["output"])) == [gain * x for x in initial]
    assert F(exact["zero_target_mse"]) == F(5, 8) * gain**2
    assert F(fixed["zero_target_mse"]) == F(1037, 512)
    assert run["simulated_return"] == -5
    config = json.loads((ROOT / "experiments/s02-data/config-v1.json").read_text())
    return {
        "result_class": "exact-calculation-not-trained-quality-evidence",
        "workload": config["toy"],
        "denoising_no_update_baseline_zero_target_mse": "5/8",
        "denoising_exact": exact,
        "denoising_scale16_nearest_even": fixed,
        "denoising_exact_gain": str(gain),
        "denoising_metric_improves": False,
        "control": run,
        "control_no_action_baseline": {
            "initial_state": 3,
            "actions": [0] * 6,
            "next_states": [3] * 6,
            "rewards": [-9] * 6,
            "return": -54,
            "unit": "negative-squared-grid-position",
            "return_difference": 49,
        },
        "full_path_scope": "all 3 denoising calls and all 6 simulated environment transitions",
        "training_steps": 0,
        "first_unsupported_step": {
            "denoising": "trained predictor: no training/data/weights contract",
            "control": "real/world-model event: no environment/reward authenticity binding",
        },
        "other_unsupported": ["real proof", "adaptive-transcript DP", "family feasibility/safety"],
        "expansion_plan_not_run": config["follow_up_expansion"],
    }


def speculation() -> dict[str, Any]:
    # Identical logical event tape. Internal wall-clock completion/admission order
    # is endogenous to each window, not an identical timestamped arrival stream.
    tape = [
        {
            "height": h,
            "compute_seconds": "1/5",
            "proof_worker_seconds": "2",
            "first_attempt_valid": h != 4,
        }
        for h in range(1, 17)
    ]
    rows = []
    for window in (1, 4):
        r = pipeline(window, fail_height=4, rounds=16)
        intervals = []
        for before, after in zip(r["trace"], r["trace"][1:], strict=False):
            if before["computed_tip"] - before["certified_height"] >= window:
                duration = F(after["time"]) - F(before["time"])
                if duration > 0:
                    intervals.append(
                        {
                            "start": before["time"],
                            "end": after["time"],
                            "duration": str(duration),
                            "computed_tip": before["computed_tip"],
                            "certified_height": before["certified_height"],
                            "work_remaining": before["computed_tip"] < 16,
                        }
                    )
        assert sum((F(i["duration"]) for i in intervals), F(0)) == F(r["backpressure_seconds"])
        episodes: list[dict[str, str]] = []
        for interval in intervals:
            if episodes and episodes[-1]["end"] == interval["start"]:
                episodes[-1]["end"] = interval["end"]
            else:
                episodes.append({"start": interval["start"], "end": interval["end"]})
        heights = [event["certified_height"] for event in r["trace"]]
        assert heights == sorted(heights) and heights[-1] == 16
        assert F(r["final_weight"]) == F(1, 65536)
        r.update(
            {
                "accepted_progress": heights[-1],
                "backpressure_intervals": intervals,
                "backpressure_event_count": len(intervals),
                "backpressure_episodes": episodes,
                "backpressure_episode_count": len(episodes),
                "backpressure_with_pending_work_count": sum(i["work_remaining"] for i in intervals),
            }
        )
        rows.append(r)
    assert [r["discarded_computations"] for r in rows] == [1, 4]
    assert [r["backpressure_event_count"] for r in rows] == [17, 6]
    return {
        "result_class": "exact-reference-model-not-wall-clock-measurement",
        "logical_event_tape": tape,
        "logical_event_tape_sha256": sha(json.dumps(tape, sort_keys=True).encode()),
        "retry_rule": "height4 first attempt fails; discard descendants; retries valid",
        "same_input_scope": "same jobs/failure/durations; endogenous completion times differ",
        "fixed_timestamp_arrival_replay": "unsupported: no exogenous arrival-trace adapter",
        "backpressure_definition": (
            "positive next-event interval at depth >= window; "
            "includes terminal draining when depth is full"
        ),
        "settings": rows,
        "capacity_upper_bound_per_second": str(capacity(F(1, 5), F(2), 8)),
        "original_synthetic_sampling": {
            "total": 16,
            "bad": 1,
            "samples": 4,
            "miss": str(miss_probability(16, 1, 4)),
            "detect": "1/4",
            "assumptions": "fixed bad trace; uniform without-replacement sampling; no proof",
        },
        "deployment_gaps": [
            "real certified evidence",
            "durable/consensus frontier",
            "scheduler contention/network",
            "privacy ledger",
        ],
    }


def parameter_evidence(algorithm: str, source: str) -> dict[str, Any]:
    if "Groth16" in algorithm:
        params, refs = (
            "Groth16 on arkworks BN254; compressed proof128 bytes; per-circuit local/test SRS",
            ["Groth16", "BN254", "Shor"],
        )
    elif "BabyJubJub" in algorithm:
        params, refs = (
            "BabyJubJub ark-ed-on-bn254=0.5.0; Pedersen G,H; context H; point32 bytes",
            ["BabyJubJub", "Shor", "SHA256"],
        )
    elif "Ed25519" in algorithm:
        params, refs = (
            "Ed25519 strict; dalek2.2.0; public key32 bytes, signature64 bytes",
            ["Ed25519", "Shor"],
        )
    elif "SHA-256" in algorithm:
        params, refs = (
            "SHA-256 256-bit digest; sha2=0.10.8; domain/context usage requires separate review",
            ["SHA256"],
        )
    elif "Paillier" in algorithm:
        params, refs = (
            "local reference n2048,g=n+1,ciphertexts modulo n^2; 64 Miller-Rabin rounds",
            ["Paillier", "Shor"],
        )
    elif "ML-DSA" in algorithm:
        params, refs = None, ["MLDSA"]
    else:
        params, refs = None, []
    return {
        "parameter_set": params,
        "primary_sources": [SOURCES[k] for k in refs] + [source],
        "parameter_status": "specified-reference-only"
        if params
        else "unknown-or-not-applicable; unsupported assurance",
    }


def quantum() -> dict[str, Any]:
    original = json.loads((ROOT / "experiments/s02-protected/pq-inventory-v1.json").read_text())
    lock = tomllib.loads((ROOT / "Cargo.lock").read_text())
    names = {
        "ark-bn254": "0.5.0",
        "ark-groth16": "0.5.0",
        "ark-ed-on-bn254": "0.5.0",
        "ed25519-dalek": "2.2.0",
        "sha2": "0.10.8",
    }
    pins = [p for p in lock["package"] if p["name"] in names]
    assert {p["name"]: p["version"] for p in pins} == names
    code = {
        p: (ROOT / p).read_text()
        for p in (
            "crates/fzkml-core/src/proof.rs",
            "crates/fzkml-core/src/private.rs",
            "crates/fzkml-core/src/model_workloads.rs",
            "crates/fzkml-core/src/aggregation/crypto.rs",
            "crates/fzkml-core/src/aggregation/roles.rs",
            "crates/fzkml-core/src/aggregation/durable.rs",
        )
    }
    for path, text in code.items():
        if path.endswith(("proof.rs", "private.rs", "model_workloads.rs", "crypto.rs")):
            assert "Bn254" in text and "Groth16" in text
    assert "verify_strict" in code["crates/fzkml-core/src/aggregation/roles.rs"]
    configs = copy.deepcopy(original["configurations"])
    m5 = copy.deepcopy(configs[0])
    m5["id"] = "m5-model-workloads-at-inspected-head"
    for primitive in m5["primitives"]:
        primitive["source"] = (
            f"https://github.com/FZKML/fzkml/blob/{BASE}/crates/fzkml-core/src/model_workloads.rs"
        )
    m5["performance_scope"] = "source inspection only; no M5 proof run in this reconciliation"
    configs.append(m5)
    current_paths = {
        "public-research-v1": ["crates/fzkml-core/src/proof.rs"],
        "private-transition-v2": ["crates/fzkml-core/src/private.rs"],
        "protected-aggregation-v1": [p for p in code if "/aggregation/" in p],
        "external-cocircom-rep3": ["experiments/s02-protected/runtime-lock.json"],
        "paillier-product-reference": ["python/fzkml_math/protected.py"],
        "pq-authentication-mixed-proposal": ["experiments/s02-protected/pq-inventory-v1.json"],
        "m5-model-workloads-at-inspected-head": ["crates/fzkml-core/src/model_workloads.rs"],
    }
    for config in configs:
        config["audit"] = audit(config)
        assert not config["audit"]["full_stack_pq_supported"]
        for row in config["primitives"]:
            row.update(parameter_evidence(row["algorithm"], row["source"]))
            row["inspected_source_urls"] = [
                f"https://github.com/FZKML/fzkml/blob/{BASE}/{p}"
                for p in current_paths[config["id"]]
            ]
        config["scope"] = (
            "inspected source configuration; not a deployed or independently reviewed stack"
        )
    return {
        "result_class": "scoped-source-inventory-not-cryptographic-audit",
        "inventory_version": original["schema_version"],
        "inspected_configuration_count": len(configs),
        "current_pins": [{k: p[k] for k in ("name", "version", "checksum")} for p in pins],
        "configurations": configs,
        "active_deployment_configuration": "unknown: no deployment selection/attestation inspected",
        "external_runtime_lock": json.loads(
            (ROOT / "experiments/s02-protected/runtime-lock.json").read_text()
        ),
        "external_scope": "prior pinned coCircom configuration; no external prover/transport rerun",
        "configuration_dispatch": "full-stack-PQ unsupported for inspected/mixed/unlisted requests",
        "dispatch_scope": "inventory decision only; no runtime/production selection added",
        "performance_measurements": "none; implemented flag is not benchmark evidence",
        "attestation": "pending-real-attested-run",
        "security_bits": None,
        "review": "specialist review required; field/key bits are not security bits",
    }


def compression() -> dict[str, Any]:
    assert sha((ROOT / "src/fzkml_research/compression.py").read_bytes()) == COMPRESSION_SHA
    g = (F(3, 5), F(4, 5))
    assert norm_squared(g) == 1
    rows = []
    expected = {
        "top1": [((F(0), F(4, 5)), (F(3, 5), F(0))), ((F(6, 5), F(0)), (F(0), F(4, 5)))],
        "top1-postclip": [((F(0), F(4, 5)), (F(3, 5), F(0))), ((F(1), F(0)), (F(1, 5), F(4, 5)))],
        "unbiased-random1": [
            ((F(6, 5), F(0)), (F(-3, 5), F(4, 5))),
            ((F(0), F(16, 5)), (F(0), F(-8, 5))),
        ],
    }
    modes: tuple[Literal["top1", "top1-postclip", "unbiased-random1"], ...] = (
        "top1",
        "top1-postclip",
        "unbiased-random1",
    )
    for mode in modes:
        config = Compressor("s02-original-synthetic-v1", mode, 2, F(1), (0, 1))
        chain = CompressionChain(config, "synthetic:fixed-model")
        opposite = CompressionChain(config, "synthetic:fixed-model")
        for step in range(2):
            before = chain.snapshot
            sent = chain.step(
                g,
                expected_digest=before.digest(),
                round_id=step,
                model_lineage="synthetic:fixed-model",
            )
            residual = chain.snapshot.residual
            assert (sent, residual) == expected[mode][step]
            assert (
                tuple(a + b - c for a, b, c in zip(g, before.residual, sent, strict=True))
                == residual
            )
            bound = replacement_l2_bound(config, step, True)
            negative = opposite.step(
                tuple(-x for x in g),
                expected_digest=opposite.snapshot.digest(),
                round_id=step,
                model_lineage="synthetic:fixed-model",
            )
            assert negative == tuple(-x for x in sent)
            distance = norm_squared(tuple(a - b for a, b in zip(sent, negative, strict=True)))
            assert distance == 4 * norm_squared(sent) and distance <= bound**2
            rows.append(
                {
                    "mode": mode,
                    "round": step,
                    "fresh": list(map(str, g)),
                    "prior_residual": list(map(str, before.residual)),
                    "sent": list(map(str, sent)),
                    "residual": list(map(str, residual)),
                    "sent_norm_squared": str(norm_squared(sent)),
                    "replacement_diameter_bound": str(bound),
                    "opposite-history_distance_squared": str(4 * norm_squared(sent)),
                    "within_derived_bound": True,
                    "snapshot_before": before.digest(),
                    "snapshot_after": chain.snapshot.digest(),
                    "compressor_digest": config.digest(),
                }
            )
    matrix = ((F(1), F(0)),)
    k = kernel_vector(matrix)
    assert k == (F(0), F(1)) and encode(matrix, k) == (F(0),)
    assert encode(matrix, tuple(100 * x for x in k)) == (F(0),)
    try:
        dense_bound_from_projection(matrix)
    except ValueError:
        pass
    else:
        raise AssertionError("projected norm was promoted to a dense bound")
    return {
        "result_class": "exact-independent-hand-calculation-conformance-not-DP-proof",
        "synthetic_origin": "new 3/5,4/5 case; not attributed to the manuscript",
        "norm": "L2, exact rational squared comparisons; C=1, dimension2",
        "dense_no_compression": {
            "fresh": list(map(str, g)),
            "norm_squared": "1",
            "replacement_diameter_bound": "2",
            "residual": ["0", "0"],
        },
        "order": "fresh L2<=C, add residual, compress, optional postclip; no combined reclip",
        "residual_definition": "r_next = fresh + r_prior - actual_transmitted_output",
        "cases": rows,
        "noninjective_kernel": {
            "encoder": [["1", "0"]],
            "kernel": list(map(str, k)),
            "scalings": [1, 100],
            "projected_to_dense_inference": "rejected",
        },
        "assumptions": (
            "fixed model/version/round/dimension/C and tape; zero initial residual; "
            "fresh norm checked each round; exact arithmetic; "
            "replacement of any allowed equal-length history"
        ),
        "excluded_claims": [
            "tight sensitivity",
            "add/remove adjacency without absence map",
            "unbiasedness of fixed tape",
            "complete observer/transcript DP",
            "hiding or sequential cryptographic proof",
        ],
        "shared_compressor_modified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--only", choices=("96", "83", "80", "60", "all"), default="all")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    signal.alarm(30)
    functions = {"96": toy, "83": quantum, "80": speculation, "60": compression}
    sources = [
        "python/fzkml_math/toy_generation.py",
        "python/fzkml_math/progress.py",
        "python/fzkml_math/pq_audit.py",
        "python/fzkml_math/protected.py",
        "experiments/s02-data/config-v1.json",
        "experiments/s02-protected/pq-inventory-v1.json",
        "Cargo.lock",
        "src/fzkml_research/compression.py",
        "crates/fzkml-core/Cargo.toml",
        "crates/fzkml-core/src/proof.rs",
        "crates/fzkml-core/src/private.rs",
        "crates/fzkml-core/src/model_workloads.rs",
        "crates/fzkml-core/src/aggregation/crypto.rs",
        "crates/fzkml-core/src/aggregation/roles.rs",
        "crates/fzkml-core/src/aggregation/durable.rs",
        "experiments/s02-protected/runtime-lock.json",
    ]
    # Fail closed if the reviewed implementation or pinned configuration changes.
    for path in sources:
        reviewed = subprocess.check_output(["git", "show", f"{BASE}:{path}"], cwd=ROOT)
        assert reviewed == (ROOT / path).read_bytes(), path
    results, diagnostics = {}, {}
    for issue, function in functions.items():
        if args.only not in (issue, "all"):
            continue
        wall, cpu = time.perf_counter(), time.process_time()
        results[issue] = function()
        diagnostics[issue] = {
            "wall_seconds": time.perf_counter() - wall,
            "process_cpu_seconds": time.process_time() - cpu,
            "scope": "one local diagnostic; excludes imports/provenance/output; no speed inference",
        }
    report = {
        "schema_version": "s02-reconciliation-1.0.0",
        "reference_sha": BASE,
        "runner_commit": git("rev-parse", "HEAD"),
        "tracked_source_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "runner_sha256": sha(Path(__file__).read_bytes()),
        "source_sha256": {path: sha((ROOT / path).read_bytes()) for path in sources},
        "python": platform.python_version(),
        "platform": platform.platform(),
        "budget": {
            "cpu_limit_seconds": 10,
            "wall_alarm_seconds": 30,
            "calculation_processes": 1,
            "provenance_subprocesses": "sequential local git reads before calculation timing",
            "gpu": False,
            "external_provers": False,
            "network": False,
            "peak_memory": "not measured",
            "proof_costs": "not run",
        },
        "measured_diagnostics": diagnostics,
        "results": results,
        "publication_approved": False,
        "private_manuscript_included": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"wrote {args.output}; issues={','.join(results)}; reference={BASE}")


if __name__ == "__main__":
    main()
