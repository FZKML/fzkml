"""The workload matrix agrees with its records, code and runners (#86-#96)."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

from fzkml_models.algebra import matrix
from fzkml_models.experiment import validate_manifest
from fzkml_models.ridge import certificate, fit, statistics, verify

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "specs/models/workload-matrix-v1.json"
# Retained by S03 with no test of their own until now.
REFERENCES = ("adapters", "families", "language")
# These describe one run. Everything else must reproduce exactly.
VOLATILE = {
    "peak_traced_python_bytes",
    "platform",
    "process_cpu_ns",
    "python",
    "source_commit",
    "source_dirty",
}


def load(name: str) -> ModuleType:
    path = ROOT / f"experiments/m5_s03_{name}/run.py"
    spec = importlib.util.spec_from_file_location(f"m5_s03_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    return [stable(v) for v in value] if isinstance(value, list) else value


def resolve(record: str, pointer: str) -> Any:
    value = json.loads((ROOT / record).read_bytes())
    for key in pointer.strip("/").split("/"):
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def check(matrix: dict[str, Any]) -> None:
    """Refuse a matrix that says more than its records, code and tests do."""

    def require(condition: object, reason: str) -> None:
        if not condition:
            raise ValueError(reason)

    for path, record in matrix["records"].items():
        digest = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
        require(digest == record["sha256"], f"record: {path}")
        revision = resolve(path, record["source_revision"])
        require(re.fullmatch(r"[0-9a-f]{40}", revision), f"source-revision: {path}")
        require(record["command"] in matrix["commands"], f"record-command: {path}")
    issues: set[int] = set()
    for row in matrix["workloads"]:
        name = row["id"]
        issues |= set(row["issues"])
        require(row["claims"] == [f"FZK-R{n - 38:03}" for n in row["issues"]], f"claim: {name}")
        require(row["unsupported"] and row["proof"]["not_proved"], f"limits: {name}")
        require(row["command"] in matrix["commands"], f"command: {name}")
        fixture = ROOT / row["data"]["fixture"]
        digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
        require(digest == row["data"]["fixture_sha256"], f"fixture: {name}")
        for item in row["functions"] + row["tests"]:
            path, symbol = item.split(":")
            source = (ROOT / path).read_text()
            require(re.search(rf"\b(def|fn) {symbol}\b", source), f"missing-code: {item}")
        require(row["outcomes"] and row["host_and_software"], f"no-outcome: {name}")
        for outcome in row["outcomes"]:
            require(outcome["record"] in matrix["records"], f"unlisted-record: {name}")
            require(
                resolve(outcome["record"], outcome["pointer"]) == outcome["value"],
                f"outcome-differs: {name}/{outcome['name']}",
            )
        for source in row["host_and_software"]:
            for pointer in source["pointers"]:
                require(resolve(source["record"], pointer), f"environment: {name}")
        # A proof claim needs a genuine proof record. A reference must not name a relation.
        proof = row["proof"]
        proved = proof["status"] == "proved"
        require(proved or proof["status"] == "reference-only", f"proof-status: {name}")
        require(proved == row["command"].endswith("-proof"), f"proof-without-prover: {name}")
        for key in ("relation", "source", "statement"):
            require(bool(proof[key]) == proved, f"proof-{key}: {name}")
    require(issues == set(range(86, 97)), "issue-coverage")
    check_admission(matrix, require)


def check_admission(matrix: dict[str, Any], require: Any) -> None:
    """The resource requests to the #115 planner. One matrix has one resource profile."""
    admission = matrix["ci_admission"]
    require(admission["status"] == "not-admitted", "unapproved-admission")
    planned = [name for m in admission["matrices"] for name in m["axes"]["command"]]
    require(sorted(planned) == sorted(matrix["commands"]), "command-axis")
    for config in admission["matrices"]:
        names, resources = config["axes"]["command"], config["resources"]
        keys = ("timeout_seconds", "cpus", "gpus", "ram_mib", "disk_mib")
        for name in names:
            command = matrix["commands"][name]
            require(all(command[k] == resources[k] for k in keys), "command-over-budget")
            require("cargo" not in command["run"], "build-inside-measured-command")
        require(resources["gpus"] == 0, "gpu-not-authorized")
        for kind in ("dataset", "software"):
            path = ROOT / f"specs/models/{config['command_id']}-{kind}.json"
            content = path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            require(digest == config[f"{kind}_sha256"], f"{kind}-manifest")
            for name, expected in json.loads(content)["files"].items():
                actual = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                # A lock file may move with any dependency change. Planning must refuse the
                # stale digest then, but it does not make the retained outcomes wrong.
                require(
                    actual == expected or name in ("Cargo.lock", "uv.lock"),
                    f"{kind}-member: {name}",
                )
        attempts = len(names) * config["attempts"]
        seconds = attempts * resources["timeout_seconds"]
        running = min(len(names), config["concurrency"])
        require(
            config["quotas"]
            == {
                "jobs": len(names),
                "attempts": attempts,
                "serial_seconds": seconds,
                "cpu_seconds": seconds * resources["cpus"],
                "gpu_seconds": 0,
                "concurrent_ram_mib": running * resources["ram_mib"],
                "concurrent_disk_mib": running * resources["disk_mib"],
                "cumulative_disk_mib": attempts * resources["disk_mib"],
            },
            "quota-total",
        )


class MatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.matrix: dict[str, Any] = json.loads(MATRIX.read_bytes())

    def test_matrix_agrees_with_records_code_and_tests(self) -> None:
        check(self.matrix)

    def test_ridge_and_adapter_proof_record_is_genuine_and_repeats(self) -> None:
        path = ROOT / "experiments/m5/ridge-adapter-proofs-v1.json"
        manifest = json.loads(path.read_bytes())
        validate_manifest(manifest)
        self.assertEqual(
            (manifest["status"], manifest["provenance"]["source_dirty"]), ("completed", False)
        )
        runs = [run["proofs"]["proofs"] for run in manifest["repetitions"]]
        self.assertEqual(len(runs), 3)
        for proofs in runs:
            for proof, first, negatives in zip(proofs, runs[0], (15, 13), strict=True):
                self.assertEqual(proof["proof_mode"], "research-real")
                self.assertEqual(proof["negatives_rejected"], negatives)
                for key in ("outputs", "constraints", "proof_bytes", "context_digest"):
                    self.assertEqual(proof[key], first[key])

    def test_overclaims_and_drift_are_refused(self) -> None:
        def reject(reason: str, change: Any) -> None:
            changed = copy.deepcopy(self.matrix)
            change(changed)
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                check(changed)

        rows = {row["id"]: i for i, row in enumerate(self.matrix["workloads"])}

        def edit(name: str, *path: str | int, value: Any) -> Any:
            def change(matrix: dict[str, Any]) -> None:
                target: Any = matrix["workloads"][rows[name]]
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value

            return change

        reject("proof-without-prover", edit("phase-forecast", "proof", "status", value="proved"))
        reject("proof-relation", edit("phase-forecast", "proof", "relation", value="train"))
        reject("outcome-differs", edit("tiny-relu-classifier", "outcomes", 0, "value", value=[-1]))
        reject("fixture", edit("ridge-statistics", "data", "fixture_sha256", value="0" * 64))
        reject(
            "missing-code", edit("coordinate-median", "tests", 0, value="tests/test_models.py:x")
        )
        reject("limits", edit("tabular-agent", "unsupported", value=[]))
        reject(
            "record",
            lambda m: m["records"]["experiments/m5/observed-x86_64.json"].update(sha256=""),
        )
        reject("claim", edit("coordinate-median", "claims", value=["FZK-R052"]))
        reject("issue-coverage", lambda m: m["workloads"].pop(rows["ridge-statistics"]))
        reject("unapproved-admission", lambda m: m["ci_admission"].update(status="admitted"))
        reject("quota-total", lambda m: m["ci_admission"]["matrices"][0].update(attempts=2))
        reject(
            "software-manifest",
            lambda m: m["ci_admission"]["matrices"][1].update(software_sha256="0" * 64),
        )
        reject(
            "build-inside-measured-command",
            lambda m: m["commands"]["m5-proof"].update(run="cargo build && true"),
        )
        reject("command-over-budget", lambda m: m["commands"]["m5-proof"].update(gpus=1))


class ReferenceRunTests(unittest.TestCase):
    def test_retained_reference_runs_reproduce(self) -> None:
        def execute(name: str) -> bytes:
            return subprocess.run(
                [sys.executable, f"experiments/m5_s03_{name}/run.py"],
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": "src"},
                capture_output=True,
                check=True,
            ).stdout

        with ThreadPoolExecutor(len(REFERENCES)) as pool:
            for name, output in zip(REFERENCES, pool.map(execute, REFERENCES), strict=True):
                retained = ROOT / f"experiments/m5_s03_{name}/observation-v1.json"
                with self.subTest(name):
                    self.assertEqual(
                        stable(json.loads(output)), stable(json.loads(retained.read_bytes()))
                    )


class NegativeTests(unittest.TestCase):
    def test_ridge_refuses_nonpositive_regularization_and_a_forged_residual(self) -> None:
        records = matrix([[1, 0], [0, 1]]), matrix([[2], [3]])
        stats = statistics(*records, (Fraction(1), Fraction(2)), ("r1", "r2"))
        for value in (Fraction(0), Fraction(-1)):
            with self.assertRaisesRegex(ValueError, "regularization-positive"):
                fit(stats, value)
        # A wrong model has a true nonzero residual. The honest certificate cannot be reused.
        good, wrong = fit(stats, Fraction(1)), matrix([[1], [1]])
        honest = certificate(stats, good, Fraction(1))
        with self.assertRaisesRegex(ValueError, "certificate-binding"):
            verify(stats, wrong, honest, Fraction(0), stats.id, Fraction(1))
        true = certificate(stats, wrong, Fraction(1))
        with self.assertRaises(ValueError):
            verify(stats, wrong, true, Fraction(0), stats.id, Fraction(1))

    def test_adapter_runner_refuses_an_update_over_the_norm_bound(self) -> None:
        runner: Any = load("adapters")
        runner.TRUE_DELTA = matrix([[9, 1, 0], [-1, 0, 1]])
        with self.assertRaisesRegex(ValueError, "delivered-norm-bound"):
            runner.comparison(False)

    def test_changed_tokenizer_and_unknown_principal_are_refused(self) -> None:
        runner = load("language")
        vocabulary = tuple(
            json.loads((runner.HERE / "model-v1.json").read_bytes())["tokenizer"]["tokens"]
        )
        smaller = tuple(word for word in vocabulary if word != "solar")
        with self.assertRaisesRegex(ValueError, "tokenizer-domain"):
            runner.pairs("east solar ok", smaller)
        with self.assertRaisesRegex(PermissionError, "unauthorized-principal"):
            runner.retrieve("gamma", "east solar", vocabulary)
        self.assertEqual(runner.retrieve("alpha", "rosebud", vocabulary), ())

    def test_each_family_refuses_its_invalid_inputs(self) -> None:
        runner = load("families")
        data = json.loads((runner.HERE / "fixture-v1.json").read_bytes())

        def swap(key: str, i: int, column: int, value: Any) -> Any:
            return lambda d: d[key][i].__setitem__(column, value)

        overlap = "entity-overlap"
        for name, reason, change in (
            ("correspondence", "alignment-manifest", swap("paired_targets", 0, 0, "z")),
            ("correspondence", "marginal-drift", swap("permuted_targets", 0, 1, 7)),
            ("correspondence", "alignment-manifest", lambda d: d["paired_targets"].pop()),
            (
                "correspondence",
                overlap,
                swap("held_out", 0, 0, data["correspondence"]["train_views"][0][0]),
            ),
            ("recommendation", "unauthorized-item-link", swap("held_out", 0, 2, "unknown")),
            (
                "recommendation",
                "one-interaction-per-user",
                lambda d: d["train"].append(d["train"][0]),
            ),
            ("recommendation", overlap, lambda d: d["held_out"].append(d["train"][0])),
            ("forecast", "future-training-row", swap("train", -1, 1, 9)),
            ("forecast", overlap, swap("held_out", 0, 0, data["forecast"]["train"][0][0])),
            ("denoising", overlap, swap("held_out", 0, 0, data["denoising"]["train"][0][0])),
            ("world", "missing-state-action", lambda d: d["transitions"].pop()),
            ("world", "rollout-domain", swap("held_out", 0, 2, 5)),
            ("world", "value-domain", swap("transitions", 0, 3, 100)),
        ):
            changed = copy.deepcopy(data[name])
            change(changed)
            with self.subTest(f"{name}: {reason}"), self.assertRaisesRegex(ValueError, reason):
                getattr(runner, name)(changed)

    def test_forged_reward_is_accepted_and_lowers_the_real_return(self) -> None:
        """Nothing authenticates a reward. A forged one passes every check and does harm."""
        runner = load("families")
        data = json.loads((runner.HERE / "fixture-v1.json").read_bytes())["world"]
        honest = runner.world(data)["return_by_episode"]
        for row in data["transitions"]:
            if row[:2] == ["high", "advance"]:
                row[3] = 30
        forged = runner.world(data)["return_by_episode"]
        self.assertEqual(honest["always_stay"], forged["always_stay"])
        self.assertLess(sum(forged["learned_greedy"]), sum(honest["learned_greedy"]))


if __name__ == "__main__":
    unittest.main()
