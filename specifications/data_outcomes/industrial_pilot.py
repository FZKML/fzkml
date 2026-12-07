"""Run and verify one provenance-bound synthetic industrial regression pilot."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import resource
import subprocess
import time
from fractions import Fraction as F
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, ValidationError

from specifications.data_outcomes.pilot import fit_pilot, generate_records, split_records
from specifications.data_outcomes.reference import require

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
ARTIFACTS = ("dataset.json", "splits.json", "predictions.json", "result.json")
PROGRAMS = (
    "pilot.py",
    "industrial_pilot.py",
    "reference.py",
    "design.py",
    "industrial-pilot-v1.json",
    "industrial-pilot-schema-v1.json",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> Any:
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= 2097152,
        "unsafe-or-oversized-pilot-artifact",
    )
    return json.loads(path.read_text())


def write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def expected_artifacts() -> dict[str, Any]:
    """Reconstruct the versioned public fixture, not arbitrary user datasets."""
    records = generate_records()
    parts = split_records(records)
    result = fit_pilot(records, parts)
    train = parts["train"]
    mean = sum((r["y"] for r in train), F(0)) / len(train)
    intercept, slope = (F(v) for v in result["weights"])
    predictions = []
    for name in ("temporal", "sites"):
        for row in parts[name]:
            prediction = intercept + slope * row["x"]
            predictions.append(
                {
                    "split": name,
                    "id": row["id"],
                    "site": row["site"],
                    "entity": row["entity"],
                    "y": str(row["y"]),
                    "prediction": str(prediction),
                    "baseline": str(mean),
                    "squared_error": str((prediction - row["y"]) ** 2),
                    "baseline_squared_error": str((mean - row["y"]) ** 2),
                }
            )
    per_site: dict[str, dict[str, Any]] = {}
    for name in ("temporal", "sites"):
        per_site[name] = {}
        for site in sorted({r["site"] for r in parts[name]}):
            points = [r for r in predictions if r["split"] == name and r["site"] == site]
            per_site[name][str(site)] = {
                "records": len(points),
                "mse": str(sum((F(r["squared_error"]) for r in points), F(0)) / len(points)),
                "baseline_mse": str(
                    sum((F(r["baseline_squared_error"]) for r in points), F(0)) / len(points)
                ),
            }
    result["sector"] = "industrial"
    result["endpoint"] = "unitless-synthetic-target-MSE"
    result["baseline_training_mean"] = str(mean)
    result["per_site"] = per_site
    result["excluded_records"] = len(parts["excluded"])
    return {
        "dataset.json": [{**r, "x": str(r["x"]), "y": str(r["y"])} for r in records],
        "splits.json": {k: [r["id"] for r in rows] for k, rows in parts.items()},
        "predictions.json": predictions,
        "result.json": result,
    }


def validate_manifest(data: dict[str, Any]) -> None:
    Draft202012Validator(read(HERE / "industrial-pilot-schema-v1.json")).validate(data)


def verify_bundle(folder: Path) -> dict[str, Any]:
    require(folder.is_dir() and not folder.is_symlink(), "unsafe-pilot-directory")
    manifest: dict[str, Any] = read(folder / "manifest.json")
    validate_manifest(manifest)
    require(
        set(p.name for p in folder.iterdir()) == {*ARTIFACTS, "manifest.json"},
        "unexpected-or-missing-pilot-artifact",
    )
    expected = expected_artifacts()
    for name in ARTIFACTS:
        path = folder / name
        payload = read(path)
        require(sha(path) == manifest["artifacts"][name], "pilot-artifact-checksum-mismatch")
        require(payload == expected[name], "pilot-data-split-or-metric-mismatch")
    require(
        manifest["source"]["programs"] == {name: sha(HERE / name) for name in PROGRAMS},
        "pilot-program-version-mismatch",
    )
    require(
        manifest["source"]["dependency_lock_sha256"] == sha(ROOT / "uv.lock"),
        "pilot-dependency-version-mismatch",
    )
    require(
        manifest["sector_cards_sha256"] == sha(HERE / "sector-cards-v1.json"),
        "pilot-sector-source-card-drift",
    )
    cards = read(HERE / "sector-cards-v1.json")["cards"]
    require(
        manifest["external_sector_statuses"]
        == {
            c["id"]: {
                k: c[k]
                for k in (
                    "local_replication_status",
                    "source_execution_status",
                    "FZKML_deployment_outcome",
                )
            }
            for c in cards
        },
        "pilot-sector-evidence-overclaim",
    )
    return manifest


def run_bundle(folder: Path) -> dict[str, Any]:
    require(not folder.exists(), "pilot-output-already-exists")
    started, cpu = time.perf_counter(), time.process_time()
    artifacts = expected_artifacts()
    compute = {
        "wall_seconds": time.perf_counter() - started,
        "cpu_seconds": time.process_time() - cpu,
    }
    folder.mkdir(parents=True)
    write_start, write_cpu = time.perf_counter(), time.process_time()
    for name, payload in artifacts.items():
        write(folder / name, payload)
    materialize = {
        "wall_seconds": time.perf_counter() - write_start,
        "cpu_seconds": time.process_time() - write_cpu,
    }
    cards = read(HERE / "sector-cards-v1.json")["cards"]

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=10).strip()

    manifest = {
        "schema_version": "s03-industrial-pilot-1.0.0",
        "sector": "industrial",
        "status": "completed-synthetic-pilot",
        "issue": 104,
        "configuration": "s03-industrial-regression-v1",
        "claim_ids": [],
        "source": {
            "commit": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
            "programs": {name: sha(HERE / name) for name in PROGRAMS},
            "dependency_lock_sha256": sha(ROOT / "uv.lock"),
        },
        "provenance": read(HERE / "industrial-pilot-v1.json"),
        "artifacts": {name: sha(folder / name) for name in ARTIFACTS},
        "sector_cards_sha256": sha(HERE / "sector-cards-v1.json"),
        "external_sector_statuses": {
            c["id"]: {
                k: c[k]
                for k in (
                    "local_replication_status",
                    "source_execution_status",
                    "FZKML_deployment_outcome",
                )
            }
            for c in cards
        },
        "execution": {
            "kind": "direct-process",
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "system": platform.system(),
            "machine": platform.machine(),
            "processor": platform.processor() or "unknown",
            "cpu_count": os.cpu_count(),
            "jsonschema": importlib.metadata.version("jsonschema"),
            "gpu": False,
            "processes": 1,
            "virtual_sites": 6,
            "repetitions": 1,
            "experiment_seed": None,
            "workflow_run_id_observed": os.environ.get("GITHUB_RUN_ID"),
            "reproduction_command": (
                "PYTHONPATH=.:src uv run --locked python -m "
                "specifications.data_outcomes.industrial_pilot --output OUTPUT_DIR"
            ),
        },
        "measurements": {
            "generate_train_evaluate": compute,
            "materialize": materialize,
            "process_lifetime_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            * (1 if platform.system() == "Darwin" else 1024),
            "artifact_bytes_excluding_manifest": sum(
                (folder / name).stat().st_size for name in ARTIFACTS
            ),
            "exclusions": (
                "Phase timings exclude tool installation, imports and final validation. "
                "RSS measures the lifetime high-water mark of the local process."
            ),
        },
        "failures": [],
        "scientific_release_approved": False,
        "evidence_scope": (
            "Pooled ridge fit and held-out predictions for this public synthetic configuration. "
            "External replication, protected comparison and field deployment remain untested."
        ),
    }
    validate_manifest(manifest)
    write(folder / "manifest.json", manifest)
    verify_bundle(folder)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    try:
        manifest = verify_bundle(args.verify) if args.verify else run_bundle(args.output)
    except (ValueError, OSError, KeyError, TypeError, ValidationError):
        print("industrial pilot failed: invalid, unavailable or inconsistent artifact/output")
        return 1
    print(
        json.dumps(
            {
                "sector": manifest["sector"],
                "status": manifest["status"],
                "source": manifest["source"]["commit"],
                "manifest_sha256": sha((args.verify or args.output) / "manifest.json"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
