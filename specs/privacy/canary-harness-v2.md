# Transcript-disclosure regression harness, version 2 (CI-18, #113; #52 S02-E1 b–d)

Contract: `specs/privacy/canary-harness-v2.json`. Result schema:
`schemas/canary-harness-result-2.0.0.json`. Code: `src/fzkml_transcript/canary_harness.py` and
the canary and scan functions in `run_privacy.py`. Tests: `tests/test_canary_harness.py`. CI step:
`scripts/validate-aggregation`, in the `validate` job.

**A byte scanner proves nothing about semantic leakage, derived values, timing or
computational privacy.** It finds only the planted canaries, in the scanned files and
streams, in the listed encodings. Every result repeats this.

## What changed from version 1

| v1 check | v1 state | v2 |
| --- | --- | --- |
| `canary-client-input` | unsupported: fixed small inputs | Clients prove per-run inputs (`--canary-inputs`). The check also requires that the released sum matches them. |
| `canary-plaintext-packet-share` | unsupported: only sealed frames were known | A test build opens the nine stored packets after the round and records the 18 plaintext scalars. |
| `role-stderr-captured` | unsupported: role stderr was dropped | Each role prints to files under `run/output/`, which are scanned. |
| `role-leak-detected` | did not exist | A second round runs with two leaking roles. The coordinator prints each aggregate share. Client 1 prints its input and the share and blind of its three packets. The scan must find exactly those values, each in that role's stderr file. |
| `run-files-classified` | did not exist | Every file of the run has exactly one holder and audience in `observer-runtime-pilot-a1-v2.json`. A new kind of file fails until someone classifies it. |
| `other-runs-clean` | did not exist | A two-round run with an authority restart, and a cancelled round, are scanned and classified too. |
| `operator-history-clean` | did not exist | A copy of the clean run goes on: status, events, exports, checkpoint, backup, restore and rotation commands, some stopped halfway, then a round aborted after its reservation. What each command prints is scanned, for canaries and for coordinator-view fields. |
| `report-redacted` | did not exist | The report may name a canary and its file. If it contained a value, no report is written. |
| known finding F1 | publication carried the clean sum | Fixed in the runtime. It is no longer an accepted exception, so its return fails the job. |

`--allow-unsupported` is no longer used in CI. A check that does not pass fails the job.

## Running it

```bash
cargo build --release --locked -p fzkml-run --features fault-injection
cargo build --release --locked -p fzkml-core --bin fzkml-verify
PYTHONPATH=src uv run --locked python -m fzkml_transcript.canary_harness \
  --work .tools/canary-harness --output .tools/canary-harness/result.json --timeout 300
```

Five runs, two at a time, took 29 s together on a 4-CPU machine.
Exit codes: 0 all checks passed, 4 a check failed or errored, 5 a check did not pass for
another reason.

## Canaries and who may hold them

| Canary | Count | May appear in |
| --- | --- | --- |
| client input pair (x, y) | 3 | no run file |
| plaintext packet share and blind | 18 | no run file |
| sealed packet frame | 9 | its recipient's store and its sender's retry cache |
| aggregate share and blind | 4 | authority and coordinator files, receipt, its recipient's store |

Version 1 also accepted sealed frames in authority and coordinator files, and aggregate shares
in any recipient's or client's file. A real run has none there, so v2 reports them.

The side file `client-input-canaries.json` holds the first two kinds and is not scanned.
Default builds contain neither the reader that opens packets nor the leak switch.

## Accepted findings

* **F3.** The receipt carries `accepted`, both `weighted_sum` fields and `shares`. DEC-9 lets
  an auditor hold the receipt.
* **F2-demo-stdout.** The demo console prints the clean weighted sum to the operator.

Both need a decision on whether the auditor and operator count as coordinator-view observers
(DEC-9, DEC-10).

## Limitations

* The weighted sum and the model are small integers. They are checked by field name and by
  the parsed console line, not by a byte search.
* Client inputs lie in [−32, 32], so only the pair is searched for. One input printed alone
  is not detected.
* Honest processes of a test build, on one host, under one OS user. Process memory, swap,
  deleted disk blocks and a compromised process are not examined.
* Five runs. In the round aborted after its reservation, only the sealed packets are searched for.
  Its client inputs and plaintext shares are not known to the scan.
* Rotations keep retired authority keys in `setup/keys/`. Private keys are not canaries here.
