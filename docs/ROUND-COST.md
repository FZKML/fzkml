# Round cost by role: pinned synthetic pilot-a1 round (OS-30, #236)

This page records the measured cost of one synthetic pilot-a1 round, broken down by role. It
covers one configuration on one host and makes no claim about other hosts, input sizes,
networks or a multi-institution deployment.

Record: [`evidence/round-cost-pilot-a1-v1.json`](../evidence/round-cost-pilot-a1-v1.json).
Harness: [`scripts/measure_round_cost.py`](../scripts/measure_round_cost.py).

## What was measured

- **Round.** `fzkml-run demo` with variant A and one round, run without `--fault` and
  without `--with-backup-restore`.
  - Every role runs as its own process on one host, talking over Unix sockets.
  - The round has three clients and three recipients with threshold 2, on synthetic
    inputs. The released aggregate is 36/4, giving model 9.
- **Fixed events inside the round.** These are part of the clean round, not faults.
  - One client-2 attempt is refused for an expired enrollment, after it has already
    proved. client-2 therefore has two processes and two proofs.
  - recipient-3 is killed once it has acknowledged every packet (dropout at threshold).
- **Repetitions.** The round ran three times. After each run, the receipt verifier
  (`fzkml-verify receipt <receipt> --trust <anchors>`) was timed three times, each as a
  fresh process.
- **Source.** Commit `e4f5c4973ba02ba42d73db5fdc10ff7c68184a29`. The Rust sources at
  that commit are the same as main `ffebb22`; the commit adds only the harness. The
  record pins the harness and both release binaries by SHA-256.
- **Host.**
  - CPU: Intel Xeon Processor @ 2.10GHz, 4 logical CPUs, 15.7 GiB RAM.
  - OS: Ubuntu 24.04.5 LTS on Linux 6.18.44, x86_64. This is a cloud container shared
    with other work.
  - Toolchain: rustc and cargo 1.85.1, Python 3.13.18.

To reproduce, run the following from a checkout of the measured commit. It builds the
release binaries, runs the round three times and writes the record:

```bash
python3 scripts/measure_round_cost.py --runs 3 --output evidence/round-cost-pilot-a1-v1.json
```

## Units and sources

- **Lifetime (`wall_seconds`).** The demo reports how long each role process lived, from
  spawn to exit. This includes time spent waiting on other roles, so it is not CPU time.
  For a role with two processes (client-2), the table sums both.
- **Prove (`prove_seconds`).** Each client process times its own proving phase.
  client-2's figure covers two proofs.
- **Peak RSS.** The largest resident set of any process of that role.
- **Socket bytes.** Bytes sent plus bytes received by the role's processes.
- **Verifier.** Wall time, user and system CPU, and peak RSS, read with `wait4` from the
  verifier process alone.
- **Table format.** Each cell gives the median with the min–max range in parentheses,
  over the completed runs. For the verifier, the cells cover all nine samples.

## Per-role cost

| role | lifetime s | prove s | peak RSS MiB | socket KiB |
| --- | --- | --- | --- | --- |
| authority | 7.651 (7.594-7.914) | n/a | 11.2 (11.2-11.4) | 35.4 (35.4-35.6) |
| client-1 | 1.861 (1.707-1.906) | 0.469 (0.466-0.480) | 21.3 (21.3-21.4) | 18.9 (18.8-19.0) |
| client-2 | 3.611 (3.361-3.866) | 0.980 (0.897-1.029) | 21.5 (21.4-21.6) | 21.1 (21.0-21.2) |
| client-3 | 1.860 (1.706-1.905) | 0.481 (0.450-0.547) | 21.3 (21.3-21.4) | 18.9 (18.9-18.9) |
| coordinator | 3.822 (3.567-4.078) | n/a | 5.4 (5.3-5.4) | 68.2 (68.2-68.6) |
| recipient-1 | 7.600 (7.544-7.864) | n/a | 9.5 (9.5-9.7) | 21.4 (21.3-21.5) |
| recipient-2 | 6.239 (6.092-6.652) | n/a | 9.6 (9.5-9.9) | 21.4 (21.4-21.5) |
| recipient-3 | 4.827 (4.623-5.184) | n/a | 9.7 (9.5-10.0) | 13.2 (13.2-13.2) |
| verifier | 0.016 (0.014-0.019) | n/a | 17.8 (17.5-17.8) | n/a |

**Whole round.**
- Demo-reported wall time: median 9.10 s (8.91–9.65 s).
- The `fzkml-run demo` process, together with every role process it reaped:
  - user CPU: median 12.9 s;
  - system CPU: 0.18 s;
  - largest single process: 21.5 MiB.
- That CPU figure also covers the demo's in-process setup (keys and proving parameters)
  and the demo's own six verifier calls. Neither is timed separately.

**Authority phases.**
- reserve-to-finish: median 0.026 s.
- finish-to-publish: median 0.002 s.

**Per run.**
- Receipt: about 43.6 KB.
- Socket traffic: about 111.5 KB in total.

## The four readiness cost rows

These are the rows that `governance/pilot-readiness-v1.json` asks for. They are copied
from the record's `summary.readiness_rows`.

| row | wall s (median) | peak RSS MiB (max) | samples | basis |
| --- | --- | --- | --- | --- |
| client | 1.860 | 21.6 | 12 | client process lifetime (includes proving and waits) |
| recipient | 6.239 | 10.0 | 9 | recipient process lifetime (mostly waiting; compute not separable) |
| verifier | 0.016 | 17.8 | 9 | `fzkml-verify receipt` as its own process |
| proof_generation | 0.475 | 21.6 | 12 | prove phase per proof; peak RSS is the client process peak (upper bound) |

`governance/pilot-readiness-v1.json` copies these four rows, and each row's `record`
points back to the row in the round-cost record. The rest of the checklist (OS-25, #213)
is still empty. To list every missing entry and who supplies it, run:

```bash
uv run --locked python scripts/check_governance.py --pilot-readiness-status governance/pilot-readiness-v1.json
```

The command exits 1 while the checklist is incomplete. Every missing entry is a
maintainer entry, covering participants, operators (DEC-6), the reviewer (DEC-10), the
incident owner (DEC-5), data rights and retention (DEC-9 remainder), the rollback plan
and the signature.

## Failed attempts and runs outside the record

- **Recorded runs.** All three recorded attempts completed: model 9, exit 0, and the
  receipt was accepted every time. If an attempt fails, the harness keeps it in
  `attempts` and runs up to two replacements.
- **Unrecorded run 1.** An earlier harness invocation at commit `07abf27` was stopped
  during its release build so the harness could be committed first. It produced no runs.
- **Unrecorded run 2.** A full three-run invocation at commit `07abf27` also completed
  (round median 9.23 s, 0.48–0.52 s per proof). It was superseded once the
  harness was changed to read each process's own proof timing. That data is not in the
  record.

## Unavailable phases

The round has the phases below, but this harness cannot measure them separately on
main. The record's `unavailable_phases` lists them too.

- **client:packet-seal and recipient:packet-open.** HPKE sealing is not on main yet:
  OS-28 (#216) lands with PR #244, and until then packets are framed but not
  encrypted. Measure these after #244 merges.
- **recipient:compute and coordinator:compute.** Only process lifetime, RSS and socket
  bytes are reported, not CPU time or share-combination time.
- **client:local-update.** Only proving is timed. The local update and packet framing
  fall inside the client's lifetime.

## Raw ledger

This commit does not include the authority ledgers or receipts. Each stays in the
harness work directory, and the record keeps only its SHA-256 and size.
- The three ledgers are each 143,360 bytes, with SHA-256 digests:
  - `28e0f099…`
  - `6f574416…`
  - `7b1f459e…`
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
- In the record, `build_seconds` is 0.2 s because the release binaries were already
  built. It is not a build cost. The first build of this tree took about 98 s.
