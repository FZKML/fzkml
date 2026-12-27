# Decision packet for the S01 issues

Status, 23 December 2026, `main` = `a45808f`: **a decision takes effect only when the maintainer
records it**, as was done for DEC-2 to DEC-4 and DEC-7 to DEC-9 in #234. The open rows below are
not decided or approved. They hold ten issues open: #9, #26, #32, #36, #44, #47, #50, #190, #192
and #220. Their code and tests are on `main`, except for the additions to #36 in #400.

**Open**

| # | Decision | Who | Holds open |
| --- | --- | --- | --- |
| 1 | DEC-1: ratify the pilot profile and its privacy label | maintainer | #190 |
| 2 | DEC-6: recipient operators | maintainer | #190 |
| 3 | DEC-5: key custody and setup owner | maintainer | #192 |
| 4 | DEC-10: name an independent reviewer | maintainer | #26, #32, #36, #44, #47, #50, and #107 |
| 5 | Promotion approver and utility threshold | maintainer | #220 |
| 7 | M0 norm cap | maintainer, with the DEC-10 reviewer | nothing today |
| 8 | Accept ADR-001 (language and proof backend) | maintainer | #9 |
| 9 | Context/State v3: names, relation, key epoch and activation | maintainer, after the DEC-10 review | #193, the released-round part of #220 |
| 10 | Correct one sentence of the protocol registry | maintainer | nothing; the record on `main` is wrong today |

**Decided on 23 December 2026, not asked again**

| Decision | Recorded |
| --- | --- |
| Reading of the reference criterion of #28 (section 6) | first reading; #28 is closed |
| #33, #34, #35, #45 and #48 | closed on their own checklists; their cryptography review stays with #107 |
| DEC-9: retention, correction and the data-rights owner | #234; the maintainer is the owner and runs the pilot, and no second approver is named |

**Short form of a reply.** Rows 1, 2, 3, 5, 8 and 10 can be answered in one comment on #234. Leave out
what you do not decide, and change any value.

> DEC-1: ratified for synthetic research use, digest `66be16a2…ea87`, label unchanged; not a security review.
> DEC-6: the profile's operator rule is adopted; no operators are named.
> DEC-5: … owns the research setups and the authority key, and receives incidents.
> #220: … approves promotions; MSE ≤ 0.05 stays the limit for `s03-paired-cell-linear` version 1.
> ADR-001: accepted for research use, with its setup limits.
> Registry: correct the registry, with the text in section 10.

## 1. DEC-1: pilot profile

**Question.** Is `protected-aggregation-v1-candidate` (`pilot-a1`) the ratified profile for the
research pilot, with the privacy label below?

**Exact subject.** `specs/profiles/pilot-a1.json`, SHA-256
`66be16a24a95a7ad3799d0f5e41dd0b429833663f63c36c346072f80149fea87`, with relation ID
`215c455bd9a1fa20c6873698a4edcbcc48fe747879bff5d158f026265a4dd83f`. Any edit to the file
changes the digest and needs a new decision.

**What it fixes.** Three training clients; three separate recipients; release needs two; at most
one colluding and one unavailable recipient; an honest-but-curious coordinator; a trusted
issuer; a trusted authority with a single writer and no rollback; one feature; fixed16 with
nearest-ties-to-even; one local step; full state.

**Privacy label proposed, in the file's own words.** DP: `unsupported`. Aggregate privacy:
"conditional on at most one colluding recipient and on what the clean aggregate itself reveals".

**Points to weigh**

- With three clients, any two of them learn the third's update from the clean aggregate, up to
  rounding and weights. The label is accurate, but it is weak.
- Two colluding recipients can reconstruct a client's value. The code cannot detect this.
- Ratifying is a scope decision. It is not a security review; that is decision 4.

**What is enforced, with tests on `main`**

| Refused before key lookup, proving or scheduling | Test |
| --- | --- |
| Four clients, two features, other rounding label, unknown profile digest | `aggregation::tests::profile_rejects_*` |
| A role key used twice, or a client key equal to a role key | `profile_rejects_recipient_key_equal_to_issuer_or_authority_key`, `contribution_rejects_client_key_equal_to_recipient_key` |
| Wrong profile, relation or key epoch in the context | `v2::profile_check_binds_v2_profile_relation_and_key_epoch` |
| Unregistered model or wrong initialization digest | `v2::unregistered_model_version_rejected_by_relation`, `v2::initialization_digest_mismatch_rejected_by_relation` |
| Wrong profile, before the key registry is even read | `envelope_profile_refused_before_registry_read` |
| Wrong profile in a run, before the round opens | `hello_profile_mismatch_refused_before_round_open` |

**Recommendation.** Ratify it for synthetic research use only, with the label unchanged.

**Record to post in #234**, if you agree:

> DEC-1: the pilot profile `specs/profiles/pilot-a1.json` with SHA-256 `66be16a2…ea87` is
> ratified for synthetic research use. DP stays unsupported. Aggregate privacy stays conditional
> as written in the file. This is not a security review.

## 2. DEC-6: recipient operators

The proposed rule is already in the profile: roles may share one host in a local synthetic
round, and no independence is claimed. A run with several institutions needs three distinct
operators, none of which operates a training client or the coordinator.
**Recommendation.** Adopt the rule now. Name operators only when a multi-institution run is
planned.

## 3. DEC-5: key custody and setup owner

Someone must own the Groth16 setup and the authority key. Whoever ran a local setup could forge
proofs, so today's keys support research evidence only.

These are two separate epochs, and rotating one does not advance the other:

| Epoch | Belongs to | Values | Test |
| --- | --- | --- | --- |
| Proof-parameter `key_epoch` | Groth16 parameters of one relation | v1: 1, 2; v2: from 3 | `registry_rejects_epoch_relation_mismatch`, `v2::v1_proof_rejected_under_v2_key_epoch` |
| Authority key epoch | the ledger's signing key | follows the ledger | `successive_authority_keys_have_distinct_epochs`, `authority_epoch_follows_the_ledger_not_the_previous_key_file` |

**Recommendation.** Name one owner for research setups now. Require a multi-party setup, or a
backend without a trusted setup, before any use beyond research.

**Decided part.** Retired authority keys follow DEC-9: they stay only in the setup that retired
them, and are destroyed once the rotation is confirmed and a ledger backup exists.

## 4. DEC-10: independent review

No reviewer is named. Under DEC-2 the maintainer reviews, which is not independent review.
Passing tests do not replace it. A reviewer needs these scopes:

| Issue | Question for the reviewer | Start at |
| --- | --- | --- |
| #26 | Is the M0 range ledger complete, and is the no-wrap threshold of 16382 sufficient? | `docs/LANGUAGE-IMPLEMENTATION.md`, `tests/test_m0_range_ledger.py` |
| #32 | Do the commitments hide and bind under the documented reuse rules? | `docs/PRIVATE-TRANSITION.md` |
| #36 | Is any relation under-constrained? | `docs/PRIVATE-TRANSITION-NEGATIVES.md` |
| #44 | Do proof, shares and commitments compose, so that the proved update is the delivered one? | `docs/PROTECTED-AGGREGATION.md`, `aggregation/crypto.rs` |
| #47 | Are the credential, linkability and observer statements correct? | `aggregation/roles.rs`, `specs/privacy/` |
| #50 | Does the scheme meet its theorem with one corrupt recipient? | `docs/PROTECTED-AGGREGATION.md` |
| #107, from #33 to #35 | Does the proof show the stated computation, and does the verifier refuse every malformed or mismatched input? | `private.rs`, `private_transition/` |
| #107, from #45 | Does the proof bind the full parent state and lineage? | `docs/OS-27-CONTEXT-STATE-V2.md` |
| #107, from #48 | Is the aggregate conserved over the accepted set? | `aggregation/durable.rs`, `aggregation/receipt.rs` |

The reviewer must not have written the code, and should record the commit reviewed, the findings
and a result for each question.

**Material prepared for the reviewer.** The last column says where it is until it merges.

| Material | Helps with | Where |
| --- | --- | --- |
| Pinned constraint digests, historical receipts and malformed keys and proofs | #44, #50, #107 | `main` (#441) |
| Compatibility matrix: 94 changed fields or versions with the boundary and code that refuses each | #44, #47, #107 | `main` (#442) |
| Whole-domain comparison of oracle and host, and circuit runs for every rounding a valid batch reaches | #26, #36, #107 | #443 |
| Negative cases for each relation; every constraint of relation C left out once | #36, #44 | #400 |
| Verifier without an operating system, compared with the current one | #107 | #409 |
| Review packet with nine questions | #107 | #411 |

This material was written by the same author as much of the code. It shows what was tested. It
does not answer the questions above.

## 5. Promotion approver and threshold (#220)

No approver is named. The only declared threshold for a measured model is the M0
preregistration's MSE ≤ 0.05 (`promotions/thresholds/s03-paired-cell-148.json`). The #148 candidate measured about 0.293, so it fails and stays
unpromoted. The threshold was fixed before that run and must not be changed to let the
candidate pass.
**Recommendation.** Name an approver. Keep 0.05 for this model, and leave the candidate
rejected. A threshold for a later model must be declared before its run starts.

## 6. Reading of the #28 criterion

The criterion says: "The exact centralized weighted aggregate matches the federated reference
for the declared roster." It has two readings:

- **Weighted mean of the clients' local updates, computed centrally.** This matches on all 261
  vectors.
- **One training step on the pooled data.** This differs by 1 on 35 of the 261 vectors, because
  each client rounds its own update.

**Decided by the maintainer on 2026-12-23:** the first reading. The second is a different function,
and the relation does not claim it.

## 7. M0 norm cap

The proposed two-feature M0 relation refuses an update with a squared norm above
`2*48^2 = 4608`. Each coordinate is already limited to 48 in magnitude, so the largest possible squared norm is
exactly 4608. For valid inputs the check never refuses anything.

| Option | Effect |
| --- | --- |
| A. Keep it and state that it is redundant | No change in meaning; a few unneeded constraints |
| B. Remove it | Same accepted set; the relation text changes, so it needs a new version |
| C. Choose a smaller cap | A different relation that refuses more; needs a reason, a new version and review |

**Recommendation.** A for now. Choose between B and C before anyone implements M0. The deployed
`fzknum-1.0.0` relation has no norm check and is not affected.

## 8. ADR-001 (#9)

`docs/ADR-001-RUST-PYTHON.md` records Rust for the protocol and proofs, Python for experiments
and reference math, and arkworks Groth16 over BN254 as the first backend. The code on `main`
follows it. #9 asks for this decision to be reviewed.
**Recommendation.** Record acceptance of the ADR for research use, with its setup limits.

## 9. Context/State v3

v2 does not bind the schema digest or the clients' snapshot commitments, and a round cannot name
a released round that it corrects. The candidate in #402 adds these fields. S02's independent
reference (#392) is on `main`, and the two agree on the same golden vectors. **Nothing is
activated.**

DEC-9 already settles that a correction adds a new record, and that the data-rights owner approves
it and never the person who asks. No second approver is named, so every correction stays refused.

| Question | Recommendation |
| --- | --- |
| Are the v3 fields, digest domains and names approved? | Yes, as a candidate for the review |
| How is a correction's disclosure counted? | As a full additional disclosure |
| Is the 248-bit context input enough (about 124 bits of collision resistance)? | Keep it, and ask the DEC-10 reviewer |
| When may v3 be activated? | After the review. It then needs a new profile version, key epoch 5, a ledger that checks the lineage, and a new genesis, together with policy 0.4.0 |
| May the runtime part be prepared before that, on a separate branch? | Your choice. It has not been started, because it needs your approval |

v2 evidence keeps its meaning and its verifier. A v2 ledger is not converted.

## 10. Registry correction

`specifications/protocol-v1.json` tells readers to verify v1 evidence "with the build at this
commit", which is `cb35906`. That commit has no `fzkml-verify` program and no receipt format, so it
cannot. `9449a75`, the last commit before v2, can: `scripts/check_historical_verifier.py` builds it
and gets the expected verdict in every case. Both commits hold the same relation file.

**Proposed `evidence_rule` text.** Only this value changes. The relation, digests, epochs and all
historical files stay as they are.

> Relation v1 evidence (Context/State v1, key epochs 1 and 2) is valid for v1 only; verify it with the build at 9449a7527dacb60d157516ce9979342a52ce51b7, the last commit before Context/State v2. The commit of this entry pins the relation file but has no fzkml-verify program or receipt format. The v2 build refuses it.

The registry file's SHA-256 then changes from `fb339df9…78cf94` to `9d8b4dbb…92330c`. Three files pin it:
`ci/publication-policy-round-v1.json`, `claims/traceability-v1.json` and
`docs/research/evidence-manifest.json`. The last one also pins the second, so both of its entries
change. With these edits `./scripts/validate-registry` passes.
**Recommendation.** Allow it: reply "correct the registry".
