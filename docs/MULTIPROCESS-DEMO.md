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
sockets in a `0700` directory; the packet frame is the unencrypted OS-28 (#216)
stand-in, so there is no network confidentiality claim. The verifier shares the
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
| 1 | operator (`setup`, `start`) | role keys, parameters, credentials, enrollments, signed manifest, `anchors.json`; run registered, round opened |
| 2 | authority (`FZKML_FAULT=K4`), recipients 1–3 (durable stores), coordinator (`--wait-trigger`) | sockets bound; every peer's first frame is a signed hello checked against the manifest |
| 3 | client 2 with an expired enrollment | refused at hello (`enrollment-expired`, exit 3); `status` shows the serial `rejected` with the explanation; no packet reaches a recipient |
| 4 | clients 1–3 | each proves, opens the coordinator first, delivers one sealed packet to each addressed recipient, submits with the three acknowledgements; all accepted |
| 5 | recipient 3 killed | dropout after acknowledgement, at threshold |
| 6 | `release.go` | coordinator freezes, reserves, collects shares from recipients 1–2, asks the authority to finish; the authority commits the release and exits 86 at K4 before publication |
| 7 | authority restarted | publishes the committed release from the outbox (same release id); the coordinator reconnects and records the result |
| 8 | `fzkml-verify receipt` (cleared environment) | exit 0, `36/4 -> 9` |
| 9 | five mutated receipts | exit 3 each: `release-certificate-mismatch` (changed model), `accepted-set-incomplete` (removed contribution), `aggregate-conservation` (swapped share), `wrong-verifying-key`, `authentication-failed` (foreign permit) |
| 10 | `--with-backup-restore` | signed checkpoint, online backup, restore into a new file; reconciliation reports the same release ids |

`demo-report.json` records the run id, every process id, the refused client's
status snapshot, the authority's fault exit code, verifier outputs, per-process
peak resident memory (`VmHWM`), bytes written and read on sockets, receipt size,
phase intervals, wall time and the limitations above.

## One observed run

On the development container (one run, release build, 2026-12-04): wall time
7.8 s for the whole demo including setup and three proofs; 10 distinct role
process ids (authority twice, client 2 twice); 115 kB written on sockets; receipt
43.7 kB; authority peak RSS about 10 MB, client peak RSS about 22 MB; proof phase
0.35–0.75 s per client. These figures describe that run only.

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

## Tests

`cargo test -p fzkml-run --features fault-injection --test demo` runs variant A
once and checks each row above, the verifier on all five mutations, untrusted
anchors, a receipt missing each certificate field (`receipt-encoding`) and
variant B. `--test roles` covers the per-role socket behaviour (OS-11).

## Stand-ins

- Profile check (`crates/fzkml-run/src/profile.rs`) stands in for OS-01.
- Parameter export and the key-file header stand in for OS-03 (`fzkml-keys`).
- The sealed packet frame (`FZKPKT01`, unencrypted) stands in for OS-28 (#216).
- Rejection codes are requested in `specs/run/rejection-codes-request-v1.json`
  until `specs/rejection-codes-v1.json` (S01) lands.
