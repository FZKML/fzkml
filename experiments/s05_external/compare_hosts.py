"""Compare full matched-arms records from two or more different machines (#106).

It generates no measurement. It refuses records that do not describe the same work.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from experiments.s05_matched_arms.run import analyze, load  # noqa: E402

SAME_WORK = ("version", "plan_sha256", "source_head", "source_files")


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def compare(records: list[dict[str, Any]]) -> dict[str, Any]:
    require(len(records) >= 2, "two-hosts-required")
    plan, config = load()
    hosts = []
    for record in records:
        require(record["profile"] == "planned", "partial-run")
        require(not record["source_dirty"], "dirty-source")
        again = analyze(plan, config, plan["seeds"], plan["rounds"], record["native"])
        require(json.loads(json.dumps(again)) == record["analysis"], "altered-analysis")
        environment = record["environment"]
        hosts.append(tuple(environment[k] for k in ("cpu", "logical_cpus", "os")))
    first = records[0]
    for key in SAME_WORK:
        require(all(r[key] == first[key] for r in records), f"unmatched-{key}")
    require(len(set(hosts)) == len(hosts), "same-host-description")

    rows = []
    for seeds in zip(*(r["analysis"]["seeds"] for r in records), strict=True):
        require(all(s["models"] == seeds[0]["models"] for s in seeds), "models-differ")
        times = [s["seconds_to_certified_useful"] for s in seeds]
        reached = all(t is not None for t in times)
        rows.append(
            {
                "seed": seeds[0]["seed"],
                "seconds_to_certified_useful": times,
                "censored_at_seconds": [s["censored_at_seconds"] for s in seeds],
                "ratio_to_first_host": [t / times[0] for t in times] if reached else None,
            }
        )
    ratios = [r["ratio_to_first_host"] for r in rows if r["ratio_to_first_host"]]
    return {
        "version": "s05-host-comparison-1",
        "approved": False,
        "source_head": first["source_head"],
        "hosts": [
            {
                "environment": r["environment"],
                "certified_useful": r["analysis"]["seconds_to_certified_useful"],
                "prove_seconds": r["analysis"]["prove_seconds"],
                "incomplete_round_seconds_lost": r["analysis"]["missing_client"]["seconds_lost"],
            }
            for r in records
        ],
        "seeds": rows,
        "seeds_without_a_ratio": len(rows) - len(ratios),
        "median_ratio_to_first_host": [
            statistics.median(column) for column in zip(*ratios, strict=True)
        ],
        "limits": [
            "Host descriptions come from the records and do not prove separate machines.",
            "All roles ran on one machine at a time. No round crossed a network.",
            "Three simulated clients per host.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, nargs="+")
    options = parser.parse_args()
    print(json.dumps(compare([json.loads(p.read_bytes()) for p in options.records]), indent=1))


if __name__ == "__main__":
    main()
