# Transcript-disclosure regression harness, version 1 (CI-18, #113; S02-E1 b–d)

Contract: `specs/privacy/canary-harness-v1.json`. Result schema:
`schemas/canary-harness-result-1.0.0.json`. Code: `src/fzkml_transcript/canary_harness.py`,
which reuses the canary extraction and file scan of `run_privacy` (#194). Tests:
`tests/test_canary_harness.py`, with fixtures in `tests/fixtures/canary_harness/`. CI step:
`scripts/validate-aggregation`, run by the `validate` job of `.github/workflows/cpu.yml`.
That workflow is not changed.

**A byte scanner proves nothing about semantic leakage, derived values, timing or
computational privacy.** It finds only the planted canaries, in the scanned files and
streams, under the listed encodings. Every result carries this limitation.

## What it runs

```bash
cargo build --release --locked -p fzkml-run --features fault-injection
cargo build --release --locked -p fzkml-core --bin fzkml-verify
PYTHONPATH=src uv run --locked python -m fzkml_transcript.canary_harness \
  --work .tools/canary-harness --output .tools/canary-harness/result.json --timeout 300
```

1. **Run the fixture.** `fzkml-run demo` on the real role binaries performs one synthetic
   pilot-a1 round with per-run client inputs, under a time bound with stdin closed. The
   demo's stdout and stderr are captured outside the run directory. A round takes about
   12 s here. A second round has two leaking roles (below).
2. **Plant canaries.**
   * Every sealed packet frame in each recipient store, held only by that recipient.
   * The share and blind scalars of every aggregate share in the receipt, held in the
     coordinator view only.
   * The plaintext share and blind scalars of all nine packets, held by no file.
   * Each client's input pair, in the text and binary forms the demo records.

   Each canary is searched for raw, in hex (both cases), in base64, and as a JSON byte
   array, including pretty-printed arrays.
3. **Checks.**

   | Check | Fails when |
   | --- | --- |
   | `run-completed` | the demo exits non-zero, times out, or writes no report |
   | `canary-scan-artifacts` | a canary appears in a file outside its holders |
   | `canary-scan-streams` | a canary appears in the captured stdout or stderr |
   | `coordinator-fields` | a coordinator-view-only field appears in an artifact for any other audience, other than a pinned known finding with exactly that field set |
   | `stream-weighted-sum` | the console prints the clean weighted sum and that is not pinned |
   | `canary-client-input` | a client's input pair appears in any run file or stream, or no input was recorded |
   | `canary-plaintext-packet-share` | a packet scalar is found by either scan, or the clients did not record all 18 |
   | `role-stderr-captured` | a role that wrote a log has no captured stdout or stderr file |
   | `leak-detected` | the scan misses a value that a leaking role printed, finds one in another file, or the leaking round does not complete |
   | `mutation-detected` | a canary planted in a copied operator log, or in a synthetic stream, is not found |

4. **Result.** The result is schema-valid and records:
   * the contract digest, the source commit and whether the tree is dirty;
   * the binary digests and the fixture IDs;
   * each check's raw status and detail, and every finding;
   * the known findings, marked present or resolved;
   * the limitations.

   The outcome is `failed` if any check failed or errored. It is `incomplete` if any
   check is unsupported or skipped, and `passed` only otherwise. `validate()` refuses a
   result whose outcome does not match its checks.
5. **Exit code.** 4 when the outcome is failed. 5 when any non-passed check is not
   explicitly allowed. 0 otherwise. CI allows none, so every check must pass.

## Known findings (pinned)

| ID | Where | Meaning |
| --- | --- | --- |
| F1 | `published/*.publication.json` carries `certificate.weighted_sum` and `released.weighted_sum` | The outbox is not public evidence until S03 or S04 drop the field (observer table F1) |
| F3 | The receipt carries `accepted`, both `weighted_sum` fields and `shares` | DEC-9 lets an auditor hold the receipt. See #57 finding A1: the shares reconstruct S. |
| F2-demo-stdout | The demo console prints `released <id> : S/D -> model` | The operator view already carries S (observer table F2) |

A pinned finding that disappears is reported as `resolved`; it does not fail the job.
A new artifact, a new audience or a changed field set fails it.

## A real leak from a real process

The second round runs with `FZKML_LEAK=client-1,coordinator`. Only a `fault-injection`
build reads that variable. Client 1 prints its input and its three packet shares to
stderr, and the coordinator prints each aggregate share it receives. `demo.rs` captures
every role's stdout and stderr in `run/streams/<name>.<pid>.{stdout,stderr}`, and the same
scan must find all three kinds of value in those two files and nowhere else. This is
S02-E1 (c): a deliberate `eprintln!` of a share fails the scan.

The clients also write the plaintext share and blind of each packet to the directory in
`FZKML_PACKET_CANARIES`, which the harness puts outside the run directory. A default
build has neither variable, and no way to read a packet's scalars.

Until #46 these three checks were reported as `unsupported`: `canary-client-input`,
`canary-plaintext-packet-share` and `role-stderr-captured`. The contract keeps the
`unsupported_on_main` field for later gaps.

## Limitations

* Small integers cannot be byte canaries. The weighted sum and the model are checked
  structurally (field names, the parsed console line). A client input is searched for as a
  pair only; a lone `x` or `y` in a file is not detected.
* The leaking round shows that these values on these two streams are found. It does not
  show that every leak would be.
* One host, one OS user, honest processes (#194 assumptions). A compromised process, a
  covert channel, timing and derived values are not modelled.
* Only one fixture, the default demo round. Fault variants such as `--fault K4` and
  `--rounds 2` are not run here.
* The job summary and artifact upload would need a workflow change. That is S04's
  workflow, and the result is written under the ignored `.tools/` only.
