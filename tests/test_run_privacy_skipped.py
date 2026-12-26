"""S02 half of rule D (#195): the run checker on ledgers with several rounds and a skip.

The export is synthetic. It has the shape ``run_privacy.export_run`` gives for the ledger
of three rounds on one authority: round 1 releases, round 2 reserves, aborts and is
skipped, and round 3 releases on the skip successor. Set ``FZKML_SKIP_DIR`` to such a real
run directory to check that too. Conformance of declared rows only; no privacy claim.
"""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fzkml_transcript.release_identity import (
    RESERVATION_ROWS,
    ReleaseIdentityError,
    release_id,
)
from fzkml_transcript.run_privacy import (
    PUBLIC_FIELDS,
    RUNTIME_EXPORT_VERSION,
    ZERO,
    _skips,
    aggregate_canaries,
    artifact_holder,
    bridge,
    check_run,
    event_hash,
    field_findings,
    load_table,
    run_dirs,
)

Export = dict[str, Any]
STATES = [bytes([0x51 + i]) * 32 for i in range(4)]  # genesis and the child of each round
EXPOSED = [("authority", "exposed-clean-sum"), ("coordinator", "exposed-clean-sum")]
CHILD = [(o, "released-child-state") for o in ("authority", "coordinator", "public")]


def rechain(export: Export) -> None:
    """Renumber the events and recompute their hash chain, so only the edit is wrong."""
    previous = ZERO
    for index, e in enumerate(export["events"], start=1):
        e["sequence"], e["previous"] = index, previous.hex()
        previous = event_hash(
            index, e["kind"], bytes.fromhex(e["context"]), bytes.fromhex(e["subject"]), previous
        )
        e["hash"] = previous.hex()


def renumber(export: Export) -> None:
    for ordinal, row in enumerate(export["observations"]):
        row["ordinal"] = ordinal


def synthetic(outcomes: tuple[str, ...] = ("released", "skipped", "released")) -> Export:
    export: Export = {
        "version": RUNTIME_EXPORT_VERSION,
        **{
            key: []
            for key in (
                "rounds",
                "events",
                "attempts",
                "observations",
                "releases",
                "outbox",
                "disclosure_slots",
                "skips",
            )
        },
        **{k: {} for k in ("publications", "receipts", "coordinator_results", "log_release_ids")},
    }
    for i, outcome in enumerate(outcomes):
        context, root = bytes([0xA0 + i]) * 32, bytes([0xB0 + i]) * 32
        parent, child = STATES[i], STATES[i + 1]
        rid = release_id(context, root)
        released = outcome == "released"
        export["rounds"].append(
            {"id": context.hex(), "phase": outcome, "root": root.hex(), "accountant_root": None}
        )
        kinds = ["round-opened", "disclosure-reserved", "clean-sum-observed"]
        rows = [*RESERVATION_ROWS, *EXPOSED]
        ends = ["reserved"]
        ids = {
            "context": context,
            "accepted_root": root,
            "release_id": rid,
            "parent": parent,
            "child": child,
        }
        if released:
            kinds += ["round-released"]
            rows += CHILD
            ends += ["released"]
            certificate = {k: list(v) for k, v in ids.items()}
            export["releases"].append(
                {
                    "parent": parent.hex(),
                    "release_id": rid.hex(),
                    "round": context.hex(),
                    "certificate": certificate,
                    "model": 9 + i,
                }
            )
            export["outbox"].append(
                {
                    "release_id": rid.hex(),
                    "state": "pending",
                    "payload_sha256": "00" * 32,
                    "payload_fields": sorted(PUBLIC_FIELDS),
                }
            )
            directory = "run" if i == 0 else f"run-{i + 1}"
            export["coordinator_results"][directory] = {"fields": [], "release_id": rid.hex()}
        else:
            kinds += ["round-aborted"]
            rows += [("public", "abort-private-reason")]
            ends += ["aborted"]
        if outcome == "skipped":
            kinds += ["round-skipped"]
            rows += [("public", "no-release-successor")]
            ends += ["skipped"]
            export["skips"].append(
                {
                    **{k: ids[k].hex() for k in ("release_id", "parent", "child")},
                    "round": context.hex(),
                    "observation": "no-release-successor",
                    "certificate": {k: v.hex() for k, v in ids.items()},
                }
            )
        export["disclosure_slots"].append({"parent": parent.hex(), "round": context.hex()})
        for kind in kinds:
            export["events"].append(
                {"kind": kind, "context": context.hex(), "subject": rid.hex()},
            )
        for observer, kind in rows:
            export["observations"].append(
                {
                    "round": context.hex(),
                    "observer": observer,
                    "kind": kind,
                    "release_id": rid.hex(),
                    "status": "recorded",
                }
            )
        for end in ends:
            export["attempts"].append([context.hex(), "07" * 32, end])
    rechain(export)
    renumber(export)
    return export


class SkippedRound(unittest.TestCase):
    def test_release_skip_release_is_accepted_and_keeps_the_exposure(self) -> None:
        report = bridge(synthetic())
        self.assertEqual(len(report.release_ids), 2)
        self.assertIn("skip-certificate", report.checked)
        self.assertIn("parent-chain", report.checked)
        skipped = [r for r in report.rust_rows if r["round"] == "a1" * 32]
        self.assertEqual(
            [r["kind"] for r in skipped][-4:],
            [
                "exposed-clean-sum",
                "exposed-clean-sum",
                "abort-private-reason",
                "no-release-successor",
            ],
        )
        # The skip recalls nothing: both clean-sum observers stay unprotected.
        for observer in ("authority", "coordinator"):
            self.assertTrue(report.accountants[observer]["unprotected_transcript"])
        self.assertNotIn(skipped[0]["release_id"], report.release_ids)

    def test_a_skip_changes_only_the_public_view(self) -> None:
        before = bridge(synthetic(("released", "aborted"))).accountants
        after = bridge(synthetic(("released", "skipped"))).accountants
        changed = {o for o in after if before[o]["root"] != after[o]["root"]}
        self.assertEqual(changed, {"public"})

    def test_two_ordinary_rounds_are_accepted(self) -> None:
        report = bridge(synthetic(("released", "released")))
        self.assertEqual(len(report.release_ids), 2)
        self.assertNotIn("skip-certificate", report.checked)

    def refused(
        self, code: str, edit: Callable[[Export], None], export: Export | None = None
    ) -> None:
        value = copy.deepcopy(export or synthetic())
        edit(value)
        with self.assertRaises(ReleaseIdentityError) as error:
            bridge(value)
        self.assertEqual(error.exception.code, code)

    def test_skip_record_must_match_the_round(self) -> None:
        def certificate(field: str) -> Callable[[Export], None]:
            return lambda e: e["skips"][0]["certificate"].update({field: "ee" * 32})

        def row(field: str, value: str) -> Callable[[Export], None]:
            return lambda e: e["skips"][0].update({field: value})

        for name, edit in {
            "no certificate": lambda e: e["skips"].clear(),
            "certificate for a round that was not skipped": row("round", "a0" * 32),
            "row release": row("release_id", "ee" * 32),
            "row parent": row("parent", "ee" * 32),
            "row child": row("child", "ee" * 32),
            "observation": row("observation", "released-child-state"),
            **{
                f"certificate {f}": certificate(f)
                for f in ("context", "accepted_root", "release_id", "parent", "child")
            },
        }.items():
            with self.subTest(name):
                self.refused("release-identity-conflict", edit)

    def test_certificate_beside_a_released_round_is_refused(self) -> None:
        def extra(e: Export) -> None:
            e["skips"].append(dict(e["skips"][0], round="a0" * 32))

        self.refused("release-identity-conflict", extra)

    def test_round_aborted_before_a_reservation_cannot_be_skipped(self) -> None:
        def unreserved(e: Export) -> None:
            context = "a1" * 32
            gone = ("disclosure-reserved", "clean-sum-observed")
            e["events"] = [
                v for v in e["events"] if v["context"] != context or v["kind"] not in gone
            ]
            e["disclosure_slots"] = [s for s in e["disclosure_slots"] if s["round"] != context]
            e["observations"] = [r for r in e["observations"] if r["round"] != context]
            e["attempts"] = [a for a in e["attempts"] if a[0] != context or a[2] != "reserved"]
            e["skips"].clear()
            rechain(e)
            renumber(e)

        def with_certificate(e: Export) -> None:
            skips = copy.deepcopy(e["skips"])
            unreserved(e)
            e["skips"] = skips

        plan = synthetic(("released", "skipped"))
        self.refused("release-identity-conflict", unreserved, plan)
        self.refused("release-identity-conflict", with_certificate, plan)

    def test_successor_must_differ_from_the_parent(self) -> None:
        def same(e: Export) -> None:
            e["skips"][0]["child"] = e["skips"][0]["parent"]
            e["skips"][0]["certificate"]["child"] = e["skips"][0]["parent"]

        self.refused("release-identity-conflict", same)

    def test_events_and_attempts_must_show_abort_then_skip(self) -> None:
        def drop(kind: str) -> Callable[[Export], None]:
            def edit(e: Export) -> None:
                e["events"] = [
                    v for v in e["events"] if (v["context"], v["kind"]) != ("a1" * 32, kind)
                ]
                rechain(e)

            return edit

        def swap(e: Export) -> None:
            at = [v["kind"] for v in e["events"]].index("round-skipped")
            e["events"][at - 1], e["events"][at] = e["events"][at], e["events"][at - 1]
            rechain(e)

        def subject(e: Export) -> None:
            next(v for v in e["events"] if v["kind"] == "round-skipped")["subject"] = "ee" * 32
            rechain(e)

        def attempt(e: Export) -> None:
            e["attempts"] = [a for a in e["attempts"] if a[2] != "skipped"]

        for name, edit in {
            "no abort": drop("round-aborted"),
            "no skip": drop("round-skipped"),
            "no reservation": drop("disclosure-reserved"),
            "skip before abort": swap,
            "other subject": subject,
            "no attempt": attempt,
        }.items():
            with self.subTest(name):
                self.refused("release-identity-conflict", edit)

    def test_public_skip_row_is_required_and_only_for_a_skip(self) -> None:
        def missing(e: Export) -> None:
            e["observations"] = [
                r for r in e["observations"] if r["kind"] != "no-release-successor"
            ]
            renumber(e)

        def extra(e: Export) -> None:
            last = dict(e["observations"][-1], kind="no-release-successor", observer="public")
            e["observations"].append(last)
            renumber(e)

        self.refused("missing-observation", missing)
        self.refused("missing-observation", extra)

    def test_next_reservation_must_be_on_the_moved_head(self) -> None:
        def old_parent(outcomes: tuple[str, ...]) -> Export:
            """The last round on some other state, consistently in every record."""
            e = synthetic(outcomes)
            other = bytes([0x77]) * 32
            e["disclosure_slots"][-1]["parent"] = other.hex()
            e["releases"][-1]["parent"] = other.hex()
            e["releases"][-1]["certificate"]["parent"] = list(other)
            return e

        for outcomes in (("released", "released"), ("released", "skipped", "released")):
            with self.subTest(outcomes):
                self.refused("stale-parent", lambda e: None, old_parent(outcomes))

    def test_no_reservation_follows_a_round_that_left_the_head(self) -> None:
        # Aborted after reservation and not skipped: the ledger is at a dead end (#195).
        self.refused("stale-parent", lambda e: None, synthetic(("released", "aborted", "released")))

    def test_reservation_before_the_skip_is_refused(self) -> None:
        def early(e: Export) -> None:
            third = [v for v in e["events"] if v["context"] == "a2" * 32]
            rest = [v for v in e["events"] if v["context"] != "a2" * 32]
            e["events"] = rest[:-1] + third + rest[-1:]
            rechain(e)

        self.refused("stale-parent", early)


class RunLayout(unittest.TestCase):
    def test_every_round_directory_is_scanned_with_its_holders(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for name in ("run", "run-2", "run-x", "running"):
                (out / name).mkdir()
            self.assertEqual([p.name for p in run_dirs(out)], ["run", "run-2"])
            for path, holder in {
                "run/recipient-1.sqlite": "recipient-1",
                "run-2/recipient-3.sqlite-wal": "recipient-3",
                "run-2/logs/coordinator.log": "log-reader",
                "run-2/metrics/client-1.json": "log-reader",
                "run/output/coordinator.1.stderr": "log-reader",
                "run-2/coordinator-result.json": "coordinator-view",
                "run-x/logs/a.log": "coordinator-view",
                "published/a.json": "public",
            }.items():
                self.assertEqual(artifact_holder(out, out / path), holder, path)

    def test_fields_of_every_round_directory_are_listed(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name in ("run", "run-2"):
                (Path(d) / name).mkdir()
                (Path(d) / name / "coordinator-result.json").write_text('{"weighted_sum": 1}')
            rows = field_findings(Path(d), load_table())
            self.assertEqual(
                [r["file"] for r in rows],
                ["run/coordinator-result.json", "run-2/coordinator-result.json"],
            )

    def test_aggregate_canaries_cover_every_receipt_once(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name, release in (("a", 1), ("receipt", 1), ("b", 2)):
                share = {"recipient": 1, "share": [release] * 32, "blind": [release + 8] * 32}
                value = {
                    "version": "fzkml-receipt-v1",
                    "certificate": {"release_id": [release] * 32},
                    "shares": [share],
                }
                (Path(d) / f"{name}.json").write_text(json.dumps(value))
            secrets = [c.secret[0] for c in aggregate_canaries(Path(d))]
            self.assertEqual(sorted(secrets), [1, 2, 9, 10])

    def test_ledger_made_before_the_skips_table_has_none(self) -> None:
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.assertEqual(_skips(db), [])
        db.execute("CREATE TABLE skips (release_id, round, parent, child, certificate)")
        self.assertEqual(_skips(db), [])
        db.execute(
            "INSERT INTO skips VALUES (?,?,?,?,?)", (ZERO, ZERO, ZERO, ZERO, '{"version":"x"}')
        )
        with self.assertRaises(ReleaseIdentityError) as error:
            _skips(db)
        self.assertEqual(error.exception.code, "unknown-run-artifact")


@unittest.skipUnless(os.environ.get("FZKML_SKIP_DIR"), "set FZKML_SKIP_DIR to a skipped run")
class RealSkippedRun(unittest.TestCase):
    def test_real_run_directory(self) -> None:
        result = check_run(Path(os.environ["FZKML_SKIP_DIR"]))
        self.assertEqual(result["canary_findings"], [])
        self.assertIn("skip-certificate", result["bridge"]["checked"])
        self.assertEqual(len(result["bridge"]["release_ids"]), 2)


if __name__ == "__main__":
    unittest.main()
