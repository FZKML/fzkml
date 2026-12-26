# Complete observer-transcript accounting for pilot-a1, version 1 (FZK-R029, #57)

Machine-readable record: `specs/privacy/accounting-pilot-a1-v1.json`. Code:
`python/fzkml_math/pilot_accounting.py`. Tests: `tests/test_pilot_accounting.py`. Builds on
the observer table (#194, `observer-views-pilot-a1-v1.json`), the release-identity ledger
rows (`release-identity-v1.md`, #195 `aborted-reservation-v1.md`), the #55 mechanism and the
#56 entropy conditions. Reuses the durable `fzkml_transcript.ledger.ReferenceAccountant`
(#73, #124, #181) unchanged.

Evidence class: classification and accounting reference with implementation-conformance
tests. **Not integrated**: the runtime adds no noise and keeps no accountant, so no DP claim
holds for any pilot-a1 observer today. Independent review is pending.

## 1. Every observer view is classified

Each readable (observer, item) pair in the #194 table gets one of the four #57 classes,
twice:

* **today**, the runtime as the #194 table records it;
* **target**, the #55 mechanism integrated exactly as requested in #55: noise added once
  where S is reconstructed, and the clean S removed from the coordinator result, the
  `status` release block and the receipt. Nothing else changes.

`require_complete()` refuses a table with an unclassified readable view
(`unclassified-observation`) or a classification for a view that no longer exists
(`stale-classification`). The test runs it against the committed table and against edited
copies.

| Class | Today | Target |
| --- | --- | --- |
| Accounted release | 0 | 1 (public released model) |
| Post-processing | 6 | 9 |
| Computationally hidden | 6 | 6 |
| Explicitly unprotected | 13 | 9 |

The full 25-row table with reasons is in the JSON record (`classification`).
"Computationally hidden" carries only the trivial declared κ = 1 until #107 reviews the
commitments, shares and proofs. It is listed so the view is classified, not as a hiding
claim.

**Observers with no explicitly unprotected view.** This is necessary for a DP claim about
an observer, not sufficient.

| Observer | Today | Target |
| --- | --- | --- |
| public | no | yes, subject to finding A3 |
| client-j | no | yes |
| recipient-j | yes (hidden views only, κ = 1) | yes |
| operator | no | no (A2, A3) |
| coordinator | no | no (A1) |
| auditor | no | no (A1) |
| authority | no | no (central noise, #56) |

### Findings

* **A1. Shares reconstruct the clean sum.** The coordinator collects at least two
  aggregate shares, and the receipt carries the shares used. Threshold 2 means either
  holder can reconstruct S. Removing `weighted_sum` from the coordinator result and the
  receipt, as #55 requested, therefore leaves both unprotected. They stay unprotected
  unless the shares are sealed to the authority, or dropped from the receipt.
* **A2. Operator views depend on the data.** `status` submission states and rejection
  codes, and the event log, include rejections that can depend on private inputs. No
  mechanism covers them.
* **A3. Timing.** Phase seconds include proving and sampling times. The #55 sampler's loop
  length reveals the noise. Publication timing is public context only if the schedule
  does not depend on the data and the sampler runs in fixed time (#55 request to S01).
  Until then, the public observer's protection also fails on timing.
* **A4. Correction to the #194 table.** Its recipient-j aggregate-share row is labelled
  post-processing by its `permit-and-context` ledger row. The share itself is held under
  `held-shares-and-aggregate-share`, which `release_identity.ROW_CLASSES` classes as
  computationally hidden. This table uses the ledger class. The test pins this as the only
  difference from the #194 labels.

## 2. Charged accounting under the target design

**Rules (fixed cohort, no amplification).**
1. The cohort is the fixed public roster of three clients. There is no subsampling, so
   every reservation is charged the unamplified #55 bound Δ(b − a)/a, with Δ = 200 and
   δ = 0. `require_unamplified` refuses a contract that declares less
   (`amplification-claim-not-supported`). Any later subsampling-amplification claim is
   separate work with its own theorem.
2. A reservation is one mechanism application. It is charged before any output that
   depends on the noisy sum.
3. Aborted and skipped reservations keep their charge (#195). A retry is a new
   reservation and is charged again.
4. Identical redelivery of a stored output is post-processing and is not charged. A
   changed payload under a stored output ID is refused.
5. Budget exhaustion refuses the reservation, so no further protected release can happen.
6. An explicitly unprotected observation, such as an abort whose reason can depend on the
   clean sum, blocks further protected-release claims for that observer.
7. Recovery reopens the journal with its spent budget. The journal is never reinitialized
   and never reopened under a different budget or cohort.
8. The contract carries the #56 entropy policy. Withdrawing any entropy assumption makes
   the contract unavailable.

**Scenario.** The public observer, an ε cap of 1 per round, and a budget of two rounds:

| Step | Result |
| --- | --- |
| r1 reservation charged | recorded |
| r1 reservation metadata | recorded |
| r1 model released | recorded |
| r1 identical redelivery | recorded, not charged |
| r2 reservation charged | recorded |
| r2 aborted (operator-cancel) | recorded; charge kept |
| r2 no-release successor | recorded |
| r3 retry reservation | **refused: privacy composition budget exhausted** |

The spent budget is 2 × 6520/6521. That is the rational upper bound of 2 × 200 · ln(b/a),
with a = 65210 and b = 2¹⁶, and it does not exceed 2.

Each rule has a test:
* replaying the same event charges nothing;
* reusing an application under a new event is refused;
* a reopened journal keeps its spend and refuses r3;
* re-creating the journal over a spent one fails;
* reopening under a five-round budget is refused as a policy mismatch;
* a model without its charged parent is refused;
* a private-reason abort blocks the next reservation;
* a withdrawn entropy assumption blocks the contract.

## Requests

* **S03 (runtime):**
  * seal aggregate shares to the authority, or otherwise keep two of them away from the
    coordinator (A1);
  * drop the shares from the receipt, or state that the auditor sees the coordinator view
    (A1);
  * keep data-dependent rejection codes out of the operator view, or record that the
    operator is unprotected (A2);
  * run one accountant per declared observer, charged at reservation (rules 2–7), and
    write its root into the certificate (`release-identity-v1` rule 7).
* **S01:** the fixed-time sampler already requested in #55 (A3).
* **Open decision (not made here):** whether the operator and auditor are meant to be
  protected observers at all, or are declared coordinator-view observers (DEC-9, DEC-10).

Decision packet: `docs/DP-DECISION-PACKET.md`. Claims not supported: `unsupported-claims-v1.md`.
A joined reference with one journal per observer: `python/fzkml_math/pilot_release_plan.py`.

## Limitations

* Not integrated. There is no runtime accountant, noise or root in the certificate.
* Declared views of honest processes on one host (#194 assumptions). A compromised
  process is not modelled.
* Basic composition only. There is no tighter composition, no amplification, and no
  accounting across observers or for collusion between observers.
* Computational hiding is the trivial κ = 1 until #107.
* The scenario is synthetic: payload digests stand in for real outputs.
