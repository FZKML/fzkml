# Operator runbook: pilot-a1 run (OS-16, #204)

Research-only. One host, one user, synthetic inputs, operator-run setup. Process
separation is not operator independence (DEC-6). Nothing here is a production,
multi-tenant, hosted or network procedure. Every command below is `fzkml-run`
(`target/release/fzkml-run`); every refusal exits 3 and prints `{"code",
"explanation"}`, except `client`, which prints `{"accepted", "code", "serial"}`
(the explanation is in `status`); usage errors exit 2. Codes are defined in the
rejection registry (`specs/rejection-codes-v1.json`, S01).

## 1. Files and directories

| Path | Contents | Mode |
|---|---|---|
| `setup/` | Authority-signed `manifest.json` with recipient HPKE certificates bound by Context v2, `keys/<role>.key`, `keys/recipient-<i>-encryption.key`, `proof-keys/` (OS-03 Groth16 files, registry, setup record), `credentials/`, `enrollments/`, `genesis.json`, `anchors.json` | role keys, recipient HPKE keys, and the proving key `0600` |
| `authority/ledger.sqlite` | the single source of truth: runs, rounds, submissions, rejections, events, releases, outbox, rotations | `0600` |
| `run/` (sockets dir) | `<role>.sock`, recipient stores `recipient-N.sqlite` (with `--durable`, plus SQLite `-wal`/`-shm`), `release.go` (trigger, `--wait-trigger`), `coordinator-result.json`, `logs/<role>.log`, `metrics/<role>-<pid>.json` | directory `0700`; refused otherwise (`socket-directory`) |
| `published/` | `<release_id>.publication.json`, written once by the outbox worker | |

The ledger is written by the authority process and by the operator commands that
take `--ledger` without `--sockets`: `start`, `cancel`, `resume`, `revoke`,
`export-revocations`, `rotate-authority`, `checkpoint` and `restore`. Each opens
it as the exclusive writer and bumps the writer epoch, so a running authority is
fenced: its next write is refused with `stale-writer-fenced`. Run those commands
only while the authority is stopped, then restart it with the same command
(section 6). While the authority runs, use `cancel`/`resume` with `--sockets`.
`status`, `events`, `backup` and `export-receipt` only read.

## 2. Set up and start

```bash
fzkml-run setup --setup setup --validity 3600
```

The ledger directory must exist; `run/` must be a real directory with mode `0700`
(section 1). Neither `start` nor `authority` creates them correctly: without
`authority/`, `start` is refused (`private-ledger-create`); without `run/`, the
authority creates it with the default mode and then refuses it
(`socket-directory`).

```bash
mkdir -p authority
install -d -m 0700 run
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
are admitted; with `--wait-trigger` it waits for the file `run/release.go`. The
coordinator exits after the release and writes `run/coordinator-result.json`.

## 3. Inspect: status and events

`status` reads the ledger file read-only (`--ledger`) or asks the running
authority (`--sockets run`); when the authority is stopped `--sockets` gives
`role-unavailable`, so use `--ledger`. `events` reads the ledger file only
(`--ledger`). Both open it with `SQLITE_OPEN_READ_ONLY`: they never change
`ledger.sqlite` or its WAL contents. SQLite may create empty
`ledger.sqlite-wal`/`ledger.sqlite-shm` files next to it and update the `-shm`
index.

```bash
fzkml-run status --setup setup --ledger authority/ledger.sqlite --human
```

```text
run         4e1f1d708536197b051562b2aa456d8fc4fe4b8d24cde29315e7eb2d2e2df2ce
profile     pilot-a1   view: operator
phase       released
terminal    yes   retry_safe: yes
next action None: released and published.
disclosure  exposed-clean-sum
release     1e0e4dc9f011f7a8ff23c97a6a0ddb57cd5bd1a2323c39a50e3cecff670a3b4d  model 9 = 36/4  (outbox: published)
export      none
evidence    local synthetic round; one host, one user; no independence claimed (DEC-6)
submissions
  010101010101…  accepted
  020202020202…  accepted
  030303030303…  accepted
event head  74e1c4dfc2a426f42856f8fd1edb10a7926f2e00933f484deaa54f835257f81b
```

Without `--human` the same document is JSON (`specs/run/run-api-v1.json`,
`status`). The release id and event head are printed in full; only submission
serials are shortened. `--all` (with `--ledger` only; it is ignored with
`--sockets`) lists every run in the ledger. The fields to act on:

| Field | Meaning |
|---|---|
| `phase` | `open`, `frozen`, `observing`, `released`, `aborted` |
| `terminal` | no further transition is possible for this run |
| `retry_safe` | repeating the last operation cannot change the outcome |
| `next_action` | the one action the operator takes next |
| `disclosure_class` | `none`, `possibly-exposed-clean-sum`, `exposed-clean-sum`; never decreases |
| `submissions[].code` | refusal code per credential serial, with an explanation |
| `outbox` | `none`, `pending` (committed, not yet published), `published` |

```bash
fzkml-run events --setup setup --ledger authority/ledger.sqlite --human
```

Events are hash-chained and written in the same transaction as the state change
they record; the chain is verified before it is printed. A broken chain is
refused (`event-chain-broken`): stop and restore (section 8).

`events` lists only this run's events (its context); ledger-wide events such as
`credential-revoked` and `authority-rotated`, and other runs' events, are not
listed, although the whole chain is verified. `event head` in `status` is the
head of the whole ledger, so it can differ from the last listed event. The human
listing prints no hashes; the JSON output carries each event's `hash` (as a byte
array).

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
| `private-payload-routing` | The frame is addressed to another recipient; the client sends each frame only to its addressed recipient. |
| `sealed-packet-size`, `sealed-packet-format`, `sealed-packet-scalar-encoding`, `sealed-packet-recipient` | The frame is malformed (`sealed-packet-recipient`: its header names no recipient 1 to 3); a defect in the client. At the client, `sealed-packet-recipient` means the manifest's certified recipient key cannot be used for sealing: check `setup/manifest.json`. |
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

## 6. Authority stopped

Restart the authority with the same command. On start it publishes any committed
release still pending in the outbox, with the same release id. What the restart
finds depends on where it stopped:

| Stopped at | Ledger after restart | Operator action |
|---|---|---|
| K1, after the disclosure reservation | `observing`, class `possibly-exposed-clean-sum` | let the coordinator retry finish (idempotent) |
| K2, after the clean sum was observed | `observing`, class `exposed-clean-sum` | same |
| K3, inside the finish transaction | `observing`, no release row | same; nothing half-written |
| K4, after the release committed | `released`, outbox `pending` | none; restart publishes (or `fzkml-run resume`) |
| K5, after the publication file | `released`, outbox `pending`, file present | none; the identical file is accepted, a different one is refused (`publication-conflict`) |
| K6, after marking published | `released`, outbox `published` | none |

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

## 8. Backup, checkpoint, restore

Stop the authority first (section 1): `checkpoint` and `restore` open the ledger
as writer and would fence a running authority. `restore` fences only after the
backup reconciles with the checkpoint, so a refused restore leaves a running
authority alone. Its output adds `previous_writer_fenced` (the replaced ledger was
opened once as writer before it was moved aside, so an authority still running on
it gets `stale-writer-fenced` instead of writing, unseen, to the moved-aside file)
and `fence_refused` (the code, when the replaced ledger could not be opened as this
authority's writer, for example because it is damaged).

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
| `ledger-relation-mismatch` | the backup was not written for this runtime's relation, for example by code before Context v2 (#244), which writes no relation row | restore a backup written by this runtime; an older ledger cannot be restored into it |

An existing ledger file is moved aside (`*.replaced-<time>`), never deleted. After
a restore, start the authority: an unpublished release in the restored ledger is
republished with the same release id. Restore reads the backup as a ledger of this
runtime: an unknown schema is refused (`unknown-ledger-schema`), and so is a ledger
for another relation (`ledger-relation-mismatch`).

## 9. Keys: revocation and rotation (OS-17)

Stop the authority first (section 1): these commands open the ledger as writer
and would fence a running authority.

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

Each role appends JSON lines to `run/logs/<role>.log` with at most the
allowlisted fields `ts, role, pid, event, code, phase, release_id, seconds,
bytes`. In practice a line has `ts, role, pid, event` and optionally `code` and
`release_id`; phase timings appear as events `phase-<name>`, and their durations
are in the metrics file. Check them:

```bash
fzkml-run check-logs --sockets run
```

`run/metrics/<role>-<pid>.json` holds peak resident memory, socket bytes, per-code
and per-event counters and `phase_seconds`. No witness, packet, share, key or
credential body is logged.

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
