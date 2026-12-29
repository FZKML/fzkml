"""Deletion scenarios on real ``fzkml-run`` processes, with synthetic data only (#196, #259).

One ledger, two rounds. Every command below is its own process of the given binary, which must be
built with ``fault-injection``. The binary needs ``client-forget`` for the client half; without it
the report says ``not-supported-by-this-runtime`` and the client copies stay. The same holds for
``skip``.

``run_scenarios`` creates everything it deletes, in a new directory. It takes no path to an
existing run, so it cannot delete anybody else's files. It raises ``ValueError`` with the name of
the step that did not behave as expected, and never puts process output in its report.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from types import TracebackType
from typing import Any

from .data_policy import load_policy
from .run_data_policy import (
    LEDGER,
    SEALED_MARKERS,
    frames_elsewhere,
    residue,
    run_inventory,
)

STOPPED = 86  # exit status of a process at its fault point
REFUSED = 3
LIMIT = 90.0
NOT_SUPPORTED = "not-supported-by-this-runtime"


def expect(condition: bool, step: str) -> None:
    if not condition:
        raise ValueError(f"scenario-failed: {step}")


class Run:
    """One operator directory: a ledger, the setup of the current round and its processes."""

    def __init__(self, runtime: Path, out: Path):
        self.runtime, self.out = runtime.resolve(), out
        self.setup, self.sockets = out / "setup", out / "run"
        self.ledger = out / LEDGER
        self.roles: dict[str, subprocess.Popen[bytes]] = {}

    def create(self) -> None:
        for path in (self.out, self.setup, self.sockets, self.ledger.parent):
            path.mkdir(mode=0o700)
        expect(self.command("setup", "--setup", str(self.setup))[0] == 0, "setup")
        self.done("start")

    def copy(self, out: Path) -> Run:
        """The same state in another directory, without sockets and processes."""
        shutil.copytree(self.out, out, ignore=shutil.ignore_patterns("*.sock"))
        twin = Run(self.runtime, out)
        twin.setup = out / self.setup.relative_to(self.out)
        twin.sockets = out / self.sockets.relative_to(self.out)
        return twin

    def __enter__(self) -> Run:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    def command(self, *words: str, fault: str = "") -> tuple[int, dict[str, Any]]:
        environment = {k: v for k, v in os.environ.items() if k != "FZKML_FAULT"}
        if fault:
            environment["FZKML_FAULT"] = fault
        done = subprocess.run(
            [str(self.runtime), *words],
            env=environment,
            capture_output=True,
            check=False,
            timeout=LIMIT,
        )
        try:
            value = json.loads(done.stdout)
        except ValueError:
            value = {}
        return done.returncode, value if isinstance(value, dict) else {}

    def operator(self, name: str, *words: str, fault: str = "") -> tuple[int, dict[str, Any]]:
        where = ("--setup", str(self.setup), "--ledger", str(self.ledger))
        return self.command(name, *where, *words, fault=fault)

    def done(self, name: str, *words: str) -> dict[str, Any]:
        status, value = self.operator(name, *words)
        expect(status == 0, name)
        return value

    def spawn(self, name: str, *words: str, fault: str = "") -> None:
        environment = {k: v for k, v in os.environ.items() if k != "FZKML_FAULT"}
        if fault:
            environment["FZKML_FAULT"] = fault
        role, _, index = name.partition("-")
        command = [str(self.runtime), role, "--sockets", str(self.sockets)]
        command += ["--setup", str(self.setup), *(("--index", index) if index else ()), *words]
        self.roles[name] = subprocess.Popen(
            command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

    def exit(self, name: str) -> int:
        return self.roles.pop(name).wait(LIMIT)

    def stop(self) -> None:
        for process in self.roles.values():
            process.kill()
            process.wait()
        self.roles.clear()

    def contribute(self, fault: str = "") -> None:
        """Start every role and let the three clients deliver; the round stays open."""
        published = str(self.out / "published")
        authority = ("--ledger", str(self.ledger), "--publish", published)
        starts: list[tuple[str, tuple[str, ...], str]] = [("authority", authority, fault)]
        starts += [(f"recipient-{i}", ("--durable",), "") for i in (1, 2, 3)]
        starts += [("coordinator", ("--wait-trigger",), "")]
        for name, words, stop in starts:
            self.spawn(name, *words, fault=stop)
            deadline = time.monotonic() + LIMIT
            while not (self.sockets / f"{name}.sock").exists():
                expect(self.roles[name].poll() is None and time.monotonic() < deadline, name)
                time.sleep(0.05)
        for i in (1, 2, 3):
            self.spawn(f"client-{i}")
        for i in (1, 2, 3):
            expect(self.exit(f"client-{i}") == 0, f"client-{i}")

    def release(self) -> None:
        (self.sockets / "release.go").write_bytes(b"go")

    def view(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self.ledger}?mode=ro", uri=True)

    def round(self) -> tuple[bytes, str]:
        """The latest round of the ledger and its phase."""
        db = self.view()
        try:
            row = db.execute("SELECT id, phase FROM rounds ORDER BY rowid DESC LIMIT 1").fetchone()
        finally:
            db.close()
        return bytes(row[0]), str(row[1])

    def evidence(self) -> str:
        """Every ledger row, so a deletion that touches one is noticed."""
        db = self.view()
        try:
            return "\n".join(db.iterdump())
        finally:
            db.close()

    def forget_recipient(self, index: int, context: bytes, fault: str = "") -> tuple[int, Any]:
        store = str(self.sockets / f"recipient-{index}.sqlite")
        where = ("--ledger", str(self.ledger), "--store", store, "--round", context.hex())
        status, value = self.command("recipient-forget", *where, fault=fault)
        return status, value.get("code") if status else value.get("removed")

    def forget_client(self, index: int, fault: str = "", sockets: Path | None = None) -> Any:
        words = ("--sockets", str(sockets or self.sockets), "--index", str(index))
        status, value = self.operator("client-forget", *words, fault=fault)
        return status, value.get("code") if status else (value.get("removed"), value.get("left"))


def copies(run: Run) -> dict[str, bytes]:
    """The private packets and retry copies of the current round, by file name."""
    files = sorted(run.sockets.glob("client-retry/*/*"))
    files += sorted(run.sockets.glob("recipient-*.sqlite"))
    return {p.relative_to(run.out).as_posix(): p.read_bytes() for p in files if p.is_file()}


def refused_while_active(run: Run, clients: bool) -> dict[str, Any]:
    context, phase = run.round()
    expect(phase not in ("released", "aborted", "skipped"), "round-is-active")
    before = copies(run)
    refusal = (REFUSED, "recipient-forget-not-terminal")
    expect(all(run.forget_recipient(i, context) == refusal for i in (1, 2, 3)), "active-recipient")
    if clients:
        expect(all(run.forget_client(i) == refusal for i in (1, 2, 3)), "active-client")
    expect(copies(run) == before, "active-round-unchanged")
    return {"phase": phase, "code": refusal[1], "deleted": 0}


def forget_all(run: Run, clients: bool, *, interrupt: bool = False) -> dict[str, Any]:
    """Delete every packet copy of the current round, then again, and search for the bytes."""
    context, phase = run.round()
    rows = run.evidence()
    markers = sealed_bytes(run, context)
    expect(len(set(markers)) == 18, "packets-present")
    removed: list[Any] = []
    for i in (1, 2, 3):
        if interrupt:
            expect(run.forget_recipient(i, context, "F1")[0] == STOPPED, "recipient-interrupted")
        status, count = run.forget_recipient(i, context)
        # An interrupted deletion may have committed already; the count is then 0.
        expect(status == 0 and (count == 3 or (interrupt and count == 0)), "recipient-deleted")
        expect(run.forget_recipient(i, context) == (0, 0), "recipient-repeated")
        removed.append(count)
    if clients:
        for i in (1, 2, 3):
            if interrupt:
                expect(run.forget_client(i, "F2")[0] == STOPPED, "client-interrupted")
                material = run.sockets / f"client-retry/client-{i}/material.json"
                expect(material.is_file(), "client-material-goes-last")
            status, counts = run.forget_client(i)
            expect(status == 0 and counts[0] >= 1, "client-deleted")
            expect(run.forget_client(i) == (0, (0, counts[1])), "client-repeated")
    expect(run.evidence() == rows, "ledger-unchanged")
    left = scan(run, markers)
    expect(not clients or not left, "sealed-bytes-gone")
    return {"phase": phase, "sealed_bytes_left_in": sorted(left)}


def sealed_bytes(run: Run, context: bytes) -> list[bytes]:
    """Two slices of every sealed packet that the three recipients hold for the round."""
    markers: list[bytes] = []
    for store in sorted(run.sockets.glob("recipient-*.sqlite")):
        db = sqlite3.connect(f"file:{store}?mode=ro", uri=True)
        try:
            for (frame,) in db.execute("SELECT frame FROM packets WHERE context=?", (context,)):
                markers.extend(bytes(frame[part]) for part in SEALED_MARKERS)
        finally:
            db.close()
    return markers


def scan(run: Run, markers: list[bytes]) -> set[str]:
    """Files anywhere in the operator directory that still hold sealed packet bytes."""
    return set(frames_elsewhere(run.out, markers)) | (
        {"recipient-stores"} if residue(run.out, markers) else set()
    )


def wrong_targets(run: Run, other: Run, clients: bool) -> dict[str, Any]:
    """A wrong round, ledger or directory deletes nothing."""
    context, _ = run.round()
    before = copies(run)
    unknown = (REFUSED, "recipient-forget-unknown-round")
    expect(run.forget_recipient(1, bytes([7]) * 32) == unknown, "unknown-round")
    own, run.ledger = run.ledger, other.ledger
    try:
        expect(run.forget_recipient(1, context) == unknown, "foreign-ledger")
        if clients:
            expect(run.forget_client(1) == unknown, "foreign-ledger-client")
    finally:
        run.ledger = own
    codes = [unknown[1]]
    if clients:
        # Client 2's cache, offered under the name of client 1.
        swapped = run.out / "swapped"
        shutil.copytree(run.sockets / "client-retry/client-2", swapped / "client-retry/client-1")
        for path in (swapped, swapped / "client-retry"):
            path.chmod(0o700)
        status, code = run.forget_client(1, sockets=swapped)
        expect(status == REFUSED, "foreign-cache")
        expect((swapped / "client-retry/client-1/material.json").is_file(), "foreign-cache-kept")
        codes.append(code)
        shutil.rmtree(swapped)
        # A directory without a cache holds nothing to delete.
        expect(run.forget_client(1, sockets=other.sockets) == (0, (0, 0)), "empty-directory")
    expect(copies(run) == before, "wrong-target-unchanged")
    return {"codes": codes, "deleted": 0}


def unknown_files(run: Run) -> dict[str, Any]:
    """Files nobody can attribute stay, and the report counts them."""
    cache = run.sockets / "client-retry/client-1"
    note, stage = cache / "operator-note.txt", run.sockets / "client-retry/unrelated"
    note.write_bytes(b"synthetic note\n")
    stage.write_bytes(b"synthetic file\n")
    status, (removed, left) = run.forget_client(1)
    expect(status == 0 and removed >= 1 and left == 1, "unknown-file-counted")
    expect([p.name for p in cache.iterdir()] == [note.name], "unknown-file-kept")
    expect(stage.is_file(), "unrelated-file-kept")
    return {"left": left, "kept": True, "outside_the_client_directory": "kept, not counted"}


def recovery_copies(run: Run) -> dict[str, Any]:
    """Stop a backup and a restore at every fault point and list the files each one leaves."""
    backup, checkpoint = run.out / "authority/backup.sqlite", run.out / "checkpoint.json"
    found: dict[str, list[str]] = {}
    kept: set[str] = set()

    def names() -> set[str]:
        return {p.name for p in run.ledger.parent.iterdir()}

    def record(step: str, before: set[str]) -> None:
        found[step] = sorted(kind(name) for name in names() - before)

    # A checkpoint raises the writer epoch, so a backup made before it would be refused as stale.
    run.done("checkpoint", "--out", str(checkpoint))
    before = names()
    # A runtime without a staged backup has no point B1. It finishes and leaves no partial file.
    copy_out = ("backup", "--ledger", str(run.ledger), "--out", str(backup))
    status, _ = run.command(*copy_out, fault="B1")
    record("backup-stopped", before)
    if status == STOPPED:
        expect(run.command(*copy_out)[0] == 0, "backup")
    expect(not backup.with_name(backup.name + ".partial").exists(), "partial-replaced")
    words = ("--backup", str(backup), "--checkpoint", str(checkpoint))
    for fault in ("X1", "X2", "X3"):
        # An open reader keeps the ledger's -wal and -shm files, as a running role would.
        reader = run.view()
        reader.execute("SELECT count(*) FROM events").fetchone()
        before = names()
        status, _ = run.operator("restore", *words, fault=fault)
        record(f"restore-stopped-{fault}", before)
        if status == STOPPED:
            run.done("restore", *words)
        else:
            expect(status == 0, "restore")
        kept |= {kind(name) for name in names()}
        reader.close()
        expect(not run.ledger.with_name(run.ledger.name + ".restoring").exists(), "staged-used")
    found["kept-after-success"] = sorted(kept)
    return found


def kind(name: str) -> str:
    """The file name with the varying time removed."""
    stem, mark, rest = name.partition(".replaced-")
    suffix = next((s for s in ("-wal", "-shm") if rest.endswith(s)), "")
    return f"{stem}{mark}<time>{suffix}" if mark else name


def run_scenarios(runtime: Path, verifier: Path, base: Path) -> dict[str, Any]:
    """Run every scenario below ``base``, an existing empty directory."""
    expect(base.is_dir() and not any(base.iterdir()), "empty-directory-required")
    usage = subprocess.run([str(runtime)], capture_output=True, text=True, check=False, timeout=30)
    commands = usage.stdout + usage.stderr
    clients, skips = "client-forget" in commands, "\n  skip " in commands
    report: dict[str, Any] = {
        "schema_version": "deletion-scenarios-1.0.0",
        "client_forget": "exercised" if clients else NOT_SUPPORTED,
    }
    with Run(runtime, base / "a") as run, Run(runtime, base / "b") as other:
        run.create()
        other.create()
        run.contribute()
        report["active-open"] = refused_while_active(run, clients)
        run.release()
        expect(run.exit("coordinator") == 0 and run.round()[1] == "released", "released")
        run.stop()
        receipt = run.out / "receipt.json"
        run.done("export-receipt", "--out", str(receipt))
        anchors = run.setup / "anchors.json"
        report["wrong-target"] = wrong_targets(run, other, clients)
        if clients:
            report["unknown-files"] = unknown_files(run.copy(base / "unknown"))
        report["released-and-interrupted"] = forget_all(run, clients, interrupt=True)

        # Round 2 reserves and then its authority stops: the sum may be known, nothing is released.
        setup = run.out / "setup-2"
        run.done("next-round", "--out", str(setup))
        run.setup, run.sockets = setup, run.out / "run-2"
        run.sockets.mkdir(mode=0o700)
        run.done("start")
        run.contribute(fault="K3")
        run.release()
        expect(run.exit("authority") == STOPPED, "authority-stopped")
        run.stop()
        report["active-reserved"] = refused_while_active(run, clients)
        run.done("cancel")
        report["aborted"] = forget_all(run.copy(base / "aborted"), clients)
        if skips:
            run.done("skip", "--out", str(run.out / "skip.json"))
            report["skipped"] = forget_all(run, clients)
        else:
            report["skipped"] = NOT_SUPPORTED

        report["recovery-files"] = recovery_copies(run)
        listed = {i["location"] for i in run_inventory(load_policy(), run.out)}
        present = {p.relative_to(run.out).as_posix() for p in run.ledger.parent.iterdir()}
        expect(present - {LEDGER} <= listed, "every-recovery-file-is-listed")
        check = subprocess.run(
            [str(verifier), "receipt", str(receipt), "--trust", str(anchors)],
            capture_output=True,
            check=False,
            timeout=LIMIT,
        )
        expect(check.returncode == 0 and json.loads(check.stdout)["accepted"], "receipt-verifies")
        report["receipt_verifies_after_deletion"] = True
    return report
