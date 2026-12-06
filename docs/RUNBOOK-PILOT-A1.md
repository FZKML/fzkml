# Operator runbook: pilot-a1 run (OS-16, #204)

Research-only. One host, one user, synthetic inputs, operator-run setup. Process
separation is not operator independence (DEC-6). Nothing here is a production,
multi-tenant, hosted or network procedure. Every command below is `fzkml-run`
(`target/release/fzkml-run`); every refusal prints `{"code", "explanation"}` and
exits 3, usage errors exit 2. Codes are defined in the rejection registry
(`specs/rejection-codes-v1.json`, S01).

## 1. Files and directories

| Path | Contents | Mode |
|---|---|---|
| `setup/` | Authority-signed `manifest.json` with recipient HPKE certificates bound by Context v2, `keys/<role>.key`, `keys/recipient-<i>-encryption.key`, `proof-keys/` (OS-03 Groth16 files, registry, setup record), `credentials/`, `enrollments/`, `genesis.json`, `anchors.json` | role keys, recipient HPKE keys, and the proving key `0600` |
| `authority/ledger.sqlite` | the single source of truth: runs, rounds, submissions, rejections, events, releases, outbox, rotations | `0600` |
| `run/` (sockets dir) | `<role>.sock`, recipient stores, `logs/<role>.log`, `metrics/<role>-<pid>.json` | directory `0700`; refused otherwise (`socket-directory`) |
| `published/` | `<release_id>.publication.json`, written once by the outbox worker: version, `release_id`, `model_id`, `model` and the roots (`context`, `accepted_root`, `parent_state`, `child_state`) only (DEC-9; `specs/run/run-api-v1.json`, `publication`) | |

Only the authority process opens the ledger for writing. Opening it bumps the
writer epoch; an older writer is fenced (`stale-writer-fenced`).

## 2. Set up and start

```bash
fzkml-run setup --setup setup --validity 3600
```

```bash
fzkml-run start --setup setup --ledger authority/ledger.sqlite
```

`start` is idempotent for the identical manifest (same `run_id`, `created:
false`). A different manifest for the same session is refused
(`run-session-equivocation`); a manifest outside pilot-a1 is refused
(`unsupported-profile`) before any round opens.

Start the roles, each as its own process, in this order:

```bash
fzkml-run authority --sockets run --setup setup --ledger authority/ledger.sqlite --publish published
```

```bash
fzkml-run recipient --sockets run --setup setup --index 1 --durable
```

(repeat for recipients 2 and 3)

```bash
fzkml-run coordinator --sockets run --setup setup
```

```bash
fzkml-run client --sockets run --setup setup --index 1
```

(repeat for clients 2 and 3). The coordinator freezes once three contributions
are admitted; with `--wait-trigger` it waits for the file `run/release.go`.

## 3. Inspect: status and events

Both read the ledger read-only (or ask the running authority with `--sockets`).

```bash
fzkml-run status --setup setup --ledger authority/ledger.sqlite --human
```

```text
run         a5c1e480d367bf2639255eabe91502c9710af0bd10508faa077fbe753703d005
profile     pilot-a1   view: operator
phase       released
terminal    yes   retry_safe: yes
next action None: released and published.
disclosure  exposed-clean-sum
release     599cc2b0…  model 9  (outbox: published)
export      none
evidence    local synthetic round; one host, one user; no independence claimed (DEC-6)
submissions
  010101010101…  accepted
  020202020202…  accepted
  030303030303…  accepted
event head  c75b4d04…
```

Without `--human` the same document is JSON (`specs/run/run-api-v1.json`,
`status`). `--all` lists every run in the ledger. The fields to act on:

| Field | Meaning |
|---|---|
| `phase` | `open`, `frozen`, `observing`, `released`, `aborted` |
| `terminal` | no further transition is possible for this run |
| `retry_safe` | repeating the last operation cannot change the outcome |
| `next_action` | the one action the operator takes next |
| `disclosure_class` | `none`, `possibly-exposed-clean-sum`, `exposed-clean-sum`; never decreases (strongest clean-sum row among the per-observer observation rows, OS-06) |
| `submissions[].code` | refusal code per credential serial, with an explanation |
| `outbox` | `none`, `pending` (committed, not yet published), `published` |
| `release` | `release_id` and `model` only; the weighted sum, denominator and certificate id stay in the coordinator view (DEC-9) |

```bash
fzkml-run events --setup setup --ledger authority/ledger.sqlite --human
```

Events are hash-chained and written in the same transaction as the state change
they record; the chain is verified before it is printed. A broken chain is
refused (`event-chain-broken`): stop and restore (section 8).

## 4. Client refused

`status` shows the serial `rejected` with a code. Common codes:

| Code | Action |
|---|---|
| `enrollment-expired` | Issue a new enrollment (`fzkml-run enroll --setup setup --index N --out FILE`); the client resubmits. |
| `enrollment-out-of-scope` | The enrollment names another run or role; enroll for this run. |
| `revoked-credential` | None; the credential cannot contribute. |
| `credential-expired` | The credential's round range excludes this round; the issuer re-issues. |
| `payload-availability-incomplete` | Redeliver packets to every recipient, then resubmit; exact retries are idempotent. |
| `duplicate-submission` | A different contribution for this serial was accepted; nothing to do. |
| `closed-or-stale-admission` | The round is frozen; the client waits for the next run. |

A client refused at hello never sends a packet to a recipient.

A recipient that refuses a packet answers the client directly; the client prints
the code and exits 3 without submitting:

| Code | Action |
|---|---|
| `sealed-packet-authentication` | The frame does not open with the recipient's key for this context, contribution and index: the client sealed to another key or for another round. Check that client and recipient use the same `setup/manifest.json`; the client proves again. |
| `sealed-packet-recipient`, `private-payload-routing` | The frame is addressed to another recipient; the client sends each frame only to its addressed recipient. |
| `sealed-packet-size`, `sealed-packet-format`, `sealed-packet-scalar-encoding` | The frame is malformed; a defect in the client. |
| `recipient-encryption-key` | At recipient start: its `keys/recipient-<i>-encryption.key` is not the key certified for its slot in the manifest. Use the setup's own key file. |

## 5. Recipient stopped

- **Before acknowledging** (the client gets `role-unavailable`): no contribution
  can be admitted without all three acknowledgements. Restart the recipient and
  have the clients resubmit, or `cancel` (section 7). Nothing was disclosed.
- **After acknowledging, at most one recipient**: the round still releases with
  two shares (threshold 2 of 3). A recipient restarted without `--durable` has
  lost its packets and answers `committed-payload-unavailable`; with `--durable`
  it replays its store and answers normally.
- **Two recipients lost after acknowledgement**: the coordinator cannot reach
  threshold (`threshold-unavailable`). The disclosure is reserved; see section 7.

### Interrupted client delivery

Rerun the same `fzkml-run client --setup SETUP --sockets RUN --index N`
command for the same run and credential. The client reloads the signed
contribution and its sealed frames from `RUN/client-retry/client-N/`. The run directory also holds the recipient
stores; independent stores that reuse a setup do not inherit its acknowledgments.
It reuses durable acknowledgments and sends the original frame only to each
recipient still awaiting acknowledgment. In fault builds, C0 stops after the
cache commits but before the first send. C1 stops after the first acknowledgment
is durable. Both restart with the same contribution.

Cache directories use mode 0700 and files use mode 0600. Keep the cache and any
incomplete staging files private. An unreadable, changed or foreign entry is
refused before any packet is sent. Preserve it for local diagnosis instead of
deleting it and retrying with a fresh proof. Cached frames and acknowledgments
are outside operator status, logs and publication reports. DEC-9 still needs to
define retention, including for cached sealed frames after acknowledgment.

## 6. Authority stopped

Restart the authority with the same command. On start it publishes any committed
release still pending in the outbox, with the same release id. What the restart
finds depends on where it stopped:

| Stopped at | Ledger after restart | Operator action |
|---|---|---|
| K0, inside reservation before commit | `frozen`, no permit, disclosure slot, observation or publication | resume the frozen round against the same accepted root; the interrupted reservation rolled back |
| K1, after the disclosure reservation | `observing`, class `possibly-exposed-clean-sum` | let the coordinator retry finish (idempotent) |
| K2, after the clean sum was observed | `observing`, class `exposed-clean-sum` | same |
| K3, inside the finish transaction | `observing`, no release row | same; nothing half-written |
| K4, after the release committed | `released`, outbox `pending` | none; restart publishes (or `fzkml-run resume`) |
| K5, after the publication file | `released`, outbox `pending`, file present | resume publication; matching legacy bytes are replaced in place with the public projection; other bytes are refused |
| K6, after marking published | `released`, outbox `published` | none |

For an offline K5 restart, stop the previous writer and run:

```bash
fzkml-run resume --setup setup --ledger authority/ledger.sqlite --publish published
fzkml-run status --setup setup --ledger authority/ledger.sqlite --human
```

The same release id must appear with outbox `published`. Repeating `resume`
does not rerun aggregation. On a compatible ledger, a pending pre-DEC-9 file
is replaced only if it matches the committed legacy outbox bytes and the
release certificate and result already in the ledger. An unexpected file
returns `publication-conflict`. Preserve the file for local reconciliation.
This replacement cannot withdraw copies readers already obtained. Handle any
prior exposure through the incident process. A single-row observation ledger
returns `superseded-ledger-schema` before modification and requires a separate
history-preserving migration.

If two authority processes run, the later one fences the earlier: the earlier
one's next write is refused with `stale-writer-fenced`. Stop it.

## 7. Disclosure reserved, round aborted

```bash
fzkml-run cancel --setup setup --sockets run
```

`cancel` aborts a round that has not released (`immutable-release-decision`
after release). If the round had reserved a disclosure, the class
(`possibly-exposed-clean-sum` or `exposed-clean-sum`) is retained in status and
events: the clean sum may have been observed although no release exists. Treat
the inputs of that round as exposed to the coordinator view; start a new run with
a new session. A parent state consumed by another run's release makes a run
terminal (`next_action` says so); start a new run from the current head.

### Forget a round's recipient shares

Once a round is released or aborted, delete its sealed packets from each durable
recipient store. Stop that recipient first (it holds its store exclusively), then:

```bash
fzkml-run recipient-forget --setup setup --ledger authority/ledger.sqlite --store run/recipient-1.sqlite
```

The ledger is opened read-only; the round is the setup's context (or `--round HEX`,
a context id). It prints `{"round", "phase", "removed"}`. Refusals: the round is not
`released` or `aborted` (`recipient-forget-not-terminal`), the ledger has no such round
(`recipient-forget-unknown-round`), a recipient process holds the store
(`recipient-store-in-use`), or the file belongs to a different set of recipient
keys (`recipient-store-key`). A non-recipient database is refused before changing
its journal mode. The rows are deleted with `secure_delete` on, then
`VACUUM` and a TRUNCATE WAL checkpoint leave no deleted byte in the store, `-wal` or
`-shm` file; rerunning on a forgotten round is safe and purges again (also after a
crash between the delete and the purge, fault point `F1`). The store keeps the round's
context id as a tombstone: a restarted recipient refuses later packets and share
requests for it (`recipient-context-forgotten`). The ledger, its exposure rows and
the receipt are not touched. Copies made elsewhere (file backups, freed filesystem
blocks, swap) are not reached. This command is operator-triggered. Automatic
expiry and retention periods require a separate DEC-9 decision.

## 8. Backup, checkpoint, restore

```bash
fzkml-run checkpoint --setup setup --ledger authority/ledger.sqlite --out checkpoint.json
```

```bash
fzkml-run backup --ledger authority/ledger.sqlite --out backup.sqlite
```

Take the checkpoint first, then the backup. The checkpoint is signed by the
authority and names the writer epoch, event head and release ids. Backups use
SQLite's online copy and are `0600`.

```bash
fzkml-run restore --setup setup --backup backup.sqlite --ledger authority/ledger.sqlite --checkpoint checkpoint.json
```

### Ledger restore refused

| Code | Meaning | Action |
|---|---|---|
| `stale-ledger` | the backup predates the checkpoint (fewer events, a different event at the checkpoint's sequence, or an older writer epoch) | restore a newer backup; never edit the checkpoint |
| `missing-release` | a release named by the checkpoint is not in the backup | restore a newer backup; a release cannot be re-created |

An existing ledger file is moved aside (`*.replaced-<time>`), never deleted. After
a restore, start the authority: an unpublished release in the restored ledger is
republished with the same release id. Restoring a `fzkml-ledger-v1` view (no schema
row, per-observer observation table) migrates it to `fzkml-ledger-v3`. A ledger with
the single-row observation table (`fzkml-ledger-v2`, or an older v1 file) is not
migrated in place and is refused (`superseded-ledger-schema`): finish or abandon its
runs with the binary that wrote it, then start a new ledger. An unknown schema is
refused (`unknown-ledger-schema`).

## 9. Keys: revocation and rotation (OS-17)

```bash
fzkml-run revoke --setup setup --ledger authority/ledger.sqlite --index 2
```

```bash
fzkml-run export-revocations --setup setup --ledger authority/ledger.sqlite --out revocations.json
```

```bash
fzkml-run rotate-authority --setup setup --ledger authority/ledger.sqlite
```

Rotation is refused while a round is active (`rotation-with-active-round`). The
hand-over record is signed by both keys; receipts carry the chain and verifiers
check it from the original anchor. The old key file is kept as
`keys/authority.retired-<time>.key`. An enrollment signed by a retired issuer is
refused (`retired-issuer`). Private key files must be `0600` (`private-file-permissions`).

## 10. Logs and counters

Each role appends JSON lines to `run/logs/<role>.log` with only the fields `ts,
role, pid, event, code, phase, release_id, seconds, bytes`. Check them:

```bash
fzkml-run check-logs --sockets run
```

`run/metrics/<role>-<pid>.json` holds peak resident memory, socket bytes and
per-code counters. No witness, packet, share, key or credential body is logged.

## 11. Receipt

```bash
fzkml-run export-receipt --setup setup --ledger authority/ledger.sqlite --out receipt.json
```

```bash
fzkml-verify receipt receipt.json --trust setup/anchors.json
```

Exit 0 accepted, 3 rejected with a code, 2 usage or I/O. See
[MULTIPROCESS-DEMO.md](MULTIPROCESS-DEMO.md) and
[`specs/run/receipt-v1.json`](../specs/run/receipt-v1.json).
