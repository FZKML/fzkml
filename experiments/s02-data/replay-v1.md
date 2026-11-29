# Snapshot and late-correction replay: Session 02 → Session 01

This reconciles #97/FZK-R059 and #99/FZK-R061 against PR #132 and supplies the
Python fixture interface for #117/CI-22. It adds a serialized replay, not a new
streaming implementation. No workflow, Rust code, manuscript fixture or Session
01 implementation is changed. Session 02 owns the Python reference and fixture;
Session 01 owns #117 CI integration and result-policy review.

## Baseline checked before editing

PR132 is merged, head `026e03597a0fb69296ed9c15599168d5581a4079`, original base
`codex/s02/exact-math-references` at `20c4b7cd5a61b9699b584c4ddc1ae0870e1efa72`,
merge `0db41c8b139bbced22d8dd9a364473b2e6509a26`. The four author/DCO trailers
and hosted governance/DCO, CPU and language checks were verified. The replay
continuation starts from S02 base `435561a614edc9e5092f8802b4d0e47d47c3de41`.
The canonical replay reproduces all four accepted-state IDs, counts and sums
in the historical PR132 raw run exactly; a regression test checks that link.
It preserves `data_lineage.py`, `streaming_data.py` and the observer ledger byte
for byte, checks their PR132 file digests and uses only the user's authorized
Guillaume Lauzier noreply DCO sign-off. Contribution certification is not an
independent mathematical/security review. No merge is performed by this work.

## Versioned interface and command

- Input: `tests/vectors/synthetic/snapshot-stream-replay-v1.json`, schema/version
  `schemas/s02-snapshot-replay-1.0.0.json` / `s02-snapshot-replay-1.0.0`.
- Output: `schemas/s02-snapshot-replay-result-1.0.0.json` /
  `s02-snapshot-replay-result-1.0.0`.
- Existing snapshot version: `snapshot-1`; raw schema `raw-row-1`; policy
  `synthetic-policy-1`; preprocessing `exact-cm-mm-v1`. Event/accepted-state
  semantics are pinned to the three unchanged PR132 implementation file hashes.
- Code: `python/fzkml_math/snapshot_replay.py`; tiny CLI
  `scripts/replay_s02_snapshot.py`; original fixture generator
  `scripts/generate_s02_replay.py`; four tests `tests/test_s02_replay.py`.

From a repository checkout with its locked Python3.11.14 environment:

```sh
mkdir -p .tools
replay_dir=$(mktemp -d .tools/snapshot-replay.XXXXXX)
PYTHONPATH=.:src uv run --locked python scripts/replay_s02_snapshot.py \
  --fixture tests/vectors/synthetic/snapshot-stream-replay-v1.json \
  --output "$replay_dir/result.json"
```

For a standard CI result adapter, dataset/source ID is
`initial.snapshot.identity`; schema/policy/preprocessor digests are
`initial.snapshot.manifest.{schema_digest,policy_digest,preprocessing_digest}`
in the fixture. Relation identity is the three pinned PR132 file hashes plus
the replay implementation/schema hashes reported by the CLI. No learning model
is executed: model identity is not applicable, and no circuit/relation proof
must be invented to fill a required field.

The output must be fresh; existing paths/symlinks are refused. `./scripts/validate-s02-replay`
also runs Ruff, strict mypy, vector regeneration and all four tests. No Rust,
GPU, network or external dataset/model is used by this command. The profile is
four cases with at most32 actions each, at most5 accepted event versions and
four releases per case, bounded temporary SQLite/journal files and a fixture
size cap300kB. Session01 should apply a120-second timeout, one CPU task and
read-only repository/token permissions; this is a proposed CI bound, not a new
workflow or measured production capacity.

For CI acceptance require **exit0 and `status=passed`**, valid output schema,
the intended source/ref, fixture SHA and expected logical replay digest. Inspect
all four case IDs and the raw outcomes, not just the final sum. A deliberate
mutated source row/unit/golden causes exit1/failed; tests exercise these cases.
`--require-real-proof` returns exit2/unsupported and a recorded failure because
no matching proof backend exists. Schema/argument errors, timeout, cancellation,
missing output and skips must fail/defer the CI gate, never count as passed.
A schema-valid unprotected reference result does not satisfy a real-proof or DP
gate. Detailed raw source/input failures are included where an input file can
be read; an absent/invalid CLI path may fail before a result is constructed.

## Immutable initial snapshot and event ordering

Initial raw rows are A/e0=(time2,value1cm,version1) and
B/e1=(time5,value2cm,version1); organization C has an explicitly empty partition.
The immutable fixture includes raw partition digests, the complete synthetic
inventory, schema/policy/preprocessor DAG and the selected transformed rows.
Source snapshot ID is
`2f9cc3bb5898820d85992809ff6116c06a79ba1f79668a811e0b70d6a15375f7`.
The runner verifies that committed snapshot **before** bootstrapping the event
store from exactly its rows. Its first accepted round must bind that source ID.
The initial fixture object is checked unchanged after replay; no original
partition/snapshot is rewritten when a correction creates a new snapshot.

All event envelopes have declared arrival tick20, with separate event time.
The logical observation clock is20, not a measured wall clock. Canonical delivery:

| Step | Delivery / operation | Event time | Version / predecessor | Next release count / sum |
| --- | --- | --- | --- | --- |
| bootstrap | a1, b1 | 2,5 | v1, no predecessor | round1 at watermark10:2 /30mm |
| late arrival | c1, value3cm | 4 | v1, no predecessor | round2 at watermark10:3 /60mm |
| late correction | a2, value4cm replaces a1 | 2 | v2, digest(a1) | round3 at watermark10:3 /90mm |
| tombstone | b2-delete binds the current b1 row | 5 | v2, digest(b1) | round4 at watermark12:2 /70mm |

Late/closed-window deliveries require explicit trusted correction authority.
The time window is cumulative [0,watermark], not an expiring sliding window.
Watermark lags are10,10,10,8 ticks; correction delay is20−2=18 ticks. Exact
source and accepted-state IDs for every case/round are in `cases[].expected.snapshots`.
Canonical accepted-state IDs, which bind the parent chain as well as source data:

| Round | Accepted-state ID |
| --- | --- |
| 1 | b569080866bfc899571d21916d825822369973c854dd9318aaf3e0ececbf0c83 |
| 2 | 85d4b67ef8cc2d77e0fd2bd8a4de68b7af2e6720d7ad961c5c7723f1609c2acb |
| 3 | 80e9a5f45ad54b74dc1f28c75c9eed23d98520094271f592becfb21e7b623ce8 |
| 4 | 213ae0d02a25b3a90ab9393b7a453b60192b85c93afbe7b93a576091b3d24020 |

## Repeat, reorder and release behavior

`transport-retries` delivers c1 and a2 twice. Each identical retry is explicitly
`identical-transport-retry-no-new-effect`. It produces the same snapshots,
final accepted head and observer root as canonical:5 accepted event versions,
4 accounted releases and4 observer entries. At-least-once delivery is distinct
from exactly-once accepted local effects.

CI22's “replay late event” negative maps to **no new accepted effect** for an
identical transport retry; it does not require an API error for every duplicate.
Changed late content under the same version is rejected. A gate that demands
hard rejection of all identical retries conflicts with the #99 reference's
at-least-once transport contract; S01/reviewers must review that wording/mapping
before declaring #117 complete.

`reordered-bootstrap` first tries a2 without a1: `missing-event-parent`, state
unchanged, no implicit buffering. Delivering b1 then a1 afterward gives the same
committed source/accepted-state chain as canonical. Raw delivery order and the
rejection are retained, rather than silently sorted out of the transcript.

`correction-before-late-arrival` applies a2 before c1. Round2 has count2 rather
than3; both sums happen to be60mm. Round3 and4 source identities converge with
canonical, but accepted-state IDs and observer roots remain different because
prior releases/parents differ. This ordering **must not** be normalized away.
The final source ID in both paths is
`eb0d8253f6b39b4b2022c327579fcac1910b5223677aa73442d5a085b1ac5daa`.

Every case also rejects changed content under the same event version, a new
release ID for an already released snapshot, and advancing with a stale parent.
Each rejection leaves accepted state, roster and ledger unchanged. Restart
reopens the same accepted head and observer history. Redelivering release1 after
round4 returns the exact cached30mm payload, keeps the final head, and adds no
observer entry. It does not authorize a new release or refund any old one.
The observer sees all4 explicitly unprotected exact releases. Numeric epsilon0
in the existing reference ledger is **not** a zero-privacy-loss guarantee; the
four-slot quota is **not** a DP budget.

## Acceptance reconciliation and open criteria

| Criterion | Evidence covered | Still open |
| --- | --- | --- |
| #97 source/transform/schema identity | Existing20 `test_s02_data` cases test mutations/version changes; new replay pins the immutable initial manifest and rejects row/unit/split/DAG mutations | No source-to-state ZK circuit or authenticated real-source ingestion |
| #97 selection vs population completeness | Existing `verify_snapshot` distinguishes selected membership from completeness relative to a separately trusted fixture inventory | Intended real-population completeness and data rights remain external assumptions |
| #97 leakage/measurement | PR132 retains hash dictionary/statistic leakage negatives and preprocessing clocks; new result pins provenance, source/ref, schema and file hashes | No hiding commitment, independent leakage/security review, or matching preprocessing proof overhead measurement |
| #99 retry vs accepted effect | Explicit retry/reorder cases,5 accepted versions and4 releases, unchanged golden identities on identical retries | Production distributed delivery/consensus is not implemented |
| #99 correction/release binding | Source and accepted parent IDs per round; stale-parent/double-release negatives; old cached payload remains visible | Real private publisher, proof verification and DP mechanism/accountant integration |
| #99 restart/faults | This replay verifies restart/roster/lineage/observer preservation; PR132's20 cases include4 actual process-crash injections and concurrent transport retry | Power-loss/Byzantine joint rollback resistance and authenticated clocks/authority |
| #117 fixtures/command/failure policy | Versioned original fixture/spec/input+result schemas, one command,4 new tests with6 data/golden mutations and honest unsupported/failed exits; language loader includes the4 tests | S01 dedicated CI workflow/gate/mutation wiring, prerequisite review and independent security/source review remain S01/reviewer work |

Old clean27-profile PR132 run SHA
`5256340727b565126faa3c132daac568335064e5dd5f6cd36d1a5495a5757132`
is historical local experiment evidence. This deterministic replay is additional
functional evidence, not a rerun or performance reclassification of that report.
No manuscript numerical values are introduced or relabeled; all new inputs and
expected scalar outputs are original synthetic examples. No scientific claim
status or issue completion checkbox is promoted by these tests.
