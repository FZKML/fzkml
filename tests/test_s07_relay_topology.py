"""Conformance cases retained from the M4 topology reference."""

from __future__ import annotations

import copy
import unittest
from itertools import combinations

from python.fzkml_math.relay_topology import check_topology, subgroup_counterexample


class RelayTopologyTests(unittest.TestCase):
    def test_hierarchy_global_cohort_and_views(self) -> None:
        roster = [f"c{i}" for i in range(12)]
        groups = [roster[i : i + 4] for i in (0, 4, 8)]
        views = {f"relay{i}": ["opaque-payloads"] for i in range(3)}
        views["coordinator"] = ["global-release"]
        check_topology(groups, set(roster), views)
        check_topology([roster], set(roster), {"coordinator": ["global-release"]})
        for bad_groups, available, bad_views, corrupt in (
            ([groups[0], groups[1], groups[1]], set(roster), views, 1),
            (groups, set(roster[:-1]), views, 1),
            (groups, set(roster), dict(views, relay0=["subgroup-sum"]), 1),
            (groups, set(roster), views, 2),
        ):
            with self.assertRaises(ValueError):
                check_topology(bad_groups, available, bad_views, corrupt)

    def test_route_changes_preserve_cohort_sum_and_global_threshold(self) -> None:
        roster = [f"c{i}" for i in range(12)]
        values = {client: i + 1 for i, client in enumerate(roster)}
        weights = dict.fromkeys(roster, 1)
        recipients = {f"recipient{i}" for i in range(3)}
        for groups in (
            [roster],
            [roster[i : i + 4] for i in (0, 4, 8)],
            [roster[i::3] for i in range(3)],
        ):
            relays = {f"relay{i}" for i in range(len(groups))} if len(groups) > 1 else set()
            views = {relay: ["routing-metadata", "opaque-payloads"] for relay in relays}
            views["coordinator"] = ["global-release"]
            routed = [client for group in groups for client in group]
            with self.subTest(groups=groups):
                self.assertCountEqual(routed, roster)
                self.assertEqual(len(set(routed)), 12)
                self.assertEqual(sum(weights[c] for c in routed), 12)
                self.assertEqual(
                    sum(sum(weights[c] * values[c] for c in group) for group in groups), 78
                )
                for count in range(4):
                    for online in combinations(sorted(recipients), count):
                        if count >= 2:
                            check_topology(
                                groups,
                                set(roster),
                                views,
                                available_relays=relays,
                                available_recipients=set(online),
                            )
                        else:
                            with self.assertRaisesRegex(ValueError, "quorum-not-met"):
                                check_topology(
                                    groups,
                                    set(roster),
                                    views,
                                    available_relays=relays,
                                    available_recipients=set(online),
                                )
                with self.assertRaisesRegex(ValueError, "reconstruction-threshold"):
                    check_topology(groups, set(roster), views, 2)
                # Additional slots cannot stand in for the three authorized principals.
                with self.assertRaisesRegex(ValueError, "quorum-not-met"):
                    check_topology(
                        groups,
                        set(roster),
                        views,
                        available_recipients={"recipient0", "relay0"},
                    )
                for role in views:
                    for forbidden in ("individual-update", "subgroup-sum"):
                        with self.assertRaisesRegex(ValueError, "unauthorized-relay"):
                            check_topology(groups, set(roster), dict(views, **{role: [forbidden]}))

    def test_relay_unavailability_aborts_without_cohort_shrink(self) -> None:
        roster = [f"c{i}" for i in range(12)]
        recipients = {f"recipient{i}" for i in range(3)}
        for groups in ([roster], [roster[i : i + 4] for i in (0, 4, 8)]):
            relays = {f"relay{i}" for i in range(len(groups))} if len(groups) > 1 else set()
            views = {relay: ["routing-metadata", "opaque-payloads"] for relay in relays}
            views["coordinator"] = ["global-release"]
            original = copy.deepcopy((groups, views, relays, recipients))
            for missing in sorted(relays):
                with self.subTest(missing=missing):
                    with self.assertRaisesRegex(ValueError, "relay-partition-requires-abort"):
                        check_topology(
                            groups,
                            set(roster),
                            views,
                            available_relays=relays - {missing},
                            available_recipients=recipients,
                        )
            with self.assertRaisesRegex(ValueError, "relay-partition-requires-abort"):
                check_topology(groups, set(roster), views, available_relays={"unlisted-relay"})
            with self.assertRaisesRegex(ValueError, "dropout-requires-abort"):
                check_topology(groups, set(roster[:-1]), views, available_relays=relays)
            self.assertEqual((groups, views, relays, recipients), original)
            # A separate all-online preflight can pass; recovery/replay is not modeled.
            check_topology(
                groups,
                set(roster),
                views,
                available_relays=relays,
                available_recipients=recipients,
            )

    def test_subgroup_outputs_expose_extra_information(self) -> None:
        pair = subgroup_counterexample()
        self.assertEqual(pair["global_left"], pair["global_right"])
        self.assertNotEqual(pair["subgroups_left"], pair["subgroups_right"])
        self.assertEqual(sum(pair["subgroups_left"]), pair["global_left"])
        self.assertEqual(sum(pair["subgroups_right"]), pair["global_right"])
