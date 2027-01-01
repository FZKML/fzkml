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
| `published/` | `<release_id>.publication.json`, written once by the outbox worker: version, `release_id`, `model_id`, `model` and the roots (`context`, `accepted_root`, `parent_state`, `child_state`) only (DEC-9; `specs/run/run-api-v1.json`, `publication`) | |

New Ed25519 role files use the OS-03 binary key header with kind 3, backend
`ed25519`, an empty relation ID, and a role-key epoch of at least one. The key ID
keeps the existing domain-separated derivation from the public key. The body is
a compact JSON array of the role, creating run ID (or an empty string), and
lowercase hex seed. Continue a recovered setup with the same keys. The loader
also reads existing private JSON signing files without rewriting them. The
recipient HPKE encryption files keep the OS-28 representation and are loaded by
a separate command path.

The ledger is written by the authority process and by the operator commands that
take `--ledger` without `--sockets`: `start`, `cancel`, `skip`, `resume`, `revoke`,
`export-revocations`, `rotate-authority`, `checkpoint` and `restore`. Each opens
it as the exclusive writer and bumps the writer epoch, so a running authority is
fenced: its next write is refused with `stale-writer-fenced`. Run those commands
only while the authority is stopped, then restart it with the same command
(section 6). While the authority runs, use `cancel`/`resume` with `--sockets`.
`status`, `events`, `backup`, `export-receipt` and `next-round` only read.

## 2. Set up and start

```bash
fzkml-run setup --setup setup --validity 3600
```

`--validity N` also sets the window of the setup's own client enrollments
(`setup/enrollments/client-<i>.json`): valid from 60 s before `setup` until
N-60 s after it. A client run after that is refused `enrollment-expired` (section 4).

The ledger directory must exist; `run/` must be a real directory with mode `0700`
(section 1). Neither `start` nor `authority` creates them correctly: without
`authority/`, `start` is refused (`private-ledger-create`); without `run/`, the
authority creates it with the default mode and then refuses it
(`socket-directory`).

```bash
mkdir -p authority
install -d -m 0700 run
```

Start the authority only after `start`: started first, it exits 3 with
`private-ledger-metadata` (no ledger file yet) and, if `run/` did not exist,
leaves it with the default mode (`0755` under umask 022), so run `start`, then
`chmod 0700 run`, then the same authority command.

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

(repeat for clients 2 and 3). A client started before the coordinator is
listening exits 3 with `role-unavailable` and leaves nothing in `status` or
`events`; it has already proved and cached its contribution in
`run/client-retry/client-N/`, so rerun the same command once the coordinator is
up. The coordinator freezes once three contributions are admitted; with
`--wait-trigger` it waits for the file `run/release.go`. The coordinator exits
after the release and writes `run/coordinator-result.json`.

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
release     1e0e4dc9f011f7a8ff23c97a6a0ddb57cd5bd1a2323c39a50e3cecff670a3b4d  model 9  (outbox: published)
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
| `enrollment-expired` | Issue a new enrollment (`fzkml-run enroll --setup setup --index N --out FILE`); the client resubmits with `--enrollment FILE`. |
| `enrollment-out-of-scope` | The enrollment names another run or role; enroll for this run. |
| `revoked-credential` | None; the credential cannot contribute. |
| `credential-expired` | The credential's round range excludes this round; the issuer re-issues. |
| `payload-availability-incomplete` | Redeliver packets to every recipient, then resubmit; exact retries are idempotent. |
| `duplicate-submission` | A different contribution for this serial was accepted; nothing to do. |
| `closed-or-stale-admission` | The round is frozen; the client waits for the next run. |

Two codes mean that a role is busy. The client has already retried, for up to about
20 seconds, nothing was verified or recorded, and `status` does not show them:

| Code | Action |
|---|---|
| `verification-queue-full` | Run the same client command again. If it repeats, look at `load` in the role's metrics file (`docs/LOAD-BOUNDS-PILOT-A1.md`). |
| `connection-limit` | The same. Look for a local process that holds connections to `run/<role>.sock`. |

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
are outside operator status, logs and publication reports. Delete the cached
sealed frames once the round has ended (section 7, "Forget a round's client retry files").

## 6. Authority stopped

Restart the authority with the same command. On start it publishes any committed
release still pending in the outbox, with the same release id. What the restart
finds depends on where it stopped:

| Stopped at | Ledger after restart | Operator action |
|---|---|---|
| G0, inside `start` before commit | no run, no round | run `start` again |
| A0, inside admission before commit; A1, after it | `open`; the submission is absent (A0) or accepted once (A1) | restart; the coordinator redelivers it and an accepted one is not counted twice |
| Z0, inside the freeze before commit; Z1, after it | `open` (Z0) or `frozen` (Z1), nothing reserved | restart; the coordinator asks again and gets the same accepted root |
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

Count releases from the ledger's `round-released` event, not from
`run/logs/authority.log`: a Finish re-delivered after a restart or a lost acknowledgement
returns the committed release and logs `finish-redelivered`, not a second
`round-released`.

## 7. Disclosure reserved, round aborted

```bash
fzkml-run cancel --setup setup --sockets run
```

`cancel` aborts a round that has not released (`immutable-release-decision`
after release). If the round had reserved a disclosure, the class
(`possibly-exposed-clean-sum` or `exposed-clean-sum`) is retained in status and
events: the clean sum may have been observed although no release exists. Treat
the inputs of that round as exposed to the coordinator view. A reservation
consumes its parent even when the round aborts. While that parent is still the
head, a new context using it fails at `start` with
`parent-already-authorized-other-disclosure`, including one with `supersedes` set.
Reopening the already registered context keeps its events and observations.

To continue on the same ledger, the round can be ended without a release (rule D,
OS-07, #195). The maintainer adopted rule D for pilot-a1 on 2026-12-23
([record](https://github.com/FZKML/fzkml/issues/195#issuecomment-8008702278)).
**Who may order a skip, and how many reservations a ledger may spend, are still open:
escalate first, and skip only with the maintainer's approval for that round recorded.** A
skip cannot be undone. Stop the authority (section 1), then:

```bash
fzkml-run skip --setup setup --ledger authority/ledger.sqlite --out skip.json
```

It signs a skip certificate with the authority key, moves the head to the same model
state with `sequence + 1`, and sets the phase to `skipped` (terminal). The reservation
and its exposure rows stay counted. `skip.json` (0600) is the certificate a verifier
needs; `created` in the output is false when the skip had already committed. After a
lost reply or a failed write, run the same command again: it exports the stored
certificate and changes nothing in the ledger. Refusals:

- `no-release-successor-state`: the round is not aborted after a reservation, or its
  parent did not come from a release. The second case covers a first round and a second
  skip in a row: `fzkml-verify` checks only release, skip, release, so the lineage could
  not be verified. Such a ledger still has no continuation; escalate.
- `stale-parent`: the head has moved.
- `setup-write`: `--out` exists with other content. Before a first skip any existing
  `--out` is refused, and nothing commits.

Then derive the next round with `next-round` (section 9). Its context names the skipped
release as both `parent_release` and `supersedes`, and keeps the roster, weights and
data binding of the setup. Verify the two releases across the skip with
`fzkml-verify receipt --chain r1.json r3.json --skip skip.json --trust anchors.json`.
The accounting attestation (`accounting-attest`) does not cover a skipped round yet.

### Forget a round's recipient shares

Once a round is released, aborted or skipped, delete its sealed packets from each durable
recipient store. Stop that recipient first (it holds its store exclusively), then:

```bash
fzkml-run recipient-forget --setup setup --ledger authority/ledger.sqlite --store run/recipient-1.sqlite
```

The ledger is opened read-only; the round is the setup's context (or `--round HEX`,
a context id). It prints `{"round", "phase", "removed"}`. Refusals: the round is not
`released`, `aborted` or `skipped` (`recipient-forget-not-terminal`), the ledger has no such round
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
blocks, swap) are not reached. This command is operator-triggered; nothing
expires by itself. Then forget the clients' copies (next section).

### Forget a round's client retry files

`recipient-forget` does not reach the clients: `run/client-retry/client-N/` keeps the same
three sealed packets, so that a client can resend after a crash. Once the round has ended,
stop that client and delete them, for each client:

```bash
fzkml-run client-forget --setup setup --ledger authority/ledger.sqlite --sockets run --index 1
```

The period decided for DEC-9 (recorded on #234, 2026-12-23) is at most 7 days after the
round ends, together with the recipient stores. It binds from policy 0.4.0 on. Nothing
enforces it: the operator runs both commands.

It prints `{"round", "phase", "client", "removed", "left"}`. `removed` counts deleted files.
`left` counts entries it could not tie to this round, such as a torn `.retry-*` directory of
a client killed before it stored its material: look at them, then delete them by hand.
Refusals, all before anything is deleted:

- the round is still open or frozen (`recipient-forget-not-terminal`), or the ledger has no
  such round (`recipient-forget-unknown-round`);
- the files do not carry this client's signature for this round, for example because
  `--sockets` names another round's directory, or they are damaged (`private-file-read`).

The empty `client-N/` directory stays: a client restarted on this round is refused
(`private-file-metadata`) instead of preparing a second contribution. Do not delete it.
Rerunning is safe, also after a crash (fault point `F2`). The ledger and the receipt are not
touched. File backups, freed filesystem blocks and swap are not reached.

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

An existing ledger file is moved aside (`*.replaced-<time>`, with `-2`, `-3` and so on
for more within one second), never deleted or overwritten. Its `-wal` file, which can
hold its last commits, moves with it.

### Backup, restore or setup interrupted

Run the same command again. What a stop leaves:

| Command | Left behind | Until it is run again |
|---|---|---|
| `backup` | `<out>.partial` | no file at `<out>`; never use the partial file |
| `restore` | `<ledger>.restoring`, and possibly no ledger at its path | every command that writes the ledger is refused (`setup-read`), so an empty ledger cannot take its place and reopen a disclosed round |
| `setup`, `next-round` | a directory without `manifest.json` | every command on it is refused (`setup-read`); use a new directory, and delete the incomplete one, which holds private keys |

If a restore cannot be finished, move the newest `*.replaced-<time>` file, and its `-wal`
if there is one, back to the ledger's path. Do not run `start` on a new ledger instead.

Only `start` creates a ledger, and `rotate-authority` when none exists yet. The other
commands refuse a path that holds none (`setup-read`): a mistyped path would otherwise
report, for example, a revocation that the real ledger never recorded.

After a restore, start the authority: an unpublished release in the restored ledger is
republished with the same release id. Restoring a `fzkml-ledger-v1` view (no schema
row, per-observer observation table) migrates it to `fzkml-ledger-v4`; a `fzkml-ledger-v3`
backup is upgraded to v4 in place (the `skips` table is added, #296). A ledger with
the single-row observation table (`fzkml-ledger-v2`, or an older v1 file) is not
migrated in place and is refused (`superseded-ledger-schema`): finish or abandon its
runs with the binary that wrote it, then start a new ledger. An unknown schema is
refused (`unknown-ledger-schema`), and so is a ledger for another relation
(`ledger-relation-mismatch`).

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
`keys/authority.retired-<sequence>.key`, where `<sequence>` is the rotation's
`sequence` in the ledger, so a second rotation never replaces an earlier retired key
(#346). A name already taken by a different key is refused (`setup-write`) before
anything is written.

The header of each authority key file carries a `key_epoch`: 1 for the key `setup`
writes, and `<sequence> + 1` for the key that rotation `<sequence>` installs. Keys
rotated before this rule all carry 1; the next rotation continues from the ledger's
sequence. It is a label for telling key files apart: the ledger and the hand-over
records identify an authority by its public key. It is not the manifest's `key_epoch`,
which names the proof parameters. An abandoned key (below) has the same epoch as the
key that replaced it.

The new key is written to `keys/authority.pending.key` before the ledger commits, and
moved over `keys/authority.key` only after the old key is copied to its retired name.
If the command is interrupted and `keys/authority.pending.key` exists, run it again
with the same `--ledger` before anything else (a ledger path that does not exist is
refused with `setup-read`):

- the ledger already committed: the re-run finishes the file moves and prints the
  committed record (same `sequence`); it does not rotate a second time;
- the ledger did not commit: the re-run moves the pending key aside to
  `keys/authority.abandoned-<public key>.key` (it is never deleted) and rotates with a
  fresh key.

If no pending file exists, the rotation either finished or never wrote anything: do not
re-run just to be sure, because that rotates again. The newest
`keys/authority.retired-<sequence>.key` shows the last finished rotation.

While a pending file exists, the setup's `authority.key` may not open the ledger
(`wrong-ledger-authority-or-genesis`), and `next-round` refuses that setup (`setup-read`)
so that an unresolved key is not copied into another setup. An enrollment signed by a retired issuer is
refused (`retired-issuer`). Private key files must be `0600` (`private-file-permissions`).

`next-round` copies no retired, abandoned or pending authority key: they stay only in the
setup that made them (DEC-9, recorded on #234 on 2026-12-23). The same decision says to
destroy a retired key once its rotation is confirmed and a ledger backup exists. No command
does that, and three points are still open, so delete none of them yet: who holds them
(DEC-5), what happens to setups derived before a rotation (their `authority.key` is the
retired key), and whether losing one is an incident. Protect every setup directory like the
first ([PROPOSAL-RETIRED-AUTHORITY-KEYS.md](PROPOSAL-RETIRED-AUTHORITY-KEYS.md)).

### Next round, with or without a rotation (#344)

After a round is released (or skipped, section 7), derive the next round's setup from the setup that holds
the current authority key and the ledger head:

```bash
fzkml-run next-round --setup setup --ledger authority/ledger.sqlite --out setup-round-2
```

It reads the ledger only, takes the head as parent and the release that produced it
as `parent_release`, and prints the parent model and sequence, `parent_release`,
`supersedes` (null unless a skip produced the head) and the authority key. The new manifest names `keys/authority.key` and is signed by it. With a
rotation, run `rotate-authority` first on the same setup, then `next-round`: the next
round carries the new key, and `anchors.json` is copied unchanged, so verifiers keep the
original anchors (receipts carry the hand-over chain). Start the round with `start
--setup setup-round-2` (section 2). Refused before anything is written: a key that
is not the ledger's current authority, such as a setup still holding the retired key
(`wrong-ledger-authority-or-genesis`); a head no release or skip produced
(`parent-release-mismatch`); an `--out` directory that is not empty (`setup-write`).
A source setup whose manifest, keys or credentials cannot be read is refused while
`--out` is written (for example `manifest-encoding`), and what was written is removed.
`--ledger` must be the round's own ledger: the check identifies the authority, not the
ledger, so another ledger under the same authority is accepted. `next-round` does not
check for an active round: run it once per head, and start only one derived
setup per head.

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
and per-event counters, `phase_seconds` and `load` (`docs/LOAD-BOUNDS-PILOT-A1.md`). A
refused connection, hello or frame is counted there each time, but logged at most once a
second per code. No witness, packet, share, key or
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

`status` always shows `export none`: `fzkml-run` does not read OS-24 export
bundles. Build the public export bundle from the receipt and its anchors, and read
its state from `verify` ([REPRODUCE.md](REPRODUCE.md), "Round export bundle"):

```bash
mkdir -p round && cp receipt.json setup/anchors.json round/
scripts/export-evidence build round --output out
scripts/export-evidence verify out
```

## 12. Second-operator rehearsal (#204)

The success test for #204 is a walkthrough by a person who did not write
`fzkml-run` (the operator), named by the maintainer under DEC-10. The operator
completes a run from this runbook and diagnoses one deliberately failed
submission. A facilitator prepares the host, injects the failure, answers
questions and records every point where the operator needed help. The
facilitator does not tell the operator the cause of the failure. The evidence is
the operator's transcript (section 12.4) and the help list, posted on #204.

A longer exercise with two rounds, a restore, a key rotation and an incident drill is in
[OPERATOR-EXERCISE-PILOT-A1.md](OPERATOR-EXERCISE-PILOT-A1.md).

### 12.1 Automated rehearsal (facilitator check before the walkthrough)

Use a fresh checkout of the reviewed candidate on one host with the pinned
toolchain. Record the source commit, command exits, and any step that required
help. Run the linked two-round exercise in a new scratch directory.

```sh
git rev-parse HEAD
out="$(mktemp -d)"
scripts/demo-multiprocess "$out" --rounds 2
runner=target/release/fzkml-run
"$runner" status --setup "$out/setup" --ledger "$out/authority/ledger.sqlite" --human
"$runner" events --setup "$out/setup" --ledger "$out/authority/ledger.sqlite" --human
"$runner" status --setup "$out/setup-round-2" --ledger "$out/authority/ledger.sqlite" --human

cargo test --release --locked -p fzkml-run --features fault-injection \
  --test roles resumes_pending_legacy_k5_publication_without_recomputing
cargo test --release --locked -p fzkml-run --features fault-injection \
  --test roles restore_fences_a_running_authority
```

Expect authority exit 86 at K4, a recovered first release of model 9, and a
second release of model 10. A fresh verifier accepts both receipts as one chain
and refuses the five broken chains. The K5 test checks for one original release,
preserved observation history, and a published outbox. The restore test checks
that subsequent writes by the old authority are fenced.

Report source commit, exit statuses, phase, outbox state, disclosure class, and
required help. Keep private material in the scratch directory and follow the
reporting fields in [the incident draft](INCIDENT-ROUTING-PILOT-A1.md). The
maintainer still names a second operator and records the incident owner,
approved contact, and route before an outside rehearsal.

### 12.2 Facilitator preparation (do not show to the operator)

Run these from the repository root of a clean checkout of `main`.

1. Record the commit and build the same binaries as `scripts/demo-multiprocess`,
   with `CARGO_TARGET_DIR` unset so the binaries land in `target/release`.
   The `fault-injection` feature only arms fault points when `FZKML_FAULT` is
   set; this walkthrough sets none.

   ```bash
   git rev-parse HEAD
   git status --short
   cargo build --release --locked -p fzkml-run --features fault-injection
   cargo build --release --locked -p fzkml-core --bin fzkml-verify
   export PATH="$PWD/target/release:$PATH"
   ```

   `git status --short` must print nothing. Give the operator the same `PATH`.

2. Create an empty working directory. Every later command, the facilitator's and
   the operator's, runs in it. The setup it will hold is synthetic; delete the
   directory after the walkthrough.

   ```bash
   work="$(mktemp -d)"
   cd "$work"
   ```

3. Give the operator a shell for each long-running role (authority, recipients
   1 to 3, coordinator) and one for commands, or tell them to start roles in the
   background with their output redirected to a file. A role prints nothing
   while it runs and does not exit on its own, except the coordinator, which
   exits after the release.

4. **Inject the failure.** After the operator has run `setup` (section 2) and
   before they start any client, write an already-expired enrollment for
   client 2:

   ```bash
   fzkml-run enroll --setup setup --index 2 --out expired.json --validity 1 --not-before 1000
   ```

   It exits 0 and prints nothing; `enroll` does not check the window. Tell the
   operator only: "start client 2 with `--enrollment expired.json`". Expected:
   the client prints
   `{"accepted":false,"code":"enrollment-expired","serial":"0202…"}` and exits
   3. `status` then shows serial `020202020202…` as `rejected  enrollment-expired`
   with its explanation, and `events` lists `submission-rejected` with subject
   `0202020202020202…`. The client is refused at hello, so no recipient log gets
   a line from it.

   A revoked credential (`revoke`, section 9) is not used here: `revoke` opens
   the ledger as writer, so the authority must be stopped, and a revoked client
   can never contribute, so a round of three clients cannot release.

5. **Coordinator down.** Section 2 gives the start order but nothing stops a
   client that starts before the coordinator. That client still proves and
   caches its contribution in `run/client-retry/client-N/`, then prints
   `{"accepted":false,"code":"role-unavailable",…}` and exits 3. It contacts no
   recipient and the ledger records nothing: `status` keeps the serial
   `pending` with no code, and `events` gains no event. The fix is to start the
   coordinator and rerun the same client command, which reuses the cached
   contribution. Do not warn the operator in advance; if they hit it, record it
   in the help table.

6. **Enrollment window.** `setup --validity 3600` (section 2) makes the
   setup's own client enrollments valid from 60 seconds before `setup` until
   59 minutes after it. If the operator starts clients 1 and 3 later than that,
   they are refused with the same `enrollment-expired` code as the injected
   failure. Watch the clock; if it happens, record it in the help table and have
   the operator re-enroll each refused client as for client 2.

7. After the walkthrough, stop the remaining role processes (authority and
   recipients) and delete `$work`.

### 12.3 Operator tasks

Work only from sections 1 to 11. For the diagnosis, use only
`fzkml-run status` and `fzkml-run events`; reading `run/logs/<role>.log`
(section 10) is allowed but goes in the transcript. Note the section used for
each task. The expected results are for the facilitator.

| # | Task (section) | Expected result |
|---|---|---|
| 1 | Set up and start a run: `setup`, `authority/` and a `0700` `run/`, `start`; then the authority, recipients 1 to 3 with `--durable`, and the coordinator, each its own process, in that order (sections 1 and 2) | each command exits 0; `start` prints `"created": true` |
| 2 | Start client 2 with `--enrollment expired.json` as the facilitator asks (section 2) | the client prints `"code":"enrollment-expired"` and exits 3 |
| 3 | Diagnose the failed submission with `status --human` and `events --human`; write down the code, the serial, the cause and the fix (sections 3 and 4) | serial `020202020202…` `rejected` with `enrollment-expired`; event `submission-rejected`; fix: issue a new enrollment and resubmit |
| 4 | Recover: issue a new enrollment for client 2 (`enroll --setup setup --index 2 --out FILE`) and rerun client 2 with `--enrollment FILE`; then start clients 1 and 3 (sections 4 and 2) | each client prints `"accepted":true` and exits 0 (rerunning client 2 without `--enrollment`, which uses the setup's own enrollment, is also a correct fix); the rerun reuses the contribution client 2 cached on its first try (section 5); the coordinator exits; `status`: phase `released`, model 9, outbox `published`, disclosure `exposed-clean-sum`, all three serials `accepted` |
| 5 | Authority stopped: stop the authority process, read status, restart it with the same command, read status again (sections 6 and 3) | while stopped, `status --sockets run` exits 3 with `role-unavailable` and `status --ledger` still shows `released`; after the restart `status --sockets run` shows the same release id, outbox `published` |
| 6 | Logs: `check-logs --sockets run` (section 10) | exit 0 with `checked_lines` |
| 7 | Receipt: `export-receipt`, then `fzkml-verify receipt receipt.json --trust setup/anchors.json` (section 11) | exit 0; `"accepted":true`, `"model":9`, `"weighted_sum":36`, `"denominator":4`, the same release id |

### 12.4 Transcript template

Paste as a reply on #204.

```text
Operator: <name; TBD under DEC-10>   Facilitator: <name>   Date: <yyyy-mm-dd>
main commit: <git rev-parse HEAD>   Host: <OS, CPU, RAM>
Operator time: start <hh:mm>  end <hh:mm>  elapsed <minutes>  (resource budget)

## Commands typed (verbatim, in order; trim long hex)
| # | Task | Runbook section | Command | Exit | Output (key lines) |
|---|---|---|---|---|---|

## Diagnosis of the failed submission (operator's own words)
code: ...   serial: ...   cause: ...   fix applied: ...
read only status/events: yes/no (list any log file read)

## Help needed (every point, however small)
| # | Task | Runbook section | What was unclear or wrong | Help given | Minutes lost | Suggested runbook change |
|---|---|---|---|---|---|---|

## Result
[ ] completed the run to release   [ ] diagnosed the failure from status/events
[ ] authority restart handled      [ ] receipt verified
```

### 12.5 Facilitator dry run (2026-12-09, see #204)

This is a dated record; the full commands and outputs are in the #204 comment.
On 2026-12-09 the facilitator steps and operator tasks above were run literally
on `main` at `20f74d5` with this section added, in one scripted pass on a shared
dev container. Every command gave the exit and output listed in 12.2 and 12.3,
except that `git status --short` listed this uncommitted section. The diagnosed
code was `enrollment-expired` for serial `020202020202…`, with event
`submission-rejected`; the run released model 9 and the receipt was accepted.
The operator tasks took 10 seconds of machine time; this measures no human time.
That pass was done by the author of this kit, so it is not the second-operator
walkthrough.

The three runbook gaps it found are fixed: section 2 now warns about a client started
before the coordinator and about the 59-minute enrollment window, and section 4 names
`--enrollment`.

One operator's success is not a usability study.


## 13. Pilot rollback plan (#213)

Operator procedure, not a reviewed claim. It orders commands documented above and
adds no security, privacy or availability claim; export-bundle steps follow
[REPRODUCE.md](REPRODUCE.md). The `rollback_plan` entry in
`governance/pilot-readiness-v1.json` stays empty until the maintainer records it
(#213).

A released round cannot be withdrawn from readers who already have it. A release
in the ledger is final (`cancel` is refused with `immutable-release-decision`; a
backup without a release the checkpoint names is refused with `missing-release`),
and a publication file, receipt or export bundle already handed over stays with
its readers. These steps stop further rounds and remove what this host still
holds; they do not recall a disclosed clean sum.

1. **Stop clients.** Stop every `fzkml-run client` process (section 2). Do not
   rerun an interrupted client; its cache stays in `run/client-retry/` (section 5,
   "Interrupted client delivery").
2. **Cancel an unreleased round** with `fzkml-run cancel --setup setup --sockets
   run` while the authority runs, or with `fzkml-run cancel --setup setup
   --ledger authority/ledger.sqlite` once it is stopped (section 1). A reserved
   disclosure stays in `status`; treat that round's inputs as exposed (section 7).
3. **Forget recipient shares** of the released or aborted round with
   `fzkml-run recipient-forget` on each durable recipient store, each recipient
   stopped first (section 7, "Forget a round's recipient shares").
4. **Restore the ledger and fence the old authority** when the ledger is suspect.
   Stop the authority and run `fzkml-run restore` with a backup that reconciles
   with the signed checkpoint (section 8); check `previous_writer_fenced` in its
   output. A refused restore leaves the ledger in place ("Ledger restore refused").
5. **Revoke or rotate keys** with the authority stopped: `fzkml-run revoke`,
   `fzkml-run export-revocations`, `fzkml-run rotate-authority` (section 9).
   Rotation is refused while a round is active (`rotation-with-active-round`), so
   cancel first (step 2).
6. **Withdraw exported payloads** from each export bundle this host holds, using
   `scripts/export-evidence` from the repository checkout (it is not installed
   with `fzkml-run`):
   `scripts/export-evidence withdraw out receipt-projection.json --reason REASON
   --date YYYY-MM-DD`; `scripts/export-evidence verify out` then exits 3 with
   `export-payload-withdrawn` ([REPRODUCE.md](REPRODUCE.md), "Round export
   bundle"). This tombstones the payload in that bundle only. No `fzkml-run`
   command withdraws `published/<release_id>.publication.json`.
7. **Route prior exposure** through
   [INCIDENT-ROUTING-PILOT-A1.md](INCIDENT-ROUTING-PILOT-A1.md) (draft, pending
   DEC-5): a round aborted after a disclosure reservation is SEV-2, a key exposure
   SEV-1.
