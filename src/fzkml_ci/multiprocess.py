"""Gate for the multi-process round's `demo-report.json` (OS-31, #218).

The scheduled job fails when the round fails or times out, when the report is
missing, or when any seeded verifier mutation is accepted. A green job shows the
round ran on one runner; it is not a security or privacy finding.

The report shape below is the contract this gate checks. `scripts/demo-multiprocess`
(OS-13, #201) writes its own internal report, which carries the weighted sum, receipt
size and coordinator view. `run_multiprocess` (#235) runs the demo in an ignored work
directory and projects that internal report into this public shape. Nothing private
is copied, and neither the internal report nor the receipt is ever uploaded.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

from .validate import ROOT, Invalid, load, public_tree, require

REPORT = Path("research/demo-a1/demo-report.json")
# The demo's own output (receipts, keys, ledger, internal report). Ignored by git and
# never uploaded.
WORK = Path(".tools/multiprocess-ci")
# The demo binds Unix sockets under WORK; the longest is this one. Linux limits a
# socket path to 107 bytes (sun_path is 108 with the terminating NUL), so a checkout
# path longer than about 50 bytes made every role "unavailable" (#43).
LONGEST_SOCKET = Path("other-ledger/run/recipient-3.sock")
SOCKET_PATH_MAX = 107
# In-process references for each synthetic round (weighted sum, denominator), the
# values `fzkml-aggregate-demo` and `aggregation/chain_tests.rs` use.
REFERENCES = [(36, 4), (40, 4)]
# The CI round runs the two-round chain (OS-29, #217): both releases and the chain check.
ROUNDS = 2
# The five OS-29 chain mutations produced by fzkml-run demo. A missing or duplicated
# result must not stand in for another seeded check in the retained report.
CHAIN_MUTATIONS = frozenset(
    {
        "chain:round2_with_stale_parent",
        "chain:reordered_receipts",
        "chain:receipt2_without_certificate1",
        "chain:receipt2_linking_other_ledger_certificate",
        "chain:released_model_outside_next_context_range",
    }
)
FIELDS = {
    "version",
    "profile",
    "source_sha",
    "status",
    "rounds",
    "mutations",
    "processes",
    "limitations",
}
# Never in an uploaded report: these belong to the coordinator view or the recipients.
PRIVATE = re.compile(r"receipt|envelope|share|packet|weighted_sum|witness|secret", re.IGNORECASE)


def keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys(v)}
    return set()


def check_demo_report(value: Any) -> str:
    """Return the report status; raise Invalid unless the gate may pass."""
    public_tree(value)
    require(isinstance(value, dict) and set(value) == FIELDS, "demo-report-fields")
    require(
        value["version"] == 1
        and value["profile"] == "pilot-a1"
        and re.fullmatch(r"[a-f0-9]{40}", str(value["source_sha"])) is not None,
        "demo-report-identity",
    )
    leaked = sorted(k for k in keys(value) if PRIVATE.search(k))
    require(not leaked, "demo-report-contains-private-field: " + ", ".join(leaked))
    rounds = value["rounds"]
    require(isinstance(rounds, list) and bool(rounds), "demo-report-rounds-missing")
    statuses = {r["status"] for r in rounds}
    require(statuses <= {"released", "aborted", "failed", "timed-out"}, "demo-report-round-status")
    if "timed-out" in statuses:
        require(value["status"] == "timed-out", "timed-out-round-not-recorded-as-timed-out")
    require(value["status"] in {"completed", "failed", "timed-out"}, "demo-report-status")
    require(value["status"] != "timed-out", "multiprocess-round-timed-out")
    require(
        value["status"] == "completed" and statuses == {"released"}, "multiprocess-round-failed"
    )
    require(all(r["oracle_match"] is True for r in rounds), "multiprocess-round-oracle-mismatch")
    mutations = value["mutations"]
    require(isinstance(mutations, list) and bool(mutations), "verifier-mutations-missing")
    for mutation in mutations:
        require(
            mutation["verdict"] == "rejected" and mutation["exit_code"] == 3,
            "verifier-mutation-accepted: " + str(mutation.get("name")),
        )
    for process in value["processes"]:
        require(
            {"role", "wall_seconds", "peak_rss_bytes", "socket_bytes"} <= set(process),
            "demo-report-process-costs",
        )
    return str(value["status"])


def checked_out_sha(root: Path) -> str:
    """The commit the job checked out: GITHUB_SHA on a hosted runner, else HEAD."""
    hosted = os.environ.get("GITHUB_SHA", "")
    if re.fullmatch(r"[a-f0-9]{40}", hosted):
        return hosted
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def verify_demo_report(root: Path, expected_sha: str | None = None) -> str:
    """Gate the lane's public report and return one evidence line for the job log.

    Beyond `check_demo_report`, the lane must have run the configured number of rounds
    and, with more than one, the chain mutations (OS-29, #217), and the report must
    name the commit the job checked out. The returned line keeps the round evidence in
    the job log after the 7-day artifact expires.
    """
    path = root / REPORT
    # A missing report fails the job; it is never treated as skipped.
    require(path.is_file() and not path.is_symlink(), "demo-report-missing")
    value = load(path)
    status = check_demo_report(value)
    require(len(value["rounds"]) == ROUNDS, "demo-report-round-count")
    chain = [m["name"] for m in value["mutations"] if str(m["name"]).startswith("chain:")]
    require(
        ROUNDS == 1 or (len(chain) == len(CHAIN_MUTATIONS) and set(chain) == CHAIN_MUTATIONS),
        "chain-mutations-missing",
    )
    expected = expected_sha if expected_sha is not None else checked_out_sha(root)
    require(value["source_sha"] == expected, "demo-report-source-sha-differs")
    models = ",".join(str(r["model"]) for r in value["rounds"])
    rejected = sum(m["verdict"] == "rejected" for m in value["mutations"])
    return (
        f"{status} source_sha={value['source_sha']} rounds={len(value['rounds'])} "
        f"models={models} mutations_rejected={rejected}/{len(value['mutations'])} "
        f"chain_mutations={len(chain)}"
    )


def oracle(weighted_sum: int, denominator: int, index: int) -> int | None:
    """Exact model for one round: round half to even, as `round_even` in the core.

    Returns None when the round's inputs are not the declared synthetic reference.
    """
    if index >= len(REFERENCES) or (weighted_sum, denominator) != REFERENCES[index]:
        return None
    return round(Fraction(weighted_sum, denominator))


def project(internal: Any, source_sha: str) -> dict[str, Any]:
    """Project the internal `fzkml-run demo` report into the public gate report.

    Each round's model is checked against this module's own exact oracle, not the
    demo's self-reported `oracle_match`. With two rounds, the chain verification and its
    broken-chain mutations (OS-29, #217) are gated as well.
    """
    require(isinstance(internal, dict), "internal-report-shape")
    released_all = internal.get("outcome") == "released"
    rounds_in = internal.get("rounds") or [internal]
    rounds = []
    for index, item in enumerate(rounds_in):
        released = released_all and item.get("model") is not None
        expected = (
            oracle(int(item["weighted_sum"]), int(item["denominator"]), index) if released else None
        )
        rounds.append(
            {
                "round": index,
                "status": "released" if released else "failed",
                "model": item.get("model"),
                "oracle_match": released and expected is not None and expected == item["model"],
            }
        )

    def verdict(m: Any, prefix: str = "") -> dict[str, Any]:
        return {
            "name": prefix + str(m["name"]),
            "exit_code": m.get("exit"),
            "verdict": "rejected" if m.get("exit") == 3 else "accepted",
            "code": m.get("code"),
        }

    mutations = [verdict(m) for m in internal.get("mutations", [])]
    chain = internal.get("chain")
    chain_ok = True
    if len(rounds_in) > 1:
        chain_ok = isinstance(chain, dict) and chain.get("verifier_exit") == 0
        mutations += [verdict(m, "chain:") for m in (chain or {}).get("mutations", [])]
    processes = [
        {
            "role": str(p["role"]),
            "wall_seconds": p.get("wall_seconds"),
            "peak_rss_bytes": int(p.get("peak_rss_kb") or 0) * 1024,
            "socket_bytes": int(p.get("socket_bytes_sent") or 0)
            + int(p.get("socket_bytes_received") or 0),
        }
        for p in internal.get("per_process", [])
    ]
    completed = released_all and chain_ok and all(r["status"] == "released" for r in rounds)
    return {
        "version": 1,
        "profile": "pilot-a1",
        "source_sha": source_sha,
        "status": "completed" if completed else "failed",
        "rounds": rounds,
        "mutations": mutations,
        "processes": processes,
        "limitations": [str(x) for x in internal.get("limitations", [])]
        + [
            "Projected from the internal demo report; weighted sums, receipts and the "
            "coordinator view are not uploaded.",
        ],
    }


def failed_report(source_sha: str) -> dict[str, Any]:
    """Public report for a demo that exited without writing its internal report."""
    return {
        "version": 1,
        "profile": "pilot-a1",
        "source_sha": source_sha,
        "status": "failed",
        "rounds": [{"round": 0, "status": "failed", "model": None, "oracle_match": False}],
        "mutations": [],
        "processes": [],
        "limitations": ["The demo exited before writing its report; see the job log."],
    }


def interrupted_report(source_sha: str, status: str) -> dict[str, Any]:
    """Public report for a round the research runner stopped (#218): never a pass."""
    value = failed_report(source_sha)
    value["status"] = status
    value["rounds"][0]["status"] = status
    value["limitations"] = [
        f"The research runner recorded the round as {status} before the demo wrote its "
        "report; see the journal and the job log."
    ]
    return value


def run_multiprocess(root: Path = ROOT) -> int:
    """Run the demo, write the public report and return the demo's exit code."""
    from .research import write  # research imports this module at load time

    source_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    # A report left by an earlier round must never stand in for this one.
    (root / REPORT).unlink(missing_ok=True)
    work = root / WORK
    if len(os.fsencode(work / LONGEST_SOCKET)) > SOCKET_PATH_MAX:
        # Fail before starting any role, with the cause, rather than "role-unavailable".
        refused = failed_report(source_sha)
        refused["limitations"] = [
            f"The checkout path is too long for the demo's Unix sockets: "
            f"{len(os.fsencode(work / LONGEST_SOCKET))} > {SOCKET_PATH_MAX} bytes. "
            "Use a shorter checkout path."
        ]
        write(root / REPORT, refused)
        print(f"multiprocess-work-path-too-long: {refused['limitations'][0]}", file=sys.stderr)
        raise Invalid("multiprocess-work-path-too-long")
    internal_path = work / "demo-report.json"
    internal_path.unlink(missing_ok=True)
    code = subprocess.call(
        ["./scripts/demo-multiprocess", str(work), "--rounds", str(ROUNDS)],
        cwd=root,
        env=dict(os.environ),
    )
    try:
        value = project(load(internal_path), source_sha) if internal_path.is_file() else None
    except (Invalid, KeyError, TypeError, ValueError):
        value = None
    if value is None or code != 0:
        value = value if value is not None else failed_report(source_sha)
        value["status"] = "failed"
    write(root / REPORT, value)
    check_demo_report(value)
    return code
