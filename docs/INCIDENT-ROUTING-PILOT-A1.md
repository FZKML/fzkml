# Pilot incident routing and severity: pilot-a1 (OS-36, #237)

**Status: DRAFT, pending DEC-5.** The incident owner, the contact and the route
are maintainer decisions under DEC-5 (key custody, checkpoint holder and incident
owner), which is open. They are written here as `PLACEHOLDER-DEC-5` and are
**not approved**. No person, address or channel in this document is an incident
contact until the maintainer records DEC-5 on the OS-26 epic (#234) and this
placeholder is replaced in a reviewed change. Until then this document describes
synthetic runs only and is not a pilot procedure.

Research-only. One host, one user, synthetic inputs, operator-run setup; process
separation is not operator independence (DEC-6). This document adds no security,
privacy or availability claim. It maps the runtime's existing failure modes and
rejection codes to severity classes, says where each goes, and says what a report
may carry. Owner: S03 with the maintainer (`governance/os-epic-v1.json`, OS-36).

## Relation to other documents

| Document | Use here |
| --- | --- |
| [SECURITY.md](../SECURITY.md), "Private reporting" and "Handling and disclosure" | Route for a suspected **vulnerability in this repository's code**. Unchanged by this document. |
| [RUNBOOK-PILOT-A1.md](RUNBOOK-PILOT-A1.md) | Operator actions. Each severity class below names the runbook section to follow. |
| `specs/rejection-codes-v1.json` | Codes cited below. |
| `specs/privacy/observer-views-pilot-a1-v1.json` (S02-E1, `views`, `coordinator_view_only_fields`); `specs/privacy/release-identity-v1.md`, "Declared observers and row classes"; `docs/PROTECTED-AGGREGATION.md`, "State, admission and observer views" | Who may see what; basis of the report rules. |
| `docs/DATA-POLICY.md` (policy 0.3.0, still with DEC-9 placeholders) | Retention classes; what must never be deleted during an incident. |
| `governance/pilot-readiness-v1.json`, field `incident` | Filled from DEC-5 when it is decided; empty today. |

## Decisions this document depends on

| Decision | State | Source |
| --- | --- | --- |
| DEC-5 key custody, checkpoint holder, **incident owner** | **open** | #234 comment of 2026-12-04 (S05 record: "DEC-1, DEC-5 and DEC-6 are unchanged") |
| DEC-5, one part: losing a retired authority key is an incident | decided 2027-01-01. Its severity, and whether finding an extra copy also counts, are open, so no class below names it | [record on #346](https://github.com/FZKML/fzkml/issues/346#issuecomment-8290506984) |
| DEC-6 recipient operators | open | #234 comment of 2026-12-04 |
| DEC-1 pilot profile and privacy label | open | same; `docs/ADR-002-PILOT-PROFILE.md` status |
| DEC-10 independent reviewer, approver, outside auditor | open | same |
| DEC-9 release audience and receipt contents | decided 2026-12-04 (default): published evidence carries model, `release_id` and roots only; an outside auditor may receive the receipt; accepted envelopes, aggregate shares and the weighted sum never leave the coordinator view | same |
| DEC-9 retention periods | decided 2026-12-23: private packets and client retry copies are deleted at most 7 days after the round ends; logs and role output are kept 30 days; receipts and observations for the ledger's lifetime. In force with policy 0.4.0, not before | [record on #234](https://github.com/FZKML/fzkml/issues/234#issuecomment-8000477286) |
| DEC-9 data-rights owner | open (`PLACEHOLDER-DEC-9`): nobody can approve a deletion request or a correction yet | same; `docs/DATA-POLICY.md` |
| DEC-4 runtime in scope (ADR-003 option A) | decided 2026-12-04 | same |
| DEC-2 workflow review by the maintainer (not independent review) | decided 2026-12-04 | same |

The decided rows are also recorded in `governance/os-epic-v1.json` (`decisions`) and,
for DEC-4, in `docs/ADR-003-RUNTIME-SCOPE.md` (`Decision: in-scope`).

## Route

| What | Route | Approved |
| --- | --- | --- |
| Suspected vulnerability in this repository's code or specifications | SECURITY.md, "Private reporting" (email to the address listed there, or GitHub's private advisory form) | Yes, as recorded in SECURITY.md. Receipt and access testing are still pending (SECURITY.md, "Private reporting"; last paragraph of "Handling and disclosure"). |
| Pilot operational incident, severity SEV-1 or SEV-2 | `PLACEHOLDER-DEC-5-INCIDENT-OWNER` via `PLACEHOLDER-DEC-5-ROUTE` | **No. DEC-5 open.** |
| Pilot operational incident, SEV-3 | operator's run record; copy to `PLACEHOLDER-DEC-5-INCIDENT-OWNER` | No. DEC-5 open. |
| SEV-4 (expected refusal) | operator's run record only | n/a |
| Synthetic run (today) | run record and, for an exercise, the exercise record below | n/a |

Whether the SECURITY.md route also serves as the pilot incident route is part of
DEC-5 and is not assumed here. No response time is promised (SECURITY.md,
"Handling and disclosure"; MAINTAINERS.md). An incident never goes in a public
issue, pull request, branch, fixture or CI log (SECURITY.md, "Private reporting"
and step 3 of "Handling and disclosure").

## Severity classes

A refusal is the runtime doing its job; the class depends on what the refusal
implies about keys, disclosure and the ledger, not on the refusal itself. When two
classes fit, use the higher one. Any verifier exit other than 0, 2 or 3 is a
defect (`specs/rejection-codes-v1.json`, `verifier_exit_convention`) and goes to
the SECURITY.md route.

### SEV-1: key compromise or private material outside its permitted view

| Signal | Code or observation | Runbook section |
| --- | --- | --- |
| A role signing key, recipient HPKE key (`setup/keys/recipient-<i>-encryption.key`) or proving key file was readable by others, copied, or is suspected disclosed | `private-file-permissions` (refusal when read), `key-file-permissions`; or an operator observation | 9. Keys: revocation and rotation (OS-17) |
| A signature verifies for a party that did not make it, or a signed object appears that no operator issued | an unexpected manifest, enrollment, permit or certificate; `run-session-equivocation`, `round-equivocation`, `session-round-equivocation` without an operator cause | 9. Keys: revocation and rotation (OS-17) |
| A client-to-recipient packet reached the coordinator | `packet-frame-at-coordinator` | 7. Disclosure reserved, round aborted |
| A packet addressed to another recipient | `private-payload-routing` | 5. Recipient stopped; 7. Disclosure reserved, round aborted |
| A packet sealed for another context, contribution or recipient key, with no setup or manifest change by an operator to explain it | `sealed-packet-authentication` | 4. Client refused (same `setup/manifest.json` on both sides); 7. Disclosure reserved, round aborted |
| A role log line carries a field outside the allowlist and that field could hold a witness, packet, share, key or credential body | `forbidden-log-field` from `fzkml-run check-logs` | 10. Logs and counters |
| A ledger, backup, recipient store, receipt or key directory left its host or reached an unintended reader | operator observation | 8. Backup, checkpoint, restore |

Packet frames are sealed with HPKE to the addressed recipient's key (OS-28,
`docs/MULTIPROCESS-DEMO.md`, "Scope"), so the coordinator process cannot open a frame
it receives. The class stays SEV-1: the coordinator must never receive a frame, the
operator who ran setup generated every recipient HPKE key and can open every frame
(DEC-6), and the construction has no independent review (DEC-10). The refusal stops
forwarding; it does not undo the exposure. Treat the round's inputs as exposed and
start a new run with a new session (runbook 7).
For a key: revoke the credential (`fzkml-run revoke`) or rotate the authority
(`fzkml-run rotate-authority`; refused during an active round with
`rotation-with-active-round`), or mark a proof key revoked (`fzkml-keys revoke`,
`specs/key-file-v1.md`, "Commands"; later use fails `revoked-proof-key`). Who holds
keys and who may order a rotation is DEC-5.

### SEV-2: disclosure, ledger or receipt integrity anomaly

| Signal | Code or observation | Runbook section |
| --- | --- | --- |
| Round aborted after a disclosure reservation | `status` shows `phase: aborted` with `disclosure_class` `possibly-exposed-clean-sum` or `exposed-clean-sum`; `threshold-unavailable` after reservation | 5. Recipient stopped; 7. Disclosure reserved, round aborted |
| Disclosure or release state refused in a way the operator did not cause | `unreserved-or-aborted-observation`, `unreserved-reconstruction`, `release-decision-substitution`, `release-identity-conflict`, `parent-already-authorized-other-disclosure`, `parent-already-released`, `immutable-abort-decision` | 6. Authority stopped; 7. Disclosure reserved, round aborted |
| Ledger rollback suspected or restore refused | `stale-ledger`, `missing-release`, `checkpoint-signature`, `unknown-ledger-schema`, `ledger-relation-mismatch`, `wrong-ledger-authority-or-genesis` | 8. Backup, checkpoint, restore ("Ledger restore refused") |
| Event chain broken | `event-chain-broken` | 3. Inspect: status and events; 8. Backup, checkpoint, restore |
| Two writers | `stale-writer-fenced` | 6. Authority stopped |
| A different publication file for a committed release | `publication-conflict` | 6. Authority stopped |
| Receipt exported by this authority fails verification | `fzkml-verify receipt` exit 3 with `release-certificate-mismatch`, `accepted-set-incomplete`, `aggregate-conservation`, `wrong-verifying-key`, `authentication-failed`, `release-certificate-binding`, `authority-rotation-chain`, `untrusted-issuer`, or `receipt-chain-*` | 11. Receipt |
| Recipient saw two bodies for one serial | `recipient-equivocation` | 5. Recipient stopped |

Raise SEV-2 to SEV-1 when the anomaly can only be explained by a signing key used
by someone other than its holder. Never edit a checkpoint (runbook "Ledger restore
refused"); never delete an observation row or ledger evidence: they are
`receipt-evidence` or `observation-permanent` (`docs/DATA-POLICY.md`, "Retention
classes"; a request is refused with `retained-artifact-deletion`). An abort after a
reservation consumes that ledger parent for good. Do not try to continue the ledger as
part of the response: whether and how it may continue is a maintainer decision (runbook 7,
`specs/privacy/aborted-reservation-v1.md`).

### SEV-3: availability, recovered by a documented procedure, disclosure unchanged

| Signal | Code or observation | Runbook section |
| --- | --- | --- |
| Authority stopped at any of K1–K6 and restarted | restart converges on the same `release_id` | 6. Authority stopped |
| A recipient stopped before acknowledging | `role-unavailable` at the client | 5. Recipient stopped |
| One recipient lost after acknowledging; release at threshold 2 of 3 | `committed-payload-unavailable` from a non-durable recipient | 5. Recipient stopped |
| Operator cancels before any reservation | `phase: aborted`, `disclosure_class: none` | 7. Disclosure reserved, round aborted |
| Storage or setup faults | `durable-ledger-operation`, `recipient-store-*`, `backup-create`, `backup-exists`, `socket-directory` | 1. Files and directories; 8. Backup, checkpoint, restore |

A SEV-3 becomes SEV-2 if the round ends aborted with a reserved disclosure.

### SEV-4: expected refusal, no incident

Client refusals listed in runbook "4. Client refused" (`enrollment-expired`,
`enrollment-out-of-scope`, `revoked-credential`, `credential-expired`,
`payload-availability-incomplete`, `duplicate-submission`,
`closed-or-stale-admission`), `unsupported-profile` at `start`,
`immutable-release-decision` on a `cancel` after release, `rotation-with-active-round`,
and usage errors (exit 2). Record in the run record; no route.

## What a report may and must not contain

The report reaches the incident owner privately. A public statement, if any, is a
separate, later step under SECURITY.md "Handling and disclosure" and DEC-9.

**May contain** (public identifiers and operator metadata):

- commit, binary SHA-256, profile ID and label, key epoch, proof key ID;
- `run_id`, context ID, round, `release_id`, `event_head`, checkpoint
  `event_sequence` and `release_ids`;
- the `status` fields `phase`, `terminal`, `retry_safe`, `next_action`,
  `disclosure_class`, `outbox`;
- rejection code, exit status, role, process id, fault point, time;
- role log lines that pass `fzkml-run check-logs` (fields `ts, role, pid, event,
  code, phase, release_id, seconds, bytes` only) and metrics files;
- credential serials, to the incident owner only: they are stable, linkable
  metadata (`docs/PROTECTED-AGGREGATION.md`), not for a public statement;
- the receipt, only to a named outside auditor (DEC-9), never in a public channel:
  it carries the coordinator view, including the aggregate shares used
  (`specs/run/receipt-v1.json`, description).

**Must not contain**:

- witnesses, blindings, client inputs or raw rows, snapshot openings or salts;
- private packets or per-client recipient shares (`recipient-private-packet`);
- aggregate shares, the weighted (clean) sum or accepted envelopes outside the
  coordinator view (DEC-9). `fzkml-verify receipt` prints `weighted_sum` on stdout:
  do not paste verifier output verbatim into anything beyond the coordinator view;
- any private key file (`setup/keys/*.key`, including the recipient HPKE keys
  `recipient-<i>-encryption.key`, the proving key), credential or
  enrollment body, or any credential, token or password (SECURITY.md, "Private
  reporting");
- the ledger file, a backup, a recipient store, a key directory,
  `run/coordinator-result.json` (it carries `weighted_sum` and `denominator`) or
  the client retry cache `run/client-retry/` (signed contributions, sealed frames
  and acknowledgments) as an attachment;
  if the owner needs one, agree a transfer arrangement first (SECURITY.md,
  "Private reporting");
- exploit inputs or vulnerability details in a public issue, PR, branch, fixture or
  CI log (SECURITY.md);
- names or contacts of people other than the reporter, and any claim about a real
  participant: pilot-a1 rounds are synthetic.

## Synthetic exercise

Runs locally with existing commands. It exercises classification and the report
contents; it does **not** exercise delivery, because no route is approved (DEC-5).

```bash
cargo build --release --locked -p fzkml-run --features fault-injection
cargo build --release --locked -p fzkml-core --bin fzkml-verify
OUT="$(mktemp -d)"
```

One command runs all four exercises below and writes one outcome record each
(`SYN-1.json` to `SYN-4.json`). It exits 1 if any observation differs from the expected
one. Its directory must not exist yet and holds synthetic private keys: attach the
records, never the directory.

```bash
scripts/incident-exercise "$OUT/exercise"
```

The steps can also be typed by hand.

**SYN-1, authority crash at K4 (SEV-3) and a tampered receipt (SEV-2).**

```bash
target/release/fzkml-run demo --out "$OUT/a" --fault K4 --with-backup-restore
target/release/fzkml-run status --setup "$OUT/a/setup" --ledger "$OUT/a/authority/ledger.sqlite" --human
target/release/fzkml-run check-logs --sockets "$OUT/a/run"
R="$(ls "$OUT"/a/*.json | grep -v -e anchors -e checkpoint -e demo-report)"
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); r["released"]["model"]=10; json.dump(r,open(sys.argv[2],"w"))' "$R" "$OUT/tampered.json"
target/release/fzkml-verify receipt "$OUT/tampered.json" --trust "$OUT/a/anchors.json"
```

Expected: the authority exits 86 at K4 and is restarted; `status` shows `released`,
`terminal yes`, outbox `published`, `disclosure exposed-clean-sum`; `check-logs`
exits 0; the genuine receipt is accepted (exit 0) and the five built-in mutations
are refused (exit 3); the tampered receipt is refused with
`release-certificate-mismatch` (exit 3). Changing `certificate.model` instead gives
`authentication-failed`.

**SYN-2, restore refused (SEV-2).**

```bash
S="$OUT/s"; mkdir -m 700 "$S" "$S/authority"
target/release/fzkml-run setup --setup "$S/setup" --validity 3600
target/release/fzkml-run start --setup "$S/setup" --ledger "$S/authority/ledger.sqlite"
target/release/fzkml-run backup --ledger "$S/authority/ledger.sqlite" --out "$S/old.sqlite"
target/release/fzkml-run revoke --setup "$S/setup" --ledger "$S/authority/ledger.sqlite" --index 2
target/release/fzkml-run checkpoint --setup "$S/setup" --ledger "$S/authority/ledger.sqlite" --out "$S/checkpoint.json"
target/release/fzkml-run restore --setup "$S/setup" --backup "$S/old.sqlite" --ledger "$S/authority/ledger.sqlite" --checkpoint "$S/checkpoint.json"
```

Expected: `restore` exits 3 with `stale-ledger` and the ledger is left in place.
A checkpoint with an edited `event_sequence` is refused with `checkpoint-signature`.
`chmod 644 "$S/setup/keys/authority.key"` followed by `checkpoint` is refused with
`private-file-permissions` (SEV-1 drill: treat the key as exposed).

**SYN-3, abort without disclosure (SEV-3).**

```bash
target/release/fzkml-run demo --out "$OUT/b" --variant b
```

Expected: clients refused with `role-unavailable`; operator cancel; `phase:
aborted`, `disclosure_class: none`, `terminal: true`.

**SYN-4, abort after the clean sum was seen (SEV-2).** Run
`scripts/incident-exercise "$OUT/syn-4" SYN-4`. It starts every role as its own process,
with `FZKML_FAULT=K3` for the authority, so the authority stops after it recorded the
clean sum and before the release commits; then it runs `fzkml-run cancel` on the ledger.

Expected: the authority exits 86; before the cancel the phase is `observing`; after it
`phase: aborted`, `disclosure_class: exposed-clean-sum`, outbox `none` and no published
file. Treat the round's inputs as exposed (runbook 7).

**Outcome record.** One JSON object per exercise, kept with the issue evidence,
holding only fields from "May contain":

```json
{
  "version": "incident-exercise-record-draft-0",
  "status": "synthetic exercise; route owner PLACEHOLDER-DEC-5 (unapproved)",
  "commit": "<git rev-parse HEAD>",
  "dirty": false,
  "scenario": "SYN-1",
  "as_expected": true,
  "severity_class": ["SEV-3", "SEV-2"],
  "release_id": "<hex>",
  "final": {"run_id": "<hex>", "phase": "released", "terminal": true, "retry_safe": true,
            "disclosure_class": "exposed-clean-sum", "outbox": "published",
            "event_head": "<hex>"},
  "verifier_exit_genuine": 0,
  "tampered_receipt": {"exit": 3, "code": "release-certificate-mismatch"},
  "route_delivery": "not exercised: no approved contact (DEC-5)"
}
```

## Open items

- DEC-5: incident owner, contact, route, key custodian, checkpoint holder. Replace
  every `PLACEHOLDER-DEC-5` and fill `incident` in
  `governance/pilot-readiness-v1.json`.
- Exercise delivery over the approved route with a benign test and record only its
  non-sensitive outcome (SECURITY.md, "Handling and disclosure", last paragraph).
- DEC-10: who reviews this classification independently.
- Run-level rejection codes are in `specs/rejection-codes-v1.json` (#243).
- `fzkml-run events --human` lists run events; a ledger-level `credential-revoked`
  event is in the chain but not printed. Cite the checkpoint `event_sequence` and
  `event_head` in a report.

## Limitations

A severity class is an operator triage label, not a security finding. The codes
detect the conditions listed; they do not show that every compromise or exposure is
detected. Pattern checks on logs and reports cannot recognize all private content
(`docs/PUBLIC-EVIDENCE-BOUNDARIES.md`). Recovery procedures restore liveness; they
do not recall a disclosed clean sum.
