# Round cost by role: pinned synthetic pilot-a1 round (OS-30, #236)

This page records the measured cost of one synthetic pilot-a1 round, broken down by role,
including HPKE packet sealing and opening. It covers one configuration on one host and makes
no claim about other hosts, input sizes, networks or a multi-institution deployment.

Record: [`evidence/round-cost-pilot-a1-v2.json`](../evidence/round-cost-pilot-a1-v2.json).
Harness: [`scripts/measure_round_cost.py`](../scripts/measure_round_cost.py).
Seal/open measurement: [`crates/fzkml-run/src/seal_cost.rs`](../crates/fzkml-run/src/seal_cost.rs).

The earlier record, [`evidence/round-cost-pilot-a1-v1.json`](../evidence/round-cost-pilot-a1-v1.json),
measured main `ffebb22`, before Context/State v2 and HPKE sealing (#244). It is kept
unchanged as history; its numbers describe that code only.

## What was measured

- **Round.** `fzkml-run demo` with variant A and one round, run without `--fault` and
  without `--with-backup-restore`.
  - Every role runs as its own process on one host, talking over Unix sockets.
  - The round has three clients and three recipients with threshold 2, on synthetic
    inputs. The released aggregate is 36/4, giving model 9.
  - Each client seals one packet to each recipient's HPKE key (115-byte frames), and each
    recipient opens, validates and stores the three packets addressed to it.
- **Fixed events inside the round.** These are part of the clean round, not faults.
  - One client-2 attempt is refused for an expired enrollment, after it has already
    proved. It is refused before it sends any packet. client-2 therefore has two
    processes and two proofs, but seals only three packets.
  - recipient-3 is killed once it has acknowledged every packet (dropout at threshold).
- **Repetitions.**
  - The round ran three times. After each run, the receipt verifier
    (`fzkml-verify receipt <receipt> --trust <anchors>`) was timed three times, each as a
    fresh process.
  - The isolated seal/open measurement ran three times, each as a fresh test process.
- **Source.** Commit `81c953a839348f44f2d373ac0cb1f14c32f13c2d`. It is main `5a5e0a4` plus
  the timing points, the seal/open test and the harness changes. The record pins the
  harness and both release binaries by SHA-256, and `source_dirty` is false.
- **Host.**
  - CPU: Intel Xeon Processor @ 2.30GHz, 4 logical CPUs, 15.7 GiB RAM.
  - OS: Ubuntu 24.04.5 LTS on Linux 6.18.44, x86_64. This is a cloud container shared
    with other work.
  - Toolchain: rustc and cargo 1.85.1, Python 3.13.18.

To reproduce, run the following from a checkout of the measured commit. It builds the
release binaries, runs the round three times, runs the seal/open measurement three times
and writes the record:

```bash
python3 scripts/measure_round_cost.py --runs 3 --output evidence/round-cost-pilot-a1-v2.json
```

## Units and sources

- **Lifetime (`wall_seconds`).** The demo reports how long each role process lived, from
  spawn to exit. This includes time spent waiting on other roles, so it is not CPU time.
  For a role with two processes (client-2), the table sums both.
- **Prove (`prove_seconds`).** Each client process times its own proving phase.
  client-2's figure covers two proofs.
- **Seal (`packet_seal_seconds`).** Each client process times `SealedPacket::seal` for each
  of its three packets and reports the sum.
- **Receive (`packet_receive_seconds`).** Each recipient times its handling of each packet
  it accepts and reports the sum over its three packets. One receive covers HPKE open,
  proof and commitment validation, and the durable SQLite commit. The durable store opens
  the frame inside `fzkml-core`, so open is not separable inside the round.
- **Peak RSS.** The largest resident set of any process of that role.
- **Socket bytes.** Bytes sent plus bytes received by the role's processes.
- **Verifier.** Wall time, user and system CPU, and peak RSS, read with `wait4` from the
  verifier process alone. **The recorded peak RSS is too high; see the correction below.**
- **Table format.** Each cell gives the median with the min–max range in parentheses,
  over the completed runs. For the verifier, the cells cover all nine samples.

## Per-role cost

| role | lifetime s | prove s | seal ms | receive ms | peak RSS MiB | socket KiB |
| --- | --- | --- | --- | --- | --- | --- |
| authority | 5.881 (5.779-5.981) | n/a | n/a | n/a | 11.5 (11.4-11.5) | 35.7 (35.7-35.9) |
| client-1 | 1.303 (1.303-1.353) | 0.350 (0.349-0.377) | 0.271 (0.267-0.292) | n/a | 21.6 (21.5-21.7) | 18.6 (18.6-18.7) |
| client-2 | 2.755 (2.755-2.855) | 0.745 (0.712-0.746) | 0.273 (0.262-0.278) | n/a | 21.6 (21.5-21.7) | 20.8 (20.7-20.8) |
| client-3 | 1.403 (1.353-1.453) | 0.356 (0.355-0.390) | 0.282 (0.260-0.286) | n/a | 21.6 (21.5-21.6) | 18.7 (18.6-18.7) |
| coordinator | 2.963 (2.862-3.012) | n/a | n/a | n/a | 5.2 (5.2-5.2) | 68.6 (68.5-68.8) |
| recipient-1 | 5.831 (5.729-5.931) | n/a | n/a | 9.993 (9.320-10.634) | 10.9 (10.7-10.9) | 21.1 (21.0-21.1) |
| recipient-2 | 4.879 (4.727-4.929) | n/a | n/a | 9.343 (9.051-9.533) | 10.7 (10.7-11.0) | 21.1 (21.0-21.1) |
| recipient-3 | 3.815 (3.765-3.865) | n/a | n/a | 9.386 (9.334-9.569) | 10.8 (10.6-10.9) | 12.9 (12.9-12.9) |
| verifier | 0.011 (0.011-0.016) | n/a | n/a | n/a | 17.9 (17.5-17.9) | n/a |

Per packet, that is about 0.09 ms to seal inside the round and about 3.1–3.3 ms to
receive. Receive is dominated by validation and storage, not by opening; see the
isolated figures below.

**Whole round.**
- Demo-reported wall time: median 6.80 s (6.80–6.96 s).
- The `fzkml-run demo` process, together with every role process it reaped:
  - user CPU: median 9.95 s;
  - system CPU: 0.09 s;
  - largest single process: 21.7 MiB.
- That CPU figure also covers the demo's in-process setup (keys and proving parameters)
  and the demo's own six verifier calls. Neither is timed separately.

**Authority phases.**
- reserve-to-finish: median 0.014 s.
- finish-to-publish: median 0.0007 s.

**Per run.**
- Receipt: about 47.3 KB.
- Socket traffic: about 110.9 KB in total.

## Isolated seal and open

`seal_cost` proves the fixture's three contributions once, then seals and opens each of
their nine real packets 200 times in one process: 1,800 seals and 1,800 opens per run.
Each open authenticates the frame and its binding to the contribution. The figures
exclude sockets, proof validation and storage.

| operation | µs per call: median of the per-run medians (min–max over 3 runs) |
| --- | --- |
| seal | 66.0 (65.3–66.0) |
| open | 59.2 (58.7–59.2) |

- Frame: 115 bytes, carrying a 65-byte plaintext.
- Inside the round, a seal costs about 0.09 ms per packet. The difference from the
  isolated 66 µs is likely first-call and start-up effects in a short-lived client
  process; it was not measured separately.
- Open is about 59 µs of a recipient's 3.1–3.3 ms per-packet receive, so under 2% of it.

## The four readiness cost rows

These are the rows that `governance/pilot-readiness-v1.json` asks for. They are copied
from the record's `summary.readiness_rows`.

| row | wall s (median) | peak RSS MiB (max) | samples | basis |
| --- | --- | --- | --- | --- |
| client | 1.378 | 21.7 | 12 | client process lifetime (includes proving and waits) |
| recipient | 4.879 | 11.0 | 9 | recipient process lifetime (mostly waiting; compute not separable) |
| verifier | 0.011 | 17.9 | 9 | `fzkml-verify receipt` as its own process |
| proof_generation | 0.357 | 21.7 | 12 | prove phase per proof; peak RSS is the client process peak (upper bound) |

**Correction: the verifier's 17.9 MiB is not its own memory.** `wait4` reports a peak that
starts from the memory of the process that launched it, here the Python harness. The harness
now reads the verifier's own peak (`VmHWM`) while it runs. On a later run, nine checks of one
real receipt peaked at 3.3 to 3.5 MiB. The v2 record and the readiness row are unchanged and
still hold the old figure, as an upper bound. The `demo_process` peaks in the record have the
same flaw. The per-role figures do not come from `wait4`.

The `basis` column is the harness's fixed wording. The client lifetime also includes
sealing, and the recipient lifetime includes about 10 ms of packet receive; see the
per-role table.

`governance/pilot-readiness-v1.json` copies these four rows, and each row's `record`
points back to the row in the v2 record. The rest of the checklist (OS-25, #213) is
still empty. To list every missing entry and who supplies it, run:

```bash
uv run --locked python scripts/check_governance.py --pilot-readiness-status governance/pilot-readiness-v1.json
```

The command exits 1 while the checklist is incomplete. Every missing entry is a
maintainer entry, covering participants, operators (DEC-6), the reviewer (DEC-10), the
incident owner (DEC-5), data rights and retention (DEC-9 remainder), the rollback plan
and the signature.

## Failed attempts and runs outside the record

- **Recorded runs.** All three recorded round attempts completed: model 9, exit 0, and
  the receipt was accepted every time. All three seal/open runs completed. If an attempt
  fails, the harness keeps it in `attempts` and runs up to two replacements.
- **Unrecorded run.** An earlier full invocation at the same commit `81c953a` completed
  (round median 6.72 s; isolated seal 63 µs and open 56 µs). Its record reported
  `source_dirty: true`, because a test file was being edited in the same checkout while
  it ran. It was discarded and the measurement repeated on a clean tree. That data is not
  in the record.

## Unavailable phases

The round has the phases below, but this harness cannot measure them separately. The
record's `unavailable_phases` lists them too.

- **recipient:packet-open inside the round.** The demo's recipients use the durable store,
  which opens the frame inside `fzkml-core` together with validation and the SQLite
  commit. The round reports `packet_receive_seconds` as an upper bound; the isolated open
  cost is above.
- **recipient:compute and coordinator:compute.** Only process lifetime, RSS, socket bytes
  and packet receive are reported, not CPU time or share-combination time.
- **client:local-update.** Only proving and sealing are timed. The local update and packet
  framing fall inside the client's lifetime.

## Raw ledger

This commit does not include the authority ledgers or receipts. Each stays in the
harness work directory, and the record keeps only its SHA-256 and size.
- The three ledgers are each 147,456 bytes, with SHA-256 digests:
  - `cd40b906…`
  - `873204ed…`
  - `34ef5b6b…`
- Each run uses fresh keys and timestamps, so a new run produces a new ledger rather
  than the same bytes.

Publishing a raw ledger as evidence needs the release-audience and retention decisions
(DEC-9 remainder) and the publication policy (OS-32, #219). Until those are made, the
reproducible command above is the way to get one.

## Limitations

- This is one host with synthetic inputs and one small configuration. The figures
  describe this measurement only and are not a performance claim.
- The container shares CPU with other work. The min–max ranges show the run-to-run
  spread here; they are not an error model.
- Lifetimes include waiting. For recipients and the coordinator, lifetime mostly
  reflects how long the round stays open, not compute.
- The peak RSS for proof generation is the client process peak, so it is an upper bound
  on proving memory.
- The isolated seal/open figures come from one warm process repeating the same nine
  packets. They are a per-call cost, not a round cost.
- The v1 record was measured on a different host (2.10 GHz rather than 2.30 GHz), so v1
  and v2 are not a like-for-like before-and-after comparison of #244.
- In the record, `build_seconds` is 0.2 s because the release binaries were already
  built. It is not a build cost.

## Cross-workload phase map (#42, #63, #236)

The retained measurements cover three different experiments. Compare phases
within their recorded experiment and denominator.

| Evidence | Source and hardware | Measured scope |
| --- | --- | --- |
| Three pilot round repetitions | #253 at `e4f5c4973ba02ba42d73db5fdc10ff7c68184a29`, shared Linux x86-64 container with four Xeon vCPUs | One synthetic round per run, separate native role processes, process lifetimes, client proof timer, fresh receipt verification, application socket counters and release boundaries. The old payload frame was unencrypted. |
| Packet-function supplement | #216 at `977ff97d73b4cf4d70ceb74b9cd80ec6e6c57575`, macOS arm64 Apple M3 Pro, Rust 1.85.1 | Five batches of 1,000 successful seals and opens of 115-byte frames after warm-up. It excludes key and proof setup, transport and persistent storage. |
| Complete local arithmetic path | #187 at `abdecd58213527514639efa0499bd359bbe1bf88`, macOS 26.5.2 arm64, pinned native wheel and two Rayon threads | Two fresh process schedules with a cold key, two genuine proofs per schedule, a wrong-output rejection and verification retry, a modeled skip and deadline, and an actual missing-file failure. It measures a public arithmetic relation and local receipt, separate from pilot-a1's protected-transition relation and local roles. |

Retained source records are the [main baseline](../evidence/round-cost-pilot-a1-v1.json),
[HPKE probe](https://github.com/FZKML/fzkml/issues/216#issuecomment-7445200519),
and [local arithmetic trials](https://github.com/FZKML/fzkml/blob/c24e932f0c59184129aa0ce53e1f265fb86569a7/experiments/s02-pipeline-unit-cost/README.md).

| Phase | Current coverage | Remaining measurement |
| --- | --- | --- |
| Training and held-out evaluation | The pilot executes one fixed synthetic update per client. The local arithmetic trial uses public golden contributions. | An agreed model, train/evaluation split, failure and staleness policy, and time to a reportably certified held-out target under #106. |
| Cold setup and warm key preparation | Role setup is included in the pilot total. #187 isolates cold key setup and uses a warm key for its second arithmetic proof. | Split fresh key setup from setup-file generation and warm registry resolution for the composed protected relation. |
| Witness and proof | #253 times the exposed client proof-call phase. #187 reports nested witness and proving clocks under one arithmetic call. | Isolated witness and proving clocks for the protected relation. The combined client call also includes binding and packet preparation. |
| Verification | #253 measures a fresh receipt-verifier process. #187 includes both a failed verification and a correct retry. | Separate warm admission-verifier service and queue delay on the composed path, with accepted, rejected and coalesced inputs counted separately. |
| Packet seal and open | The #216 batched probe isolates the packet functions. | Connect seal/open and work counts to a pinned composed run while preserving its own configuration. |
| Transport | #253 retains per-role application socket counters over one host. | Unique application message bytes, actual network traffic and RTT need separate collection. For a role, send plus receive measures endpoint work. Summing both endpoints can count the same local transfer twice. |
| Persistence | #253 keeps ledger file sizes and digests. #187 keeps explicit file operations and size counters. | Separate SQLite commit, filesystem checkpoint/restore, and outbox delivery time and I/O across failures. Application file bytes and block-operation counters cannot estimate physical media traffic without calibration. |
| Release | #253 records reservation-to-finish and finish-to-publication spans. #187 records local receipt persistence after verification and reduction. | Phase-specific resource work, retransmission costs and verified external delivery on the composed runtime. |

Use monotonic elapsed time for end-to-end latency, summed CPU time for
aggregate work and the disjoint attempt spans for unit costs. Nested witness
and proof clocks explain an outer call. Retain the outer call once in totals.
A single-process RSS peak is not the aggregate simultaneous footprint of
separate role processes. Mark RAM, VRAM, disk, network, energy and spend
unavailable when the counter or attribution is absent. Keep invalid work,
failures and deadline outcomes in the attempted-work totals while reporting
accepted and certified denominators separately. An empty denominator has no
rate. Shared-runner measurements remain diagnostic pending a reviewed noise
model and threshold.

The retained ledger hashes identify the original private files. A replacement
run can reproduce the procedure but will generate different bytes. The DEC-9
rights owner and authorized retrieval route are prerequisites for transferring
the retained coordinator ledgers. The public measurement records contain
sizes and hashes only.
