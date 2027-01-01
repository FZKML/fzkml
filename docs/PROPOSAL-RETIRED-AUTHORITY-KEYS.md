# Proposal: retired authority keys (DEC-5, DEC-9; #346 part 3)

**Status: option 1 is accepted and implemented; destruction is accepted but not built.** The
maintainer accepted row 6 of the DEC-9 packet on 2026-12-23
([record on #234](https://github.com/FZKML/fzkml/issues/234#issuecomment-8000477286)):

- a retired key stays only in the setup that retired it, and a new round's setup gets no
  copy. `next_round_setup` does this;
- it is destroyed later, once the rotation is confirmed and a ledger backup exists. No code
  deletes a key, because questions 2 and 3 and part of question 4 at the end are still open.

The decision does not name abandoned keys (B). They are not copied either, as option 1
says, and none is deleted. The text below is the proposal as it was put to the maintainer.

## Problem

`fzkml-run rotate-authority` retires a private key and keeps its file.
`fzkml-run next-round` then copied all of `keys/` into the setup of the next round. A
retired secret therefore gained one more copy per round, although nothing uses it.

| Copy | File | Where |
| --- | --- | --- |
| A | `keys/authority.retired-<sequence>.key` | the setup that rotated, and every setup derived after it |
| B | `keys/authority.abandoned-<public key>.key` (a rotation stopped before its commit; the key never signed for the ledger) | the same setups |
| C | `keys/authority.key` | **every setup derived before the rotation**: its current key became the retired one |

Copy C needs no copying step. Excluding A and B from derived setups does not remove it.

`authority.pending.key` is not part of this proposal: `next-round` refuses a setup that
holds one (`setup-read`).

## Three kinds of material, kept apart

| Kind | What | Needed for | Holder and period |
| --- | --- | --- | --- |
| Active private key | `keys/authority.key` of the newest setup | signing releases, checkpoints and the next hand-over | the authority operator; until it is rotated |
| Historical public material | trust anchors, hand-over records in the ledger and in receipts, release certificates | checking any earlier receipt, also after several rotations | anyone; keep it as long as a receipt may be checked. It holds no secret |
| Retired private material | copies A, B and C above | nothing in normal operation | open: DEC-5 (holder), DEC-9 (destroyed after the rotation is confirmed and a ledger backup exists) |

Destroying the third kind does not affect the second: receipts from before a rotation
verify from public material only.

**Proposed order for a later destruction step (not built).** For one retired key at a
time: (1) the hand-over is in the ledger, and the new key opens it; (2) a backup and a
checkpoint signed by the new key exist and reconcile; (3) every receipt made under the
old key verifies in a fresh process; (4) copies A, B and C are listed for the holder;
(5) the holder confirms by name; (6) the files are deleted and a record without key
bytes is kept. If any step fails, nothing is deleted.

## What a retired key can still do

- It cannot open the ledger, sign a new release or start a round: the ledger answers to
  the newest key only (`wrong-ledger-authority-or-genesis`,
  `rotation_interrupted_at_every_step_recovers_and_round_two_chains`).
- It cannot replace a certificate after its hand-over in a two-round chain
  (`receipt-chain-authority`).
- It can still make valid signatures. A holder could sign a second history that ends
  before the hand-over. A verifier that sees only that history has no way to tell
  ([OS-29-RECEIPT-CHAIN.md](OS-29-RECEIPT-CHAIN.md), global consistency). Fewer copies
  mean fewer places this can start from. No option removes the risk.
- Nothing needs it. Verifiers use the public keys in the hand-over records and trust
  anchors. No command reads a retired or abandoned file, except to check that a new one
  does not overwrite it. A retired key would only be useful for restoring a ledger backup
  taken before the rotation; with a current signed checkpoint that restore is refused
  (`stale-ledger`).

## Options

| Option | Derived setups | Original files | Reversible | Needs |
| --- | --- | --- | --- | --- |
| 0. Today | get every A and B | kept | yes | nothing |
| 1. Do not copy | get no A or B | kept in the setup that rotated | yes: the file can still be copied by hand | DEC-5: who holds that setup |
| 2. Archive | get no A or B | moved to a separate directory, checked, then removed from the setup | yes, while the archive exists | DEC-5: archive holder and place; DEC-9: period |
| 3. Destroy | get no A or B | deleted once the hand-over is recorded | **no** | DEC-5 and DEC-9; a rule for restoring old backups; copies C and host backups |

File deletion does not prove erasure on journaled or copy-on-write storage, or in host
backups. Option 3 would have to say so.

## Recommendation

Option 1 now. It stops new copies, deletes nothing and leaves options 2 and 3 open.
DEC-9 can then set a period for the files that remain, including copies C in old setups.

The change for option 1 is a filter in `next_round_setup`
(`crates/fzkml-run/src/roles.rs`): skip `keys/` entries named
`authority.retired-*.key` or `authority.abandoned-*.key`. The test it needs: rotate
twice with one abandoned key, run `next-round`, and check that the derived `keys/` holds
exactly the setup's role keys, the source setup is unchanged, and round 2 releases and
verifies. No proof, receipt, manifest or ledger format changes.

## Decision requested

Question 1 is answered: option 1 now, option 3 later. Question 4 is answered in part: losing
a retired key is an incident (maintainer, 2027-01-01,
[#346](https://github.com/FZKML/fzkml/issues/346#issuecomment-8290506984)). Its severity,
and whether finding an extra copy is one too, are open, like questions 2 and 3.

1. Option 0, 1, 2 or 3 for A and B.
2. What happens to copies C (superseded setups): keep, archive or destroy, and when.
3. Who holds retired keys (DEC-5) and for how long (DEC-9).
4. Whether losing a retired key, or finding an extra copy, is an incident, and its
   severity ([INCIDENT-ROUTING-PILOT-A1.md](INCIDENT-ROUTING-PILOT-A1.md) treats a copied
   signing key as SEV-1 without separating retired ones).

Record the answers on #346 and in `governance/os-epic-v1.json`.
