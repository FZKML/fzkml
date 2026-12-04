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


def inspect(
    root: Path, revision: str, gates: list[dict[str, str]], observations: list[dict[str, Any]]
) -> dict[str, Any]:
    if (
        not re.fullmatch(r"[0-9a-f]{40}", revision)
        or git(root, "cat-file", "-e", f"{revision}^{{commit}}").returncode
    ):
        raise Invalid("pinned-commit-required")
    rows = []
    for gate in gates:
        source = git(root, "cat-file", "-t", f"{revision}:{gate['implementation']}")
        workflow = git(root, "show", f"{revision}:{gate['workflow']}")
        invocation = False
        if workflow.returncode == 0:
            definition = yaml.load(workflow.stdout, Loader=yaml.BaseLoader)
            job = definition.get("jobs", {}).get(gate["job"], {})
            invocation = any(
                step.get("name") == gate["step"] and step.get("run") == gate["command"]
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
                "job_conclusion": item["job_conclusion"],
                "step_conclusion": item["step_conclusion"],
                "url": (
                    f"https://github.com/FZKML/fzkml/actions/runs/{item['run_id']}"
                    f"/job/{item['job_id']}"
                ),
            }
            for item in observations
            if item["workflow"] == gate["workflow"]
            and item["job"] == gate["job"]
            and item["step"] == gate["step"]
        ]
        exact = [
            receipt
            for receipt in receipts
            if receipt["source_commit"] == receipt["checkout_commit"] == revision
            and receipt["event"] == "push"
            and receipt["head_branch"] == "main"
        ]
        passed = any(
            receipt["job_conclusion"] == receipt["step_conclusion"] == "success"
            for receipt in exact
        )
        execution = (
            "successful"
            if passed
            else "unsuccessful"
            if exact
            else "mismatched"
            if receipts
            else "unavailable"
        )
        rows.append(
            {
                **gate,
                "implementation_present": present,
                "invocation_present": invocation,
                "execution": execution if present and invocation else "unverified",
                "observations": receipts,
            }
        )
    return {
        "version": 1,
        "inspected_default_commit": revision,
        "gates": rows,
        "limitations": [
            "Observations are supplied metadata. Verify their links against the public run.",
            "A pull-request merge checkout is a different revision.",
            "Workflow execution and branch protection are separate.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--revision", required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--observations", type=Path)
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
        result = inspect(args.repository, args.revision, gates, observations)
    except (Invalid, OSError, KeyError, TypeError, AttributeError, yaml.YAMLError) as error:
        parser.exit(1, f"gate reachability input rejected ({type(error).__name__})\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
