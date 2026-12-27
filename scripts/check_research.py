"""Check scientific metadata consistency; never promote evidence strength."""

import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def read(root: Path, path: str) -> Any:
    return json.loads((root / path).read_text(encoding="utf-8"))


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def unique(records: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    result = {r[key]: r for r in records}
    require(len(result) == len(records), "duplicate " + key)
    return result


def local_file(root: Path, relative: str) -> Path:
    path = root / relative
    require(
        not path.is_symlink() and path.resolve().is_relative_to(root.resolve()) and path.is_file(),
        "invalid local evidence path",
    )
    return path


def validate(root: Path = ROOT, ci_root: Path | None = None) -> dict[str, Any]:
    manuscript = read(root, "docs/research/manuscript.json")
    coverage = read(root, "docs/research/coverage.json")
    index = read(root, "docs/research/source-index.json")
    registry = read(root, "claims/registry.json")
    contexts = read(root, "docs/research/claim-context.json")["claims"]
    claims = unique(registry["claims"], "id")
    evidence = unique(registry["evidence"], "id")
    require(set(contexts) == set(claims), "claim context coverage differs")
    require(
        coverage["source_version"] == index["source_version"] == manuscript["source_version"],
        "source version mismatch",
    )
    require(
        manuscript["source_version"] == "text-" + manuscript["text_only_sha256"],
        "source digest/version mismatch",
    )
    require(
        bool(re.fullmatch(r"[a-f0-9]{64}", manuscript["text_only_sha256"])), "invalid text digest"
    )
    require(
        manuscript["observed_revision_id"] and manuscript["tab_id"],
        "missing manuscript revision/tab",
    )
    items = coverage["items"]
    for kind, count in (("chapter", 80), ("exercise", 48)):
        rows = [r for r in items if r["kind"] == kind]
        require(
            len(rows) == count and {r["number"] for r in rows} == set(range(1, count + 1)),
            "incomplete " + kind + " coverage",
        )
    require(len(items) == 128, "unexpected coverage item")
    mapped = set()
    for row in items:
        require(
            row["planned_issues"] and all(type(n) is int and n > 0 for n in row["planned_issues"]),
            "missing planned issue",
        )
        require(
            row["extraction_status"] in {"pending-extraction", "partial", "extracted"},
            "unknown extraction status",
        )
        require(
            row["source_location"]["tab_id"] == manuscript["tab_id"]
            and row["source_location"]["start_utf16"] < row["source_location"]["end_utf16"],
            "invalid source location",
        )
        require(set(row["claim_ids"]) <= claims.keys(), "dangling coverage claim")
        if row["extraction_status"] == "pending-extraction":
            require(not row["claim_ids"], "pending item has extracted claims")
        for cid in row["claim_ids"]:
            if row["kind"] == "chapter":
                require(
                    claims[cid]["source"]["chapter"] == row["number"],
                    "claim mapped to wrong chapter",
                )
            mapped.add(cid)
    require(mapped == claims.keys(), "unmapped registered claim")
    equations = unique(index["equations"], "id")
    require(
        len(equations) + len(index["non_chapter_equations"])
        == manuscript["native_equations"]["count"],
        "native equation count mismatch",
    )
    for eq in list(equations.values()) + index["non_chapter_equations"]:
        require(eq["start_utf16"] < eq["end_utf16"], "invalid equation range")
        if eq["source_review"] != "pending-source-review":
            require(
                eq["source_review"] == "equation-markup-inspected" and eq.get("inspection_record"),
                "native equation review requires an authorized inspected artifact",
            )
            inspection = read(root, eq["inspection_record"])
            require(
                eq["id"] in inspection["inspected_native_equation_ids"]
                and inspection["source_version"] == manuscript["source_version"]
                and inspection["export_sha256"]
                and not inspection["independent_review"],
                "source inspection identity mismatch; inspection is not theorem review",
            )
    for entry in evidence.values():
        local_file(root, entry["path"].split("::")[0])
    for cid, claim in claims.items():
        context = contexts[cid]
        require(
            re.fullmatch(r"FZK-[A-Z0-9]+-C\d{2}-[A-Z0-9]+-\d{3}", cid), "invalid stable claim ID"
        )
        require(
            cid.split("-")[1] == claim["source"]["edition"]
            and int(cid.split("-")[2][1:]) == claim["source"]["chapter"],
            "claim ID/source mismatch",
        )
        require(
            claim["source"]["version"] == context["source_version"] == manuscript["source_version"],
            "claim version mismatch",
        )
        for field in (
            "observer",
            "privacy_unit",
            "numerical_semantics",
            "required_validation",
            "implementation_status",
            "experiment_status",
        ):
            require(context[field], "missing scientific context: " + field)
        require(set(context["native_equation_ids"]) <= equations.keys(), "dangling source equation")
        require(
            context["source_location"]["heading_id"]
            == claim["source"]["section"].removeprefix("anchor."),
            "claim section/context mismatch",
        )
        require(
            context["specification"]
            in [evidence[e]["path"] for e in claim["evidence_ids"] if e in evidence],
            "unlinked specification",
        )
        require(set(claim["evidence_ids"]) <= evidence.keys(), "dangling claim evidence")
        require(
            claim["statement"] and claim["assumptions"] and claim["limitations"],
            "incomplete scoped claim",
        )
        if context["implementation_status"] == "unimplemented":
            require(
                claim["status"] not in {"implemented", "tested", "replicated"},
                "unimplemented claim promoted",
            )
        if context["experiment_status"] == "not-run":
            require(claim["status"] != "replicated", "unrun claim promoted")
        for attribute, expected in (
            ("formal_proof", "formal-proof"),
            ("independent_review", "independent-review"),
        ):
            for eid in claim[attribute]["artifact_ids"]:
                require(
                    eid in claim["evidence_ids"]
                    and eid in evidence
                    and evidence[eid]["kind"] == expected,
                    "wrong special evidence kind",
                )
        if claim["formal_proof"]["artifact_ids"]:
            require(
                context.get("formal_kernel") and context.get("formal_axioms") is not None,
                "formal artifact needs declared kernel/axioms",
            )
        if claim["status"] == "reviewed":
            require(claim["independent_review"]["artifact_ids"], "review status without review")

    matrix = read(root, "experiments/m0/capabilities.json")
    families = unique(matrix["families"], "family")
    require(len(families) == 12, "model family coverage gap")
    for family in families.values():
        require(set(family["assurance_modes"]) == set(matrix["modes"]), "assurance mode gap")
        require(
            set(family["assurance_modes"].values())
            <= {"planned", "implemented", "unsupported", "excluded"},
            "unknown capability status",
        )
        require(
            set(family["unproved_steps"])
            == {"preprocessing", "feature_extraction", "optimization", "randomness", "lineage"}
            and all(family["unproved_steps"].values()),
            "unproved-step coverage gap",
        )
    require(set(matrix["payload_types"]) == {"full-state", "delta"}, "payload type gap")
    release = read(root, "claims/first-release-v1.json")
    require(set(release["claims"]) <= claims.keys(), "dangling first-release claim")
    require(
        release["status"] == ("confirmed" if release["confirmation"] else "proposed"),
        "first-release set needs a recorded maintainer confirmation",
    )
    statement = local_file(root, "docs/assurance.md").read_text(encoding="utf-8")
    for claim_id, status in re.findall(
        r"\| `(FZK-[A-Z0-9-]+)` \| [a-z ]+ \| ([a-z-]+) \|", statement
    ):
        require(
            claim_id in claims and claims[claim_id]["status"] == status,
            "assurance statement differs from the claim registry",
        )
    for relative, digest in re.findall(r"\]\(\.\./(\S+?)\)[^|]*\| `([0-9a-f]{64})` \|", statement):
        require(
            hashlib.sha256(local_file(root, relative).read_bytes()).hexdigest() == digest,
            "assurance statement names another specification version",
        )
    for card in read(root, "experiments/m0/replication-cards.json")["cards"]:
        require(
            card["mode"] in {"reproduction", "replication", "adaptation"},
            "unknown replication mode",
        )
        require(
            set(card["population"])
            == {
                "source_sites",
                "training_clients",
                "held_out_sites",
                "virtual_clients",
                "physical_concurrent_participants",
            },
            "population ambiguity",
        )
        require(
            card["missing"] and card["resources"] and card["code_license"] and card["data_license"],
            "incomplete replication provenance",
        )
        require(
            card["execution_status"] == "not-run", "replication execution requires run artifacts"
        )
    obligations = read(root, "docs/research/security-obligations.json")["obligations"]
    unique(obligations, "id")
    for obligation in obligations:
        require(set(obligation["affected_claim_ids"]) <= claims.keys(), "dangling obligation claim")
        require(
            obligation["status"] == "open" and not obligation["review_artifact_ids"],
            "obligation closure requires independent review evidence",
        )

    cases = read(root, "experiments/m0/reporting-cases.json")
    require(
        {c["status"] for c in cases["cases"]}
        == {"successful", "failed", "not-run", "unsupported", "inconclusive"},
        "reporting outcome gap",
    )
    events = cases["accounting_example"]["events"]
    event_ids = unique(events, "cost_id")
    require(
        all(r["setup_cost_id"] in event_ids for r in cases["accounting_example"]["reuse"]),
        "dangling shared setup cost",
    )

    sys.path.insert(0, str(root / "scripts"))
    from research_fixtures import canonical_bytes, default_entities, generate, split

    payload = (root / "assets/public/synthetic-cross-silo-v1.json").read_bytes()
    require(payload == canonical_bytes(generate()), "fixture generation drift")
    parts = split(json.loads(payload)["records"], *default_entities())
    require(
        len(parts["train"]) == 32
        and len(parts["evaluation"]) == 16
        and len(parts["excluded"]) == 52,
        "fixture split count mismatch",
    )

    manifest_path = root / "docs/research/evidence-manifest.json"
    if manifest_path.exists():
        for artifact in read(root, "docs/research/evidence-manifest.json")["artifacts"]:
            path = local_file(root, artifact["path"])
            require(
                hashlib.sha256(path.read_bytes()).hexdigest() == artifact["sha256"],
                "research artifact checksum drift",
            )

    shared_schema = "not checked: CI-05 checkout not selected"
    if ci_root is None and (root / "schemas/claims-1.0.0.json").exists():
        sys.path.insert(0, str(root / "src"))
        from fzkml_ci.validate import validate_claims

        validate_claims(registry)
        shared_schema = "checked against CI-05 schema and semantic validator"
    if ci_root is not None:
        sys.path.insert(0, str(ci_root / "src"))
        from fzkml_ci.validate import schema

        schema(registry, "claims")
        shared_schema = "checked against CI-05 claims-1.0.0"

    return {
        "claims": len(claims),
        "chapters": 80,
        "exercises": 48,
        "source_equations_pending": sum(
            eq["source_review"] == "pending-source-review"
            for eq in list(equations.values()) + index["non_chapter_equations"]
        ),
        "by_status": dict(sorted(Counter(c["status"] for c in claims.values()).items())),
        "extraction": dict(sorted(Counter(r["extraction_status"] for r in items).items())),
        "unimplemented": sum(
            c["implementation_status"] == "unimplemented" for c in contexts.values()
        ),
        "untested": sum(
            not any(evidence[e]["kind"] in {"unit-test", "experiment"} for e in c["evidence_ids"])
            for c in claims.values()
        ),
        "scientific_experiments_not_run": sum(
            c["experiment_status"] == "not-run" for c in contexts.values()
        ),
        "contradicted": sum(c["status"] == "refuted" for c in claims.values()),
        "empirical_evidence": sum(e["kind"] == "experiment" for e in evidence.values()),
        "externally_reviewed": sum(
            bool(c["independent_review"]["artifact_ids"]) for c in claims.values()
        ),
        "formal_artifacts_with_declared_assumptions": sum(
            bool(c["formal_proof"]["artifact_ids"]) for c in claims.values()
        ),
        "shared_schema": shared_schema,
    }


# Primary inputs whose content the coverage report is bound to (OS-22, #210).
REPORT_INPUTS = (
    "docs/research/manuscript.json",
    "docs/research/coverage.json",
    "docs/research/source-index.json",
    "docs/research/claim-context.json",
    "claims/registry.json",
)
REPORT_PATH = "docs/research/coverage-report.md"
REVISION_LINE = re.compile(r"Input revision: `([a-f0-9]{40}|uncommitted)`\.")
DATE_LINE = re.compile(r"Generated on: (\d{4}-\d{2}-\d{2})\.")


def input_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for relative in REPORT_INPUTS:
        data = local_file(root, relative).read_bytes()
        digest.update(relative.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n")
    return "sha256:" + digest.hexdigest()


def input_revision(root: Path) -> str:
    """Last commit touching the report inputs, if their content is committed."""
    try:
        commit = subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--", *REPORT_INPUTS],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = subprocess.run(
            ["git", "diff", "--quiet", "HEAD", "--", *REPORT_INPUTS],
            cwd=root,
            stderr=subprocess.DEVNULL,
        ).returncode
    except (OSError, subprocess.CalledProcessError):
        return "uncommitted"
    return commit if re.fullmatch(r"[a-f0-9]{40}", commit) and dirty == 0 else "uncommitted"


def report(summary: dict[str, Any], digest: str, revision: str, generated: str) -> str:
    lines = [
        "# Research coverage at the current specification/reference snapshot",
        "",
        "Generated by `scripts/check_research.py --write-report`. This is metadata",
        "coverage, not scientific verification. No training/proof benchmark has run.",
        "",
        f"Input digest: `{digest}`.",
        f"Input revision: `{revision}`.",
        f"Generated on: {generated}.",
        "",
        "The input digest covers " + ", ".join(f"`{p}`" for p in REPORT_INPUTS) + ".",
        "`scripts/check_research.py --check-report` regenerates this file in memory and",
        "fails when any count or the input digest differs. The revision and date are",
        "informational: history rewrites and merges change commit IDs, not content.",
        "",
        "| Category | Count |",
        "| --- | --- |",
    ]
    for key in (
        "claims",
        "chapters",
        "exercises",
        "source_equations_pending",
        "unimplemented",
        "untested",
        "scientific_experiments_not_run",
        "contradicted",
        "empirical_evidence",
        "externally_reviewed",
        "formal_artifacts_with_declared_assumptions",
    ):
        lines.append(f"| {key.replace('_', ' ')} | {summary[key]} |")
    lines += [
        "",
        "Claim statuses: " + json.dumps(summary["by_status"], sort_keys=True) + ".",
        "Extraction states: " + json.dumps(summary["extraction"], sort_keys=True) + ".",
        "",
        "Pending extraction includes every unextracted exercise and chapter. Partial",
        "extraction identifies selected claims only. Native equations without an explicit",
        "inspection record remain pending-source-review. Required independent reviews are",
        "obligations; source inspection and reference unit tests do not discharge them.",
        "Formal artifacts, if later supplied, retain their axioms",
        "and checked scope; no all-book-proven status is generated.",
        "",
    ]
    return "\n".join(lines)


def check_report(root: Path, summary: dict[str, Any]) -> None:
    """Regenerate in memory and compare; only revision/date lines may differ in value."""
    path = local_file(root, REPORT_PATH)
    actual = path.read_text(encoding="utf-8")
    # Name the drifted counts first: they are what a reader would act on.
    rows = dict(re.findall(r"^\| ([a-z][a-z ]+) \| (\d+) \|$", actual, flags=re.M))
    counts = re.findall(r"^\| ([a-z][a-z ]+) \| (\d+) \|$", report(summary, "", "", ""), flags=re.M)
    drift = [
        f"{label}: report {rows.get(label, 'missing')}, generator {value}"
        for label, value in counts
        if rows.get(label) != value
    ]
    require(not drift, "coverage report counts drifted (" + "; ".join(drift) + ")")
    revision = REVISION_LINE.search(actual)
    generated = DATE_LINE.search(actual)
    if revision is None:
        raise ValueError("coverage report does not name its input revision")
    if generated is None:
        raise ValueError("coverage report does not state its generation date")
    expected = report(summary, input_digest(root), revision[1], generated[1])
    if actual == expected:
        return
    actual_lines, expected_lines = actual.splitlines(), expected.splitlines()
    for current, wanted in zip(actual_lines, expected_lines, strict=False):
        if current != wanted:
            label = current.strip("| ").split(" |")[0] if current.startswith("|") else current
            raise ValueError(
                "coverage report drifted from generator at "
                + repr(label)
                + "; expected "
                + repr(wanted)
                + "; run scripts/check_research.py --write-report"
            )
    raise ValueError("coverage report drifted from generator (length differs)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--ci-root", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write-report", action="store_true")
    mode.add_argument("--check-report", action="store_true")
    args = parser.parse_args()
    try:
        summary = validate(args.root, args.ci_root)
        if args.write_report:
            (args.root / REPORT_PATH).write_text(
                report(
                    summary,
                    input_digest(args.root),
                    input_revision(args.root),
                    datetime.date.today().isoformat(),
                )
            )
        elif args.check_report:
            check_report(args.root, summary)
        print(json.dumps(summary, sort_keys=True))
    except (ValueError, KeyError, OSError) as error:
        print("research check failed: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
