"""Check the map from each privacy assumption to its enforcement in the pilot-a1 runtime.

The map is `specs/privacy/assumption-map-pilot-a1-v1.json`. This module checks that every
assumption of the four privacy records is mapped, that each cited line, test and profile value
exists, and that a missing feature is still missing. It reads source text: it does not run the
cited tests, and a passing check is neither a review nor a privacy guarantee.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

from . import pilot_dp_gate as gate

ROOT = Path(__file__).resolve().parents[2]
MAP_PATH = ROOT / "specs/privacy/assumption-map-pilot-a1-v1.json"
TOPICS = (
    "privacy-unit",
    "adjacency",
    "input-sensitivity",
    "entropy",
    "noise-distribution",
    "finite-arithmetic",
    "selective-abort",
    "recipient-collusion",
    "sampling",
    "cohort-membership",
    "repeated-disclosures",
    "composition-budget",
    "transcript-accounting",
)
VERIFIED, DECLARED, UNSUPPORTED, REVIEW = (
    "verified-by-code",
    "declared-by-configuration",
    "unsupported",
    "awaiting-review",
)
Read = Callable[[str], str]


@cache
def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def load() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    return value


def obligations(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for topic in document["topics"] for row in topic["obligations"]]


def resolve(value: Any, pointer: str) -> Any:
    for part in pointer.strip("/").split("/"):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


@cache
def runtime_source(text: str) -> str:
    """A source file without comment lines and without an inline Rust test module."""
    text = re.split(r"#\[cfg\(test\)\]\n\s*mod \w+ \{", text, maxsplit=1)[0]
    return re.sub(r"(?m)^\s*(?://|#(?!\[)).*$", "", text)


def rust_test(text: str, name: str) -> str | None:
    """Body of the Rust test function `name`, up to the next test attribute."""
    before, found, after = text.partition(f"fn {name}()")
    attributes = before.rpartition("}")[2]
    if not found or "#[test]" not in attributes:
        return None
    return after.split("#[test]", 1)[0]


def runtime_files() -> list[str]:
    return sorted(str(path.relative_to(ROOT)) for path in ROOT.glob("crates/*/src/**/*.rs"))


def record_pointers(document: dict[str, Any], source: Read = read) -> set[str]:
    """One pointer for every entry of the record parts that state assumptions."""
    found = set()
    for name, parts in document["record_parts"].items():
        record = json.loads(source(document["records"][name]))
        for part in parts:
            value = resolve(record, part)
            if isinstance(value, str):
                found.add(f"{name}:{part}")
            else:
                keys = range(len(value)) if isinstance(value, list) else value
                found |= {f"{name}:{part}/{key}" for key in keys}
    return found


def _evidence_problems(row: dict[str, Any], source: Read, sources: dict[str, str]) -> list[str]:
    problems = []
    status = row["status"]
    kinds = {
        VERIFIED: {"runtime", "tests"},
        DECLARED: {"config"},
        UNSUPPORTED: {"gap", "owner"},
        REVIEW: {"gap", "owner"},
    }
    if status not in kinds:
        return ["unknown-status"]
    allowed = kinds[status] | {VERIFIED: {"absent"}, UNSUPPORTED: {"absent", "contradicts"}}.get(
        status, set()
    )
    fields = {k for k in row if k not in ("id", "statement", "status", "covers")}
    if not kinds[status] <= {k for k in fields if row[k]}:
        problems.append("evidence-missing")
    if fields - allowed:
        problems.append("evidence-of-another-status")
    for key in ("runtime", "contradicts"):
        for item in row.get(key, ()):
            if "tests" in Path(item["file"]).name:
                problems.append("runtime-evidence-is-a-test")
            elif item["contains"] not in runtime_source(source(item["file"])):
                problems.append(f"{key}-line-not-found")
    for item in row.get("tests", ()):
        body = rust_test(source(item["file"]), item["name"])
        if body is None:
            problems.append("test-not-found")
        elif item["asserts"] not in body:
            problems.append("test-does-not-assert-it")
    for item in row.get("config", ()):
        try:
            value = resolve(json.loads(source(item["file"])), item["pointer"])
        except (KeyError, IndexError):
            value = None
        if type(value) is not type(item["value"]) or value != item["value"]:
            problems.append("profile-value-differs")
    if "absent" in row and any(re.search(row["absent"], text) for text in sources.values()):
        problems.append("feature-now-present")
    return problems


def problems(document: dict[str, Any], source: Read = read) -> list[str]:
    """Every way in which the map disagrees with the records, the source or the profile."""
    found = []
    if tuple(topic["topic"] for topic in document["topics"]) != TOPICS:
        found.append("topics-differ")
    rows = obligations(document)
    ids = [row["id"] for row in rows]
    if len(set(ids)) != len(ids):
        found.append("duplicate-obligation")
    covered = [pointer for row in rows for pointer in row["covers"]]
    covered += document["not_an_assumption"]
    expected = record_pointers(document, source)
    found += [f"assumption-not-mapped: {p}" for p in sorted(expected - set(covered))]
    found += [f"assumption-unknown: {p}" for p in sorted(set(covered) - expected)]
    if len(set(covered)) != len(covered):
        found.append("assumption-mapped-twice")
    sources = {path: runtime_source(source(path)) for path in runtime_files()}
    for row in rows:
        found += [f"{row['id']}: {code}" for code in _evidence_problems(row, source, sources)]
    return found


def open_obligations(document: dict[str, Any]) -> list[str]:
    """Obligations that keep DP mode unsupported."""
    return [r["id"] for r in obligations(document) if r["status"] in (UNSUPPORTED, REVIEW)]


def require_dp_unsupported(document: dict[str, Any], profile: dict[str, Any]) -> None:
    """Refuse a profile that admits DP while an obligation is open."""
    still_open = open_obligations(document)
    if still_open and profile["privacy"]["DP"] != "unsupported":
        raise ValueError("dp-mode-with-open-obligations: " + ",".join(still_open))


def check() -> dict[str, Any]:
    document = load()
    found = problems(document)
    if found:
        raise ValueError("; ".join(found))
    profile = gate.profile_record()
    require_dp_unsupported(document, profile)
    verdict = gate.evaluate(gate.dp_config(Fraction(4), 2), profile)
    if verdict["outcome"] != "rejected":
        raise ValueError("dp-gate-accepts-the-pilot")
    counts = {
        status: sum(row["status"] == status for row in obligations(document))
        for status in (VERIFIED, DECLARED, UNSUPPORTED, REVIEW)
    }
    return {"map": document["version"], "dp_mode": "unsupported", "obligations": counts}


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
