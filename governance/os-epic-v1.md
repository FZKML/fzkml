# Operating-system coordination epic (OS-26)

Generated from `governance/os-epic-v1.json` by `scripts/check_os_epic.py --write`.
Charter decision DEC-4: **in-scope** (`docs/ADR-003-RUNTIME-SCOPE.md`). Blocked stages: none.
Issue and exit states observed at `a35d29c4280a36dd358a65053a17025675fc9efb` on 2027-01-01.

## Stages

| Stage | Name | Exit | Exit met | Evidence |
| --- | --- | --- | --- | --- |
| 1 | decisions, repairs and design notes | ADR-003 recorded, CI repairs on main, design notes merged | yes | ADR-003, the CI repairs and the design notes are on main. |
| 2 | one synthetic multi-process round | OS-13 round passes on main and the hosted lane retains demo-report.json | yes | Run 51308818259 on main (8218480) passed two rounds and retained demo-report.json. |
| 3 | versioned protocol change and publication control | Context/State v2 merged; round policy on main as proposed | yes | Context/State v2 is on main; ci/publication-policy-round-v1.json is on main as proposed, with no approval. |
| 4 | deployment and recovery | recipient restart, backup/restore, key custody, chain and auditor walkthrough pass | no | Recipient restart, backup and restore, key custody and the chain pass. The outside auditor walkthrough (#221) and the second operator (#204) are missing. |
| 5 | pilot readiness | pilot-readiness checklist signed by the maintainer | no | The checklist is not signed. It waits for DEC-5, DEC-6 and DEC-10. |

## Items

| Stage | Plan ID | Issue | State | Owner | Entry | Exit | Blocked |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | OS-01 | #190 | open | S01 with maintainer sign-off | DEC-1 asked of the maintainer | pilot profile protected-aggregation-v1-candidate ratified; mismatched profiles rejected | no |
| 1 | OS-07 | #195 | open | S03 (runtime), S02 (continuation definition), S01 (v2 field) | issue body is empty; maintainer to confirm | continuation rule after an aborted disclosure reservation written; supersedes field requested from OS-27 (#215) | no |
| 1 | OS-18 | #206 | closed | S04 | none | protocol-invariants profile reported without blocking main | no |
| 1 | OS-19 | #207 | closed | S04 with maintainer sign-off | none | DCO check accepts repaired merge commits; Dependabot rule recorded | no |
| 1 | OS-20 | #208 | closed | S04 | none | six red Dependabot PRs triaged; update procedure documented | no |
| 1 | OS-21 | #209 | closed | S04 | none | session-branch inventory with land-or-retire decisions | no |
| 1 | OS-22 | #210 | closed | S04 (S03 owns check_research.py) | none | generated research snapshots self-identifying and drift fails validation | no |
| 1 | OS-23 | #211 | closed | S04 | none | protected reports and weekly lanes reach a terminal state | no |
| 1 | OS-26 | #214 | closed | S04; maintainer owns charter decision | DEC-4 asked of the maintainer | ADR-003 merged, epic open, check_os_epic.py passes on an issue export | no |
| 2 | OS-02 | #191 | closed | S01 | OS-01 (#190) on main | contribution envelope v1 and cross-process verifier with stable rejection codes on main | no |
| 2 | OS-03 | #192 | open | S01 | OS-01 (#190) on main | parameters persisted; keys resolved by relation and epoch | no |
| 2 | OS-10 | #198 | closed | S03; reviewer maintainer | stage 1 exit | operator run API, CLI and run event schema on main | no |
| 2 | OS-11 | #199 | closed | S03; cryptographic reviewer under #107 (DEC-10) | OS-10 (#198) | pilot-a1 roles run as separate authenticated processes | no |
| 2 | OS-12 | #200 | closed | S03 | OS-06 (#194) specification | round committed once: release table, outbox, writer fencing, restart trace | no |
| 2 | OS-13 | #201 | closed | S03; S01 owns fzkml-verify | OS-02 (#191), OS-10 (#198), OS-11 (#199), OS-12 (#200) | multi-process synthetic round with genuine proofs and receipt verified by fzkml-verify receipt | no |
| 2 | OS-28 | #216 | closed | S01 with S03; reviewer under #107 | DEC-8; OS-01 (#190) merged | sealed-packet tests pass and an OS-11 (#199) round delivers packets across processes | no |
| 2 | OS-31 | #218 | closed | S04 | OS-13 (#201) script on main; workflow reviewer named (DEC-2) | one run on refs/heads/main retains demo-report.json and a seeded verifier mutation fails the job | no |
| 3 | OS-05 | #193 | open | S02 (schema, digests); S01 (Rust field change inside OS-27) | snapshot/preprocessing/consent schema on main (stage 2 part) | digests bound in the round state through OS-27 (#215) | no |
| 3 | OS-06 | #194 | closed | S02 (specification, accountant, replay export); S03 (durable.rs table) | specification on main (stage 1-2 part, input to OS-12) | one release identity across ledger, observer and export | no |
| 3 | OS-09 | #197 | closed | S02 | pinned S02 revisions identified | S02 privacy and data references on main | no |
| 3 | OS-24 | #212 | closed | S04 | OS-32 (#219) policy as proposed; OS-13 (#201) receipt | accepted-round evidence bundle exported with digest-bound approval | no |
| 3 | OS-27 | #215 | closed | S01 (single editor); S02 and S03 send field requests | DEC-7; OS-02 (#191) vectors frozen on v1; design note (stage 1) | one PR holds v2 spec, code, vectors and registry pin | no |
| 3 | OS-32 | #219 | open | S04 with S02 | observer table and receipt schema on main; DEC-9 recorded | policy on main as proposed; publish refused; local export passes | no |
| 4 | OS-08 | #196 | open | maintainer (policy text); S02 (schema, exercise) | stage 3 exit | pilot data policy v0.1 on main with retention and deletion exercise | no |
| 4 | OS-14 | #202 | closed | S03 | stage 3 exit | durable recipient share storage and recipient restart | no |
| 4 | OS-15 | #203 | closed | S03 | stage 3 exit | backup and restore with release reconciliation and rollback detection | no |
| 4 | OS-16 | #204 | open | S03; second operator named by maintainer | stage 3 exit | operator runbook validated by a second operator | no |
| 4 | OS-17 | #205 | closed | S03; decision owner maintainer | stage 3 exit | role signing-key custody, rotation and revocation | no |
| 4 | OS-29 | #217 | open | S03 (script, receipt chain); S01 tests on its files | OS-13 (#201) passes on main; OS-27 (#215) merged | two-round chain verifies and all five mutations are rejected | no |
| 4 | OS-30 | #236 | closed | S07 (measurement), S04 (shared CI registration) | OS-13 (#201) on main | client, recipient, verifier and proof-generation costs measured separately over three repetitions | no |
| 4 | OS-33 | #220 | open | S01 with S02 | OS-27 (#215) design note; #148 cell on main | registry on main (stage 3); one synthetic promotion record validates and its negatives fail | no |
| 4 | OS-34 | #221 | open | S04 through exporter integration, then S08 (guide), with S03 receipt review | one receipt and one bundle produced on main at a recorded revision | signed walkthrough record exists and the guide test passes | no |
| 4 | OS-35 | not filed | not-filed | S08 (release and reporting source), S04 (shared CI and export enforcement) | OS-13 (#201) on main | packaging and upgrade checklist on #41 and #25 | no |
| 4 | OS-36 | #237 | open | S03 with maintainer | DEC-5 incident owner | incident route: contact, severity classes and runbook sections | no |
| 5 | OS-25 | #213 | open | maintainer (S04 drafts, S03 supplies runtime evidence) | stage 4 exit (checklist and validator prepared in stage 4) | pilot-readiness checklist signed by the maintainer | no |

OS-31 (#218) also tracks #235. Closed report-adapter implementation. #218 owns hosted gate acceptance.

## Extensions

| Stage | ID | Parent | Owner | Subject |
| --- | --- | --- | --- | --- |
| 1 | S02-E1 | none recorded | S02 | pilot-a1 observer visibility table specs/privacy/observer-views-pilot-a1-v1.json (part b: canary absence from role logs) |
| 1 | S04-E1 | #149 | S04 | gate inventory row for the multi-process job, reported absent until OS-31 (#218) lands |
| 1 | S04-E2 | none recorded | S04 | corrected docs/REPRODUCE.md consumed by OS-34 (#221) |
| 1 | S04-E3 | #209 | S04 | session-branch content inventory input to OS-21 (#209) |
| 3 | S02-E5 | #195 | S02 -> S01 | supersedes field, absorbed by OS-27 (#215) |
| 4 | S02-E6 | #196 | S02 | consent and data-policy references consumed by OS-08 (#196) |

## Maintainer decisions

| ID | Subject | Owner | Status |
| --- | --- | --- | --- |
| DEC-1 | pilot profile and its privacy label | repository maintainer | open |
| DEC-2 | reviewer for workflow changes (GOVERNANCE.md:40-41) | repository maintainer | decided 2026-12-04: the maintainer reviews (not independent review) |
| DEC-3 | DCO sign-off and landing of session-branch content (#148 cell, local commit c5b4fff8) | repository maintainer | decided 2026-12-04: land the #148 cell; c5b4fff8 unused |
| DEC-4 | charter: is a federated-run runtime repository scope (ADR-003) | repository maintainer | decided 2026-12-04: in-scope (ADR-003 option A) |
| DEC-5 | key custody, checkpoint holder and incident owner | repository maintainer | open; one part decided 2027-01-01: losing a retired authority key is an incident (#346 comment 8290506984) |
| DEC-6 | recipient operators | repository maintainer | open |
| DEC-7 | Context/State v2 and which relation digest is the identifier | repository maintainer | decided 2026-12-04: v2 as in docs/OS-27-CONTEXT-STATE-V2.md |
| DEC-8 | new dependency for client-to-recipient packet encryption | repository maintainer | decided 2026-12-04: an HPKE crate may be added |
| DEC-9 | release audience, receipt contents, retention and data-rights owner | repository maintainer | decided 2026-12-04 for release audience and receipt contents (default); decided 2026-12-23 for retention and correction rules (#234 comment 8000477286); data-rights owner decided 2026-12-23 as the repository maintainer (#234 comment 8002407748), who operates the pilot runs; the second approver stays empty on purpose (#234 comments 8012562871 and 8012682803), so correction and deletion requests stay refused |
| DEC-10 | independent reviewer, approver and outside auditor | repository maintainer | open |

## Limitations

- The epic tracks issues, not whether a capability reached main; a green branch is not such evidence.
- Stages marked blocked wait on DEC-4; stage 2 is useful under either answer.
