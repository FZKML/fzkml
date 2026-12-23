"""Benchmark declarations on real result rows (#42), report costs and uncertainty (#17, #25),
and the reproduction timing diagnostic and refusals (#43). Every record here is synthetic."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fzkml_ci import reproduction
from fzkml_ci.benchmark import compare, declaration
from fzkml_ci.report import render, verify_report, write_report
from fzkml_ci.research import proof_results
from fzkml_ci.s04 import DIGESTS, NEGATIVES
from fzkml_ci.validate import ROOT, Invalid, load, schema, validate_bundle, validate_result


def script_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def receipt(prove: float = 0.25) -> dict[str, Any]:
    """Made-up proof receipt for the producer's record builder; no proof is executed."""
    phases = ["prepare", "witness", "verify", "negative-setup", "negative-verify", "end-to-end"]
    return {
        "backend": "ark-groth16-0.5.0-bn254",
        "source_commit": "1" * 40,
        "source_dirty": False,
        "proof_bytes": 128,
        "negatives": dict.fromkeys(NEGATIVES, True),
        "seconds": {**dict.fromkeys(phases, 0.125), "setup": 0.5, "prove": prove},
        "workflow_run": None,
        "limitations": ["Synthetic unit metadata, not a proof."],
        **{k: "sha256:" + "1" * 64 for k in DIGESTS},
    }


def produced(prove: float = 0.25) -> dict[str, Any]:
    value: dict[str, Any] = script_module("s04_proof").result_bundle(receipt(prove))
    return value


def tiny(bundle: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = next(r for r in bundle["results"] if r["scenario"]["id"] == "tiny-proof")
    return row


def claims() -> dict[str, Any]:
    return {"schema_version": "1.0.0", "claims": [], "evidence": []}


def published(row: dict[str, Any]) -> str:
    row["publication_review"]["approved"] = True  # Synthetic publication fixture only.
    return render({"schema_version": "1.2.0", "results": [row]}, claims())["report.md"]


def repeated() -> dict[str, Any]:
    """The tiny-proof row with a second synthetic repetition and recomputed summaries."""
    row = tiny(produced())
    second = copy.deepcopy(row["repetitions"][0])
    second["id"] = "rep2"
    for m in second["measurements"]:
        if m["quantity"] == "time":
            m["value"] *= 3
    row["repetitions"].append(second)
    for metric in row["metrics"]:
        metric["repetition_ids"] = ["rep1", "rep2"]
        if metric["quantity"] == "time":
            metric["value"] *= 2
    return row


class ResultSchemaTests(unittest.TestCase):
    def test_producer_rows_carry_metrics_and_declaration(self) -> None:
        bundle = produced()
        self.assertEqual(bundle["schema_version"], "1.2.0")
        proof_results(bundle)
        validate_bundle(bundle, claims())
        row = tiny(bundle)
        values = {(m["phase"], m["quantity"]): m["value"] for m in row["metrics"]}
        self.assertEqual(values[("setup", "time")], 0.5)
        self.assertEqual(values[("prove", "time")], 0.25)
        self.assertEqual(values[("verify", "time")], 0.125)
        self.assertEqual(values[("prove", "proof-bytes")], 128)
        for result in bundle["results"]:
            self.assertNotIn("communication", [m["quantity"] for m in result["metrics"]])
            for name in ["peak_memory", "communication"]:
                self.assertRegex(result["benchmark"]["resources"][name], r"^unavailable: \w")
        self.assertEqual(row["benchmark"]["resources"]["proof_bytes"], "measured")
        digests = {r["benchmark"]["workload_digest"] for r in bundle["results"]}
        self.assertEqual(len(digests), 3)

    def test_older_versions_keep_their_meaning(self) -> None:
        old = load(ROOT / "examples/results.json")
        validate_bundle(old, claims())
        new = tiny(produced())
        for version in ["1.0.0", "1.1.0"]:
            with self.subTest(version), self.assertRaisesRegex(Invalid, "result-schema-invalid"):
                validate_result({**new, "schema_version": version})
        # A 1.2.0 bundle holds rows of every version; an older bundle refuses a newer row.
        mixed = {"schema_version": "1.2.0", "results": [new, old["results"][0]]}
        validate_bundle(mixed, claims())
        with self.assertRaisesRegex(Invalid, "bundle-schema-invalid"):
            schema({**mixed, "schema_version": "1.1.0"}, "bundle")

    def test_declaration_must_match_measurements(self) -> None:
        cases: list[tuple[str, Callable[[dict[str, Any]], Any]]] = [
            ("result-schema-invalid", lambda r: r.pop("benchmark")),
            (
                "result-schema-invalid",
                lambda r: r["benchmark"]["resources"].update(peak_memory="unavailable"),
            ),
            (
                "result-schema-invalid",
                lambda r: r["benchmark"]["phases"].update(total="unavailable: "),
            ),
            (
                "benchmark-declared-measurement-missing",
                lambda r: r["benchmark"]["resources"].update(peak_memory="measured"),
            ),
            (
                "benchmark-declared-measurement-missing",
                lambda r: r["benchmark"]["phases"].update(total="measured"),
            ),
            (
                "benchmark-declaration-conflict",
                lambda r: r["benchmark"]["resources"].update(proof_bytes="unavailable: hidden"),
            ),
            (
                "benchmark-declaration-conflict",
                lambda r: r["benchmark"]["phases"].update(setup="not-applicable"),
            ),
        ]
        for code, mutation in cases:
            row = tiny(produced())
            mutation(row)
            with self.subTest(code), self.assertRaisesRegex(Invalid, code):
                validate_result(row)

    def test_unavailable_job_declares_every_resource(self) -> None:
        report = script_module("s04_report")
        journal: dict[str, Any] = {"status": "failed", "source_sha": "", "repetitions": []}
        journal["source_sha"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        for attempt, status in [
            ({"index": 0, "status": "not-run", "seconds": None}, "not-run"),
            ({"index": 0, "status": "timed-out", "seconds": 12.0}, "failed"),
        ]:
            journal["repetitions"] = [attempt]

            def injected(path: Path) -> Any:
                return journal if path.name == "journal.json" else load(path)

            with (
                self.subTest(status),
                patch.dict("os.environ", {"GITHUB_RUN_ID": "1"}),
                patch.object(report, "load", side_effect=injected),
                patch.object(report, "journal"),
            ):
                bundle = report.bundle()
                validate_bundle(bundle, claims())
                row = bundle["results"][0]
                self.assertEqual(row["outcome"]["status"], status)
                for value in row["benchmark"]["resources"].values():
                    self.assertIn("unavailable: no verified proof result", value)
                markdown = published(row)
                self.assertIn("Peak memory: unavailable: no verified proof result", markdown)
                self.assertIn(
                    "Failures: unavailable: no repetition was executed"
                    if status == "not-run"
                    else "1 failed (including 1 timed out)",
                    markdown,
                )

    def test_comparison_stays_diagnostic(self) -> None:
        row = repeated()
        # The real rows cannot be ranked: no total time and no scientific quality outcome.
        with self.assertRaisesRegex(Invalid, "benchmark-quality-threshold"):
            compare(row, copy.deepcopy(row))
        for rep in row["repetitions"]:
            rep["quality"] = "pass"
            rep["measurements"].append(
                {"phase": "total", "quantity": "time", "unit": "s", "value": 1.0}
            )
        row["benchmark"]["phases"]["total"] = "measured"
        row["provenance"]["hardware"].update(cpu="unit-fixture-cpu", os="unit", memory_bytes=1)
        value = compare(row, copy.deepcopy(row))
        self.assertEqual(value["status"], "diagnostic")
        self.assertNotIn("winner", value)

    def test_builder_refuses_unknown_names(self) -> None:
        for phases, resources in [({"warp": "measured"}, {}), ({}, {"energy": "measured"})]:
            with self.assertRaises(Invalid):
                declaration(
                    "sha256:" + "1" * 64,
                    phases=phases,
                    resources=resources,
                    otherwise="x",
                    setup_amortization="none",
                    cached_work="none",
                    quality_threshold="none",
                )


class ReportCostTests(unittest.TestCase):
    def test_single_repetition_has_no_uncertainty_estimate(self) -> None:
        markdown = published(tiny(produced()))
        for expected in [
            "- setup time median: 0.5 s; repetitions rep1\n"
            "  - Uncertainty: not estimated (1 retained repetition)",
            "- prove proof-bytes median: 128 byte",
            "- Proof bytes (prove): 128 byte; uncertainty not estimated (1 retained repetition)",
            "- Peak memory: unavailable: the adapter does not measure process peak memory",
            "- Communication: unavailable: prover and verifier share one process",
            "- Phase aggregate time: not-applicable",
            "- Phase total time: unavailable: end-to-end adapter time",
            "- Failures: 0 failed (including 0 timed out), 0 inconclusive, 0 excluded, "
            "of 1 recorded repetitions",
        ]:
            self.assertIn(expected, markdown)
        self.assertNotIn("observed range", markdown)

    def test_repetitions_show_sample_count_and_range(self) -> None:
        row = repeated()
        markdown = published(row)
        self.assertIn(
            "- prove time median: 0.5 s; repetitions rep1, rep2\n"
            "  - Uncertainty: n=2, observed range 0.25 to 0.75 s; no interval estimated",
            markdown,
        )
        self.assertEqual(
            markdown.count("  - Uncertainty: "), len(row["metrics"]), "one line per metric"
        )

    def test_failed_and_excluded_values_stay_out_of_resources_but_are_counted(self) -> None:
        row = repeated()
        row["repetitions"][1].update(status="failed", timeout=True)
        third = copy.deepcopy(row["repetitions"][0])
        third.update(id="rep3", excluded=True)
        row["repetitions"].append(third)
        row["metrics"] = []
        markdown = published(row)
        self.assertIn(
            "1 failed (including 1 timed out), 0 inconclusive, 1 excluded, of 3", markdown
        )
        self.assertIn("Proof bytes (prove): 128 byte; uncertainty not estimated", markdown)
        self.assertIn("Summary metrics: none declared.", markdown)
        self.assertNotIn("Costs/quality: not measured.", markdown)
        row["repetitions"] = row["repetitions"][1:2]
        row["outcome"]["status"] = "failed"
        self.assertIn(
            "Proof bytes: unavailable: no value from an included successful repetition",
            published(row),
        )

    def test_measured_memory_and_communication_are_rendered(self) -> None:
        row = repeated()
        for i, rep in enumerate(row["repetitions"]):
            rep["measurements"] += [
                {"phase": "total", "quantity": "memory", "unit": "byte", "value": 1000 + i},
                {"phase": "transfer", "quantity": "communication", "unit": "byte", "value": 7},
            ]
        row["benchmark"]["resources"].update(peak_memory="measured", communication="measured")
        markdown = published(row)
        self.assertIn(
            "- Peak memory (total): see range; uncertainty n=2, observed range 1000 to 1001 byte",
            markdown,
        )
        self.assertIn("- Communication (transfer): 7 byte; uncertainty n=2", markdown)

    def test_older_rows_say_that_nothing_was_declared(self) -> None:
        markdown = render(load(ROOT / "examples/results.json"), claims())["report.md"]
        self.assertIn("Benchmark declaration: unavailable: not recorded in this result", markdown)
        self.assertIn("Peak memory: unavailable: not recorded in this result", markdown)

    def test_written_report_verifies(self) -> None:
        # The declaration's key order must not change the rendered bytes.
        bundle = produced()
        for row in bundle["results"]:
            row["publication_review"]["approved"] = True
            plan = row["benchmark"]
            plan["phases"] = dict(reversed(plan["phases"].items()))
            plan["resources"] = dict(reversed(plan["resources"].items()))
        with tempfile.TemporaryDirectory() as temporary:
            write_report(bundle, claims(), Path(temporary) / "out")
            verify_report(Path(temporary) / "out")


class TimingDiagnosticTests(unittest.TestCase):
    def records(self, directory: Path, values: list[float], cpu: str = "unit-cpu") -> Path:
        directory.mkdir()
        for i, value in enumerate(values):
            bundle = produced(value)
            for row in bundle["results"]:
                row["provenance"]["hardware"]["cpu"] = cpu
            (directory / f"rep-{i}-proof-results.json").write_text(json.dumps(bundle))
        return directory

    def test_distribution_without_a_recorded_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            retained = self.records(root / "new", [0.25, 0.75, 0.5])
            output = "\n".join(reproduction.timing(retained, root / "absent"))
        self.assertIn("not an acceptance criterion", output)
        self.assertIn(
            "prove [s]: n=3; min 0.250000 median 0.500000 max 0.750000; "
            "raw 0.250000, 0.750000, 0.500000",
            output,
        )
        self.assertIn("Declared distribution: none recorded (absent does not exist)", output)

    def test_repository_records_no_distribution(self) -> None:
        # docs/REPRODUCE.md says so; adding one means updating that text and this test.
        self.assertFalse((ROOT / reproduction.DECLARED).exists())
        self.assertIn(reproduction.DECLARED, (ROOT / "docs/REPRODUCE.md").read_text())

    def test_recorded_distribution_is_shown_beside_the_new_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            retained = self.records(root / "new", [0.25])
            same = "\n".join(reproduction.timing(retained, self.records(root / "same", [0.5, 1.0])))
            other = "\n".join(
                reproduction.timing(retained, self.records(root / "other", [0.5], "other-cpu"))
            )
        self.assertIn("prove [s]: n=1; distribution not estimated (single repetition)", same)
        self.assertIn("prove [s]: n=2; min 0.500000 median 0.750000 max 1.000000", same)
        self.assertIn("does not establish equal machines", same)
        self.assertIn("not comparable", other)

    def test_missing_mixed_or_unmatched_records_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "empty").mkdir()
            with self.assertRaisesRegex(Invalid, "timing-records-missing"):
                reproduction.timing(root / "empty", root / "absent")
            retained = self.records(root / "new", [0.25, 0.5])
            changed = load(retained / "rep-1-proof-results.json")
            for row in changed["results"]:
                row["provenance"]["source_commit"] = "2" * 40
            (retained / "rep-1-proof-results.json").write_text(json.dumps(changed))
            with self.assertRaisesRegex(Invalid, "timing-records-mixed"):
                reproduction.timing(retained, root / "absent")
            good = self.records(root / "good", [0.25])
            declared = self.records(root / "declared", [0.5])
            foreign = load(declared / "rep-0-proof-results.json")
            tiny(foreign)["scenario"]["relation_version"] = "another-relation"
            (declared / "rep-0-proof-results.json").write_text(json.dumps(foreign))
            with self.assertRaisesRegex(Invalid, "declared-timing-workload-mismatch"):
                reproduction.timing(good, declared)


STUBS = {
    # Installation is outside this test: uv runs the current interpreter, and there is
    # no native toolchain, which is exactly the unavailable backend.
    "uv": """#!/bin/bash
case "$1" in
  --version) echo 'uv 0.9.11' ;;
  run) shift; test "$1" != --locked || shift; test "$1" = python; shift; exec {python} "$@" ;;
esac
""",
    "rustc": "#!/bin/bash\necho 'rustc 1.85.1 (stub)'\n",
    "cargo": "#!/bin/bash\necho 'stub cargo: native toolchain unavailable' >&2\nexit 101\n",
    "python3.11": """#!/bin/bash
mkdir -p "$3/bin"
printf '#!/bin/sh\\nexit 0\\n' > "$3/bin/python"
chmod +x "$3/bin/python"
""",
}


class UnreproducibleTests(unittest.TestCase):
    """Runs the real scripts in a copy of this checkout whose tools or inputs are missing."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repository = self.base / "repository"
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, text=True)
        for name in filter(None, names.split("\0")):
            target = self.repository / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        self.tools = self.base / "tools"
        self.tools.mkdir()
        for name, body in STUBS.items():
            (self.tools / name).write_text(body.replace("{python}", sys.executable))
            (self.tools / name).chmod(0o755)
        self.git("init", "--quiet")
        self.commit()

    def git(self, *arguments: str) -> None:
        identity = ["-c", "user.name=unit", "-c", "user.email=unit@example.invalid"]
        subprocess.run(
            ["git", *identity, "-c", "commit.gpgsign=false", *arguments],
            cwd=self.repository,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def commit(self) -> None:
        self.git("add", "--all", "--force")
        self.git("commit", "--quiet", "--message", "unit fixture")

    def script(self, *command: str) -> subprocess.CompletedProcess[str]:
        environment = {
            k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "UV_", "CARGO_"))
        }
        environment.update(
            PATH=f"{self.tools}{os.pathsep}{os.environ['PATH']}", TMPDIR=str(self.base)
        )
        return subprocess.run(
            list(command),
            cwd=self.repository,
            env=environment,
            capture_output=True,
            text=True,
            timeout=300,
        )

    def refused(self, result: subprocess.CompletedProcess[str], phase: str) -> None:
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr, rf"UNREPRODUCIBLE:? phase={phase} exit=[1-9]")
        self.assertNotIn("Reproduced --", result.stdout)
        self.assertNotIn("VERIFIED", result.stdout + result.stderr)

    def test_contract_only_control_passes_in_the_same_copy(self) -> None:
        result = self.script("./scripts/reproduce", "--contract-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Reproduced --contract-only", result.stdout)
        self.assertNotIn("UNREPRODUCIBLE", result.stderr)

    def test_reproduce_unavailable_adapter(self) -> None:
        adapter = self.repository / "ci/proof-adapter.json"
        adapter.write_text(json.dumps({**json.loads(adapter.read_text()), "status": "unavailable"}))
        self.commit()
        result = self.script("./scripts/reproduce", "--full")
        self.refused(result, "reference-proof")
        self.assertIn("proof-backend-unavailable", result.stderr)

    def test_reproduce_unavailable_native_backend(self) -> None:
        result = self.script("./scripts/reproduce", "--full")
        self.refused(result, "reference-proof")
        self.assertIn("real-proof-execution-failed", result.stderr)

    def test_reproduce_missing_or_changed_input(self) -> None:
        fixture = self.repository / reproduction.FIXTURE
        fixture.write_bytes(fixture.read_bytes() + b"\n")
        self.commit()
        result = self.script("./scripts/reproduce", "--full")
        self.refused(result, "authorized-inputs")
        self.assertIn("authorized-input-changed", result.stderr)
        fixture.unlink()
        self.commit()
        result = self.script("./scripts/reproduce", "--full")
        self.refused(result, "authorized-inputs")
        self.assertIn("authorized-input-missing", result.stderr)

    def models(self, phase: str) -> str:
        output = self.base / "models-output"
        result = self.script("./scripts/reproduce-models", str(output))
        self.refused(result, phase)
        status = (output / "status.txt").read_text()
        self.assertTrue(status.startswith(f"UNREPRODUCIBLE phase={phase} "), status)
        self.assertFalse((output / "results.json").exists())
        return (output / "reproduction.log").read_text()

    def test_reproduce_models_unavailable_pinned_tool(self) -> None:
        (self.tools / "uv").write_text("#!/bin/bash\necho 'uv 0.0.0'\n")
        self.assertIn("UNREPRODUCIBLE: uv 0.9.11 required", self.models("tools"))

    def test_reproduce_models_unavailable_native_producer(self) -> None:
        self.assertIn("native toolchain unavailable", self.models("genuine-model-workload"))

    def test_reproduce_models_missing_input(self) -> None:
        # Let the build step pass, so that the absent fixture is what stops the run.
        (self.tools / "cargo").write_text("#!/bin/bash\nexit 0\n")
        (self.repository / "assets/public/model-capacity-v1.json").unlink()
        self.commit()
        log = self.models("genuine-model-workload")
        self.assertIn("No such file or directory", log)
        self.assertIn("model-capacity-v1.json", log)


if __name__ == "__main__":
    unittest.main()
