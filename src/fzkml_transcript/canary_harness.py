"""Transcript-disclosure regression harness on the real pilot-a1 role binaries (CI-18, #113).

Runs one `fzkml-run demo` round under a time bound, captures the demo's stdout and stderr,
scans every run file and both streams for the planted canaries, checks coordinator-view
fields and the console line against pinned known findings, plants a canary in a copy of
the run to prove the scan fails, and writes a schema-valid result.

A byte scanner proves nothing about semantic leakage, derived values, timing or
computational privacy; see ``specs/privacy/canary-harness-v2.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import operator_history
from . import run_observers as ro
from . import run_privacy as rp
from .release_identity import ReleaseIdentityError

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "specs/privacy/canary-harness-v2.json"
RESULT_VERSION = "canary-harness-result-2.0.0"
SCHEMAS = {v: ROOT / f"schemas/{v}.json" for v in ("canary-harness-result-1.0.0", RESULT_VERSION)}
OTHER_RUNS = {
    "two-rounds": ("--rounds", "2", "--fault", "K4"),
    "aborted": ("--variant", "b"),
}
# What the demo report must say: outcome, rounds, authority exit code (86 = injected crash).
OTHER_REPORTS = {
    "two-rounds": ("released", 2, 86),
    "aborted": ("aborted-without-disclosure", 0, None),
}
PACKETS = 9  # three clients, three recipients
STATUSES = ("passed", "failed", "unsupported", "skipped", "error")
LEAK = "FZKML_CANARY_LEAK"  # read only by fault-injection builds
CONSOLE = re.compile(rb"released ([0-9a-f]{64}) : (-?\d+)/(\d+) -> (-?\d+)")


def load_contract(path: Path = CONTRACT) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()

    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


def scan_streams(streams: dict[str, bytes], canaries: list[rp.Canary]) -> list[dict[str, str]]:
    """Canaries in captured streams. The streams are an operator view: no canary belongs there."""
    findings = []
    for name, data in sorted(streams.items()):
        flat = rp._collapse(data)
        for canary in canaries:
            if any(f in data or f in flat for f in canary.patterns()):
                findings.append({"canary": canary.name, "file": f"<{name}>"})
    return findings


def field_check(
    rows: list[dict[str, Any]], known: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Split coordinator-view fields outside coordinator artifacts into new and known."""
    pins = {(k["artifact"], tuple(k["fields"])): k["id"] for k in known}
    new, seen = [], []
    for row in rows:
        fields = tuple(row["coordinator_view_fields_present"])
        if not fields or row["audience"] == "coordinator":
            continue
        pin = pins.get((row["artifact"], fields))
        if pin is None:
            new.append(row)
        else:
            seen.append(pin)
    return new, sorted(set(seen))


def console_sum(stdout: bytes, weighted_sum: int | None) -> bool:
    """True when the demo console prints the clean weighted sum."""
    return weighted_sum is not None and any(
        int(m.group(2)) == weighted_sum for m in CONSOLE.finditer(stdout)
    )


def mutation_detected(run: Path, canaries: list[rp.Canary]) -> dict[str, Any]:
    """Plant an aggregate-share canary in a copied operator log and in a stream: both must fail."""
    planted = next((c for c in canaries if c.name.startswith("aggregate-share")), None)
    if planted is None:
        return {"status": "error", "detail": "no aggregate canary to plant"}
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "run"
        shutil.copytree(
            run,
            copy,
            ignore=lambda d, names: [
                n for n in names if not (Path(d) / n).is_file() and not (Path(d) / n).is_dir()
            ],
        )
        log = copy / "run/logs/coordinator.log"
        with log.open("ab") as stream:
            stream.write(b"\nmutation " + planted.secret.hex().encode() + b"\n")
        in_file = rp.scan_canaries(copy, [planted])
    in_stream = scan_streams({"stderr": b"share=" + planted.secret.hex().encode()}, [planted])
    ok = bool(in_file) and bool(in_stream)
    return {
        "status": "passed" if ok else "failed",
        "detail": f"planted {planted.name}: file findings {len(in_file)}, stream findings "
        f"{len(in_stream)}",
    }


def planted_check(run: Path, canaries: list[rp.Canary]) -> dict[str, dict[str, Any]]:
    """Were the client inputs and the plaintext packet scalars really in this run?"""
    side = run / rp.CANARY_FILE
    rounds = json.loads(side.read_text(encoding="utf-8"))["rounds"] if side.is_file() else []
    result = json.loads((run / "run/coordinator-result.json").read_text(encoding="utf-8"))
    clients = [c for c in canaries if c.name.startswith("client-input:")]
    released = len(rounds) == 1 and all(
        rounds[0][k] == result[k] for k in ("weighted_sum", "denominator", "model")
    )
    scalars = {c.secret for c in canaries if c.name.startswith("plaintext-packet-")}
    return {
        "canary-client-input": {
            "status": "passed" if len(clients) == 3 and released else "failed",
            "detail": f"{len(clients)} client inputs planted, release matches them: {released}",
        },
        "canary-plaintext-packet-share": {
            "status": "passed" if len(scalars) == 2 * PACKETS else "failed",
            "detail": f"{len(scalars)} distinct plaintext scalars",
        },
    }


def output_check(run: Path) -> dict[str, Any]:
    """Every process in the demo report has both output files, and no other file is there."""
    pids = json.loads((run / "demo-report.json").read_text(encoding="utf-8"))["pids"]
    expected = {
        f"{name.replace('#', '-')}.{number}.{stream}"
        for name, started in pids.items()
        for number in range(1, len(started) + 1)
        for stream in ("stdout", "stderr")
    }
    present = {p.name for p in (run / "run/output").glob("*") if p.is_file()}
    return {
        "status": "passed" if expected and present == expected else "failed",
        "detail": f"{len(expected)} output files expected, {len(present)} present",
    }


def all_canaries(run: Path) -> list[rp.Canary]:
    return rp.packet_canaries(run) + rp.aggregate_canaries(run) + rp.side_file_canaries(run)


def files_check(run: Path) -> dict[str, Any]:
    try:
        files = ro.classify(run, ro.load_table())
    except ReleaseIdentityError as error:
        return {"status": "failed", "detail": "; ".join([error.code, *error.__notes__])}
    return {"status": "passed", "detail": f"{len(files)} files in {len(set(files.values()))} rows"}


def other_check(runs: dict[str, tuple[Path, dict[str, Any]]]) -> dict[str, Any]:
    """The runs beside the main one: complete, clean and fully classified."""
    details, ok = [], True
    for name, (run, completed) in sorted(runs.items()):
        if completed["status"] != "passed":
            return {"status": "error", "detail": f"{name}: {completed['detail']}"}
        report = json.loads((run / "demo-report.json").read_text(encoding="utf-8"))
        kind = (report["outcome"], len(report["rounds"]), report["authority_fault_exit"])
        canaries = all_canaries(run)
        hits, files = rp.scan_canaries(run, canaries), files_check(run)
        ok &= bool(canaries) and not hits and files["status"] == "passed"
        ok &= kind == OTHER_REPORTS[name]
        details.append(
            f"{name}: {kind[0]}, {kind[1]} rounds, {len(canaries)} canaries, "
            f"{len(hits)} findings, {files['detail']}"
        )
    return {"status": "passed" if ok and runs else "failed", "detail": "; ".join(details)}


def printed_fields(run: Path) -> list[dict[str, str]]:
    """Coordinator-view-only fields in the JSON that operator commands printed or wrote."""
    forbidden = set(rp.load_table()["coordinator_view_only_fields"])
    names = ("checkpoint.json", "revocations.json", "skip.json")
    paths = [p for p in map(run.joinpath, names) if p.is_file()]
    found = []
    for path in [*paths, *sorted(run.glob("run*/output/operator-*.stdout"))]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue  # `--human` text and the output of a stopped command
        for key in sorted({k.rsplit(".", 1)[-1] for k in rp.key_paths(value)} & forbidden):
            found.append({"field": key, "file": path.relative_to(run).as_posix()})
    return found


def history_check(run: Path, commands: list[str] | str) -> dict[str, Any]:
    """The run extended by operator commands and an aborted round: clean and classified."""
    if isinstance(commands, str):
        return {"status": "error", "detail": commands}
    canaries = all_canaries(run)
    hits, files, fields = rp.scan_canaries(run, canaries), files_check(run), printed_fields(run)
    # Nine sealed packets of each round. Without the second nine, round 2 was not scanned.
    packets = sum(c.name.startswith("sealed-packet:") for c in canaries)
    ok = packets == 2 * PACKETS and not hits and not fields and files["status"] == "passed"
    return {
        "status": "passed" if ok and commands else "failed",
        "detail": f"{len(commands)} operator commands, {len(canaries)} canaries, "
        f"{len(hits)} findings, {len(fields)} coordinator fields printed, {files['detail']}",
    }


def redaction_check(body: dict[str, Any], canaries: list[rp.Canary]) -> dict[str, Any]:
    """The report names a leaked canary and its file. It must never contain the value."""
    text = json.dumps(body, sort_keys=True).encode()
    shown = [hit["canary"] for hit in scan_streams({"report": text}, canaries)]
    return {
        "status": "failed" if shown or not canaries else "passed",
        "detail": f"{len(canaries)} canaries of every run, {len(shown)} in the report",
    }


def leak_check(run: Path, completed: dict[str, Any]) -> dict[str, Any]:
    """The scan must find what the coordinator and client 1 printed, each only in its stderr."""
    if completed["status"] != "passed":
        return {"status": "error", "detail": f"leaking run: {completed['detail']}"}
    canaries = all_canaries(run)
    names = [c.name for c in canaries]
    credential = json.loads((run / "setup/credentials/client-1.json").read_text(encoding="utf-8"))
    serial = rp.as_id(credential["serial"]).hex()[:8]
    shares = [n for n in names if n.startswith("aggregate-share")]
    inputs = [n for n in names if n == "client-input:round-1:client-1"]
    packets = [n for n in names if n.startswith("plaintext-packet-") and n.endswith(f":{serial}")]
    hits = {(h["canary"], h["file"]) for h in rp.scan_canaries(run, canaries)}
    expected = {(n, "run/output/coordinator.1.stderr") for n in shares} | {
        (n, "run/output/client-1.1.stderr") for n in inputs + packets
    }
    complete = bool(shares) and len(inputs) == 1 and len(set(packets)) == 6
    return {
        "status": "passed" if complete and hits == expected else "failed",
        "detail": f"printed: {len(shares)} aggregate shares, {len(inputs)} client input, "
        f"{len(packets)} packet scalars; {len(hits)} findings, as expected: {hits == expected}",
    }


def check(
    run: Path,
    streams: dict[str, bytes],
    contract: dict[str, Any],
    completed: dict[str, Any],
    extra: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Every contract check, with its raw outcome."""
    checks: dict[str, dict[str, Any]] = {"run-completed": completed}
    findings: list[dict[str, Any]] = []
    known_seen: list[str] = []
    if completed["status"] != "passed":
        for c in contract["checks"]:
            checks.setdefault(c["id"], {"status": "skipped", "detail": "run did not complete"})
    else:
        canaries = all_canaries(run)
        artifact_hits = rp.scan_canaries(run, canaries)
        stream_hits = scan_streams(streams, canaries)
        findings += [{"check": "canary-scan-artifacts", **h} for h in artifact_hits]
        findings += [{"check": "canary-scan-streams", **h} for h in stream_hits]
        checks["canary-scan-artifacts"] = {
            "status": "failed" if artifact_hits else "passed",
            "detail": f"{len(canaries)} canaries, {len(artifact_hits)} findings",
        }
        checks["canary-scan-streams"] = {
            "status": "failed" if stream_hits else "passed",
            "detail": f"{len(canaries)} canaries, {len(stream_hits)} findings",
        }
        new, seen = field_check(rp.field_findings(run, rp.load_table()), contract["known_findings"])
        known_seen += seen
        findings += [{"check": "coordinator-fields", **row} for row in new]
        checks["coordinator-fields"] = {
            "status": "failed" if new else "passed",
            "detail": f"new {len(new)}, known {seen}",
        }
        result_file = run / "run/coordinator-result.json"
        weighted = (
            json.loads(result_file.read_text(encoding="utf-8")).get("weighted_sum")
            if result_file.is_file()
            else None
        )
        printed = console_sum(streams.get("stdout", b""), weighted)
        pinned = any(k["check"] == "stream-weighted-sum" for k in contract["known_findings"])
        if printed and pinned:
            known_seen.append(
                next(
                    k["id"]
                    for k in contract["known_findings"]
                    if k["check"] == "stream-weighted-sum"
                )
            )
        checks["stream-weighted-sum"] = {
            "status": "failed" if printed and not pinned else "passed",
            "detail": "console prints the weighted sum (pinned)" if printed else "not printed",
        }
        checks |= planted_check(run, canaries)
        checks["role-stderr-captured"] = output_check(run)
        checks["run-files-classified"] = files_check(run)
        checks |= extra
        checks["mutation-detected"] = mutation_detected(run, canaries)
    for name, why in contract["unsupported_on_main"].items():
        checks[name] = {"status": "unsupported", "detail": why["reason"], "request": why["request"]}
    known = [
        {"id": k["id"], "status": "present" if k["id"] in known_seen else "resolved"}
        for k in contract["known_findings"]
    ]
    return {"checks": checks, "findings": findings, "known_findings": known}


def overall(checks: dict[str, dict[str, Any]]) -> str:
    statuses = {c["status"] for c in checks.values()}
    if statuses & {"failed", "error"}:
        return "failed"
    if statuses - {"passed"}:
        return "incomplete"
    return "passed"


def exit_code(result: dict[str, Any], allowed: set[str]) -> int:
    """0 only when nothing failed and every non-passed check is explicitly allowed."""
    if result["outcome"] == "failed":
        return 4
    pending = {k for k, c in result["checks"].items() if c["status"] != "passed"}
    return 0 if pending <= allowed else 5


def run_demo(
    binary: Path, verifier: Path, out: Path, timeout: float, *options: str, leak: bool = False
) -> tuple[dict[str, Any], dict[str, bytes]]:
    start = time.monotonic()
    env = {k: v for k, v in os.environ.items() if k != LEAK}
    if leak:
        env[LEAK] = "stderr"
    try:
        proc = subprocess.run(
            [
                str(binary),
                "demo",
                "--out",
                str(out),
                "--verifier",
                str(verifier),
                "--canary-inputs",
                *options,
            ],
            env=env,
            capture_output=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as error:
        streams = {"stdout": error.stdout or b"", "stderr": error.stderr or b""}
        return {"status": "error", "detail": f"timeout after {timeout} s"}, streams
    seconds = round(time.monotonic() - start, 1)
    streams = {"stdout": proc.stdout, "stderr": proc.stderr}
    ok = proc.returncode == 0 and (out / "demo-report.json").is_file()
    return {
        "status": "passed" if ok else "failed",
        "detail": f"exit {proc.returncode} in {seconds} s",
    }, streams


def extend(
    binary: Path, run: Path, out: Path, timeout: float, completed: dict[str, Any]
) -> list[str] | str:
    """The operator commands that ran, or why the history is not complete."""
    if completed["status"] != "passed":
        return "the run to extend did not complete"
    try:
        return operator_history.build(binary, run, out, timeout)
    except operator_history.HistoryError as error:
        return str(error)


def harness(
    binary: Path, verifier: Path, work: Path, timeout: float, contract: dict[str, Any]
) -> dict[str, Any]:
    run = work / "run"
    if run.exists():
        raise ValueError("fresh-work-directory-required")
    leaking = work / "leak-run"
    # The runs share nothing but the binaries. Two at a time keep a 4-CPU machine responsive.
    with ThreadPoolExecutor(2) as pool:
        clean = pool.submit(run_demo, binary, verifier, run, timeout)
        leaked = pool.submit(run_demo, binary, verifier, leaking, timeout, leak=True)
        others = {
            name: pool.submit(run_demo, binary, verifier, work / name, timeout, *options)
            for name, options in OTHER_RUNS.items()
        }
        completed, streams = clean.result()
        history = pool.submit(extend, binary, run, work / "history", timeout, completed)
        extra = {
            "operator-history-clean": history_check(work / "history", history.result()),
            "role-leak-detected": leak_check(leaking, leaked.result()[0]),
            "other-runs-clean": other_check(
                {name: (work / name, future.result()[0]) for name, future in others.items()}
            ),
        }
    for name, data in streams.items():
        (work / f"demo.{name}").write_bytes(data)  # outside the run directory
    body = check(run, streams, contract, completed, extra)
    if completed["status"] == "passed":
        runs = [run, leaking, work / "history", *(work / name for name in OTHER_RUNS)]
        planted = [c for one in runs if one.is_dir() for c in all_canaries(one)]
        body["checks"]["report-redacted"] = redaction_check(body, planted)
        if body["checks"]["report-redacted"]["status"] == "failed":
            raise ValueError("canary-in-report")  # Writing the report would repeat the leak.
    result = {
        "schema_version": RESULT_VERSION,
        "contract": {"version": contract["version"], "sha256": sha256_file(CONTRACT)},
        "source": source(),
        "binaries": {"fzkml-run": sha256_file(binary), "fzkml-verify": sha256_file(verifier)},
        "fixtures": [f["id"] for f in contract["fixtures"]],
        **body,
        "limitations": contract["limitations"],
    }
    result["outcome"] = overall(result["checks"])
    return result


def validate(result: dict[str, Any]) -> None:
    """Schema-valid, and the outcome is exactly what the check statuses give."""
    import jsonschema

    schema = SCHEMAS.get(result.get("schema_version", ""))
    if schema is None:
        raise ValueError("unknown-result-version")
    jsonschema.validate(result, json.loads(schema.read_text(encoding="utf-8")))
    if result["outcome"] != overall(result["checks"]):
        raise ValueError("outcome-inconsistent-with-checks")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bin", type=Path, default=ROOT / "target/release/fzkml-run")
    parser.add_argument("--verifier", type=Path, default=ROOT / "target/release/fzkml-verify")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--allow-unsupported",
        default="",
        help="comma-separated check ids that may stay unsupported without a nonzero exit",
    )
    args = parser.parse_args(argv)
    contract = load_contract()
    args.work.mkdir(parents=True, exist_ok=True)
    result = harness(args.bin, args.verifier, args.work, args.timeout, contract)
    validate(result)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    allowed = {x for x in args.allow_unsupported.split(",") if x}
    unknown = allowed - set(contract["unsupported_on_main"])
    if unknown:
        sys.stderr.write(f"unknown allowed checks: {sorted(unknown)}\n")
        return 2
    code = exit_code(result, allowed)
    sys.stdout.write(
        json.dumps(
            {"outcome": result["outcome"], "exit": code, "findings": len(result["findings"])}
        )
        + "\n"
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
