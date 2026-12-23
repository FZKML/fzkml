"""Operator commands and an abort after a reservation, on a copy of a finished run (#52, #113).

`build` extends a copy of one released demo run, so the original stays as the demo left it:

* every operator command runs as its own process, and what it prints is kept with the output of
  the roles, where the canary scan reads it;
* a checkpoint, a stopped and a finished backup, stopped and finished restores, a key rotation;
* a second round whose authority stops after the reservation, then `cancel` and,
  if the runtime has it, `skip`.

The binary must be a `fault-injection` build. One host, synthetic inputs, honest processes.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

STOPPED = 86  # exit status of a process at its fault point
RELEASE = re.compile(r"[0-9a-f]{64}\.json")


class HistoryError(ValueError):
    """A step did not end as expected. The message names the step only."""


class History:
    def __init__(self, binary: Path, out: Path, timeout: float):
        self.binary, self.out = binary.resolve(), out.resolve()
        self.setup, self.sockets = self.out / "setup", self.out / "run"
        self.ledger = self.out / "authority/ledger.sqlite"
        self.deadline = time.monotonic() + timeout
        self.commands: list[str] = []
        self.roles: dict[str, subprocess.Popen[bytes]] = {}

    def start(self, label: str, words: list[str], fault: str) -> subprocess.Popen[bytes]:
        environment = {k: v for k, v in os.environ.items() if not k.startswith("FZKML_")}
        if fault:
            environment["FZKML_FAULT"] = fault
        output = self.sockets / "output"
        output.mkdir(mode=0o700, exist_ok=True)
        number = 1
        while (output / f"{label}.{number}.stdout").exists():
            number += 1
        with (
            (output / f"{label}.{number}.stdout").open("xb") as stdout,
            (output / f"{label}.{number}.stderr").open("xb") as stderr,
        ):
            return subprocess.Popen(
                [str(self.binary), *words],
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
            )

    def wait(self, step: str, process: subprocess.Popen[bytes]) -> int:
        try:
            return process.wait(max(self.deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise HistoryError(f"{step}: timeout") from None

    def command(self, name: str, *words: str | Path, fault: str = "", setup: bool = True) -> int:
        """Run one operator command. With `fault`, it may stop there and is then run again."""
        where = ["--setup", str(self.setup)] if setup else []
        arguments = [name, *where, "--ledger", str(self.ledger), *map(str, words)]
        status = self.wait(name, self.start(f"operator-{name}", arguments, fault))
        if status != 0 and not (fault and status == STOPPED):
            raise HistoryError(f"{name}: exit {status}")
        self.commands.append(name)
        if status == STOPPED:
            self.command(name, *words, setup=setup)
        return status

    def spawn(self, name: str, *words: str | Path, fault: str = "") -> None:
        role, _, index = name.partition("-")
        arguments = [role, "--sockets", str(self.sockets), "--setup", str(self.setup)]
        arguments += [*(("--index", index) if index else ()), *map(str, words)]
        self.roles[name] = self.start(name, arguments, fault)

    def serve(self, name: str, *words: str | Path, fault: str = "") -> None:
        self.spawn(name, *words, fault=fault)
        while not (self.sockets / f"{name}.sock").exists():
            if self.roles[name].poll() is not None or time.monotonic() > self.deadline:
                raise HistoryError(f"{name}: no socket")
            time.sleep(0.05)

    def stop(self) -> None:
        for process in self.roles.values():
            process.kill()
            process.wait()
        self.roles.clear()

    def upkeep(self) -> None:
        """Status, events, checkpoint, backup, restore, receipt export and key rotation."""
        backup, checkpoint = self.out / "authority/backup.sqlite", self.out / "checkpoint.json"
        self.command("status")
        self.command("status", "--human")
        self.command("events")
        self.command("events", "--human")
        self.command("accounting-rows")
        self.command("export-revocations", "--out", self.out / "revocations.json")
        receipt = next(p for p in sorted(self.out.iterdir()) if RELEASE.fullmatch(p.name))
        receipt.unlink()
        self.command("export-receipt", "--out", receipt)
        # A checkpoint raises the writer epoch, so a backup made before it would be stale.
        self.command("checkpoint", "--out", checkpoint)
        self.command("backup", "--out", backup, fault="B1", setup=False)
        for fault in ("X1", "X2", "X3"):
            self.command("restore", "--backup", backup, "--checkpoint", checkpoint, fault=fault)
        self.command("rotate-authority", fault="R2")

    def aborted_round(self) -> None:
        """Three contributions, a reservation, a stopped authority, then `cancel` and `skip`."""
        following = self.out / "setup-round-2"
        self.command("next-round", "--out", following)
        self.setup, self.sockets = following, self.out / "run-2"
        self.sockets.mkdir(mode=0o700)
        self.command("start")
        published = self.out / "published"
        self.serve("authority", "--ledger", self.ledger, "--publish", published, fault="K3")
        for i in (1, 2, 3):
            self.serve(f"recipient-{i}", "--durable")
        self.serve("coordinator", "--wait-trigger")
        for i in (1, 2, 3):
            self.spawn(f"client-{i}", "--canary-input")
        for i in (1, 2, 3):
            if self.wait(f"client-{i}", self.roles.pop(f"client-{i}")) != 0:
                raise HistoryError(f"client-{i}: failed")
        (self.sockets / "release.go").write_bytes(b"go")
        if self.wait("authority", self.roles.pop("authority")) != STOPPED:
            raise HistoryError("authority: did not stop after the reservation")
        self.stop()
        self.command("cancel")
        self.command("status")
        self.command("events")
        usage = subprocess.run([str(self.binary)], capture_output=True, check=False, timeout=30)
        if b"\n  skip " in usage.stdout + usage.stderr:  # PR #393; a runtime may not have it yet.
            self.command("skip", "--out", self.out / "skip.json")
        self.command("accounting-rows")


def build(binary: Path, run: Path, out: Path, timeout: float) -> list[str]:
    """Copy `run` to `out` and extend the copy; returns the operator commands that ran."""
    shutil.copytree(run, out, ignore=shutil.ignore_patterns("*.sock"))
    history = History(binary, out, timeout)
    try:
        history.upkeep()
        history.aborted_round()
    finally:
        history.stop()
    return history.commands
