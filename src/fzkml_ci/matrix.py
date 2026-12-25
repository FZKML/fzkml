"""CI-20 (#115): bind, revalidate and execute a reviewed CPU experiment matrix.

The planner in `specifications/ci_assurance/planner.py` expands a matrix and checks
its quotas. This module is its only consumer. It

* takes approvals from the *committed* `ci/matrix-approvals-v1.json` of a source commit
  that is in the default branch's history, so a working-tree or pull-request edit
  approves nothing;
* writes a plan bound to the matrix, that commit and the plan's own digest;
* derives the plan again before the first attempt and refuses any difference;
* runs a fixed worker under per-attempt and total budgets, and records every planned
  attempt, including failed, timed-out, cancelled and never-started ones.

The synthetic matrix needs no approval: it only runs the reference contracts' own
public fixtures. Every other matrix needs a maintainer approval; none exists. GPU
work is refused by the planner. A successful run is an engineering result.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import resource
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import Any

from specifications.ci_assurance.parameters import check_parameters
from specifications.ci_assurance.planner import matrix_digest, plan_matrix, validate_plan
from specifications.ci_assurance.rounds import ACTIONS, replay

from .research import write
from .validate import ROOT, Invalid, load, load_bytes, require

CONTRACTS = ROOT / "specifications/ci_assurance"
MATRIX = CONTRACTS / "matrix-v1.json"
REVIEW = CONTRACTS / "matrix-review-v1.json"
INPUTS = (CONTRACTS / "dataset-v1.json", CONTRACTS / "software-v1.json")
APPROVALS = "ci/matrix-approvals-v1.json"
DEFAULT_REF = "origin/main"
APPROVAL_FIELDS = {"matrix_digest", "reviewer", "date", "scope", "evidence_url"}
PLAN_FIELDS = {"version", "mode", "source_commit", "approval", "plan", "plan_digest"}
FINAL = frozenset({"completed", "failed", "timed-out", "cancelled", "budget-exhausted"})
LIMITATIONS = [
    "Engineering control on public synthetic fixtures; not a benchmark or scientific result.",
    "An approval is a record merged to the default branch; it does not prove who reviewed it.",
    "Limits apply per process (address space, CPU time, file size); no container isolation.",
]


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=30)
    require(result.returncode == 0, "matrix-git-metadata-unavailable")
    return result.stdout.strip()


def digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def clean_head() -> str:
    require(not git("status", "--porcelain", "--untracked-files=no"), "matrix-source-dirty")
    return git("rev-parse", "HEAD")


def approval(matrix: str, commit: str, default_ref: str = DEFAULT_REF) -> dict[str, Any]:
    """The approval of this exact matrix committed at `commit` on the default branch."""
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, default_ref], cwd=ROOT, capture_output=True
    )
    require(ancestor.returncode == 0, "matrix-source-not-on-default-branch")
    record = load_bytes(git("show", f"{commit}:{APPROVALS}").encode())
    require(
        isinstance(record, dict)
        and set(record) == {"version", "approvals"}
        and record["version"] == 1
        and isinstance(record["approvals"], list),
        "matrix-approvals-shape",
    )
    for row in record["approvals"]:
        require(
            isinstance(row, dict)
            and set(row) == APPROVAL_FIELDS
            and all(isinstance(v, str) and v.strip() for v in row.values())
            and re.fullmatch(r"[0-9a-f]{64}", row["matrix_digest"]) is not None
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"]) is not None
            and row["evidence_url"].startswith("https://github.com/FZKML/fzkml/"),
            "matrix-approval-fields",
        )
    rows = [row for row in record["approvals"] if row["matrix_digest"] == matrix]
    require(len(rows) == 1, "matrix-human-approval-missing")
    return dict(rows[0])


def authorize(config: dict[str, Any], commit: str) -> tuple[str, dict[str, Any] | None]:
    matrix = matrix_digest(config)
    if matrix in load(REVIEW)["synthetic_digests"]:
        return "synthetic-test-only", None
    return "approved", approval(matrix, commit)


def build_plan(config: dict[str, Any]) -> dict[str, Any]:
    commit = clean_head()
    mode, record = authorize(config, commit)
    plan = plan_matrix(config, frozenset({matrix_digest(config)}), *INPUTS)
    body = {
        "version": 1,
        "mode": mode,
        "source_commit": commit,
        "approval": record,
        "plan": plan,
    }
    return {**body, "plan_digest": digest(body)}


def revalidate(config: dict[str, Any], bound: Any) -> None:
    """Consumer-side check: derive everything again; trust nothing in the plan file."""
    require(isinstance(bound, dict) and set(bound) == PLAN_FIELDS, "matrix-plan-fields")
    body = {k: v for k, v in bound.items() if k != "plan_digest"}
    require(bound["plan_digest"] == digest(body), "matrix-plan-digest")
    require(bound["source_commit"] == clean_head(), "matrix-plan-source-drift")
    mode, record = authorize(config, bound["source_commit"])
    require((bound["mode"], bound["approval"]) == (mode, record), "matrix-plan-authorization")
    validate_plan(config, frozenset({matrix_digest(config)}), *INPUTS, bound["plan"])


def limits(resources: dict[str, Any]) -> Callable[[], None]:
    def apply() -> None:
        memory = resources["ram_mib"] * 1024 * 1024
        disk = resources["disk_mib"] * 1024 * 1024
        cpu = resources["timeout_seconds"] * resources["cpus"]
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        resource.setrlimit(resource.RLIMIT_FSIZE, (disk, disk))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))

    return apply


def worker_command(row: dict[str, str]) -> list[str]:
    arguments = [part for name in sorted(row) for part in (f"--{name}", row[name])]
    return [sys.executable, "-m", "fzkml_ci.matrix", "worker", *arguments]


def attempt(command: list[str], timeout: float, resources: dict[str, Any]) -> str:
    # Output is discarded: only bounded codes are recorded. A kill includes descendants.
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=dict(os.environ, PYTHONPATH=f"{ROOT}{os.pathsep}{ROOT / 'src'}"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        preexec_fn=limits(resources),
    )
    try:
        return "completed" if process.wait(timeout=timeout) == 0 else "failed"
    except subprocess.TimeoutExpired:
        return "timed-out"
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def execute(
    config: dict[str, Any],
    bound: dict[str, Any],
    output: Path,
    command: Callable[[dict[str, str]], list[str]] = worker_command,
) -> dict[str, Any]:
    """Run every job at most `attempts` times; keep each attempt, whatever its result."""
    revalidate(config, bound)
    require(not output.exists(), "matrix-journal-exists")
    state: dict[str, Any] = {
        "version": 1,
        "plan_digest": bound["plan_digest"],
        "source_commit": bound["source_commit"],
        "outcome": "running",
        "jobs": [
            {
                "row": row,
                "attempts": [
                    {"index": i, "status": "not-started", "seconds": None}
                    for i in range(config["attempts"])
                ],
            }
            for row in bound["plan"]["rows"]
        ],
        "limitations": LIMITATIONS,
    }
    write(output, state)
    budget = float(config["quotas"]["serial_seconds"])
    begin = time.monotonic()

    def cancel(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, cancel)
    current: dict[str, Any] | None = None
    stopped: str | None = None
    try:
        for job in state["jobs"]:
            for current in job["attempts"]:
                remaining = budget - (time.monotonic() - begin)
                if remaining <= 0:
                    stopped = "budget-exhausted"
                    break
                current["status"] = "running"
                write(output, state)
                start = time.monotonic()
                timeout = min(float(config["resources"]["timeout_seconds"]), remaining)
                current["status"] = attempt(command(job["row"]), timeout, config["resources"])
                current["seconds"] = round(time.monotonic() - start, 3)
                write(output, state)
                if current["status"] == "completed":
                    break
            if stopped:
                break
    except KeyboardInterrupt:
        stopped = "cancelled"
        if current is not None and current["status"] == "running":
            current["status"] = "cancelled"
    finally:
        signal.signal(signal.SIGTERM, previous)
    for job in state["jobs"]:
        done = any(a["status"] == "completed" for a in job["attempts"])
        for item in job["attempts"]:
            if item["status"] == "not-started":
                item["status"] = "not-needed" if done else stopped or "failed"
    state["outcome"] = stopped or (
        "successful" if all(job_completed(job) for job in state["jobs"]) else "failed"
    )
    write(output, state)
    return state


def job_completed(job: dict[str, Any]) -> bool:
    return any(a["status"] == "completed" for a in job["attempts"])


def check_run(config: dict[str, Any], bound: dict[str, Any], state: Any) -> dict[str, int]:
    """Accept a journal only if every planned job is present and completed."""
    revalidate(config, bound)
    require(
        isinstance(state, dict)
        and state.get("version") == 1
        and state.get("plan_digest") == bound["plan_digest"]
        and state.get("source_commit") == bound["source_commit"],
        "matrix-run-plan-binding",
    )
    require([job["row"] for job in state["jobs"]] == bound["plan"]["rows"], "matrix-run-jobs")
    counts = dict.fromkeys(sorted(FINAL | {"not-needed"}), 0)
    for job in state["jobs"]:
        statuses = [a["status"] for a in job["attempts"]]
        require(
            [a["index"] for a in job["attempts"]] == list(range(config["attempts"])),
            "matrix-run-attempts",
        )
        require(set(statuses) <= set(counts), "matrix-run-incomplete")
        last = statuses.index("completed") if "completed" in statuses else len(statuses)
        require(
            set(statuses[:last]) <= {"failed", "timed-out", "cancelled", "budget-exhausted"}
            and set(statuses[last + 1 :]) <= {"not-needed"},
            "matrix-run-attempt-order",
        )
        for status in statuses:
            counts[status] += 1
    require(all(job_completed(job) for job in state["jobs"]), "matrix-run-not-successful")
    require(state["outcome"] == "successful", "matrix-run-not-successful")
    return {"jobs": len(state["jobs"]), **counts}


def worker(profile: str, seed: str) -> int:
    """One synthetic cell: exact parameter check and 16 seeded fault schedules."""
    parameters = load(CONTRACTS / "fixtures-v1.json")["parameters"]
    if profile == "replace":
        parameters.update(
            adjacency="replace-fixed-slot", sensitivity=2, releases=parameters["releases"][:1]
        )
    check_parameters(parameters, CONTRACTS / "dp-geometric-v1.md")
    generator = random.Random(f"{profile}:{seed}")
    for _ in range(16):
        # `replay` compares the reference model with the lock-based authority at each event.
        state = replay([list(generator.choice(ACTIONS)) for _ in range(64)])
        require(state.releases <= 1 and state.charged <= 1, "matrix-worker-invariant")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "execute", "check"):
        item = sub.add_parser(name)
        item.add_argument("--matrix", type=Path, default=MATRIX)
        item.add_argument("--plan", type=Path, required=True)
        if name != "plan":
            item.add_argument("--journal", type=Path, required=True)
    item = sub.add_parser("worker")
    item.add_argument("--profile", choices=["add-remove", "replace"], required=True)
    item.add_argument("--seed", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "worker":
            return worker(args.profile, args.seed)
        config = load(args.matrix)
        if args.command == "plan":
            bound = build_plan(config)
            write(args.plan, bound)
            print(json.dumps({"mode": bound["mode"], **bound["plan"]["totals"]}, sort_keys=True))
            return 0
        bound = load(args.plan)
        if args.command == "execute":
            state = execute(config, bound, args.journal)
            print(json.dumps({"outcome": state["outcome"]}))
            return 0 if state["outcome"] == "successful" else 1
        print(json.dumps(check_run(config, bound, load(args.journal)), sort_keys=True))
        return 0
    except Invalid as error:
        print(f"matrix rejected: {error}", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        # Planner and schema errors can embed input text; keep the diagnostic bounded.
        print("matrix rejected: matrix-input-or-plan-invalid", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
