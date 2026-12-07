"""Continuation after an aborted disclosure reservation on Context/State v2 (OS-07, #195).

Reference model, not the Rust ledger. Two rule sets over the v2 fields `parent`,
`parent_release` and `supersedes` (PR #244, `docs/OS-27-CONTEXT-STATE-V2.md`):

* ``"pr244"`` mirrors `durable.rs` of #244 at 83deb2a: `begin` needs head == parent and
  `check_lineage` (a `parent_release` must name a release whose certificate child is the
  parent; a `supersedes` must name an aborted reservation). `reserve` takes the parent's
  disclosure slot once. Nothing moves the head after an abort, so every later round on
  that parent can begin and collect packets but never reserve (option A, the dead end).
* ``"D"`` is the transition proposed in `specs/privacy/aborted-reservation-v1.md` (rule D),
  written onto the v2 fields: `skip` records a signed no-release certificate whose child is
  the parent at sequence + 1, and moves the head there. The next context names that state
  as `parent`, the aborted release as `parent_release`, and the same release as
  `supersedes`. `supersedes` is required exactly when the parent came from a skip, so the
  continuation is visible inside the proved context. A round that does not continue from
  the head is refused at `begin`, before any client sends a packet.

Neither rule removes an exposure: every reservation stays counted (`exposures`), and the
aborted round keeps its slot, release ID and observation row. Rule D is a proposal; no
maintainer decision adopts it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from . import state_v2 as v2

RULES = ("pr244", "D")


class ContinuationError(ValueError):
    pass


def ensure(ok: bool, code: str) -> None:
    if not ok:
        raise ContinuationError(code)


def release_id(context: str, root: bytes) -> str:
    """Stand-in for the permit's release ID (one per reservation); opaque here."""
    return hashlib.sha256(b"one-release-v1\0" + bytes.fromhex(context) + root).hexdigest()


@dataclass
class Round:
    context: dict[str, Any]
    phase: str = "open"
    release: str | None = None
    contributions: int = 0


@dataclass
class Ledger:
    rule: str
    head: dict[str, Any]
    rounds: dict[str, Round] = field(default_factory=dict)
    slots: dict[str, str] = field(default_factory=dict)  # parent state id -> round
    certificates: dict[str, dict[str, Any]] = field(default_factory=dict)  # release -> cert
    observations: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        ensure(self.rule in RULES, "unknown-rule")

    # -- lineage ------------------------------------------------------------
    def _check_lineage(self, context: dict[str, Any]) -> None:
        parent = v2.state_id(context["parent"])
        release = context["parent_release"]
        if release is not None:
            certificate = self.certificates.get(bytes(release).hex())
            ensure(
                certificate is not None and certificate["child"] == parent,
                "parent-release-mismatch",
            )
        supersedes = context["supersedes"]
        if supersedes is not None:
            aborted = {r.release for r in self.rounds.values() if r.phase in ("aborted", "skipped")}
            ensure(bytes(supersedes).hex() in aborted, "supersedes-unknown-release")
        if self.rule == "D":
            from_skip = (
                release is not None
                and self.certificates[bytes(release).hex()]["phase"] == "skipped"
            )
            # Proposed: `supersedes` is set exactly when the parent is a skip successor,
            # and then names that skip's release.
            ensure(
                (supersedes is not None) == from_skip
                and (supersedes is None or supersedes == release),
                "supersedes-lineage-mismatch",
            )
            # Proposed: a parent whose slot is taken cannot open a round at all.
            ensure(parent not in self.slots, "parent-already-authorized-other-disclosure")

    def begin(self, context: dict[str, Any]) -> str:
        cid = v2.context_id(context)
        ensure(v2.state_id(self.head) == v2.state_id(context["parent"]), "stale-parent")
        self._check_lineage(context)
        self.rounds.setdefault(cid, Round(context))
        return cid

    def admit(self, cid: str) -> None:
        round_ = self.rounds[cid]
        ensure(round_.phase == "open", "round-not-open")
        round_.contributions += 1

    def reserve(self, cid: str, root: bytes) -> str:
        round_ = self.rounds[cid]
        ensure(round_.phase in ("open", "reserved"), "reserve-round-state")
        ensure(v2.state_id(self.head) == v2.state_id(round_.context["parent"]), "stale-parent")
        parent = v2.state_id(round_.context["parent"])
        ensure(
            self.slots.setdefault(parent, cid) == cid, "parent-already-authorized-other-disclosure"
        )
        if round_.release is None:
            round_.release = release_id(cid, root)
            self.observations.append(
                {"round": cid, "release": round_.release, "kind": "possibly-exposed-clean-sum"}
            )
        round_.phase = "reserved"
        return round_.release

    def release(self, cid: str, model: int) -> dict[str, Any]:
        round_ = self.rounds[cid]
        ensure(round_.phase == "reserved" and round_.release is not None, "release-round-state")
        parent = round_.context["parent"]
        child = v2.state(model, sequence=parent["sequence"] + 1)
        self.certificates[str(round_.release)] = {
            "phase": "released",
            "release": round_.release,
            "child": v2.state_id(child),
        }
        round_.phase = "released"
        self.head = child
        return child

    def abort(self, cid: str, reason: str) -> None:
        round_ = self.rounds[cid]
        ensure(round_.phase != "released", "immutable-release-decision")
        ensure(round_.phase in ("open", "reserved"), "immutable-abort-decision")
        round_.phase = "aborted"
        if round_.release is not None:
            self.observations.append(
                {"round": cid, "release": round_.release, "kind": f"aborted:{reason}"}
            )

    def skip(self, cid: str) -> dict[str, Any]:
        """Rule D: no-release successor = parent with sequence + 1, head moves there."""
        ensure(self.rule == "D", "no-release-successor-state")
        round_ = self.rounds[cid]
        ensure(
            round_.phase == "aborted" and round_.release is not None,
            "no-release-successor-state",
        )
        parent = round_.context["parent"]
        ensure(v2.state_id(self.head) == v2.state_id(parent), "stale-parent")
        successor = dict(parent, sequence=parent["sequence"] + 1)
        self.certificates[str(round_.release)] = {
            "phase": "skipped",
            "release": round_.release,
            "child": v2.state_id(successor),
        }
        round_.phase = "skipped"
        self.observations.append(
            {"round": cid, "release": round_.release, "kind": "no-release-successor"}
        )
        self.head = successor
        return successor

    def exposures(self) -> int:
        """Possible clean-sum exposures: reservations, released or not; never decreases."""
        return sum(o["kind"] == "possibly-exposed-clean-sum" for o in self.observations)


def _as_list(value: str | None) -> list[int] | None:
    return list(bytes.fromhex(value)) if value is not None else None


def successor_context(
    template: dict[str, Any],
    parent: dict[str, Any],
    *,
    session: bytes,
    parent_release: str | None,
    supersedes: str | None,
) -> dict[str, Any]:
    """A v2 Context for the next round from `template` (any valid v2 context)."""
    return dict(
        template,
        session=list(session),
        round=parent["sequence"],
        parent=parent,
        parent_release=_as_list(parent_release),
        supersedes=_as_list(supersedes),
    )
