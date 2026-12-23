"""What a noisy pilot-a1 round would have to record, as a synthetic reference (#55-#57).

The runtime adds no noise and keeps no accountant. This module joins the existing references
so that the missing runtime rules can be tested together:

* `EntropyJournal`: a durable record of which entropy instance belongs to which reservation;
* `RoundBook`: one journal per declared pilot observer, charged before any noise is drawn;
* exact laws for an abort that depends on the noise, and for changing cohorts;
* the arithmetic behind `docs/DP-DECISION-PACKET.md`.

It enforces nothing in the runtime and proves no privacy of a deployed system.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Iterable
from fractions import Fraction
from pathlib import Path
from typing import Any

from fzkml_transcript.entropy import EntropyPolicy
from fzkml_transcript.ledger import Observation, ReferenceAccountant, canonical, digest
from python.fzkml_math import pilot_accounting as pa
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps

ZERO = "0" * 64
FIELDS = ("release", "context", "contributor", "instance", "seed_tag")


def seed_tag(seed: bytes) -> str:
    """Public tag of a secret seed: equal seeds always give equal tags.

    A salted commitment would hide reuse. The tag hides the seed only if the seed is
    uniform and long, so shorter seeds are refused.
    """
    if type(seed) is not bytes or len(seed) != 32:
        raise ValueError("a 32-byte seed is required")
    return hashlib.sha256(b"FZK-S02-ENTROPY-TAG-01\0" + seed).hexdigest()


class EntropyJournal:
    """Append-only, hash-chained bindings of entropy instances to reservations.

    `entropy.EntropyUseRegistry` keeps the same rule in memory only, so a restart forgets it.
    This journal also refuses the same seed under a new instance name. It relies on an honest
    entropy service to compute the tag from the seed that it really uses.
    """

    def __init__(self, path: Path, policy: EntropyPolicy, *, create: bool = False):
        policy.require_available()
        self.path = path
        flags = os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if create else 0)
        os.close(os.open(path, flags, 0o600))
        self.rows()

    @staticmethod
    def _parse(data: bytes) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        previous = ZERO
        for line in data.splitlines(keepends=True):
            try:
                row = json.loads(line)
            except ValueError as error:
                raise ValueError("malformed entropy journal") from error
            if (
                not isinstance(row, dict)
                or set(row) != {*FIELDS, "previous", "hash"}
                or canonical(row) != line
                or row["previous"] != previous
                or row["hash"] != digest({k: v for k, v in row.items() if k != "hash"})
            ):
                raise ValueError("entropy journal chain mismatch")
            rows.append(row)
            previous = row["hash"]
        return rows

    def rows(self) -> list[dict[str, Any]]:
        return self._parse(self.path.read_bytes())

    def bind(self, **binding: str) -> None:
        """Bind once. An identical repeat is accepted; anything else is refused."""
        if set(binding) != set(FIELDS) or not all(binding.values()):
            raise ValueError("release, context, contributor, instance and seed tag required")
        if not re.fullmatch(r"[a-f0-9]{64}", binding["seed_tag"]):
            raise ValueError("seed tag required")
        with open(os.open(self.path, os.O_RDWR | os.O_NOFOLLOW), "r+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            rows = self._parse(stream.read())
            for row in rows:
                if all(row[k] == binding[k] for k in FIELDS):
                    return
                if row["release"] == binding["release"]:
                    if row["contributor"] == binding["contributor"]:
                        raise ValueError("release identifier cannot change context or entropy")
                    if row["context"] != binding["context"]:
                        raise ValueError("release identifier cannot change context or entropy")
                if row["instance"] == binding["instance"]:
                    raise ValueError("declared entropy instance reused")
                if row["seed_tag"] == binding["seed_tag"]:
                    raise ValueError("seed reused under another entropy instance")
            row = binding | {"previous": rows[-1]["hash"] if rows else ZERO}
            stream.seek(0, os.SEEK_END)
            stream.write(canonical(row | {"hash": digest(row)}))
            stream.flush()
            os.fsync(stream.fileno())

    def contributors(self, release: str) -> frozenset[str]:
        return frozenset(r["contributor"] for r in self.rows() if r["release"] == release)


# The six pilot observers of S02-E3 (#57) and the views that each one combines.
OBSERVERS: dict[str, tuple[str, ...]] = {
    "public": ("public",),
    "honest-client": ("client-j", "public"),
    "recipient": ("recipient-j", "public"),
    "coordinator": ("coordinator", "public"),
    "coordinator-and-recipient": ("coordinator", "recipient-j", "public"),
    "operator-logs": ("operator", "public"),
}


def unprotected_views(observer: str) -> list[str]:
    """Views of the #57 target design that no mechanism covers for this observer."""
    return sorted(
        f"{o}/{item}"
        for (o, item), entry in pa.TABLE.items()
        if o in OBSERVERS[observer] and entry.target == "explicitly-unprotected"
    )


class RoundBook:
    """Reservations, entropy bindings and one accountant for each pilot observer.

    Order of a reservation: charge every protected observer, then bind the entropy, then draw
    the noise. A crash in between leaves a charge without a release, never the reverse.
    """

    def __init__(
        self,
        directory: Path,
        epsilon_cap: Fraction,
        rounds: int,
        contributors: frozenset[str] = frozenset({"authority"}),
        *,
        create: bool = False,
    ):
        if not contributors:
            raise ValueError("at least one noise contributor required")
        self.cap, self.contributors = epsilon_cap, contributors
        self.entropy = EntropyJournal(directory / "entropy.jsonl", pa.POLICY, create=create)
        self.journals = {
            name: ReferenceAccountant(
                directory / f"{name}.jsonl", pa.policy(name, epsilon_cap, rounds), create=create
            )
            for name in OBSERVERS
        }

    def protected(self) -> list[str]:
        return [name for name in OBSERVERS if not unprotected_views(name)]

    def _everyone(self, item: Observation) -> None:
        for journal in self.journals.values():
            journal.authorize(item)

    def reserve(self, round_id: str, context: str, seeds: dict[str, bytes]) -> None:
        """Charge the round. `seeds` maps each contributor to the seed that it will use."""
        for name in self.protected():
            self.journals[name].authorize(pa.charge(round_id, self.cap))
        for name in OBSERVERS:
            for view in unprotected_views(name):
                label = view.replace("/", "-")
                self.journals[name].authorize(
                    Observation(
                        event_id=f"synthetic:{round_id}:{label}",
                        output_id=f"synthetic:{round_id}:{label}",
                        kind="diagnostic",
                        classification="explicitly-unprotected",
                        payload_digest=digest({"round": round_id, "view": view}),
                        justification="no-mechanism-covers-this-view",
                    )
                )
        for contributor, seed in sorted(seeds.items()):
            self.entropy.bind(
                release=round_id,
                context=context,
                contributor=contributor,
                instance=f"{round_id}/{contributor}",
                seed_tag=seed_tag(seed),
            )

    def _state(self, round_id: str) -> tuple[bool, bool]:
        """(released, aborted), read from the public journal."""
        events = [
            json.loads(line)["observation"]["event_id"]
            for line in self.journals["public"].path.read_bytes().splitlines()[1:]
        ]
        return f"synthetic:{round_id}:model" in events, f"synthetic:{round_id}:abort" in events

    def release(self, round_id: str) -> None:
        """Record the noisy model, unless a noise share is missing or the round was aborted."""
        if self.entropy.contributors(round_id) != self.contributors:
            raise ValueError("noise share missing; release refused")
        if self._state(round_id)[1]:
            raise ValueError("aborted reservation cannot release")
        for name in self.protected():
            self.journals[name].authorize(pa.model(round_id))

    def abort(self, round_id: str) -> None:
        """End a reservation without a release. The charge stays."""
        if self._state(round_id)[0]:
            raise ValueError("released round cannot abort")
        self._everyone(pa.public_event(round_id, "failure", "abort"))

    def spent(self) -> dict[str, Fraction]:
        return {n: Fraction(j.summary()["epsilon"]) for n, j in self.journals.items()}


# Exact laws on small profiles.


def abort_and_retry_law(
    mech: pm.Mechanism, weighted_sum: int, accept: Callable[[int], bool], attempts: int
) -> dict[tuple[int, int | None], Fraction]:
    """Law of (aborted attempts, released value) when each abort is chosen after the noise.

    Every attempt is a new reservation with fresh noise. After `attempts` the budget is spent
    and nothing is released (value None).
    """
    if attempts < 1:
        raise ValueError("attempts")
    law = mech.output_law(weighted_sum)
    accepted = {r: p for r, p in law.items() if accept(r)}
    rejected = 1 - sum(accepted.values(), Fraction(0))
    result: dict[tuple[int, int | None], Fraction] = {
        (k, r): rejected**k * p for k in range(attempts) for r, p in accepted.items()
    }
    result[(attempts, None)] = rejected**attempts
    return result


def max_ratio(left: dict[Any, Fraction], right: dict[Any, Fraction]) -> Fraction | None:
    """Largest probability ratio in either direction, or None when a support differs."""
    worst = Fraction(1)
    for key in left.keys() | right.keys():
        p, q = left.get(key, Fraction(0)), right.get(key, Fraction(0))
        if not p and not q:
            continue
        if not p or not q:
            return None
        worst = max(worst, p / q, q / p)
    return worst


def rounds_seen(cohorts: Iterable[frozenset[str]]) -> dict[str, int]:
    """Reservations that contain each client. Cohorts must be public and data-independent."""
    counts: dict[str, int] = {}
    for cohort in cohorts:
        for client in cohort:
            counts[client] = counts.get(client, 0) + 1
    return counts


def entity_sensitivity(clients: int) -> int:
    """Exact largest change of S when one entity's records sit at `clients` clients."""
    if not 1 <= clients <= ps.CLIENTS:
        raise ValueError("clients")
    widths = (max(u) - min(u) for u in (ps.reachable(w) for w in range(-32, 33)))
    return clients * 4 * max(widths)  # every weight can be 4 and updates are independent


# Arithmetic for the decision packet. Floats are for display only.


def budget_row(total: Fraction, rounds: int) -> dict[str, Any]:
    """Split a total pure epsilon evenly over the reserved rounds."""
    delta = pa.sensitivity()
    mech = pm.Mechanism(pm.calibrate(delta, total / rounds), 2**16, pm.DEMO_MODULUS)
    p = float(mech.p)
    sigma = math.sqrt(2 * p) / (1 - p)
    return {
        "total_epsilon": str(total),
        "rounds": rounds,
        "per_round": str(total / rounds),
        "sigma_sum": round(sigma),
        "within_half_unit": round(float(1 - mech.tail(6)), 3),
        # Equal weights c: sensitivity 50 c and D = n c, so c cancels.
        "clients_for_half_unit": math.ceil(2 * sigma * 50 / delta),
        "wraps_below_2^-64": mech.wrap_bound() < Fraction(1, 2**64),
    }


def gaussian_sigma(total: float, rounds: int, delta: float) -> float:
    """Ideal Gaussian sigma for the same total, by zCDP: eps = rho + 2 sqrt(rho ln(1/delta)).

    A comparison only (Bun and Steinke 2016). No finite sampler or proof here covers it.
    """
    log = math.log(1 / delta)
    rho = (math.sqrt(log + total) - math.sqrt(log)) ** 2
    return pa.sensitivity() * math.sqrt(rounds / (2 * rho))
