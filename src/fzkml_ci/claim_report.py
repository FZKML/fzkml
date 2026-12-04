"""FZK-R070 metadata adapter over CI-25 rows; never a manuscript export."""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import json
import re
import subprocess
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from jsonschema import Draft202012Validator

from .evidence_gates import claim_portal, render_portal
from .validate import ROOT, load, public_tree, require, validate_claims

SNAPSHOT = "1a8192fb1552ae4e124ef305841e81f540079d43"
RECEIPT = "ci/claim-report-receipt-v1.json"
MAIN_RECEIPT = "ci/claim-report-main-receipt-v1.json"
OUTPUT = ROOT / "docs/claim-evidence-v1"
INPUTS = [
    "claims/registry.json",
    "claims/traceability-v1.json",
    "claims/source-map-v1.json",
    "docs/research/claim-context.json",
    "docs/research/coverage.json",
    "docs/research/evidence-manifest.json",
    "experiments/m0/reporting-cases.json",
    "experiments/m0/replication-cards.json",
    "specs/ci/evidence-run-v1.schema.json",
]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=512)
def blob(commit: str, path: str) -> bytes:
    require(bool(re.fullmatch("[a-f0-9]{40}", commit)), "immutable-commit-required")
    require(
        bool(re.fullmatch("[A-Za-z0-9_. /-]+", path))
        and not Path(path).is_absolute()
        and ".." not in Path(path).parts
        and not set(Path(path).parts) & {"private", "restricted", ".git"},
        "public-artifact-path",
    )
    mode = subprocess.check_output(
        ["git", "ls-tree", commit, "--", path], cwd=ROOT, stderr=subprocess.DEVNULL
    )
    require(mode.startswith(b"100644 blob ") or mode.startswith(b"100755 blob "), "not-public-blob")
    data = subprocess.check_output(
        ["git", "show", commit + ":" + path], cwd=ROOT, stderr=subprocess.DEVNULL
    )
    require(len(data) <= 1_000_000, "artifact-bound")
    return data


def read(path: str) -> Any:
    return json.loads(blob(SNAPSHOT, path))


def resolve(path: str, digest: str, commit: str) -> dict[str, Any]:
    file, _, symbol = path.partition("::")
    result: dict[str, Any] = {
        "path": path,
        "pinned_commit": commit,
        "expected_sha256": digest,
        "observed_sha256": None,
        "availability": "unavailable",
        "url": None,
    }
    try:
        data = blob(commit, file)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return result
    result["observed_sha256"] = sha(data)
    if sha(data) != digest:
        result["availability"] = "digest-mismatch"
        return result
    line = None
    if symbol:
        if not re.fullmatch("test_[A-Za-z0-9_]+", symbol):
            result["availability"] = "unavailable-symbol"
            return result
        tree = ast.parse(data)
        methods = [
            node
            for cls in tree.body
            if isinstance(cls, ast.ClassDef)
            and any(ast.unparse(base).endswith("TestCase") for base in cls.bases)
            for node in cls.body
            if isinstance(node, ast.FunctionDef) and node.name == symbol
        ]
        if len(methods) != 1:
            result["availability"] = "unavailable-symbol"
            return result
        line = methods[0].lineno
    result["availability"] = "available"
    result["url"] = f"https://github.com/FZKML/fzkml/blob/{commit}/{quote(file, safe='/')}" + (
        f"#L{line}" if line else ""
    )
    return result


def receipt_check(entry: dict[str, Any]) -> dict[str, Any]:
    execution = entry.get("execution")
    if not execution:
        return {"status": "not-run", "job_url": None, "actual_checkout_commit": None}
    receipt = load(ROOT / RECEIPT)
    path, _, symbol = entry["path"].partition("::")
    matched = (
        execution["outcome"] == "successful"
        and execution["run_url"] == receipt["run_url"]
        and execution["source_commit"] == entry["source_commit"] == receipt["head_commit"]
        and receipt["status"] == "completed"
        and receipt["conclusion"] == "success"
        and path == receipt["artifact_path"]
        and symbol in receipt["successful_named_tests"]
        and entry["sha256"] == receipt["artifact_sha256"]
    )
    actual = resolve(entry["path"], entry["sha256"], receipt["actual_checkout_commit"])
    provenance = receipt["data_provenance"]
    verified = (
        matched
        and actual["availability"] == "available"
        and provenance["checkout"] == receipt["actual_checkout_commit"]
        and provenance["path"] == path
        and provenance["sha256"] == entry["sha256"]
    )
    return {
        "status": "verified-historical-test" if verified else "unverified-receipt",
        "job_url": receipt["job_url"] if matched else None,
        "actual_checkout_commit": receipt["actual_checkout_commit"] if matched else None,
        "configuration": receipt["configuration"] if verified else None,
        "data_provenance": provenance if verified else None,
    }


def main_reference(entry: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any] | None:
    """Attach only a named test that ran with the same reference bytes on pinned main."""
    path, _, name = entry["path"].partition("::")
    artifact = receipt["test_artifact"]
    implementation = receipt["named_tests"].get(name)
    commit = receipt["checkout_commit"]
    if not (
        receipt["version"] == 1
        and commit == receipt["source_commit"]
        and receipt["event"] == "push"
        and receipt["head_branch"] == "main"
        and receipt["job_conclusion"] == receipt["step_conclusion"] == "success"
        and receipt["workflow"]
        == receipt["workflow_artifact"]["path"]
        == ".github/workflows/cpu.yml"
        and receipt["job"] == "validate"
        and receipt["step"] == "Run ./scripts/validate"
        and artifact["path"] == path
        and artifact["sha256"] == entry["sha256"]
        and implementation
    ):
        return None
    test = resolve(entry["path"], entry["sha256"], commit)
    source = resolve(implementation["path"], implementation["sha256"], commit)
    historical = resolve(implementation["path"], implementation["sha256"], entry["source_commit"])
    pins = [
        resolve(receipt[key]["path"], receipt[key]["sha256"], commit)
        for key in ("workflow_artifact", "command_artifact")
    ]
    if not all(ref["availability"] == "available" for ref in [test, source, historical, *pins]):
        return None
    workflow = blob(commit, receipt["workflow"])
    command = blob(commit, "scripts/validate")
    if not (
        b"needs: [validate, proof, conformance, registry]" in workflow
        and b"run: ./scripts/validate" in workflow
        and b"-p test_transcript_privacy.py -v" in command
        and receipt["required_within_cpu_workflow"] is True
        and receipt["required_by_branch_protection"] is False
    ):
        return None
    return {
        "checkout_commit": commit,
        "test": test,
        "implementation": source,
        "job_url": (
            f"https://github.com/FZKML/fzkml/actions/runs/{receipt['run_id']}"
            f"/job/{receipt['job_id']}"
        ),
        "job_outcome": "successful",
        "required_within_cpu_workflow": True,
        "required_by_branch_protection": False,
    }


def claim_assurance(row: dict[str, Any]) -> dict[str, Any]:
    evidence = row["evidence"]
    checked_main = [item["main_reference"] for item in evidence if item.get("main_reference")]
    observed = any(
        (item.get("receipt_check") or {}).get("status") == "verified-historical-test"
        for item in evidence
    )
    attached = (
        "verified-execution"
        if observed
        else "public-reference-available"
        if any(item["availability"] == "available" for item in evidence)
        else "unavailable"
    )
    return {
        "implementation": row["implementation_status"],
        "main_integration": "verified-reference" if checked_main else "unverified",
        "main_actions": checked_main,
        "attached_evidence": attached,
        "independent_review": row["independent_review"]["status"],
        "scientific_publication": "pending-authorization",
    }


def rows(trace: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    registry = read("claims/registry.json")
    validate_claims(registry)
    manifest = trace if trace is not None else read("claims/traceability-v1.json")
    portal = claim_portal(registry, manifest, read("claims/source-map-v1.json"))
    claims = {c["id"]: c for c in registry["claims"]}
    contexts = read("docs/research/claim-context.json")["claims"]
    attestations = {e["evidence_id"]: e for e in manifest["evidence"]}
    main_receipt = load(ROOT / MAIN_RECEIPT)
    for row in portal:
        claim, context = claims[row["id"]], contexts[row["id"]]
        # Existing registry statements are already public, but this preview is metadata only.
        row["statement"] = "Claim text omitted from this metadata preview; see public registry."
        row["scope"] = claim["scope"]
        row["implementation_status"] = context["implementation_status"]
        row["experiment_status"] = context["experiment_status"]
        row["independent_review"] = {
            "status": "pending"
            if not claim["independent_review"]["artifact_ids"]
            else "attestation-required",
            "scope": claim["independent_review"]["scope"],
            "artifact_ids": claim["independent_review"]["artifact_ids"],
        }
        row["tested_commits"] = []
        enriched = []
        for item in row["evidence"]:
            eid = item["id"]
            if eid not in attestations:
                enriched.append(
                    dict(
                        item,
                        execution_status="unavailable",
                        tested_commit=None,
                        artifact_ref=None,
                        receipt_check=None,
                    )
                )
                continue
            entry = attestations[eid]
            commit = entry["source_commit"] if entry["source_commit"] else SNAPSHOT
            reference = resolve(entry["path"], entry["sha256"], commit)
            item.update(
                availability=reference["availability"],
                artifact_ref=reference,
                execution_status=entry["execution"]["outcome"] if entry["execution"] else "not-run",
                receipt_check=receipt_check(entry),
            )
            if entry["execution"] and entry["source_commit"]:
                row["tested_commits"].append(entry["source_commit"])
            if item["receipt_check"]["status"] == "verified-historical-test":
                item["main_reference"] = main_reference(entry, main_receipt)
            enriched.append(item)
        row["tested_commits"] = sorted(set(row["tested_commits"]))
        row["evidence"] = enriched
        row["assurance"] = claim_assurance(row)
    return portal


def portal_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Project supplemental metadata onto the unchanged closed CI-25 row schema."""
    document = read("specs/ci/evidence-run-v1.schema.json")
    definition = {"$defs": document["$defs"], "$ref": "#/$defs/claim"}
    validator = Draft202012Validator(definition)
    fields = document["$defs"]["claim"]["required"]
    projected = [{key: row[key] for key in fields} for row in report["claims"]]
    require(all(validator.is_valid(row) for row in projected), "CI25-row-compatibility")
    return projected


def generator() -> dict[str, str]:
    path = "src/fzkml_ci/claim_report.py"
    commit = subprocess.check_output(
        ["git", "log", "-1", "--format=%H", "--", path], cwd=ROOT, text=True
    ).strip()
    if commit and blob(commit, path) != (ROOT / path).read_bytes():
        commit = ""
    return {
        "path": path,
        "sha256": sha((ROOT / path).read_bytes()),
        "commit": commit or "uncommitted",
    }


def snapshot_distance(revision: str) -> int | None:
    """Commits between the pinned input snapshot and ``revision``; None if not a descendant."""
    if not re.fullmatch("[a-f0-9]{40}", revision):
        return None
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", SNAPSHOT, revision],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ancestor.returncode != 0:
        return None
    return int(
        subprocess.check_output(
            ["git", "rev-list", "--count", f"{SNAPSHOT}..{revision}"], cwd=ROOT, text=True
        ).strip()
    )


def distance_text(behind: int | None, reference: str) -> str:
    if behind is None:
        return (
            f"Input snapshot `{SNAPSHOT[:12]}` is not an ancestor of {reference}; "
            "distance unknown (history rewritten, shallow or uncommitted)."
        )
    return f"Input snapshot `{SNAPSHOT[:12]}` is {behind} commits behind {reference}."


def build() -> dict[str, Any]:
    claims = rows()
    pending = [
        r["id"]
        for r in claims
        if not any(
            e.get("execution_status") == "successful"
            and e["availability"] == "available"
            and e.get("receipt_check", {}).get("status") == "verified-historical-test"
            for e in r["evidence"]
        )
    ]
    report = {
        "version": "claim-evidence-report-1.0.0",
        "report_snapshot_commit": SNAPSHOT,
        "generator": generator(),
        # The snapshot stays pinned deliberately; its age is stated, not hidden (OS-22).
        "snapshot_commits_behind_generator": None,
        "metadata_only": True,
        "private_manuscript_included": False,
        "canonical_book_modified": False,
        "portal_interface": "CI-25 claim_portal/render_portal v1",
        "input_artifacts": [
            {
                "path": p,
                "sha256": sha(blob(SNAPSHOT, p)),
                "url": f"https://github.com/FZKML/fzkml/blob/{SNAPSHOT}/{p}",
            }
            for p in INPUTS
        ],
        "claims": claims,
        "status_counts": dict(sorted(Counter(r["status"] for r in claims).items())),
        "awaiting_execution_evidence": pending,
        "awaiting_independent_review": [
            r["id"] for r in claims if r["independent_review"]["status"] == "pending"
        ],
        "experiments_not_run": [r["id"] for r in claims if r["experiment_status"] == "not-run"],
        "coverage": [
            {k: r[k] for k in ["kind", "number", "claim_ids", "source_review", "extraction_status"]}
            for r in read("docs/research/coverage.json")["items"]
        ],
        "metadata_manifest_checks": [
            resolve(r["path"], r["sha256"], SNAPSHOT)
            for r in read("docs/research/evidence-manifest.json")["artifacts"]
        ],
        "replication_cards": [
            {k: r[k] for k in ["id", "execution_status", "mode", "missing"]}
            for r in read("experiments/m0/replication-cards.json")["cards"]
        ],
        "fictional_reporting_cases": read("experiments/m0/reporting-cases.json")["cases"],
        "receipt_observation": load(ROOT / RECEIPT),
        "main_observation": load(ROOT / MAIN_RECEIPT),
        "limitations": [
            "Historical public metadata snapshot, not the latest private manuscript.",
            "Authored status, actual execution outcome and artifact availability are separate.",
            "Five analytic unit tests provide no formal, security, DP or independent review.",
            "Reporting cases are fictional display fixtures, not scientific experiments.",
            "Private manuscript text/URLs and unapproved measurements are excluded.",
        ],
    }
    report["snapshot_commits_behind_generator"] = snapshot_distance(report["generator"]["commit"])
    public_tree(report)
    return report


def validate(report: dict[str, Any]) -> None:
    public_tree(report)
    portal_rows(report)
    require(report == build(), "report-omission-promotion-or-reference-drift")
    require(len(report["claims"]) == 23 and len(report["coverage"]) == 128, "report-coverage")
    for kind, total in [("chapter", 80), ("exercise", 48)]:
        require(
            {r["number"] for r in report["coverage"] if r["kind"] == kind}
            == set(range(1, total + 1)),
            "book-coverage",
        )
    require("docs.google.com" not in json.dumps(report), "private-manuscript-url")


def markdown(report: dict[str, Any]) -> str:
    def clean(s: Any) -> str:
        return html.escape(str(s)).replace("|", "\\|").replace("\n", " ")

    lines = [
        "# Claim evidence metadata preview",
        "",
        f"Input snapshot: `{SNAPSHOT}`. Generator: `{report['generator']['commit']}`.",
        distance_text(
            report["snapshot_commits_behind_generator"],
            f"generator commit `{report['generator']['commit'][:12]}`",
        ),
        "Historical metadata only; authored status is not a new execution or independent review.",
        "Private manuscript text and URLs are excluded. No canonical book is edited.",
        "",
        "| Claim | Status / experiment | Tested commit | Evidence / reference | Scope | Review |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["claims"]:
        evidence = []
        for entry in row["evidence"]:
            ref = entry.get("artifact_ref")
            label = entry["id"]
            link = f"[{label}]({ref['url']})" if ref and ref["url"] else label
            receipt = entry.get("receipt_check")
            if receipt and receipt["status"] == "verified-historical-test":
                link += f" ([hosted job]({receipt['job_url']}))"
            evidence.append(f"{link}: {entry['execution_status']} / {entry['availability']}")
        lines.append(
            "| "
            + " | ".join(
                [
                    row["id"],
                    clean(row["status"] + " / " + row["experiment_status"]),
                    ", ".join(row["tested_commits"]) or "none recorded",
                    "<br>".join(evidence),
                    clean(row["scope"]),
                    row["independent_review"]["status"],
                ]
            )
            + " |"
        )
    lines += [
        "",
        "## Assurance by claim",
        "",
        "| Claim | Implementation | On main | Main Actions | Attached evidence |"
        " Review | Publication |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["claims"]:
        state = row["assurance"]
        action = next(iter(state["main_actions"]), None)
        job = f"[passed]({action['job_url']})" if action else "unverified"
        lines.append(
            f"| {row['id']} | {state['implementation']} | {state['main_integration']} | "
            f"{job} | {state['attached_evidence']} | {state['independent_review']} | "
            f"{state['scientific_publication']} |"
        )
    lines += ["", "## Awaiting execution evidence", ""] + [
        "- " + x for x in report["awaiting_execution_evidence"]
    ]
    lines += ["", "## Awaiting independent review", ""] + [
        "- " + x for x in report["awaiting_independent_review"]
    ]
    lines += ["", "## Manifest reference checks", ""]
    lines += [
        f"- {r['path']}: {r['availability']} at `{r['pinned_commit']}`."
        for r in report["metadata_manifest_checks"]
    ]
    lines += ["", "## Unrun replication cards", ""] + [
        f"- {r['id']}: {r['execution_status']}; {r['missing']}" for r in report["replication_cards"]
    ]
    lines += [
        "",
        "## Complete book item coverage (metadata only)",
        "",
        "| Item | Claims | Extraction / source review |",
        "| --- | --- | --- |",
    ]
    lines += [
        f"| {r['kind']} {r['number']} | {', '.join(r['claim_ids']) or 'none extracted'} | "
        f"{r['extraction_status']} / {r['source_review']} |"
        for r in report["coverage"]
    ]
    lines += ["", "## Limitations", ""] + ["- " + s for s in report["limitations"]]
    return "\n".join(lines) + "\n"


def preview(report: dict[str, Any]) -> str:
    # Keep CI-25's row renderer unchanged. Add readable scoped/pinned links above it.
    base = render_portal(portal_rows(report), SNAPSHOT, [])
    receipt = report["receipt_observation"]
    config = receipt["configuration"]
    table = [
        "<p>Historical evidence preview using CI-25. Experiments remain explicitly unrun.</p>",
        "<p>Recorded analytic and synthetic tests ran in "
        f'<a href="{html.escape(receipt["job_url"])}">CPU validation</a> '
        f"on {html.escape(config['runner_image'])} image "
        f"{html.escape(config['runner_image_revision'])} "
        f"with Python {html.escape(config['python'])}. See report.json for the "
        "tested checkout, input provenance and reproduction command.</p>",
        "<table><caption>Claim evidence</caption><tr><th>Claim</th><th>Status / experiment</th>"
        "<th>Tested commit</th><th>Evidence</th><th>Scope</th><th>Assurance status</th></tr>",
    ]
    for r in report["claims"]:
        links = []
        for e in r["evidence"]:
            ref = e.get("artifact_ref")
            label = html.escape(e["id"] + ": " + e["execution_status"] + " / " + e["availability"])
            links.append(
                f'<a href="{html.escape(ref["url"], quote=True)}">{label}</a>'
                if ref and ref["url"]
                else label
            )
        state = r["assurance"]
        action = next(iter(state["main_actions"]), None)
        job = (
            f'<a href="{html.escape(action["job_url"], quote=True)}">main job passed</a>'
            if action
            else "main Actions unverified"
        )
        cells = [
            html.escape(r["id"]),
            html.escape(r["status"] + " / " + r["experiment_status"]),
            html.escape(", ".join(r["tested_commits"]) or "none recorded"),
            "<br>".join(links),
            html.escape(r["scope"]),
            "<br>".join(
                [
                    "Implementation " + html.escape(state["implementation"]),
                    "On main " + html.escape(state["main_integration"]),
                    job,
                    "Attached evidence " + html.escape(state["attached_evidence"]),
                    "Independent review " + html.escape(state["independent_review"]),
                    "Publication " + html.escape(state["scientific_publication"]),
                ]
            ),
        ]
        table.append("<tr>" + "".join("<td>" + c + "</td>" for c in cells) + "</tr>")
    table.append(
        '</table><p>See the <a href="../EVIDENCE-INTEGRITY-STATUS.md">issue evidence matrix</a> '
        "for source, reproduction and unavailable results.</p>"
    )
    return base.replace(
        "<h2>Synthetic gate outcomes</h2>",
        "\n".join(table)
        + "<h2>Synthetic gate outcomes (none executed by this metadata report)</h2>",
    )


def generate(output: Path, check: bool = False) -> None:
    report = build()
    validate(report)
    contents = {
        "report.json": json.dumps(report, sort_keys=True, indent=2) + "\n",
        "report.md": markdown(report),
        "portal.html": preview(report),
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, text in contents.items():
        path = output / name
        require(not path.is_symlink(), "report-output-symlink")
        if check:
            require(path.read_text() == text, "noncanonical-claim-report")
        else:
            path.write_text(text)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    # The checkout moves with every commit, so this line is printed, not written to report.md.
    print(distance_text(snapshot_distance(head), f"the checkout `{head[:12]}`"))
    print(
        f"Claim report:23 claims; {len(report['awaiting_execution_evidence'])} await execution; "
        f"{len(report['awaiting_independent_review'])} awaiting independent review."
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generate(args.output, args.check)


if __name__ == "__main__":
    main()
