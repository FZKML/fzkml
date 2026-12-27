"""Inspect a pinned Git tree and optional, separately collected Actions observations."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from .validate import Invalid, load


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


EXECUTION_VALUES = (
    "successful",
    "failed",
    "cancelled",
    "skipped",
    "waiting",
    "pending",
    "mismatched",
    "unavailable",
    "unverified",
    "not-on-default-branch",
)


def mismatch(item: dict[str, Any], revision: str, events: list[str]) -> list[str]:
    """Name every reason a receipt is not an execution of the pinned default revision."""
    reasons = []
    if item["source_commit"] != revision:
        reasons.append("source-commit-differs")
    if item["checkout_commit"] != item["source_commit"]:
        reasons.append("synthetic-merge-checkout")
    if item["event"] not in events:
        reasons.append("event-not-accepted")
    if item["head_branch"] != "main":
        reasons.append("not-default-branch")
    return reasons


def step_name(step: dict[str, Any]) -> str:
    """The name Actions shows: the declared one, else ``Run`` and the first command line."""
    if step.get("name"):
        return str(step["name"])
    return "Run " + str(step.get("run", "")).split("\n", 1)[0]


def outcome(receipt: dict[str, Any]) -> str:
    if receipt["job_status"] != "completed" or receipt["job_conclusion"] is None:
        return "waiting"
    if receipt["job_conclusion"] == receipt["step_conclusion"] == "success":
        return "successful"
    if "cancelled" in (receipt["job_conclusion"], receipt["step_conclusion"]):
        return "cancelled"
    if receipt["step_conclusion"] == "skipped" or receipt["job_conclusion"] == "skipped":
        return "skipped"
    return "failed"


def inspect(
    root: Path,
    revision: str,
    gates: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    default_ref: str | None = None,
) -> dict[str, Any]:
    if (
        not re.fullmatch(r"[0-9a-f]{40}", revision)
        or git(root, "cat-file", "-e", f"{revision}^{{commit}}").returncode
    ):
        raise Invalid("pinned-commit-required")
    on_default: bool | None = None
    if default_ref is not None:
        if git(root, "rev-parse", "--verify", "--quiet", f"{default_ref}^{{commit}}").returncode:
            raise Invalid("default-ref-missing")
        on_default = git(root, "merge-base", "--is-ancestor", revision, default_ref).returncode == 0
    rows = []
    for gate in gates:
        events = list(gate.get("events", ["push"]))
        if not events or any(not isinstance(event, str) for event in events):
            raise Invalid("gate-events-invalid")
        # A step may have been renamed: receipts and older trees keep the name they ran under.
        steps = [gate["step"], *gate.get("earlier_steps", [])]
        if any(not isinstance(name, str) or not name for name in steps):
            raise Invalid("gate-steps-invalid")
        source = git(root, "cat-file", "-t", f"{revision}:{gate['implementation']}")
        workflow = git(root, "show", f"{revision}:{gate['workflow']}")
        invocation = False
        if workflow.returncode == 0:
            definition = yaml.load(workflow.stdout, Loader=yaml.BaseLoader)
            job = definition.get("jobs", {}).get(gate["job"], {})
            invocation = any(
                step_name(step) in steps and step.get("run") == gate["command"]
                for step in job.get("steps", [])
            )
        present = source.stdout.strip() == "blob"
        receipts = [
            {
                "source_commit": item["source_commit"],
                "checkout_commit": item["checkout_commit"],
                "event": item["event"],
                "head_branch": item["head_branch"],
                "run_id": item["run_id"],
                "run_attempt": item["run_attempt"],
                "job_id": item["job_id"],
                "job_status": item.get("job_status", "completed"),
                "job_conclusion": item["job_conclusion"],
                "step_conclusion": item["step_conclusion"],
                "mismatch": mismatch(item, revision, events),
                "url": (
                    f"https://github.com/FZKML/fzkml/actions/runs/{item['run_id']}"
                    f"/job/{item['job_id']}"
                ),
            }
            for item in observations
            if item["workflow"] == gate["workflow"]
            and item["job"] == gate["job"]
            and item["step"] in steps
        ]
        exact = [receipt for receipt in receipts if not receipt["mismatch"]]
        if any(outcome(receipt) == "successful" for receipt in exact):
            execution = "successful"
        elif exact:
            latest = max(exact, key=lambda receipt: (receipt["run_id"], receipt["run_attempt"]))
            execution = outcome(latest)
        elif receipts:
            execution = "mismatched"
        elif "schedule" in events:
            execution = "pending"
        else:
            execution = "unavailable"
        if on_default is False:
            execution = "not-on-default-branch"
        elif not (present and invocation):
            execution = "unverified"
        rows.append(
            {
                **gate,
                "events": events,
                "implementation_present": present,
                "invocation_present": invocation,
                "execution": execution,
                "observations": receipts,
            }
        )
    return {
        "version": 1,
        "inspected_default_commit": revision,
        "default_ref": default_ref,
        "revision_on_default_branch": on_default,
        "gates": rows,
        "limitations": [
            "Observations are supplied metadata. Verify their links against the public run.",
            "A pull-request merge checkout is a different revision.",
            "Workflow execution and branch protection are separate.",
            "A scheduled gate with no receipt for this revision is pending, not passed.",
            "A successful job shows that the step ran and exited zero on one hosted runner. "
            "It is not evidence for a scientific, security or privacy claim.",
        ]
        + (
            []
            if default_ref is not None
            else ["No default ref was given, so reachability from main was not checked."]
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--revision", required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--observations", type=Path)
    parser.add_argument(
        "--default-ref", help="Ref whose history must contain --revision, e.g. origin/main"
    )
    args = parser.parse_args()
    try:
        gates = load(args.inventory)
        observations = load(args.observations) if args.observations else []
        if not isinstance(gates, list) or not isinstance(observations, list):
            raise Invalid("inventory-and-observations-must-be-arrays")
        for item in observations:
            if any(
                type(item[key]) is not int or item[key] < 1
                for key in ("run_id", "job_id", "run_attempt")
            ):
                raise Invalid("invalid-actions-identifiers")
            if item.get("job_status", "completed") not in (
                "queued",
                "in_progress",
                "waiting",
                "completed",
            ):
                raise Invalid("invalid-job-status")
        result = inspect(args.repository, args.revision, gates, observations, args.default_ref)
    except (Invalid, OSError, KeyError, TypeError, AttributeError, yaml.YAMLError) as error:
        parser.exit(1, f"gate reachability input rejected ({type(error).__name__})\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
