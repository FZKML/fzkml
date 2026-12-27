"""CI-16/CI-17 (#111, #112): require the named native tests to have really run.

`cargo test` exits 0 when a test is renamed, deleted, filtered out or `#[ignore]`d.
This reads the saved cargo output and requires each named test to appear exactly
once with the result `ok`. A missing, ignored or failed test is an error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from .validate import ROOT, Invalid, load, require

CASES = "specifications/ci_assurance/native-cases-v1.json"
MAX_LOG = 16_000_000
RESULT = re.compile(r"^test (?P<name>[A-Za-z0-9_:]+) \.\.\. (?P<result>ok|FAILED|ignored)\b", re.M)
FAULTS = {
    "CI-16": {
        "duplicate-delivery",
        "service-restart",
        "timeout",
        "dropped-share",
        "reordered-messages",
        "abort-classification",
    },
    "CI-17": {"conflicting-heads", "simultaneous-nullifier-acceptance", "concurrent-release"},
}


def check(config: Any, log: str) -> dict[str, Any]:
    require(isinstance(config, dict) and config.get("schema_version") == "1.0.0", "native-cases")
    covered: dict[str, set[str]] = {}
    for case in config["cases"]:
        require(bool(case["tests"]), "native-case-without-tests")
        covered.setdefault(case["contract_id"], set()).add(case["fault"])
    require(covered == FAULTS, "native-fault-coverage")
    names = [name for case in config["cases"] for name in case["tests"]]
    require(len(set(names)) == len(names), "native-test-listed-twice")
    seen: dict[str, list[str]] = {}
    for match in RESULT.finditer(log):
        seen.setdefault(match["name"], []).append(match["result"])
    for name in names:
        results = seen.get(name, [])
        require(bool(results), f"native-test-not-run:{name}")
        require(results == ["ok"], f"native-test-not-ok:{name}")
    return {"cases": len(config["cases"]), "tests": len(names), "outcome": "successful"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, action="append", required=True)
    args = parser.parse_args(argv)
    try:
        text = ""
        for path in args.log:
            require(path.is_file() and path.stat().st_size <= MAX_LOG, "native-log-unavailable")
            text += path.read_text(encoding="utf-8", errors="replace") + "\n"
        print(json.dumps(check(load(ROOT / CASES), text), sort_keys=True))
    except Invalid as error:
        print(f"native cases rejected: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
