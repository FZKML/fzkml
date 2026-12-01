"""Bounded post-start queue model; separate from the round's disclosure ledger."""

from __future__ import annotations

import hashlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from specifications.ci_assurance.rounds import Authority, State, model_step, require
from specifications.m4.reference import AdmissionReference

Event = tuple[str, int]
ACTIONS: tuple[Event, ...] = tuple(
    (op, slot) for slot in (0, 1) for op in ("cancel", "finish", "stale-finish", "retry")
)
PAYLOADS = (b"payload-a", b"payload-b")
KEYS = ("a", "b")


@dataclass(frozen=True)
class CompletionState:
    phases: tuple[str, str] = ("running", "running")
    cancelled: tuple[bool, bool] = (False, False)
    commits: tuple[int, int] = (0, 0)


def step(state: CompletionState, event: Event) -> tuple[CompletionState, str | bool]:
    """Independent transition rules; no calls into the mutable queue implementation."""
    op, slot = event
    require(event in ACTIONS, "unsupported-completion-event")
    phase = state.phases[slot]
    phases, cancelled, commits = list(state.phases), list(state.cancelled), list(state.commits)
    result: str | bool
    if op == "retry":
        result = "retransmission" if phase == "committed" else "joined-or-terminal-retry"
    elif op == "cancel":
        if phase == "committed":
            result = "already-committed"
        else:
            if phase == "running":
                cancelled[slot] = True
            result = phase
    elif op == "stale-finish" or phase != "running":
        result = False
    else:
        phases[slot] = "cancelled" if cancelled[slot] else "committed"
        result = phases[slot] == "committed"
        commits[slot] += int(result)
    return replace(
        state,
        phases=(phases[0], phases[1]),
        cancelled=(cancelled[0], cancelled[1]),
        commits=(commits[0], commits[1]),
    ), result


class CompletionTrace:
    """Observe linearization under the reference's own reentrant lock, not a load test."""

    def __init__(self) -> None:
        self.queue = AdmissionReference(workers=2, waiting=2, work=4)
        for key, payload in zip(KEYS, PAYLOADS, strict=True):
            require(self.queue.submit(key, payload, 2) == "queued", "completion-setup")
        starts = [self.queue.start(), self.queue.start()]
        require(all(item is not None for item in starts), "completion-starts")
        self.tokens = tuple(item[1] for item in starts if item is not None)
        self.state = CompletionState()
        self.success_returns = [0, 0]
        self.history: list[Event] = []

    def apply(self, event: Event) -> None:
        with self.queue.lock:
            op, slot = event
            expected, response = step(self.state, event)
            key = KEYS[slot]
            if op == "retry":
                actual: str | bool = self.queue.submit(key, PAYLOADS[slot], 2)
            elif op == "cancel":
                actual = self.queue.cancel(key)
            else:
                token = self.tokens[slot] if op == "finish" else 0
                actual = self.queue.finish(key, token, True)
                self.success_returns[slot] += int(actual)
            require(
                type(actual) is type(response) and actual == response,
                "queue-completion-response-divergence",
            )
            jobs = [self.queue.jobs[k] for k in KEYS]
            require(
                tuple(j.state for j in jobs) == expected.phases
                and tuple(j.cancel_requested for j in jobs) == expected.cancelled
                and tuple(self.success_returns) == expected.commits,
                "queue-completion-state-divergence",
            )
            running = sum(phase == "running" for phase in expected.phases)
            accepted = {
                k: hashlib.sha256(p).hexdigest()
                for k, p, count in zip(KEYS, PAYLOADS, expected.commits, strict=True)
                if count == 1
            }
            require(
                all(c in (0, 1) for c in expected.commits)
                and self.queue.accepted == accepted
                and (self.queue.running, self.queue.reserved) == (running, 2 * running)
                and not self.queue.queue
                and len(self.queue.jobs) == 2,
                "queue-commit-or-reservation-invariant",
            )
            self.state = expected
            self.history.append(event)


def explore_completion(max_states: int = 256) -> dict[str, Any]:
    """Check each reachable edge against a fresh reference replay of its shortest prefix."""
    require(type(max_states) is int and 1 <= max_states <= 256, "completion-resource-bound")
    initial = CompletionState()
    queue: deque[tuple[CompletionState, tuple[Event, ...]]] = deque([(initial, ())])
    seen = {initial}
    edges = 0
    while queue:
        state, path = queue.popleft()
        for action in ACTIONS:
            edges += 1
            candidate, _ = step(state, action)
            reference = CompletionTrace()
            for event in (*path, action):
                reference.apply(event)
            require(reference.state == candidate, "completion-model-divergence")
            if candidate not in seen:
                if len(seen) >= max_states:
                    return {"outcome": "inconclusive", "states": len(seen), "edges": edges}
                seen.add(candidate)
                queue.append((candidate, (*path, action)))
    return {"outcome": "successful", "states": len(seen), "edges": edges}


def round_projection(trace: CompletionTrace) -> None:
    """Only successful worker commits may become verified round admissions."""
    authority, expected = Authority(), State()
    events = [
        ("admit", f"c{i}", f"p{i}", "h0")
        for i, count in enumerate(trace.state.commits)
        if count == 1
    ]
    events += [
        (op, identity, "", "h0")
        for op, identity in (
            ("freeze", ""),
            ("reserve", ""),
            ("share", "s0"),
            ("share", "s1"),
            ("release", ""),
            ("release", ""),
        )
    ]
    if sum(trace.state.commits) < 2:
        events.append(("timeout", "", "", "h0"))
    for event in events:
        expected = model_step(expected, event)
        require(authority.apply(event) == expected, "completion-round-projection-divergence")
    if sum(trace.state.commits) == 2:
        require(
            expected.phase == "released" and expected.releases == expected.charged == 1,
            "completion-round-release",
        )
    else:
        require(
            expected.phase == "aborted" and expected.releases == expected.charged == 0,
            "cancelled-cohort-must-not-release",
        )


def concurrent_completion() -> int:
    race = CompletionTrace()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(race.apply, list(ACTIONS) * 2))
    for action in (("finish", 0), ("finish", 1), ("retry", 0), ("retry", 1)):
        race.apply(action)
    round_projection(race)
    successful = CompletionTrace()
    operations: list[Event] = [
        (op, slot) for op in ("finish", "retry", "stale-finish") for slot in (0, 1)
    ] * 2
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(successful.apply, operations))
    for action in (("cancel", 0), ("cancel", 1), ("finish", 0), ("finish", 1)):
        successful.apply(action)
    require(successful.state.commits == (1, 1), "successful-completion-missing")
    round_projection(successful)
    return len(race.history) + len(successful.history)
