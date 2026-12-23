"""Transcript-disclosure regression harness on the real pilot-a1 role binaries (CI-18, #113).

Runs one `fzkml-run demo` round under a time bound with per-run client inputs, captures
the demo's stdout and stderr, scans every run file (each role's captured stdout and stderr
included) and both streams for the planted canaries, checks coordinator-view fields and the
console line against pinned known findings, and plants a canary in a copy of the run to
prove the scan fails. A second round then runs with two real role processes told to print
private values; the same scan must find them. Writes a schema-valid result.

A byte scanner proves nothing about semantic leakage, derived values, timing or
computational privacy; see ``specs/privacy/canary-harness-v1.json``.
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
from pathlib import Path
from typing import Any

from . import run_privacy as rp

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "specs/privacy/canary-harness-v1.json"
SCHEMA = ROOT / "schemas/canary-harness-result-1.0.0.json"
RESULT_VERSION = "canary-harness-result-1.0.0"
STATUSES = ("passed", "failed", "unsupported", "skipped", "error")
INPUT_CANARIES = "client-input-canaries.json"
# Roles told to print private values in the second round (crates/fzkml-run/src/canary.rs).
LEAKING = ("client-1", "coordinator")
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
            if any(f in data or f in flat for f in rp.encodings(canary.secret)):
                findings.append({"canary": canary.name, "file": f"<{name}>"})
    return findings


def packet_scalars(directory: Path) -> list[rp.Canary]:
    """Plaintext share and blind of every packet the clients dealt (test builds only)."""
    canaries = []
    for path in sorted(directory.glob("client-*.json")):
        value = json.loads(path.read_text(encoding="utf-8"))
        for packet in value["packets"]:
            for part in ("share", "blind"):
                canaries.append(
                    rp.Canary(
                        f"packet-{part}:client-{value['client']}:recipient-{packet['recipient']}",
                        bytes.fromhex(packet[part]),
                        frozenset({f"recipient-{packet['recipient']}"}),
                    )
                )
    return canaries


def input_hits(run: Path, streams: dict[str, bytes]) -> tuple[int, list[dict[str, str]]]:
    """Client inputs found in any run file or stream, and how many inputs were searched for.

    Inputs are bounded to [-32, 32], so the forms are those the demo records: the pair in
    common text layouts and its binary encodings (crates/fzkml-run/src/canary.rs).
    """
    source_file = run / INPUT_CANARIES
    if not source_file.is_file():
        return 0, []
    clients = [
        (f"client-input:client-{c['index']}", [t.encode() for t in c["text"]], c["binary_hex"])
        for r in json.loads(source_file.read_text(encoding="utf-8"))["rounds"]
        for c in r["clients"]
    ]
    files = {
        p.relative_to(run).as_posix(): p.read_bytes()
        for p in sorted(run.rglob("*"))
        if p.is_file() and p != source_file
    }
    files |= {f"<{name}>": data for name, data in streams.items()}
    hits = []
    for name, data in files.items():
        flat = rp._collapse(data)
        for canary, text, binary in clients:
            if bytes.fromhex(binary) in data or any(t in data or t in flat for t in text):
                hits.append({"canary": canary, "file": name})
    return len(clients), hits


def role_streams(run: Path) -> dict[str, Any]:
    """Every role that wrote a log also has a captured stdout and stderr file."""
    roles, missing = 0, []
    for directory in rp.run_dirs(run):
        for log in sorted((directory / "logs").glob("*.log")):
            roles += 1
            for kind in ("stdout", "stderr"):
                if not any((directory / "streams").glob(f"{log.stem}[.-]*.{kind}")):
                    missing.append(f"{directory.name}/{log.stem}.{kind}")
    return {
        "status": "passed" if roles and not missing else "failed",
        "detail": f"{roles} roles, missing {missing}",
    }


def leak_detected(run: Path, packets: Path, completed: dict[str, Any]) -> dict[str, Any]:
    """The scan of a round whose roles in `LEAKING` really printed private values."""
    if completed["status"] != "passed":
        return {"status": "error", "detail": f"leaking round: {completed['detail']}"}
    canaries = packet_scalars(packets) + rp.aggregate_canaries(run)
    found = rp.scan_canaries(run, canaries) + input_hits(run, {})[1]
    client, coordinator = (re.compile(rf"run/streams/{r}\.\d+\.stderr") for r in LEAKING)
    kinds = {
        "client input": (f"client-input:{LEAKING[0]}", client),
        "packet share": (f"packet-share:{LEAKING[0]}:", client),
        "aggregate share": ("aggregate-share:", coordinator),
    }
    missed = [
        kind
        for kind, (canary, file) in kinds.items()
        if not any(h["canary"].startswith(canary) and file.fullmatch(h["file"]) for h in found)
    ]
    elsewhere = sorted(
        {h["file"] for h in found if not any(f.fullmatch(h["file"]) for f in (client, coordinator))}
    )
    return {
        "status": "failed" if missed or elsewhere else "passed",
        "detail": f"{len(found)} findings from {' and '.join(LEAKING)}, missed {missed}, "
        f"in other files {elsewhere}",
    }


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


def check(
    run: Path,
    streams: dict[str, bytes],
    contract: dict[str, Any],
    completed: dict[str, Any],
    packets: Path,
) -> dict[str, Any]:
    """Every contract check, with its raw outcome."""
    checks: dict[str, dict[str, Any]] = {"run-completed": completed}
    findings: list[dict[str, Any]] = []
    known_seen: list[str] = []
    if completed["status"] != "passed":
        for c in contract["checks"]:
            checks.setdefault(c["id"], {"status": "skipped", "detail": "run did not complete"})
    else:
        scalars = packet_scalars(packets)
        canaries = rp.packet_canaries(run) + rp.aggregate_canaries(run) + scalars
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
        inputs, leaked = input_hits(run, streams)
        findings += [{"check": "canary-client-input", **h} for h in leaked]
        checks["canary-client-input"] = {
            "status": "passed" if inputs and not leaked else "failed",
            "detail": f"{inputs} inputs, {len(leaked)} findings",
        }
        # 3 clients, 3 recipients, a share and a blind each; the two scans above search them.
        dirty = [h for h in artifact_hits + stream_hits if h["canary"].startswith("packet-")]
        checks["canary-plaintext-packet-share"] = {
            "status": "passed" if len(scalars) == 18 and not dirty else "failed",
            "detail": f"{len(scalars)} scalars, {len(dirty)} findings",
        }
        checks["role-stderr-captured"] = role_streams(run)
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
    binary: Path, verifier: Path, out: Path, timeout: float, packets: Path, leaking: str = ""
) -> tuple[dict[str, Any], dict[str, bytes]]:
    packets.mkdir(mode=0o700)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FZKML_")}
    env["FZKML_PACKET_CANARIES"] = str(packets.resolve())
    if leaking:
        env["FZKML_LEAK"] = leaking
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [str(binary), "demo", "--out", str(out), "--verifier", str(verifier)]
            + ["--canary-inputs"],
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


def harness(
    binary: Path, verifier: Path, work: Path, timeout: float, contract: dict[str, Any]
) -> dict[str, Any]:
    run = work / "run"
    if run.exists():
        raise ValueError("fresh-work-directory-required")
    packets = work / "packets"  # outside the run directory, like the streams
    completed, streams = run_demo(binary, verifier, run, timeout, packets)
    for name, data in streams.items():
        (work / f"demo.{name}").write_bytes(data)  # outside the run directory
    body = check(run, streams, contract, completed, packets)
    if completed["status"] == "passed":
        leak, leak_packets = work / "leak", work / "leak-packets"
        done, _ = run_demo(binary, verifier, leak, timeout, leak_packets, ",".join(LEAKING))
        body["checks"]["leak-detected"] = leak_detected(leak, leak_packets, done)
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

    jsonschema.validate(result, json.loads(SCHEMA.read_text(encoding="utf-8")))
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
