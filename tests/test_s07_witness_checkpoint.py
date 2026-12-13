"""Statement conservation and prefix replay retained from PR #156."""

from __future__ import annotations

import hashlib
import tempfile
import unittest

from python.fzkml_math.witness_checkpoint import (
    check_checkpoint,
    check_external,
    checkpoint,
    memory_case,
    word,
)


class WitnessCheckpointTests(unittest.TestCase):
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
