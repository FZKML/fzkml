"""Project a verified native pilot-a1 ledger trace onto the pinned CI-16/17 model.

The model has two abstract slots. The first admitted identity maps to c0 and the other two
accepted identities form c1 once both arrive. The full native admission order,
reservation, release identifier and disclosure status stay in the report.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA = "91445ba22f57eaa25ccbdefc074670a7aef08993"
REFINEMENT_SHA = "ca8c0b64b2a663f9dae03e7dcfd20113e595b8e8"
REFERENCE_DIGEST = "b87cbb6debd5ff217b5d9b1e9cd0d45378e8d3d01eb6194118438537059f7490"
RELEVANT = {
    "submission-accepted",
    "round-frozen",
    "disclosure-reserved",
    "clean-sum-observed",
    "round-released",
    "release-published",
    "round-aborted",
}


PROCESS_ROLES = ("authority", "coordinator") + tuple(
    f"{kind}-{index}" for kind in ("recipient", "client") for index in range(1, 4)
)
PROCESS_EVENTS = {
    "listening",
    "check-hello",
    "hello-refused",
    "submit",
    "admit",
    "packet",
    "aggregate",
    "finish",
    "released",
    "publish",
    "release-republished",
    "authority-reconnect",
    "share-unavailable-recipient-1",
    "share-unavailable-recipient-2",
    "share-unavailable-recipient-3",
    "share-rejected-recipient-1",
    "share-rejected-recipient-2",
    "share-rejected-recipient-3",
}


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def reference(path: Path) -> Any:
    require(hashlib.sha256(path.read_bytes()).hexdigest() == REFERENCE_DIGEST, "reference-pin")
    spec = importlib.util.spec_from_file_location("pinned_ci_assurance_rounds", path)
    if spec is None or spec.loader is None:
        raise ValueError("reference-loader")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def source(runtime: Path, verifier: Path | None) -> dict[str, Any]:
    """Record the checkout and the exact binaries behind this replay."""

    def git(*args: str) -> str | None:
        try:
            result = subprocess.run(
                ("git", "-C", str(ROOT), *args),
                capture_output=True,
                text=True,
                timeout=45,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout

    def digest(path: Path | None) -> str | None:
        if path is None:
            return None
        # A bare name runs from PATH (as subprocess does), so hash that file.
        if os.sep not in str(path):
            found = shutil.which(str(path))
            if found is not None:
                path = Path(found)
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain") if commit is not None else None
    return {
        "commit": commit.strip() if commit is not None else None,
        "dirty": bool(status.strip()) if status is not None else None,
        "runtime_sha256": digest(runtime),
        "verifier_sha256": digest(verifier),
    }


def invoke(*args: str) -> Any:
    result = subprocess.run(args, capture_output=True, text=True, timeout=45, check=True)
    return json.loads(result.stdout)


def project(
    model: Any,
    events: list[dict[str, Any]],
    status: dict[str, Any],
    release: str | None,
    publication: str,
) -> dict[str, Any]:
    state = model.State()
    admissions: list[str] = []
    projected: list[list[str]] = []
    release_events = publication_events = 0
    observed = False

    def step(operation: str, actor: str = "", payload: str = "") -> None:
        nonlocal state
        event = (operation, actor, payload, "h0")
        state = model.model_step(state, event)
        model.invariant(state)
        projected.append(list(event))

    for event in events:
        kind = event["kind"]
        subject = event["subject"]
        if kind == "submission-accepted":
            require(
                state.phase == "open" and subject not in admissions, "native-duplicate-admission"
            )
            admissions.append(subject)
            require(len(admissions) <= 3, "native-cohort-bound")
            if len(admissions) == 1:
                step("admit", "c0", subject)
            elif len(admissions) == 3:
                batch = hashlib.sha256(bytes.fromhex("".join(admissions[1:]))).hexdigest()
                step("admit", "c1", batch)
        elif kind == "round-frozen":
            require(state.phase == "open" and len(admissions) == 3, "native-freeze-order")
            step("freeze")
        elif kind == "disclosure-reserved":
            require(state.phase == "frozen", "native-reservation-order")
            step("reserve")
        elif kind == "clean-sum-observed":
            require(state.phase == "reserved" and not observed, "native-observation-order")
            observed = True
        elif kind == "round-released":
            require(
                state.phase == "reserved" and observed and subject == release,
                "native-release-order-or-identity",
            )
            # The caller verified the original receipt, including its distinct shares.
            step("share", "s0")
            step("share", "s1")
            step("release")
            release_events += 1
        elif kind == "release-published":
            require(state.phase == "released" and subject == release, "native-publication-order")
            publication_events += 1
        elif kind == "round-aborted":
            require(state.phase not in {"released", "aborted"}, "native-terminal-transition")
            step("timeout")

    native_phase = {"observing": "reserved"}.get(status["phase"], status["phase"])
    disclosure = (
        "exposed-clean-sum"
        if observed
        else "possibly-exposed-clean-sum"
        if state.charged
        else "none"
    )
    require(
        state.phase == native_phase and status["disclosure_class"] == disclosure,
        "native-terminal-state-disagrees",
    )
    require(release_events == state.releases == int(release is not None), "native-release-count")
    require(publication_events == int(publication == "published"), "native-publication-count")
    require(not release or status["release"]["release_id"] == release, "native-status-release")
    return {
        "native_phase": status["phase"],
        "disclosure_class": disclosure,
        "native_release_id": release,
        "native_publication_events": publication_events,
        "native_accepted_order": admissions,
        "reference_state": model.asdict(state),
        "projection": projected,
    }


def process_trace(directory: Path) -> list[dict[str, str | int]]:
    events = []
    for role in PROCESS_ROLES:
        path = directory / f"{role}.log"
        if not path.is_file():
            continue
        for position, line in enumerate(path.read_text().splitlines(), 1):
            entry = json.loads(line)
            require(entry["role"] == role, "native-process-role")
            if entry["event"] in PROCESS_EVENTS:
                event = {"role": role, "position": position, "event": entry["event"]}
                for name in ("code", "release_id"):
                    if name in entry:
                        event[name] = entry[name]
                events.append(event)
    require(any(event["role"] == "authority" for event in events), "native-process-authority")
    return events


def verify_process(
    events: list[dict[str, str | int]], release: str | None, share_recipients: set[int]
) -> None:
    coordinator = [
        event.get("release_id")
        for event in events
        if event["role"] == "coordinator" and event["event"] == "released"
    ]
    require(
        set(coordinator) == ({release} if release is not None else set()),
        "native-process-release-identity",
    )
    aggregators = {
        event["role"]
        for event in events
        if event["event"] == "aggregate" and event.get("code") is None
    }
    require(
        {f"recipient-{slot}" for slot in share_recipients} <= aggregators,
        "native-recipient-aggregate-missing",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime", "ledger", "setup", "reference"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("verifier", "receipt", "anchors", "role-logs"):
        parser.add_argument(f"--{name}", type=Path)
    args = parser.parse_args()
    provenance = source(args.runtime, args.verifier)
    model = reference(args.reference)
    common = ("--setup", str(args.setup), "--ledger", str(args.ledger))
    status = invoke(str(args.runtime), "status", *common)
    ledger_events = invoke(str(args.runtime), "events", *common)
    events = [
        {"kind": row["kind"], "subject": bytes(row["subject"]).hex(), "sequence": row["sequence"]}
        for row in ledger_events
        if row["kind"] in RELEVANT
    ]
    with sqlite3.connect(args.ledger.absolute().as_uri() + "?mode=ro", uri=True) as database:
        context = database.execute(
            "SELECT context FROM runs WHERE run_id=?", (bytes.fromhex(status["run_id"]),)
        ).fetchone()[0]
        stored = database.execute(
            "SELECT release_id FROM releases WHERE round=?", (context,)
        ).fetchall()
        accepted = database.execute(
            "SELECT serial FROM accepted WHERE round=?1 ORDER BY serial", (context,)
        ).fetchall()
        outbox = database.execute(
            "SELECT outbox.state FROM outbox JOIN releases USING(release_id) "
            "WHERE releases.round=?1",
            (context,),
        ).fetchall()
        columns = {row[1] for row in database.execute("PRAGMA table_info(observations)")}
        observer_rows = None
        if {"observer", "kind", "release", "ordinal", "status"} <= columns:
            observer_rows = [
                {
                    "observer": observer,
                    "kind": kind,
                    "release_id": release_id.hex(),
                    "ordinal": ordinal,
                    "status": row_status,
                }
                for observer, kind, release_id, ordinal, row_status in database.execute(
                    "SELECT observer,kind,release,ordinal,status FROM observations "
                    "WHERE round=?1 ORDER BY ordinal",
                    (context,),
                )
            ]
    require(len(stored) <= 1, "native-multiple-releases")
    require(
        outbox == ([(status["outbox"],)] if stored else []) and len(outbox) == len(stored),
        "native-outbox-state",
    )
    release = stored[0][0].hex() if stored else None
    share_recipients: set[int] = set()
    if release is not None:
        require(args.verifier and args.receipt and args.anchors, "native-receipt-required")
        verified = invoke(
            str(args.verifier), "receipt", str(args.receipt), "--trust", str(args.anchors)
        )
        require(
            verified["accepted"] is True and verified["release_id"] == release, "native-receipt"
        )
        share_recipients = {
            share["recipient"] for share in json.loads(args.receipt.read_bytes())["shares"]
        }
    outcome = project(model, events, status, release, status["outbox"])
    require(
        sorted(outcome["native_accepted_order"]) == [row[0].hex() for row in accepted],
        "native-accepted-set",
    )
    if observer_rows is not None:
        ordinal = [row["ordinal"] for row in observer_rows]
        require(ordinal == sorted(set(ordinal)), "native-observer-order")
        require(len({row["release_id"] for row in observer_rows}) <= 1, "native-observer-release")
        if release is not None:
            require(
                len(observer_rows) == 14
                and all(row["release_id"] == release for row in observer_rows),
                "native-terminal-observer-scope",
            )
        if outcome["disclosure_class"] == "none":
            require(
                all(row["kind"] == "abort-public-reason" for row in observer_rows),
                "native-unreserved-observer-scope",
            )
    mutants = []
    if release is not None:
        committed = next(row for row in events if row["kind"] == "round-released")
        reserve = next(i for i, row in enumerate(events) if row["kind"] == "disclosure-reserved")
        moved = [row for row in events if row != committed]
        moved.insert(reserve, committed)
        for name, mutated in (
            ("duplicate-release", events + [committed]),
            ("release-before-reserve", moved),
        ):
            try:
                project(model, mutated, status, release, status["outbox"])
            except ValueError as error:
                mutants.append({"name": name, "reason": str(error)})
            else:
                raise ValueError("native-mutant-survived")
    processes = process_trace(args.role_logs) if args.role_logs else None
    if processes is not None:
        verify_process(processes, release, share_recipients)
        if release is not None:
            mutant = [
                {**event, "release_id": "0" * 64}
                if event["role"] == "coordinator" and event["event"] == "released"
                else event
                for event in processes
            ]
            try:
                verify_process(mutant, release, share_recipients)
            except ValueError as error:
                mutants.append({"name": "substituted-process-release", "reason": str(error)})
            else:
                raise ValueError("native-process-mutant-survived")
    print(
        json.dumps(
            {
                "reference_commit": REFERENCE_SHA,
                "refinement_contract_commit": REFINEMENT_SHA,
                "source": provenance,
                "ledger_context": context.hex(),
                "trace": events,
                "outcome": outcome,
                "rejected_mutants": mutants,
                "observer_rows": observer_rows,
                "role_process_trace": processes,
                "privacy_scope": "identity-only rows. Clean sums remain unprotected.",
                "scope": "three native admissions projected into two reference slots",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
