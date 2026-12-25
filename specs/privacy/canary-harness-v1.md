# Transcript-disclosure regression harness, version 1 (CI-18, #113; S02-E1 b–d)

**Superseded by `canary-harness-v2.md`.** Kept because recorded v1 results name this contract.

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
  --work .tools/canary-harness --output .tools/canary-harness/result.json --timeout 300 \
  --allow-unsupported canary-client-input,canary-plaintext-packet-share,role-stderr-captured
```

1. **Run the fixture.** `fzkml-run demo` on the real role binaries performs one synthetic
   pilot-a1 round, under a time bound with stdin closed. The demo's stdout and stderr are
   captured outside the run directory. A round takes about 12 s here.
2. **Plant canaries.**
   * Every sealed packet frame in each recipient store, held only by that recipient.
   * The share and blind scalars of every aggregate share in the receipt, held in the
     coordinator view only.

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
   explicitly allowed. 0 otherwise. CI allows exactly the three checks below, so the job
   stays green while reporting `incomplete`, never `passed`.

## Known findings (pinned)

| ID | Where | Meaning |
| --- | --- | --- |
| F1 | `published/*.publication.json` carries `certificate.weighted_sum` and `released.weighted_sum` | The outbox is not public evidence until S03 or S04 drop the field (observer table F1) |
| F3 | The receipt carries `accepted`, both `weighted_sum` fields and `shares` | DEC-9 lets an auditor hold the receipt. See #57 finding A1: the shares reconstruct S. |
| F2-demo-stdout | The demo console prints `released <id> : S/D -> model` | The operator view already carries S (observer table F2) |

A pinned finding that disappears is reported as `resolved`; it does not fail the job.
A new artifact, a new audience or a changed field set fails it.

## Unsupported on main (reported, never passed)

| Check | Why | Request |
| --- | --- | --- |
| `canary-client-input` | Client inputs are the fixed `FIXTURE` small integers, which cannot be searched for | S03: a test-only witness option, so distinct canaries can be planted in x and y (observer table F6) |
| `canary-plaintext-packet-share` | Packet frames are stored sealed. The sealed frame is a canary, but no plaintext share or blind reaches the harness. | S03: under `fault-injection`, write each plaintext share and blind to a harness-only file outside `run/` |
| `role-stderr-captured` | `demo.rs` pipes each role's stderr and never reads it | S03: drain each role's stdout and stderr into `run/logs/<role>.<pid>.{stdout,stderr}` |

**Real-binary mutation (local evidence, not committed).** I patched the coordinator
role to `eprintln!` each aggregate share in hex, then rebuilt `fzkml-run` (binary digest
`7829091dec3b…` against the clean `bb8e807a4109…`). The harness still reported
`incomplete` with exit 0 and no finding. The share went to a role stderr pipe that the
demo drops. So S02-E1 (c), "a deliberate `eprintln!` of a share fails the job", is
**not met on main**. It is blocked on the third request above. The harness's own planted
mutation (a canary in a copied log and in a stream) does fail.

## Limitations

* Small integers cannot be byte canaries: the weighted sum, the model and today's client
  inputs. They are checked structurally (field names, the parsed console line) or not at
  all.
* One host, one OS user, honest processes (#194 assumptions). A compromised process, a
  covert channel, timing and derived values are not modelled.
* Only one fixture, the default demo round. Fault variants such as `--fault K4` and
  `--rounds 2` are not run here.
* The job summary and artifact upload would need a workflow change. That is S04's
  workflow, and the result is written under the ignored `.tools/` only.
