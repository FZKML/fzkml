# DEC-9 decision packet: retention, data rights and correction (#196)

**Status: the maintainer accepted the recommended column on 2026-12-23. It is not active yet.**
Version 0.3.0 stays the current policy until version 0.4.0 is adopted. Every fact below was
checked on `main` `8568539` with synthetic runs only. This is not legal advice.

**Owner:** the repository maintainer (GitHub: `guillaumelauzier`) took this role on 2026-12-23.

DEC-9 settled the release audience on 2026-12-04. These seven points were decided now.

| # | Decision | Recommended and accepted |
| --- | --- | --- |
| 1 | Retention period per class | Tie periods to events, not dates (table below) |
| 2 | Data-rights owner | One named person who does not operate the run |
| 3 | Who authorizes a correction | The data-rights owner; never the person who asks |
| 4 | Client retry material | Delete when the round is terminal |
| 5 | Recipient private packets | Delete when the round is terminal, together with 4 |
| 6 | Retired private keys | Keep only in the setup where they were retired, then destroy |
| 7 | Receipts and observations | Keep for the ledger's lifetime; never delete to "correct" |

**Do all of this in one policy version, together with v3 activation.** The policy digest is
fixed for a ledger. A new version changes every State and Context ID and needs a new genesis.
Context/State v3 needs a new genesis too, so one step avoids doing it twice.

## 1. Periods by class

| Class | Recommended period | If shorter | If longer |
| --- | --- | --- | --- |
| `source-deletable` | client's choice, not before its round is terminal | the client cannot answer a dispute about its own input | raw data stays exposed longer |
| `terminal-deletable` | delete at the next maintenance step after the round is terminal, at most 7 days later | a round still open loses its shares and cannot release | two recipients' stores and keys reveal every client's update |
| `receipt-evidence` | the ledger's lifetime, and as long as a released model or claim relies on it | receipts can no longer be checked | none known for synthetic data |
| `observation-permanent` | at least as long as the receipts | recorded exposure is understated | none |
| `operational-deletable` | 30 days | faults become harder to trace | logs and role output keep timing and client serials |

The 7 and 30 days are operational rules. No program enforces them (`docs/LIFECYCLE-PILOT-A1.md`).

## 2 and 3. Owner and corrections

The repository maintainer is the data-rights owner. Version 0.3.0 still says
`PLACEHOLDER-DEC-9`; the name takes effect with version 0.4.0.

**Limit:** by rows 2 and 3 the owner does not operate the run and never approves their own
request. The maintainer decided on 2026-12-23 to operate the pilot runs. So the maintainer stays
the owner but can approve no request for these runs. Somebody else must approve, and no such
person is named: **every correction or deletion request for a pilot run stays refused.**
Deletions that follow the periods in section 1 need no request and go on.

Recommended rules, which the reference already follows:

* The original record stays. A correction is a new record that names it by digest.
* The requester and the approver are different people.
* A correction of an observation may only add exposure, never remove it.

**Still needed after the decision:** a signing key for the approver, and a runtime command.
The reference chains records by hash, which does not show a removed tail.

## 4 and 5. Forgetting a round does not remove its packets today

`fzkml-run recipient-forget` cleans the recipient stores. On a synthetic run, all nine sealed
packets were gone from those stores afterwards. **The same nine packets were still in the
clients' retry caches**, and no command deletes them.

The recipient keys that open them also stay. `next-round` copies all private keys, so one
recipient key opens that recipient's packets from every round. With two recipient keys and the
caches, someone can compute every client's update.

Options:

| Option | Effect | Cost |
| --- | --- | --- |
| **A. Delete the cache when the round is terminal** (recommended) | forgetting becomes real within the run directory | S03 adds a client command that first checks the round is released, aborted or skipped |
| B. Delete it after the third acknowledgement | shorter exposure | a client that lost the coordinator's answer cannot resend the same contribution |
| C. Keep it | nothing to build | `recipient-forget` gives no protection against stolen recipient keys |

New recipient encryption keys for each round would also limit the damage. That changes setup and
certification, so it is a separate proposal for S01 and S03.

## 6. Retired private keys

After a rotation has finished, no code reads `authority.retired-<n>.key` again, except a rerun
of an interrupted rotation. Verifiers use the public key in the hand-over record. A copy of the
private key can still sign a second history up to the hand-over.

Recommended: keep it only in the setup where it was retired, never copy it to a new round
(#346), and destroy it once the rotation is confirmed and a ledger backup exists. Keep the
public key and the rotation record as receipt evidence.

## 7. Receipts and observations

Keep both. Deleting an observation row would hide that a value was seen. A deletion request
cannot recall a released model or an aggregate, and it gives no privacy budget back.

## Files the policy does not list yet

Version 0.3.0 has no entry for these. The proposed classes would go into the next version.

| Files | Proposed class |
| --- | --- |
| client retry cache | `terminal-deletable` |
| coordinator result, logs, metrics, role output, enrollments | `operational-deletable` |
| published files, receipts, anchors, manifests, credentials, checkpoints and backups | `receipt-evidence` |
| recipient `forgotten` marker | `observation-permanent` |
| private keys | a new class for key custody (DEC-5) |

A backup copies the ledger only, not recipient stores or caches.

## What happens next

1. **Second approver:** the role stays empty on purpose
   ([decision of 2026-12-23](https://github.com/FZKML/fzkml/issues/234#issuecomment-8012682803)).
   Every correction or deletion request for a pilot run stays refused until the maintainer names
   someone who does not operate the runs and is not the one who asks. Deletions by the accepted
   periods are not affected.
2. **S02:** the draft is `specs/policy/draft/consent-policy-pilot-a1-0.4.0.json`. It moves into
   the version history together with v3 activation, as recommended above.
3. **S03:** a client command that deletes the retry cache of a terminal round. New setups no
   longer copy retired authority keys (PR #397, on `main`).

Not decided by this packet: old setups whose current key was retired later, who holds a
retired key (DEC-5), and whether losing one is an incident (#346).
