"""Bounded local/CI execution journal. This is operational metadata, not results."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .multiprocess import REPORT as MULTIPROCESS_REPORT
from .multiprocess import interrupted_report, run_multiprocess, verify_demo_report
from .s04 import COMMANDS, artifact_tree, journal, proof_receipt, reproducer, summary
from .validate import (
    ROOT,
    Invalid,
    _pairs,
    bounded_file,
    load,
    public_tree,
    require,
    schema,
    validate_result,
)

PROFILES = {
    "contract",
    "tiny-reference",
    "conformance",
    "nightly-adversarial",
    "weekly-proof",
    "integration",
    "protocol-invariants",
    "multiprocess-round",
}


def write(path: Path, value: Any) -> None:
    if path.absolute().is_relative_to(ROOT):
        current = ROOT
        for part in path.absolute().relative_to(ROOT).parts[:-1]:
            current /= part
            require(not current.is_symlink(), "output-parent-symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def profile(name: str) -> dict[str, Any]:
    require(name in PROFILES, "profile-not-allowlisted")
    value: dict[str, Any] = load(ROOT / "ci" / "profiles" / f"{name}.json")
    require(
        set(value)
        == {
            "version",
            "id",
            "task",
            "repetitions",
            "timeout_seconds",
            "threads",
            "max_input_bytes",
            "warmups",
        },
        "profile-fields",
    )
    require(value["version"] == 1 and value["id"] == name, "profile-version-or-id")
    require(value["task"] in set(COMMANDS) | {"unavailable"}, "profile-task")
    for key, maximum in [
        ("repetitions", 5),
        ("timeout_seconds", 900),
        ("threads", 2),
        ("max_input_bytes", 1000000),
    ]:
        require(type(value[key]) is int and 1 <= value[key] <= maximum, "profile-budget")
    require(value["warmups"] == 0, "warmup-policy")
    require(
        (ROOT / "assets/public/numeric-v1.json").stat().st_size <= value["max_input_bytes"],
        "profile-input-budget",
    )
    return value


def proof_results(value: Any) -> None:
    # Reuse CI-04's executable contract; do not invent a second scientific schema.
    schema(value, "bundle")
    for row in value["results"]:
        validate_result(row)
    records = {row["scenario"]["id"]: row for row in value["results"]}
    require(len(records) == len(value["results"]), "duplicate-proof-scenario")
    for name in ["tiny-proof", "native-circuit-conformance", "negative-cases"]:
        require(name in records, "mandatory-proof-case-missing")
        row = records[name]
        scenario = row["scenario"]
        require(row["outcome"]["status"] == "successful", "mandatory-proof-case-not-passed")
        require(scenario["security_mode"] == "research", "real-proof-mode-required")
        require(
            not any(
                word in scenario["backend"].lower()
                for word in ["mock", "dev", "pending", "synthetic"]
            ),
            "real-backend-required",
        )
        for field in ["program_digest", "circuit_digest", "parameters_digest", "key_digest"]:
            require(scenario[field] != "sha256:" + "0" * 64, "proof-identity-unavailable")
        require(bool(row["repetitions"]), "mandatory-proof-repetitions-missing")
        require(
            all(
                r["status"] == "successful" and not r["timeout"] and not r["excluded"]
                for r in row["repetitions"]
            ),
            "proof-repetition-failed-or-skipped",
        )


def proof_command() -> list[str]:
    adapter = load(ROOT / "ci" / "proof-adapter.json")
    require(
        adapter["version"] == 1 and adapter["status"] == "available", "proof-backend-unavailable"
    )
    command = adapter["command"]
    require(
        isinstance(command, list) and bool(command) and all(isinstance(x, str) for x in command),
        "proof-command-invalid",
    )
    # An adapter is reviewed code. Never accept command/ref/seed strings from dispatch inputs.
    require(command[0].startswith("./scripts/") and ".." not in command[0], "proof-adapter-path")
    return list(command)


def execute(command: list[str], timeout: float, threads: int) -> tuple[str, float]:
    environment = dict(
        os.environ,
        OMP_NUM_THREADS=str(threads),
        OPENBLAS_NUM_THREADS=str(threads),
        MKL_NUM_THREADS=str(threads),
        RAYON_NUM_THREADS=str(threads),
    )
    start = time.monotonic()
    # Discard raw logs; publish bounded codes. Kill includes descendants.
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code = process.wait(timeout=timeout)
        status = "completed" if code == 0 else "failed"
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        status = "timed-out"
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise
    return status, time.monotonic() - start


def initialize(name: str, output: Path) -> dict[str, Any]:
    config = profile(name)
    state = {
        "version": 1,
        "profile": name,
        "source_sha": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "workflow_run": os.environ.get("GITHUB_RUN_ID", "local"),
        "attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
        "status": "initialized",
        "repetitions": [
            {"index": i, "status": "not-started", "seconds": None}
            for i in range(config["repetitions"])
        ],
        "limitations": [
            "Operational journal, not scientific measurement or proof evidence.",
            "Artifact survival is not guaranteed; reconcile missing jobs from API.",
        ],
    }
    write(output, state)
    return state


def run(name: str, output: Path) -> int:
    config = profile(name)
    state = load(output)
    journal(state)
    require(state["profile"] == name and state["status"] == "initialized", "journal-state")
    require(
        state["source_sha"]
        == subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "journal-source-drift",
    )
    try:
        require(config["task"] != "unavailable", "dependent-protocol-unavailable")
        command = COMMANDS[config["task"]]
        if config["task"] == "proof":
            proof_command()
    except Invalid:
        state["status"] = "unavailable"
        for repetition in state["repetitions"]:
            repetition["status"] = "not-run"
        write(output, state)
        return 1
    if config["task"] == "multiprocess":
        # The demo writes its public report only when it finishes; a killed or timed-out
        # round would otherwise leave an earlier passing report for the gate (#218).
        (ROOT / MULTIPROCESS_REPORT).unlink(missing_ok=True)
    seconds: float | None
    for repetition in state["repetitions"]:
        state["status"] = "running"
        repetition["status"] = "running"
        write(output, state)
        try:
            status, seconds = execute(command, config["timeout_seconds"], config["threads"])
        except OSError:
            status, seconds = "failed", None
        repetition.update(status=status, seconds=seconds)
        write(output, state)
        if config["task"] == "multiprocess" and status == "timed-out":
            write(ROOT / MULTIPROCESS_REPORT, interrupted_report(state["source_sha"], status))
        if (
            status == "completed"
            and config["task"] == "proof"
            and (ROOT / "research/proof-results.json").exists()
        ):
            source = ROOT / "research/proof-results.json"
            proof_results(load(source))
            shutil.copyfile(source, output.parent / f"rep-{repetition['index']}-proof-results.json")
        if status != "completed":
            write(
                output.parent / "reproducer.json",
                {
                    "profile": name,
                    "repetition": repetition["index"],
                    "command": f"./scripts/research run {name}",
                    "source_sha": state["source_sha"],
                    "public_seed": 20261125,
                    "fixture_digest": "sha256:"
                    + hashlib.sha256(
                        (ROOT / "assets/public/numeric-v1.json").read_bytes()
                    ).hexdigest(),
                },
            )
    state["status"] = (
        "completed" if all(r["status"] == "completed" for r in state["repetitions"]) else "failed"
    )
    write(output, state)
    return 0 if state["status"] == "completed" else 1


def verify_reproducer(state: Any, value: Any) -> None:
    """A retained reproducer must belong to a repetition this journal records as failed."""
    journal(state)
    public_tree(value)
    reproducer(value)
    require(
        value["profile"] == state["profile"]
        and value["source_sha"] == state["source_sha"]
        and any(
            r["index"] == value["repetition"] and r["status"] not in {"completed", "not-run"}
            for r in state["repetitions"]
        ),
        "reproducer-not-from-this-journal",
    )


UNAVAILABLE_REPORT = "UNAVAILABLE \u2014 not run, not passed"
DECLARED_UNAVAILABLE_JOB = "declared-unavailable"


def declared_unavailable(name: str, exit_code: int, state: Any) -> None:
    """Accept only the expected unavailable outcome of a declared placeholder profile.

    The report job concludes successfully when, and only when, the placeholder
    still behaves as declared: the inner command exits 1, the journal says
    ``unavailable`` and no repetition ran. It is not a gate and never a pass.
    """
    require(profile(name)["task"] == "unavailable", "declared-unavailable-profile-has-task")
    journal(state)
    require(state["profile"] == name, "declared-unavailable-journal-profile")
    require(exit_code == 1, "declared-unavailable-unexpected-exit")
    require(state["status"] == "unavailable", "declared-unavailable-journal-status")
    require(
        bool(state["repetitions"])
        and all(r["status"] == "not-run" and r["seconds"] is None for r in state["repetitions"]),
        "declared-unavailable-repetition-ran",
    )


def reported_state(name: Any, conclusion: str) -> str:
    # A successful declared-unavailable job only confirms the placeholder did not run.
    if isinstance(name, str) and name.startswith(DECLARED_UNAVAILABLE_JOB):
        if conclusion == "success":
            return "unavailable-not-run-not-passed"
        return "declared-unavailable-check-" + conclusion
    # Never upgraded: a cancelled job stays cancelled even if every step succeeded.
    return conclusion


def reconcile(jobs: Any, journal: Any | None) -> dict[str, Any]:
    require(isinstance(jobs, dict) and isinstance(jobs.get("jobs"), list), "workflow-jobs-shape")
    records = []
    for job in jobs["jobs"]:
        conclusion = job.get("conclusion")
        records.append(
            {
                "id": job["id"],
                "name": job.get("name"),
                "status": job["status"],
                "conclusion": conclusion,
                "reported_state": reported_state(job.get("name"), str(conclusion)),
                "repetitions": "unknown-without-journal" if journal is None else "see-journal",
            }
        )
    return {
        "version": 1,
        "jobs": records,
        "status": "inconclusive" if journal is None else "reconciled",
        "limitations": [
            "Never infer successful repetitions from a job conclusion.",
            "A declared-unavailable job reports a placeholder that was not run, never a pass.",
            "Cancelled/timed-out/missing journals retain unknown repetitions.",
        ],
    }


OUTCOME_FIELDS = {
    "version",
    "profile",
    "source_sha",
    "workflow_run",
    "attempt",
    "computation",
    "journal",
    "publication",
    "upload",
    "limitations",
}
CODE = r"[a-z0-9]+(?:-[a-z0-9]+)*"
WITHHELD = "withheld:"
MALFORMED = "malformed:"
OUTCOME_LIMITATIONS = [
    "Operational outcome record: bounded codes only, never record contents.",
    "Computation, journal validity and publication eligibility are separate axes.",
    "Withheld evidence is structurally valid but not approved; it is not uploaded.",
    "No scientific, security or privacy claim is made by this record.",
]


def computation(state: dict[str, Any] | None) -> dict[str, Any]:
    if state is None:
        return {"status": "unknown-without-journal", "repetitions": []}
    return {
        "status": state["status"],
        "repetitions": [r["status"] for r in state["repetitions"]],
    }


def classify(directory: Path) -> dict[str, Any]:
    """Classify a research tree on three separate axes; never raises ``Invalid``.

    Computation and journal validity come from the journal; publication is
    ``eligible``, ``withheld:<code>``, ``not-applicable`` or ``malformed:<code>``.
    Only ``eligible`` and ``not-applicable`` trees may be uploaded.
    """
    path = directory / "journal.json"
    state: dict[str, Any] | None = None
    if not path.exists() and not path.is_symlink():
        validity = "missing"
    else:
        try:
            value = load(path)
            journal(value)
            state = value
            validity = "valid"
        except Invalid as error:
            validity = f"invalid:{error}"
        except (OSError, ValueError, KeyError, TypeError):
            validity = "invalid:journal-unreadable"
    try:
        publication = artifact_tree(directory, strict=False)
    except Invalid as error:
        publication = f"{MALFORMED}{error}"
    except (OSError, ValueError, KeyError, TypeError):
        publication = f"{MALFORMED}artifact-unreadable"
    outcome = {
        "version": 1,
        "profile": None if state is None else state["profile"],
        "source_sha": None if state is None else state["source_sha"],
        "workflow_run": os.environ.get("GITHUB_RUN_ID", "local"),
        "attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
        "computation": computation(state),
        "journal": validity,
        "publication": publication,
        "upload": publication in {"eligible", "not-applicable"},
        "limitations": list(OUTCOME_LIMITATIONS),
    }
    check_outcome(outcome)
    return outcome


def check_outcome(value: Any) -> None:
    """Shape of research-outcome.json; upload follows publication eligibility only."""
    public_tree(value)
    require(isinstance(value, dict) and set(value) == OUTCOME_FIELDS, "outcome-fields")
    require(value["version"] == 1, "outcome-version")
    require(value["profile"] is None or value["profile"] in PROFILES, "outcome-profile")
    require(
        value["source_sha"] is None
        or (
            isinstance(value["source_sha"], str)
            and re.fullmatch(r"[a-f0-9]{40}", value["source_sha"]) is not None
        ),
        "outcome-source",
    )
    for key in ["workflow_run", "attempt"]:
        require(
            isinstance(value[key], str)
            and re.fullmatch(r"local|[0-9]{1,20}", value[key]) is not None,
            "outcome-run-identity",
        )
    work = value["computation"]
    require(
        isinstance(work, dict)
        and set(work) == {"status", "repetitions"}
        and isinstance(work["status"], str)
        and re.fullmatch(CODE, work["status"]) is not None
        and isinstance(work["repetitions"], list)
        and len(work["repetitions"]) <= 5
        and all(isinstance(r, str) and re.fullmatch(CODE, r) for r in work["repetitions"]),
        "outcome-computation",
    )
    require(
        isinstance(value["journal"], str)
        and re.fullmatch(rf"valid|missing|invalid:{CODE}", value["journal"]) is not None,
        "outcome-journal",
    )
    publication = value["publication"]
    require(
        isinstance(publication, str)
        and len(publication) <= 120
        and re.fullmatch(rf"eligible|not-applicable|(?:withheld|malformed):{CODE}", publication)
        is not None,
        "outcome-publication",
    )
    require(
        value["upload"] is (publication in {"eligible", "not-applicable"}),
        "outcome-upload-requires-eligibility",
    )
    require(
        value["journal"] == "valid" or publication.startswith(MALFORMED),
        "outcome-invalid-journal-not-malformed",
    )
    require(
        isinstance(value["limitations"], list)
        and bool(value["limitations"])
        and all(isinstance(x, str) for x in value["limitations"]),
        "outcome-limitations",
    )


def outcome_summary(value: dict[str, Any]) -> str:
    work = value["computation"]
    status = UNAVAILABLE_REPORT if work["status"] == "unavailable" else work["status"]
    repetitions = ", ".join(work["repetitions"]) or "none recorded"
    publication = value["publication"]
    if publication.startswith(MALFORMED):
        upload = (
            f"refused. The tree is malformed (`{publication[len(MALFORMED) :]}`); "
            "nothing is uploaded and this step fails."
        )
    elif publication.startswith(WITHHELD):
        upload = (
            f"withheld. The tree is valid but not approved for publication "
            f"(`{publication[len(WITHHELD) :]}`); it is not uploaded and this step succeeds."
        )
    elif publication == "eligible":
        upload = (
            "allowed. Every result row is approved and the publication policy preflight passes."
        )
    else:
        upload = (
            "allowed. The tree holds no result rows and no proof receipt "
            "(operational journal and reproducer files only)."
        )
    lines = [
        f"### Research outcome: {value['profile'] or 'unknown profile'}",
        "",
        "| Axis | State |",
        "| --- | --- |",
        f"| Computation | {status} (repetitions: {repetitions}) |",
        f"| Journal validity | {value['journal']} |",
        f"| Publication eligibility | {publication} |",
        "",
        f"Evidence upload: {upload}",
        "Operational record only; no scientific, security or privacy claim.",
    ]
    return "\n".join(lines) + "\n"


def append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(text)


# Reconcile v2 (metadata only). Step names are the reviewed workflow step names.
EXECUTE_PREFIX = "Execute "
UNNAMED_UPLOAD = "Run actions/upload-artifact@"
ANCHOR_STEPS = {
    "Initialize bounded manifest": "initial",
    "Validate operational journal separately": "journal",
    "Validate bounded public artifact tree": "public",
    "Gate on the public demo report; a missing report fails": "demo",
}
UPLOAD_STEPS = {
    "Upload initial journal": "initial",
    "Upload operational journal": "journal",
    "Upload outcome record": "outcome",
    "Upload evidence tree": "public",
    "Upload public demo report": "demo",
}
RECONCILE_LIMITATIONS = [
    "Metadata only: no run artifact was downloaded or executed.",
    "Never infer successful repetitions from a job or step conclusion.",
    "A cancelled job is never reported as success, even when every step succeeded.",
    "timed-out-inferred compares elapsed time with the producer workflow's timeout-minutes; "
    "confirmation needs check-run annotations (checks: read), which this job does not hold.",
    "A declared-unavailable job reports a placeholder that was not run, never a pass.",
    "Before outcome records, the public-tree gate code is only in the job log, not in metadata.",
]


def producer_timeouts(text: str) -> dict[str, int | None]:
    """Job key and ``name:`` to timeout-minutes; YAML is parsed as data only."""
    try:
        workflow = yaml.load(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as error:
        raise Invalid("producer-workflow-yaml") from error
    require(
        isinstance(workflow, dict) and isinstance(workflow.get("jobs"), dict),
        "producer-workflow-shape",
    )
    timeouts: dict[str, int | None] = {}
    for key, job in workflow["jobs"].items():
        require(isinstance(job, dict), "producer-workflow-shape")
        raw = job.get("timeout-minutes")
        minutes = int(raw) if isinstance(raw, str) and raw.isdigit() else None
        timeouts[key] = minutes
        if isinstance(job.get("name"), str) and "${{" not in job["name"]:
            timeouts[job["name"]] = minutes
    return timeouts


def job_timeout(name: Any, timeouts: dict[str, int | None]) -> int | None:
    if not isinstance(name, str):
        return None
    if name in timeouts:
        return timeouts[name]
    return timeouts.get(re.sub(r" \([^()]*\)$", "", name))


def elapsed_seconds(job: dict[str, Any]) -> int | None:
    try:
        start = datetime.fromisoformat(str(job["started_at"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(job["completed_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    return max(0, int((end - start).total_seconds()))


def termination(job: dict[str, Any], elapsed: int | None, timeout: int | None) -> str:
    if job.get("status") != "completed":
        return "in-progress"
    conclusion = job.get("conclusion")
    if conclusion == "cancelled":
        if elapsed is not None and timeout is not None and elapsed >= timeout * 60:
            return "timed-out-inferred"
        return "cancelled"
    if conclusion == "timed_out":
        return "timed-out-reported"
    if conclusion == "skipped":
        return "skipped"
    if conclusion in {"success", "failure", "neutral"}:
        return "completed"
    return "unknown"


def step_state(step: dict[str, Any] | None) -> str | None:
    if step is None:
        return None
    if step.get("status") != "completed":
        return "in-progress"
    conclusion = step.get("conclusion")
    return conclusion if isinstance(conclusion, str) and conclusion else "unknown"


def step_axes(steps: Any) -> dict[str, str]:
    """Derive the three axes from step metadata.

    Unnamed historic upload steps ("Run actions/upload-artifact@...") belong to
    the closest preceding validation step; named uploads map by name.
    """
    candidates = [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []
    ordered = sorted(candidates, key=lambda s: s["number"] if type(s.get("number")) is int else 0)
    checks: dict[str, dict[str, Any]] = {}
    uploads: dict[str, dict[str, Any]] = {}
    anchor = None
    for step in ordered:
        name = step.get("name")
        if not isinstance(name, str):
            continue
        if name in ANCHOR_STEPS:
            anchor = ANCHOR_STEPS[name]
            checks.setdefault(anchor, step)
        elif name.startswith(EXECUTE_PREFIX):
            anchor = "computation"
            checks.setdefault(anchor, step)
        elif name in UPLOAD_STEPS:
            uploads.setdefault(UPLOAD_STEPS[name], step)
        elif name.startswith(UNNAMED_UPLOAD) and anchor is not None:
            uploads.setdefault(anchor, step)
    work = step_state(checks.get("computation"))
    if work is None:
        computed = "not-in-metadata"
    elif work in {"success", "failure"}:
        computed = f"completed({work})"
    else:
        computed = work
    check, upload = step_state(checks.get("journal")), step_state(uploads.get("journal"))
    if check is None:
        retained = "not-in-metadata"
    elif "in-progress" in {check, upload}:
        retained = "in-progress"
    else:
        retained = "valid-retained" if check == upload == "success" else "missing"
    if "demo" in checks:
        gate, upload = step_state(checks["demo"]), step_state(uploads.get("demo"))
        if "in-progress" in {gate, upload}:
            published = "in-progress"
        elif gate == upload == "success":
            published = "projected-report-published"
        else:
            published = "projected-report-missing"
    elif "public" in checks:
        gate, upload = step_state(checks["public"]), step_state(uploads.get("public"))
        # New format: the code lives in the outcome record, but only an
        # outcome upload that succeeded proves the record was retained.
        record = step_state(uploads.get("outcome"))
        if "in-progress" in {gate, upload, record}:
            published = "in-progress"
        elif gate == "failure":
            if record == "success":
                published = "malformed (code in outcome record)"
            elif record is None:
                published = "gate-failed (code not in metadata)"
            else:
                published = "gate-failed (no outcome record)"
        elif gate != "success":
            published = f"gate-{gate}"
        elif upload == "success":
            published = "published"
        elif upload == "skipped":
            if record == "success":
                published = "withheld"
            elif record is None:
                published = "upload-skipped"
            else:
                published = "withheld (outcome record missing)"
        else:
            published = f"upload-{upload or 'not-in-metadata'}"
    else:
        published = "not-in-metadata"
    return {"computation": computed, "journal": retained, "publication": published}


RUN_FIELDS = (
    "id",
    "run_attempt",
    "head_sha",
    "name",
    "path",
    "event",
    "status",
    "conclusion",
)


def run_metadata(path: Path) -> dict[str, Any]:
    """Load the run-attempt JSON and keep only the fields reconcile reads.

    The full response carries free text (``head_commit.message``,
    ``display_title``) that reconcile never reads; the public string policy
    applies to the projection only, so a long commit message cannot abort it.
    """
    try:
        value = json.loads(bounded_file(path), object_pairs_hook=_pairs)
    except (ValueError, RecursionError, UnicodeError) as error:
        raise Invalid("invalid-json") from error
    require(isinstance(value, dict), "workflow-run-shape")
    projected = {key: value.get(key) for key in RUN_FIELDS}
    require(
        all(projected[key] is None or isinstance(projected[key], (str, int)) for key in RUN_FIELDS),
        "workflow-run-shape",
    )
    public_tree(projected)
    return projected


def reconcile_run(
    jobs: Any,
    run: Any,
    producer_workflow: str,
    expected_run_id: str,
    expected_attempt: str,
    expected_sha: str,
) -> dict[str, Any]:
    """Reconcile v2: metadata of one attempt, bound to the triggering run."""
    require(isinstance(jobs, dict) and isinstance(jobs.get("jobs"), list), "workflow-jobs-shape")
    require(isinstance(run, dict), "workflow-run-shape")
    require(
        expected_run_id.isdigit()
        and expected_attempt.isdigit()
        and re.fullmatch(r"[a-f0-9]{40}", expected_sha) is not None,
        "reconcile-expected-identity",
    )
    expected = (expected_run_id, expected_attempt, expected_sha)
    require(
        (str(run.get("id")), str(run.get("run_attempt")), run.get("head_sha")) == expected
        and all(
            isinstance(job, dict)
            and (str(job.get("run_id")), str(job.get("run_attempt")), job.get("head_sha"))
            == expected
            for job in jobs["jobs"]
        ),
        "reconcile-provenance-mismatch",
    )
    timeouts = producer_timeouts(producer_workflow)
    records = []
    for job in jobs["jobs"]:
        elapsed = elapsed_seconds(job)
        timeout = job_timeout(job.get("name"), timeouts)
        ended = termination(job, elapsed, timeout)
        conclusion = job.get("conclusion")
        axes = step_axes(job.get("steps"))
        if isinstance(job.get("name"), str) and job["name"].startswith(DECLARED_UNAVAILABLE_JOB):
            # Its Execute step succeeds when the placeholder was NOT run; never a computation.
            work = axes["computation"]
            axes["computation"] = (
                "unavailable-not-run"
                if work == "completed(success)"
                else "declared-unavailable-check-" + re.sub(r"[()]", "-", work).strip("-")
            )
        records.append(
            {
                "id": job["id"],
                "name": job.get("name"),
                "status": job.get("status"),
                "conclusion": job.get("conclusion"),
                "elapsed_seconds": elapsed,
                "timeout_minutes": timeout,
                "termination": ended,
                **axes,
                "reported_state": reported_state(
                    job.get("name"), conclusion if isinstance(conclusion, str) else ended
                ),
                "repetitions": "unknown-without-journal",
            }
        )
    by_termination: dict[str, int] = {}
    for record in records:
        by_termination[record["termination"]] = by_termination.get(record["termination"], 0) + 1
    value = {
        "version": 2,
        "provenance": {
            "producer": {
                "workflow": run.get("name"),
                "path": run.get("path"),
                "event": run.get("event"),
                "run_id": run.get("id"),
                "run_attempt": run.get("run_attempt"),
                "head_sha": run.get("head_sha"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
            },
            "reconciliation": {
                "revision": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                ).strip(),
                "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
                "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "local"),
            },
        },
        "jobs": records,
        "status": "inconclusive",
        "producer_outcome": {
            "run_status": run.get("status"),
            "run_conclusion": run.get("conclusion"),
            "jobs": len(records),
            "by_termination": dict(sorted(by_termination.items())),
            "failed_jobs": sorted(str(r["name"]) for r in records if r["conclusion"] == "failure"),
        },
        "limitations": list(RECONCILE_LIMITATIONS),
    }
    public_tree(value)
    return value


def reconcile_summary(value: dict[str, Any]) -> str:
    producer = value["provenance"]["producer"]
    reconciliation = value["provenance"]["reconciliation"]
    outcome = value["producer_outcome"]
    lines = [
        f"### Reconciliation: {producer['workflow']} run {producer['run_id']} "
        f"attempt {producer['run_attempt']}",
        "",
        f"Producer: `{producer['path']}` ({producer['event']}) at `{producer['head_sha']}`; "
        f"run status {producer['status']}, conclusion {producer['conclusion']}.",
        f"Reconciled at revision `{reconciliation['revision']}` "
        f"(run {reconciliation['run_id']}, attempt {reconciliation['run_attempt']}). "
        f"Status: {value['status']} (metadata only; repetitions unknown without a journal).",
        f"Failed producer jobs: {', '.join(outcome['failed_jobs']) or 'none'}.",
        "",
        "| Job | Termination | Reported state | Computation | Journal | Publication "
        "| Elapsed s | Timeout min |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for job in value["jobs"]:
        reported = (
            UNAVAILABLE_REPORT
            if job["reported_state"] == "unavailable-not-run-not-passed"
            else job["reported_state"]
        )
        name = str(job["name"]).replace("|", "\\|")
        lines.append(
            f"| {name} | {job['termination']} | {reported} | {job['computation']} "
            f"| {job['journal']} | {job['publication']} | {job['elapsed_seconds']} "
            f"| {job['timeout_minutes']} |"
        )
    lines += [""] + [f"- {item}" for item in value["limitations"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation",
        choices=[
            "init",
            "run",
            "proof",
            "reconcile",
            "verify-artifacts",
            "verify-journal",
            "verify-reproducer",
            "summary",
            "verify-demo-report",
            "multiprocess-demo",
            "declared-unavailable",
            "classify-artifacts",
        ],
    )
    parser.add_argument("profile", nargs="?", default="contract")
    parser.add_argument("--output", type=Path, default=Path("research/journal.json"))
    parser.add_argument("--jobs", type=Path)
    parser.add_argument("--run-exit", type=int)
    parser.add_argument("--outcome", type=Path, default=Path("research-outcome.json"))
    parser.add_argument("--run", type=Path)
    parser.add_argument("--producer-workflow", type=Path)
    parser.add_argument("--expected-run-id")
    parser.add_argument("--expected-attempt")
    parser.add_argument("--expected-sha")
    args = parser.parse_args()
    try:
        if args.operation == "verify-journal":
            journal(load(args.output))
        elif args.operation == "verify-reproducer":
            state, value = load(args.output), load(args.output.parent / "reproducer.json")
            verify_reproducer(state, value)
        elif args.operation == "verify-artifacts":
            artifact_tree(args.output.parent)
        elif args.operation == "classify-artifacts":
            outcome = classify(args.output.parent)
            write(args.outcome, outcome)
            append(os.environ.get("GITHUB_STEP_SUMMARY"), outcome_summary(outcome))
            append(
                os.environ.get("GITHUB_OUTPUT"),
                f"publication={outcome['publication']}\n"
                f"upload={'true' if outcome['upload'] else 'false'}\n",
            )
            print(
                f"research outcome: computation={outcome['computation']['status']} "
                f"journal={outcome['journal']} publication={outcome['publication']} "
                f"upload={'true' if outcome['upload'] else 'false'}"
            )
            if outcome["publication"].startswith(MALFORMED):
                print(
                    f"research gate failed: {outcome['publication'][len(MALFORMED) :]}",
                    file=sys.stderr,
                )
                return 1
        elif args.operation == "verify-demo-report":
            print(verify_demo_report(ROOT))
        elif args.operation == "multiprocess-demo":
            # The profile command (OS-31, #218): run the demo, write the public report.
            return 1 if run_multiprocess(ROOT) else 0
        elif args.operation == "summary":
            print(summary(args.output))
        elif args.operation == "init":
            initialize(args.profile, args.output)
        elif args.operation == "run":
            if not args.output.exists():
                initialize(args.profile, args.output)
            return run(args.profile, args.output)
        elif args.operation == "declared-unavailable":
            require(args.run_exit is not None, "run-exit-required")
            declared_unavailable(args.profile, args.run_exit, load(args.output))
            print(f"{args.profile}: {UNAVAILABLE_REPORT}")
        elif args.operation == "reconcile":
            require(
                None
                not in {
                    args.jobs,
                    args.run,
                    args.producer_workflow,
                    args.expected_run_id,
                    args.expected_attempt,
                    args.expected_sha,
                },
                "reconcile-inputs-required",
            )
            value = reconcile_run(
                load(args.jobs),
                run_metadata(args.run),
                bounded_file(args.producer_workflow).decode("utf-8"),
                args.expected_run_id,
                args.expected_attempt,
                args.expected_sha,
            )
            write(args.output, value)
            append(os.environ.get("GITHUB_STEP_SUMMARY"), reconcile_summary(value))
            print(f"reconciliation: {value['status']}; {len(value['jobs'])} jobs (metadata only)")
        else:
            command = proof_command()
            (ROOT / "research" / "proof-results.json").unlink(missing_ok=True)
            (ROOT / "research" / "proof-check.json").unlink(missing_ok=True)
            status, _ = execute(command, 600, 2)
            require(status == "completed", "real-proof-execution-failed")
            source = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip()
            receipt = load(ROOT / "research/proof-check.json")
            proof_receipt(receipt, source)
            if os.environ.get("GITHUB_RUN_ID"):
                results = load(ROOT / "research/proof-results.json")
                proof_results(results)
                require(
                    all(row["provenance"]["source_commit"] == source for row in results["results"]),
                    "stale-proof-results",
                )
            else:
                print("Local genuine proof executed; publication remains pending review.")
    except Invalid as error:
        # Name the bounded code (for example publication-review-pending) so a red
        # lane says why; codes are fixed identifiers, never record contents.
        print(f"research gate failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print(
            "research gate failed: unavailable backend, invalid record or execution",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
