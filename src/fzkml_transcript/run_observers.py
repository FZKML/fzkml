"""Who holds what in a pilot-a1 run of the current runtime (FZK-R024, #52; S02-E1 a).

Two checks against ``specs/privacy/observer-runtime-pilot-a1-v2.json``:

* ``classify``: every file of a run directory has exactly one declared holder and audience.
  A file the table does not name is an error, so a new artifact cannot appear unnoticed.
* ``learned``: what a set of colluding roles can compute from the exact values it holds.
  Every share is a linear form in the six unknowns (u1, u2, u3, r1, r2, r3), where client
  i's packet for recipient j is u_i + j r_i. A value is learned when its form lies in the
  span of the held forms. Arithmetic is over the rationals.

The coalition result covers exact linear knowledge only. It leaves out range effects (a
weighted sum at its extreme fixes every update), commitments, proofs, timing and metadata,
and it is not a privacy guarantee.
"""

from __future__ import annotations

import fnmatch
import json
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import Any

from .release_identity import ReleaseIdentityError, ensure

ROOT = Path(__file__).resolve().parents[2]
TABLE = ROOT / "specs/privacy/observer-runtime-pilot-a1-v2.json"
WEIGHTS = (1, 2, 1)
Form = tuple[Fraction, ...]
ROLES = (
    "client-1",
    "client-2",
    "client-3",
    "recipient-1",
    "recipient-2",
    "recipient-3",
    "coordinator",
    "authority",
    "auditor",
    "operator",
    "public",
)


def load_table(path: Path = TABLE) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


# --------------------------------------------------------------------------- run files


def classify(out: Path, table: dict[str, Any]) -> dict[str, str]:
    """Run file -> artifact id; raises on a file that no row, or more than one row, names."""
    found: dict[str, str] = {}
    for path in sorted(p for p in out.rglob("*") if p.is_file() or p.is_socket()):
        name = path.relative_to(out).as_posix()
        rows = [
            row["id"]
            for row in table["artifacts"]
            if any(_matches(name, pattern) for pattern in row["paths"])
        ]
        if len(rows) != 1:
            error = ReleaseIdentityError("unknown-run-artifact")
            error.add_note(f"{name}: {rows or 'no row'}")
            raise error
        found[name] = rows[0]
    return found


def _matches(name: str, pattern: str) -> bool:
    """``fnmatch`` per segment, so ``*`` never crosses a directory. ``<id>`` is 64 hex digits."""
    parts, wanted = name.split("/"), pattern.replace("<id>", "[0-9a-f]" * 64).split("/")
    return len(parts) == len(wanted) and all(
        fnmatch.fnmatchcase(a, b) for a, b in zip(parts, wanted, strict=True)
    )


# --------------------------------------------------------------------------- coalitions


def _form(**terms: int) -> Form:
    names = ("u1", "u2", "u3", "r1", "r2", "r3")
    ensure(set(terms) <= set(names), "unclassified-observation")
    return tuple(Fraction(terms.get(name, 0)) for name in names)


def packet_share(client: int, recipient: int) -> Form:
    return _form(**{f"u{client}": 1, f"r{client}": recipient})


def aggregate_share(recipient: int) -> Form:
    terms = [
        [Fraction(w) * x for x in packet_share(i, recipient)] for i, w in enumerate(WEIGHTS, 1)
    ]
    return tuple(sum(column, Fraction(0)) for column in zip(*terms, strict=True))


def update(client: int) -> Form:
    return _form(**{f"u{client}": 1})


def weighted_sum() -> Form:
    return _form(u1=WEIGHTS[0], u2=WEIGHTS[1], u3=WEIGHTS[2])


def held(role: str) -> list[Form]:
    """Exact linear forms a role receives, stores or computes in a released round."""
    kind, _, index = role.partition("-")
    ensure(role in ROLES, "unclassified-observation")
    if kind == "client":
        return [packet_share(int(index), j) for j in (1, 2, 3)]
    if kind == "recipient":
        return [packet_share(i, int(index)) for i in (1, 2, 3)]
    if role in ("coordinator", "authority", "auditor"):
        # Threshold 2: the collected, stored or receipt shares, any two of the three.
        return [aggregate_share(1), aggregate_share(2)]
    return []  # operator and public: the rounded model is not a linear form


def rank(forms: list[Form]) -> int:
    rows, count = [list(f) for f in forms], 0
    for column in range(6):
        pivot = next((r for r in range(count, len(rows)) if rows[r][column]), None)
        if pivot is None:
            continue
        rows[count], rows[pivot] = rows[pivot], rows[count]
        for r in range(count + 1, len(rows)):
            factor = rows[r][column] / rows[count][column]
            rows[r] = [a - factor * b for a, b in zip(rows[r], rows[count], strict=True)]
        count += 1
    return count


def learned(roles: tuple[str, ...]) -> list[str]:
    """Targets the coalition can compute exactly: ``S`` and each client's update."""
    forms = [form for role in roles for form in held(role)]
    base = rank(forms)
    targets = {"S": weighted_sum()} | {f"u{i}": update(i) for i in (1, 2, 3)}
    return [name for name, form in targets.items() if rank([*forms, form]) == base]


def minimal_coalitions(target: str) -> list[list[str]]:
    """Smallest role sets that learn ``target``, leaving out sets that contain another."""
    found: list[frozenset[str]] = []
    for size in range(1, len(ROLES) + 1):
        for roles in combinations(ROLES, size):
            if any(small <= set(roles) for small in found):
                continue
            if target in learned(roles):
                found.append(frozenset(roles))
    return [[r for r in ROLES if r in small] for small in found]
