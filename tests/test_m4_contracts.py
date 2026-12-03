"""Adversarial semantics for M4 references; no genuine-proof or privacy claims."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

from jsonschema import Draft202012Validator, ValidationError

from specifications.m4.reference import (
    AdmissionReference,
    certificate,
    check_certificate_structure,
    check_checkpoint,
    check_external,
    check_topology,
    checkpoint,
    context,
    subgroup_counterexample,
    word,
)
from specifications.m4.run import ROOT, memory_case, observations, validate_observations


class M4ContractsTests(unittest.TestCase):
    def test_memory_strategies_bind_one_statement(self) -> None:
        for n in (64, 256, 1024):
            rows = [memory_case(n, mode) for mode in ("ram", "recompute", "external-memory")]
            with self.subTest(n=n):
                self.assertEqual(len({r["statement_sha256"] for r in rows}), 1)
                self.assertEqual(len({r["witness_sha256"] for r in rows}), 1)
                self.assertEqual([r["prepare_generated_records"] for r in rows], [n] * 3)
                self.assertEqual([r["compute_generated_records"] for r in rows], [n, 2 * n, n])
                for i, row in enumerate(rows):
                    for field in (
                        "application_file_read_bytes",
                        "application_file_write_bytes",
                        "temporary_file_bytes_peak",
                    ):
                        self.assertEqual(row[field], n * 8 if i == 2 else 0)
                    for field in (
                        "peak_process_rss_bytes",
                        "peak_vram_bytes",
                        "prove_seconds",
                        "verify_seconds",
                    ):
                        self.assertIsNone(row[field])
                    self.assertEqual(row["proof_outcome"], "not-run")
        with self.assertRaises(ValueError):
            memory_case(1000000, "ram")

    def test_checkpoint_resume_matches_uninterrupted_reference(self) -> None:
        bound = {
            "n": 64,
            "checkpoint_version": "synthetic-prefix-v1",
            "program": "indexed-word-v1",
            "parameters": "seed17-u64-le",
            "witness": hashlib.sha256(b"".join(word(i) for i in range(64))).hexdigest(),
            "statement": "same-witness-hash",
            "randomness": "deterministic-no-challenge-adaptation",
            "transcript_position": 32,
        }
        prefix = b"".join(word(i) for i in range(32))
        record = checkpoint(bound, 1, 32, prefix)
        check_checkpoint(record, bound, 1, 32, prefix)
        restored = hashlib.sha256(prefix)
        for i in range(32, 64):
            restored.update(word(i))
        self.assertEqual(restored.hexdigest(), bound["witness"])
        for field in bound:
            if field == "n":
                continue
            changed = dict(bound, **{field: "changed"})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "binding-or-replay"):
                check_checkpoint(record, changed, 1, 32, prefix)

    def test_checkpoint_replay_context_and_truncation(self) -> None:
        bound = {"n": 64, "statement": "original", "transcript_position": 32}
        payload = b"".join(word(i) for i in range(32))
        record = checkpoint(bound, 1, 32, payload)
        check_checkpoint(record, bound, 1, 32, payload)
        for bad_context, seq, data in (
            (bound, 2, payload),
            (dict(bound, statement="other"), 1, payload),
            (bound, 1, payload[:-1]),
        ):
            with self.assertRaises(ValueError):
                check_checkpoint(record, bad_context, seq, 32, data)
        with tempfile.TemporaryFile() as external:
            external.write(payload)
            external.truncate(len(payload) - 1)
            external.seek(0)
            with self.assertRaisesRegex(ValueError, "truncated"):
                check_external(external.read(), 32, hashlib.sha256(payload).hexdigest())

    def test_queue_bounds_and_work_reservation(self) -> None:
        q = AdmissionReference(workers=1, waiting=2, work=2)
        self.assertEqual(q.submit("one", b"fixture", 2), "queued")
        key, token = q.start()  # type: ignore[misc]
        q.cancel(key)
        self.assertEqual(q.submit("two", b"fixture", 1), "backpressure")
        self.assertEqual(q.reserved, 2)
        self.assertFalse(q.finish(key, token + 1, True))
        self.assertEqual(q.reserved, 2)
        self.assertFalse(q.finish(key, token, True))
        self.assertEqual(q.reserved, 0)
        self.assertFalse(q.finish(key, token, True))
        self.assertEqual(q.cancel(key), "cancelled")
        self.assertEqual(q.accepted, {})
        self.assertEqual((q.running, q.reserved), (0, 0))
        self.assertEqual(q.submit(key, b"fixture", 2), "joined-or-terminal-retry")
        self.assertEqual((len(q.queue), q.reserved), (0, 0))
        self.assertEqual(q.submit("two", b"fixture", 1), "queued")
        with self.assertRaises(ValueError):
            q.submit("two", b"changed", 1)
        with self.assertRaises(ValueError):
            q.submit("oversized", b"x" * 257, 1)

    def test_waiting_saturation_and_queued_cancel_release_once(self) -> None:
        q = AdmissionReference(workers=1, waiting=2, work=8)
        self.assertEqual(q.submit("a", b"payload-a", 2), "queued")
        self.assertEqual(q.submit("b", b"payload-b", 2), "queued")
        self.assertEqual(q.submit("c", b"payload-c", 2), "backpressure")
        self.assertNotIn("c", q.jobs)
        self.assertEqual((len(q.queue), q.running, q.reserved, len(q.accepted)), (2, 0, 4, 0))
        first = q.start()
        assert first is not None
        self.assertEqual(q.cancel("b"), "cancelled")
        self.assertEqual((len(q.queue), q.running, q.reserved), (0, 1, 2))
        self.assertEqual(q.cancel("b"), "cancelled")
        self.assertEqual(q.reserved, 2)
        self.assertEqual(q.submit("c", b"payload-c", 2), "queued")
        self.assertIsNone(q.start())  # Worker bound, not queue/work exhaustion.
        self.assertEqual((len(q.queue), q.running, q.reserved), (1, 1, 4))
        self.assertTrue(q.finish(*first, True))
        second = q.start()
        assert second is not None
        self.assertFalse(q.finish(*second, False))
        self.assertEqual(q.accepted, {"a": hashlib.sha256(b"payload-a").hexdigest()})
        self.assertEqual((len(q.queue), q.running, q.reserved), (0, 0, 0))
        self.assertEqual((q.peak_queue, q.peak_reserved), (2, 4))

    def test_concurrent_completion_commits_once_per_logical_request(self) -> None:
        q = AdmissionReference(workers=2, waiting=2, work=4)
        for key in ("a", "b"):
            self.assertEqual(q.submit(key, ("payload-" + key).encode(), 2), "queued")
        first, second = q.start(), q.start()
        assert first is not None and second is not None
        jobs = (first, second)
        self.assertFalse(q.finish(first[0], second[1], True))
        self.assertEqual((q.running, q.reserved, len(q.accepted)), (2, 4, 0))
        barrier = threading.Barrier(8, timeout=10)

        def complete(index: int) -> tuple[str, bool]:
            key, token = jobs[index % 2]
            barrier.wait()
            return key, q.finish(key, token, True)

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(complete, range(8)))
        commits = {key: sum(ok for name, ok in outcomes if name == key) for key in ("a", "b")}
        self.assertEqual(commits, {"a": 1, "b": 1})
        expected = {
            key: hashlib.sha256(("payload-" + key).encode()).hexdigest() for key in ("a", "b")
        }
        self.assertEqual(q.accepted, expected)
        self.assertEqual((q.running, q.reserved, len(q.queue)), (0, 0, 0))
        for key, token in jobs:
            self.assertFalse(q.finish(key, token, True))
            self.assertEqual(q.cancel(key), "already-committed")
            self.assertEqual(q.submit(key, ("payload-" + key).encode(), 2), "retransmission")
            with self.assertRaisesRegex(ValueError, "conflicting-retry"):
                q.submit(key, b"changed", 2)
        self.assertEqual(q.accepted, expected)
        self.assertEqual((q.running, q.reserved, len(q.queue)), (0, 0, 0))

    def test_concurrent_duplicate_completion(self) -> None:
        q = AdmissionReference()
        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = list(
                pool.map(lambda _: q.submit("same-context-nullifier", b"fixture", 2), range(32))
            )
        self.assertEqual(admitted.count("queued"), 1)
        self.assertEqual(admitted.count("joined-or-terminal-retry"), 31)
        self.assertEqual((len(q.queue), q.reserved), (1, 2))
        job = q.start()
        assert job is not None
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: q.finish(*job, True), range(32)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(q.accepted), 1)
        self.assertEqual(q.submit("same-context-nullifier", b"fixture", 2), "retransmission")
        self.assertEqual((q.running, q.reserved), (0, 0))

    def test_cancel_finish_linearization(self) -> None:
        for _ in range(16):
            q = AdmissionReference()
            q.submit("one", b"fixture", 1)
            job = q.start()
            assert job is not None
            started_job: tuple[str, int] = job
            barrier = threading.Barrier(2)

            def cancel(q: AdmissionReference = q, barrier: threading.Barrier = barrier) -> str:
                barrier.wait()
                return q.cancel("one")

            def finish(
                q: AdmissionReference = q,
                barrier: threading.Barrier = barrier,
                job: tuple[str, int] = started_job,
            ) -> bool:
                barrier.wait()
                return q.finish(*job, True)

            with ThreadPoolExecutor(max_workers=2) as pool:
                cancelled = pool.submit(cancel)
                completed = pool.submit(finish)
                result = completed.result()
                state = cancelled.result()
            self.assertEqual(len(q.accepted), int(result))
            self.assertEqual(state == "already-committed", result)
            self.assertEqual((q.running, q.reserved), (0, 0))

    def test_invalid_flood_cannot_grow_identity_history(self) -> None:
        q = AdmissionReference(identities=2)
        for key in ("a", "b"):
            q.submit(key, b"invalid-synthetic", 1)
            job = q.start()
            assert job is not None
            q.finish(*job, False)
        self.assertEqual(q.submit("c", b"invalid", 1), "identity-capacity")
        self.assertEqual((len(q.jobs), len(q.accepted)), (2, 0))

    def test_certificate_state_roster_weights_and_availability(self) -> None:
        tree = certificate()
        self.assertEqual(check_certificate_structure(tree, context())["sum"], 10)
        for field in ("parent", "key", "optimizer_state", "accepted_root"):
            bad = copy.deepcopy(tree)
            bad["children"][0]["children"][0]["context"][field] = "wrong"
            with self.assertRaises(ValueError):
                check_certificate_structure(bad, context())
        for mutation in ("weight", "availability", "duplicate", "omitted", "sum", "order"):
            bad = copy.deepcopy(tree)
            leaf = bad["children"][0]["children"][0]
            if mutation == "weight":
                leaf["weight"] = 2
            elif mutation == "availability":
                leaf["available"] = False
            elif mutation == "duplicate":
                bad["children"][0]["children"][1] = copy.deepcopy(leaf)
            elif mutation == "omitted":
                bad["children"].pop()
                bad["sum"], bad["weight"] = 3, 2
            elif mutation == "sum":
                bad["sum"] = 11
            else:
                bad["children"].reverse()
            with self.assertRaises(ValueError):
                check_certificate_structure(bad, context())

    def test_certificate_preserves_history_and_public_scope(self) -> None:
        expected, tree = context(), certificate()
        original = copy.deepcopy(tree)
        result = check_certificate_structure(tree, expected)
        self.assertEqual(
            (result["sum"], result["weight"], result["depth"], result["leaves"]), (10, 4, 2, 4)
        )
        self.assertEqual(tree, original)
        self.assertEqual(result["proof_backend"], "not-integrated")
        self.assertEqual(result["zero_knowledge"], "not-established")
        for field in expected:
            if field == "roster":
                continue  # Existing duplicate/omission/weight/order fixtures cover roster policy.
            bad = copy.deepcopy(tree)
            bad["children"][1]["children"][1]["context"][field] = "changed"
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "disconnected-state"),
            ):
                check_certificate_structure(bad, expected)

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

    def test_report_case_and_resource_conservation(self) -> None:
        data = observations()
        validate_observations(data)
        bad = copy.deepcopy(data)
        bad["memory"][0]["statement_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "statement-conservation"):
            validate_observations(bad)
        bad = copy.deepcopy(data)
        bad["memory"][0] = copy.deepcopy(bad["memory"][1])
        with self.assertRaisesRegex(ValueError, "case-coverage"):
            validate_observations(bad)
        bad = copy.deepcopy(data)
        bad["queue"][0]["peak_reserved_work"] = 13
        with self.assertRaisesRegex(ValueError, "queue-bound"):
            validate_observations(bad)

    def test_report_cannot_advertise_genuine_proof_or_ZK(self) -> None:
        data = observations()
        schema = json.loads((ROOT / "specifications/m4/report-schema-v1.json").read_text())
        validator = Draft202012Validator(schema["properties"]["observations"])
        validator.validate(data)
        data["certificate"]["zero_knowledge"] = "proved"
        with self.assertRaises(ValidationError):
            validator.validate(data)
        data = observations()
        data["queue"][0]["genuine_proofs_verified"] = 1
        with self.assertRaises(ValidationError):
            validator.validate(data)


if __name__ == "__main__":
    unittest.main()
