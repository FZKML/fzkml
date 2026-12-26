# Multi-process pilot-a1 demo (OS-13, #201)

One synthetic pilot-a1 round runs as separate operating-system processes on one
host: an authority, a coordinator, three recipients, three clients and, after the
release, a separate verifier process. Three genuine Groth16 proofs are produced,
recipient 3 stops after acknowledging every packet (threshold 2 of 3), the
authority stops at fault point K4 (release committed, not yet published) and is
restarted, and `fzkml-verify receipt` accepts the exported receipt and rejects five
mutations.

**Scope.** One host, one user, synthetic inputs, operator-run setup. Process
separation is not operator independence (DEC-6). Sockets are same-host Unix
sockets in a `0700` directory, so there is no network confidentiality claim.
Each client seals every packet to its recipient's HPKE key (OS-28 (#216),
`specs/packet-encoding-v1.json`): a construction the maintainer reviews but no
independent cryptographer has reviewed (#107, DEC-10), and the operator, who runs
setup, generates every recipient key and can open every frame. The verifier shares the
Rust core with the prover: a separate process, not a second implementation. One
run is not a performance study.

## Run it

```bash
scripts/demo-multiprocess
```

The script builds `fzkml-run` with `--features fault-injection` and
`fzkml-verify`, runs the demo into `.tools/multiprocess-demo`, checks every role
log against the logging allowlist and re-runs the verifier on the receipt. The
same steps by hand:

```bash
cargo build --release --locked -p fzkml-run --features fault-injection
```

```bash
cargo build --release --locked -p fzkml-core --bin fzkml-verify
```

```bash
target/release/fzkml-run demo --out .tools/demo --fault K4 --with-backup-restore
```

```bash
target/release/fzkml-verify receipt .tools/demo/<release_id>.json --trust .tools/demo/anchors.json
```

Variant B (recipient 3 lost before acknowledging; the operator cancels and the
round aborts without disclosure):

```bash
target/release/fzkml-run demo --out .tools/demo-b --variant b
```

Without the `fault-injection` feature, `--fault` has no effect and the authority
is not restarted.

## What happens (variant A)

| Step | Processes | Observable result |
|---|---|---|
| 1 | operator (`setup`, `start`) | role keys, recipient HPKE keys (certified by each recipient's Ed25519 key in the signed manifest), parameters, credentials, enrollments, signed manifest, `anchors.json`; run registered, round opened |
| 2 | authority (`FZKML_FAULT=K4`), recipients 1–3 (durable stores), coordinator (`--wait-trigger`) | sockets bound; every peer's first frame is a signed hello checked against the manifest |
| 3 | client 2 with an expired enrollment | refused at hello (`enrollment-expired`, exit 3); `status` shows the serial `rejected` with the explanation; no packet reaches a recipient |
| 4 | clients 1–3 | each proves, opens the coordinator first, delivers one HPKE-sealed packet (115 bytes) to each addressed recipient, which opens it with its own key and the associated data it recomputes, submits with the three acknowledgements; all accepted |
| 5 | recipient 3 killed | dropout after acknowledgement, at threshold |
| 6 | `release.go` | coordinator freezes, reserves, collects shares from recipients 1–2, asks the authority to finish; the authority commits the release and exits 86 at K4 before publication |
| 7 | authority restarted | publishes the committed release from the outbox (same release id); the coordinator reconnects and records the result |
| 8 | `fzkml-verify receipt` (cleared environment) | exit 0, `36/4 -> 9` |
| 9 | five mutated receipts | exit 3 each: `release-certificate-mismatch` (changed model), `accepted-set-incomplete` (removed contribution), `aggregate-conservation` (swapped share), `wrong-verifying-key`, `authentication-failed` (foreign permit) |
| 10 | `--with-backup-restore` | signed checkpoint, online backup, restore into a new file; reconciliation reports the same release ids |

`demo-report.json` records the run id, every process id, the refused client's
status snapshot, the authority's fault exit code, verifier outputs, per-process
peak resident memory (`VmHWM`), bytes written and read on sockets, receipt size,
phase intervals, wall time and the limitations above. It is the coordinator view:
its weighted sums and denominators come from the coordinator's result and the
receipt. The operator status it embeds (`final_status`) carries the release id
and model only; the files in `published/` carry the model, release id and roots
(version, `release_id`, `model_id`, `model`, and `context`, `accepted_root`,
`parent_state`, `child_state`; DEC-9, `specs/run/run-api-v1.json`, `publication`).
Neither carries the weighted sum or the denominator. The CI gate uploads a
projection without the weighted sums (`src/fzkml_ci/multiprocess.py`).

## One observed run

On the development container (one run, release build, 2026-12-04): wall time
7.8 s for the whole demo including setup and three proofs; 10 distinct role
process ids (authority twice, client 2 twice); 115 kB written on sockets; receipt
43.7 kB; authority peak RSS about 10 MB, client peak RSS about 22 MB; proof phase
0.35–0.75 s per client. These figures describe that run only.

## Two connected rounds and the receipt chain (OS-29, #217)

`--rounds 2` (variant A only; the default stays 1) adds a second round on the same
authority ledger after the steps above:

```bash
./scripts/demo-multiprocess "$PWD/reports/demo-a1-chain" --rounds 2
```

```bash
target/release/fzkml-verify receipt --chain reports/demo-a1-chain/<release_id_1>.json reports/demo-a1-chain/<release_id_2>.json --trust reports/demo-a1-chain/anchors.json
```

The release ids are `rounds[0].release_id` and `rounds[1].release_id` in
`demo-report.json`; the script runs the chain check itself as its last step.

| Step | Processes | Observable result |
|---|---|---|
| R2.1 | every round-1 process stopped; a fresh authority process on the same ledger | `status` reports round 1 `released`, outbox `published`; ledger head is round 1's child (model 9, sequence 1) |
| R2.2 | operator (`setup-round-2`, `start`) | same keys, parameters, credentials and anchors; new session; context round 1 with round 1's released child as parent; run registered on the same ledger, which refuses any other parent (`stale-parent`) |
| R2.3 | authority, recipients 1–3, coordinator, clients 1–3 (new processes, `run-2/`) | three new proofs; release `40/4 -> 10` from parent 9; the release certificate's `predecessor` is release certificate 1 |
| R2.4 | `fzkml-verify receipt --chain` (cleared environment) | exit 0, models 9 and 10 |
| R2.5 | round 1 again on an independent ledger under the same setup (`other-ledger/`) | a second release certificate for the same run and the same child state |
| R2.6 | five broken chains (`chain-mutations/<name>/`) | exit 3 each, below |

| Broken chain | Code |
|---|---|
| `round2_with_stale_parent`: receipt 2 claims the genesis state round 1 consumed | `receipt-chain-parent` |
| `reordered_receipts`: receipt 2 given first | `receipt-chain-order` |
| `receipt2_without_certificate1`: receipt 2's certificate re-signed by the authority without a predecessor (valid on its own) | `receipt-chain-predecessor` |
| `receipt2_linking_other_ledger_certificate`: receipt 1 from the independent ledger (same child state) | `receipt-chain-predecessor` |
| `released_model_outside_next_context_range`: receipt 1 claims a release of 33, outside ±32 (v2 never releases one) | `unsupported-complete-state` |

The chain check takes the links first (order, parent state, next-context range,
certificate predecessor, then the v2 `parent_release`) and then runs every
single-receipt check on both receipts. The single-receipt command is unchanged. Usage or I/O errors exit 2.

Both models match an exact oracle: `tests/chain.rs` runs the `sgd-rne-v1` rule of
`reference/numeric.py` with Python's `fractions.Fraction` (round half to even) on
the fixture inputs (16, 16), (−8, −16), (24, 8) and weights 1, 2, 1, giving 36/4 → 9
from parent 8 and 40/4 → 10 from parent 9.

`demo-report.json` keeps every one-round field (the top-level release fields
describe round 1; process ids, socket bytes and per-process figures cover the
whole demo) and adds `rounds` (per round: ids, certificate and predecessor ids,
result, `oracle_match`, wall time from role start to release, socket bytes,
per-process peak RSS, socket bytes and wall time), `between_rounds` and `chain`
(verifier output and the five mutation verdicts). One-round reports have one
`rounds` entry and no `chain`.

One observed run (development container, release build, 2026-12-04; that run
only): whole demo 21.4 s including the independent-ledger round; round 1 8.2 s and
116 kB on sockets (with the K4 restart and the refused client), round 2 5.4 s and
116 kB; 27 distinct process ids; client peak RSS about 22 MB, authority about 11 MB.

Tests: `cargo test --release -p fzkml-run --features fault-injection --test chain`
runs the two-round demo once and checks `two_round_chain_multiprocess_releases_twice`,
`round2_with_stale_parent_rejected` (also `fzkml-run start` against a copy of the
ledger: `stale-parent` for the genesis parent and for round 1's child after round
2), `reordered_receipts_rejected`, `receipt2_without_certificate1_rejected`,
`receipt2_linking_other_ledger_certificate_rejected`,
`released_model_outside_next_context_range_rejected` (also `fzkml-run start` of a
signed round-2 manifest with parent model 33: `unsupported-profile`) and
`authority_restart_between_rounds_keeps_head_and_chain`. The fixture inputs cannot
release a model outside ±32, so that case is exercised on a signed manifest and a
mutated receipt, not on a released round.

**Limitations.** One authority, one host, synthetic inputs, two rounds. A chain
shows order under one trusted, non-rollbackable authority, not global consistency
or liveness; an authority that keeps two ledgers is caught only when a verifier
holds certificates from both. Nothing is claimed beyond two rounds, about forks
across authorities, or about client dropout in round 2.

## Receipt

Schema: [`specs/run/receipt-v1.json`](../specs/run/receipt-v1.json). The receipt
holds the authority-signed release certificate (every field required, provisional
rule-7 fields), the released result, the round context, the accepted
contributions with their proofs, the release permit, the aggregate shares used and
the authority rotation chain. It never holds a private packet, a witness or a
per-client share. `anchors.json` (authority, issuer, proof key, relation id,
profile, key epoch, retired issuers) is what the verifier trusts and is delivered
out of band.

Exit codes of `fzkml-verify`: 0 accepted, 3 rejected with a stable code (JSON on
stdout), 2 usage or I/O error. Only the `receipt` subcommand exists here; the
other `fzkml-verify` subcommands belong to OS-02.

## Role output

Every role process writes its stdout and stderr to `run/output/<name>.<n>.stdout` and
`.stderr` (`run-2/output/` in the second round). `<n>` counts the processes started under
that name, and `#` in a name becomes `-`. The files have mode 0600 and are meant for the
operator. The disclosure harness (`specs/privacy/canary-harness-v2.md`) scans them.

## Tests

`cargo test -p fzkml-run --features fault-injection --test demo` runs variant A
once and checks each row above, the verifier on all five mutations, untrusted
anchors, a receipt missing each certificate field (`receipt-encoding`) and
variant B. `--test roles` covers the per-role socket behaviour (OS-11).

## Per-run client input canaries (test only)

With a `fault-injection` build, `fzkml-run client --canary-input` proves an input
derived from the run id and the round's parent model (`crates/fzkml-run/src/canary.rs`)
instead of the fixture, so the client input itself is a leak canary. `fzkml-run demo
--canary-inputs` starts every client that way (both rounds and the independent ledger
with `--rounds 2`), checks each release against the plain computation over those inputs
in place of `REFERENCE`, and writes them to `client-input-canaries.json` in the output
directory (per round: run id, parent model, weights, expected weighted sum, denominator
and model, and per client `x`, `y`, the text forms to search for and the 16-byte i64 LE
binary form, and after the round the plaintext share and blind of every stored packet). That file is their only legitimate copy, so a scanner skips it;
`demo-report.json` names the file and holds no input value. Builds without the feature
refuse both flags as usage errors (exit 2); the default demo, `FIXTURE` and `REFERENCE`
are unchanged.

Inputs are bounded to [−32, 32] by the circuit, so the derivation picks two-digit
values, six distinct per round, a negative value in every pair, a releasable model and a
weighted sum different from the fixture's (a client that ignored the switch fails the
oracle). The text forms are `"x":X,"y":Y`, `x:X,y:Y`, `x=X,y=Y`, `[X,Y]`, `(X,Y)`, the
binary form in hex (both cases), base64 and decimal bytes, and the packed data message
(x + 32) + 65 (y + 32) as a 32-byte LE scalar in hex and decimal bytes; they are compared
as is and with ASCII whitespace removed. `--test roles
canary_client_inputs_release_computed_model_and_never_leak` runs a round with canary
inputs, checks the release, and finds no form in any file under the run root (setup,
ledger, recipient stores, logs, metrics, coordinator result, publications, exported
receipt), in any role's stdout, or in the operator and per-client status views and the
`status`, `status --human`, `status --all` and `events` outputs. A canary not found is
evidence about these encodings and these files only.

## Profiles, keys, and rejection codes

- The run checks contexts with the OS-01 `Profile`. The run profile adapter
  maps role reuse to `role-key-reuse`.
- Groth16 keys use OS-03 key files under `setup/proof-keys/`. The registry resolves
  them by proof key, relation, and key epoch. Receipts carry the verifying-key file.
- Role signing keys and recipient HPKE keys use the same binary key-file header
  (kinds 3 and 4, `specs/key-file-v1.md`). Older JSON key files stay readable.
- The recipient HPKE public keys are bound in Context v2 (OS-27 (#215)) and
  certified for each session by the recipient's Ed25519 key; the operator generates
  every recipient key. The OS-28 (#216) construction is implemented but unreviewed
  (`confirmed_by_reviewer: false`).
- Every run-level rejection code is in `specs/rejection-codes-v1.json` (S01's
  single registry, #243); there is no separate request file.
