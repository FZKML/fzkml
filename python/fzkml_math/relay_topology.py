"""Public synthetic topology reference retained from PRs #125 and #155."""

from __future__ import annotations

from typing import Any


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def check_topology(
    groups: list[list[str]],
    available: set[str],
    views: dict[str, list[str]],
    colluding_recipients: int = 1,
    *,
    available_relays: set[str] | None = None,
    available_recipients: set[str] | None = None,
) -> None:
    """Check declared release preconditions, not shares, transport or confidentiality.

    Omitted availability arguments retain the original all-online fixture.
    Recipient slots denote three distinct principals, globally, in every route.
    """
    require(1 <= len(groups) <= 12 and all(groups), "topology-shape")
    roster = [f"c{i}" for i in range(12)]
    flattened = [client for group in groups for client in group]
    require(
        sorted(flattened) == sorted(roster) and len(set(flattened)) == 12,
        "changed-cohort-or-duplicate-route",
    )
    require(available == set(roster), "partition-or-dropout-requires-abort")
    roles = {"coordinator"} | (
        {f"relay{i}" for i in range(len(groups))} if len(groups) > 1 else set()
    )
    require(set(views) == roles, "missing-role-observer-view")
    require(
        all(
            set(view) <= {"routing-metadata", "opaque-payloads", "global-release"}
            for view in views.values()
        ),
        "unauthorized-relay-observation",
    )
    require(
        type(colluding_recipients) is int and 0 <= colluding_recipients < 2,
        "reconstruction-threshold-exceeded",
    )
    relays = roles - {"coordinator"}
    require(
        available_relays is None or available_relays == relays,
        "relay-partition-requires-abort",
    )
    recipients = {"recipient0", "recipient1", "recipient2"}
    online = recipients if available_recipients is None else available_recipients
    require(online <= recipients and len(online) >= 2, "global-recipient-quorum-not-met")


def subgroup_counterexample() -> dict[str, Any]:
    left = list(range(1, 13))
    right = list(left)
    right[0] += 1
    right[4] -= 1
    groups = [list(range(i, i + 4)) for i in (0, 4, 8)]
    return {
        "global_left": sum(left),
        "global_right": sum(right),
        "subgroups_left": [sum(left[i] for i in g) for g in groups],
        "subgroups_right": [sum(right[i] for i in g) for g in groups],
        "scope": "same global output, distinguishable clear relay sums; no DP theorem",
    }
