# Issue-closure ledger

Generated from `governance/closure-ledger-v1.json` by `scripts/check_closure_ledger.py --write`.
Assessed at main `4d7fb55ca82ac1a9bb759664344aa2558548bf4a` on 2026-12-23. 118 open issues.

- The ledger is a work record. It closes no issue, changes no acceptance criterion and is not a review.
- Criteria text is copied from each issue. Issues without a checklist are summarized from their outcome and tests. Conditions outside the checklist start with "Also required".
- branch-only covers open pull requests and old branches. history lists the pull requests that the text or comments of an issue name; a mention is not proof that the pull request implements it.
- Rows of S01, S02, S03 and S05 include corrections that those sessions sent on 23 December 2026. An owner check is not an independent review.
- Hosted runs show conformance on synthetic inputs. They do not establish security, privacy or an independent review.

| Issue state | Issues |
| --- | ---: |
| ready-for-closure | 0 |
| ready-for-implementation | 3 |
| needs-integration | 39 |
| awaiting-maintainer | 37 |
| awaiting-independent-review | 34 |
| awaiting-external-research | 5 |

| Criterion state | Criteria |
| --- | ---: |
| verified-on-main | 234 |
| on-main-unverified | 2 |
| branch-only | 116 |
| missing | 10 |
| awaiting-maintainer | 60 |
| awaiting-independent-review | 55 |
| awaiting-external-resources | 6 |

## Pull requests that merged into a session branch only

The ledger lists for each issue the pull requests that its text or comments name, by outcome. Those below never merged into main themselves.

| Where the files are now | Pull requests |
| --- | ---: |
| on-main | 30 |
| in-open-pull-request | 3 |
| partly-on-old-branch-only | 37 |

Files on an old branch only are listed by branch, with a proposed decision, in `docs/BRANCH-INVENTORY.md`.

## Next action for each issue

| Issue | Owner | State | Criteria met | Next action |
| --- | --- | --- | --- | --- |
| #5 [GOV-05] Define maintainers, project decisions, and review responsibilities | S04 | awaiting-maintainer | 5 of 7 | Maintainer: confirm that you accept the responsibilities in MAINTAINERS.md and that the conduct contact works, as a comment here. |
| #6 [GOV-06] Establish private vulnerability reporting and disclosure handling | S04 | awaiting-maintainer | 3 of 5 | Maintainer: send one harmless private report through the form, confirm that you received it, and record only that outcome. |
| #9 [LANG-01] Record the Rust/Python architecture and proof-backend decision | S01 | awaiting-maintainer | 3 of 5 | Maintainer: accept docs/ADR-001-RUST-PYTHON.md, or say what must change. |
| #10 [CI-01] Bootstrap a locked Rust/Python development and CI toolchain | S04 | needs-integration | 1 of 3 | Merge #413, then the maintainer decides whether merged version updates count as reviewed changes. |
| #11 [CI-13] Harden public-fork workflows and privilege boundaries | S04 | awaiting-maintainer | 3 of 4 | Maintainer: read back the 'publication' and GPU environment settings (reviewers and allowed branches) and record them here. |
| #12 [FZK-R001] Extract and populate the scientific claim register from the book | S04 | needs-integration | 3 of 4 | Merge #411, then the maintainer confirms the 23 claims in claims/first-release-v1.json as the first-release set. |
| #13 [FZK-R002] Specify one deployment, threat model and reactive functionality | S04 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent reviewer for the threat model, or record that this specification closes without one. |
| #17 [CI-06] Generate readable CI summaries and versioned research reports | S04 | needs-integration | 4 of 5 | Merge #416, then the maintainer approves the publication policy so that the v0.1 report can be published. |
| #19 [FZK-R004] Preregister the matched baseline and outcome experiment design | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent learning-validity reviewer and have the review recorded in #414 and #418; the merge follows. |
| #20 [FZK-R005] Create authorized synthetic and public-data fixture policies | S02 | awaiting-independent-review | 3 of 4 | Maintainer: name a reviewer for the fixture provenance policy in specs/m0/fixtures-v0.1.md. |
| #21 [FZK-R006] Define the model and assurance capability registry | S04 | needs-integration | 2 of 3 | Merge #411, which corrects the readiness row for this issue, then close. |
| #22 [FZK-R007] Register primary-source replications and their scope | S04 | needs-integration | 2 of 3 | Merge #411, then a person with access to the discrete-Gaussian paper fills that card's population counts or records them as unobtainable. |
| #23 [FZK-R008] Specify the first instantiation security argument and open obligations | S04 | needs-integration | 3 of 5 | Merge #411, then the maintainer names the independent reviewer of the obligation ledger. |
| #24 [GOV-07] Publish the security and assurance statement | S04 | needs-integration | 3 of 7 | Merge #411, then the maintainer records a disposition of docs/assurance.md 1.1.0 by someone other than its author. |
| #25 [GOV-10] Define the release and evidence-publication policy | S04 | needs-integration | 1 of 7 | Merge #408 and #416, then the maintainer approves the publication policy. |
| #26 [FZK-R009] Specify integer, fixed-point and field semantics | S01 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent arithmetic reviewer for specs/NUMERIC-CONTRACT.md and the range ledger merged in #384. |
| #30 [LANG-04] Package a thin Python binding with PyO3 and maturin | S01 | needs-integration | 3 of 4 | Merge #405, which tests that a Rust panic is contained; S01 then records the criteria. |
| #31 [LANG-05] Integrate a Python/PyTorch experiment adapter with explicit numeric semantics | S01 | needs-integration | 4 of 5 | Merge #405, which adds the pilot workload adapter; S01 then records the criteria. |
| #32 [FZK-R012] Specify hiding commitments and canonical public statements | S01 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent cryptography reviewer for the commitment and statement encoding. |
| #33 [FZK-R013] Prove and verify a tiny complete local training transition | S01 | awaiting-maintainer | 4 of 5 | Maintainer: either close this on its own criteria and leave the review to #107, or name the independent reviewer. |
| #34 [FZK-R011] Audit proof-backend conformance against the independent arithmetic contract | S01 | awaiting-maintainer | 3 of 4 | Maintainer: either close this on its own criteria and leave the review to #107, or name the independent reviewer. |
| #35 [FZK-R014] Harden public-input, verifier-key and proof parsing boundaries | S01 | awaiting-maintainer | 4 of 5 | Maintainer: either close this on its own criteria and leave the review to #107, or name the independent reviewer. |
| #36 [FZK-R015] Build the underconstraint and wrong-function adversarial corpus | S01 | needs-integration | 2 of 4 | Merge #400, which adds the three missing negative cases; the independent review (DEC-10) follows. |
| #38 [CI-03] Add a bounded scheduled CPU research lane | S04 | needs-integration | 3 of 5 | Merge #406, then link one scheduled run on main that retains the journal. |
| #39 [CI-07] Enable dependency maintenance, code scanning and license inventory | S04 | awaiting-maintainer | 1 of 4 | Maintainer: turn Dependabot alerts on again in the repository settings, or record why they are off. |
| #40 [CI-08] Add an explicitly authorized optional GPU research workflow | S04 | awaiting-maintainer | 3 of 4 | Maintainer: decide whether to authorize a GPU provider and a budget, or defer this issue in writing. |
| #41 [CI-09] Publish and verify release provenance and evidence bundles | S04 | needs-integration | 2 of 4 | Merge #408, then the maintainer approves the publication policy and creates the first tag. |
| #42 [CI-11] Define fair benchmark comparisons and regression policies | S04 | needs-integration | 2 of 4 | Merge #416; the maintainer then decides what quality and total time mean for a tiny proof, so that two rows can be compared. |
| #43 [CI-12] Add clean-environment reproduction and evidence retention policy | S04 | needs-integration | 1 of 4 | Merge #416; the tagged report then waits for #17 and #41, and the maintainer decides whether to record a timing distribution. |
| #44 [FZK-R016] Bind the proved contribution to the delivered protected payload | S01 | awaiting-independent-review | 2 of 3 | Maintainer: name an independent protocol reviewer for the contribution binding, including #343. |
| #45 [FZK-R017] Bind model, optimizer and local state lineage | S01 | awaiting-maintainer | 3 of 4 | Maintainer: either close this on its own criteria and leave the review to #107, or name the independent reviewer. |
| #46 [FZK-R018] Complete a minimal protected aggregation vertical slice | S03 | awaiting-independent-review | 3 of 5 | Maintainer: merge #419, then name an independent protocol reviewer for the multi-process round. |
| #47 [FZK-R020] Implement admission, duplicate prevention and identity semantics | S01 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent protocol reviewer for admission and duplicate prevention. |
| #48 [FZK-R021] Verify accepted roster, weights and aggregate conservation | S01 | awaiting-maintainer | 3 of 4 | Maintainer: either close this on its own criteria and leave the review to #107, or name the independent reviewer. |
| #49 [FZK-R022] Make retries, dropout and recovery release-idempotent | S03 | ready-for-implementation | 2 of 3 | S01 and S02: define the final accounting record for a round that fails after its reservation; S03 then writes it. #407 can merge before that. |
| #50 [FZK-R019] Extend secure aggregation to the declared malicious and dropout model | S01 | awaiting-independent-review | 2 of 4 | S01: state in writing whether a malicious coordinator is in scope for the pilot; the present protocol does not cover one. |
| #51 [FZK-R023] Establish connected certified histories and non-equivocation assumptions | S03 | awaiting-independent-review | 3 of 4 | Maintainer: merge #410 and name an external cryptography reviewer for docs/OS-29-RECEIPT-CHAIN.md. |
| #52 [FZK-R024] Audit witness, logs and computing-role visibility | S02 | needs-integration | 0 of 5 | Maintainer: merge #419, then decide whether the console and receipt may show the weighted sum. |
| #53 [FZK-R025] Demonstrate valid-but-harmful updates and robustness limits | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #415; the merge follows. S01 confirms the three new relations first. |
| #54 [FZK-R026] Derive sensitivity for the exact released function | S02 | needs-integration | 2 of 4 | S02: finish #385, then ask for the independent review of the sensitivity bound. |
| #55 [FZK-R027] Implement one theorem-matched finite-arithmetic DP mechanism | S02 | needs-integration | 2 of 4 | Maintainer: merge #421 and name an independent reviewer. The pilot adds no output noise (decided 2026-12-23), so the sampler does not block it. |
| #56 [FZK-R028] Model honest entropy, noise thresholds and selective abort | S02 | awaiting-independent-review | 2 of 4 | Maintainer: merge #421 and name an independent reviewer for the entropy assumptions. |
| #57 [FZK-R029] Account for the complete observer transcript | S02 | needs-integration | 1 of 6 | Maintainer: merge #421 and decide whether operator and auditor are protected observers; S03 then adds the receipt field. |
| #58 [FZK-R030] Reproduce correlated-release and coalition covariance geometry | S02 | awaiting-independent-review | 4 of 5 | Maintainer: name an independent mathematical reviewer; S02 knows of no remaining implementation gap. |
| #59 [FZK-R031] Model completion-aware sampling and learned-population bias | S02 | needs-integration | 2 of 3 | Maintainer: review and merge #390. |
| #60 [FZK-R032] Verify compression, error feedback and dense-update bounds | S02 | needs-integration | 0 of 4 | Maintainer: review and merge #387. |
| #61 [FZK-R033] Implement statistically valid empirical privacy audits | S02 | needs-integration | 0 of 4 | Maintainer: merge #387, then decide who may register a real audit; the current runs are synthetic. |
| #62 [FZK-R034] Implement private evaluation and conditional fairness certificates | S02 | needs-integration | 0 of 4 | Maintainer: merge #387, which has the epsilon, alpha, beta and threshold fields; an external review follows. |
| #63 [FZK-R035] Profile the complete time and resource path | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #423 and #424; the merge follows. |
| #64 [FZK-R036] Compare proof backends on the same adequate relation | S05 | awaiting-maintainer | 0 of 5 | Maintainer: decide whether an isolated crate with its own Cargo lock is accepted (#425, stacked on #423); cryptography and provenance review follow. |
| #65 [FZK-R037] Optimize tensor, lookup and accelerator kernels with semantic checks | S05 | awaiting-maintainer | 1 of 6 | Maintainer: take the same Cargo lock decision as for #64. The kernels run on CPU only; GPU use stays unauthorized (#40). |
| #76 [FZK-R038] Compare streaming, recomputation and external-memory proving | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #423 and #424; the merge follows. |
| #77 [FZK-R039] Stress bounded verification queues and accepted-state concurrency | S03 | ready-for-implementation | 1 of 3 | S01: register two refusal codes; S03 then connects the bounded queue to the live authority, which has no connection limit today. |
| #78 [FZK-R040] Compose recursive or aggregated certificates without losing state meaning | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #429; the merge follows, after #423, #425 and #428. |
| #79 [FZK-R041] Separate transport hierarchy from privacy cohorts | S05 | awaiting-maintainer | 3 of 5 | Maintainer, with S01: decide whether the protocol gets a 12-client profile. It is fixed at three clients, so no real hierarchical transport can run. |
| #80 [FZK-R042] Track certified progress in asynchronous and speculative execution | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent learning-validity reviewer and have the review recorded in #396; the merge follows; #276 then closes as superseded. |
| #81 [FZK-R043] Benchmark collaborative proving with protected distributed witnesses | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #428; the merge follows, after #423 and #425. |
| #82 [FZK-R044] Compare HE, MPC and attested execution for one matched workload | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent privacy reviewer and have the review recorded in #426; the merge follows. An attested arm needs enclave hardware and is not run. |
| #83 [FZK-R045] Audit post-quantum claims across the complete stack | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #430; the merge follows. |
| #84 [FZK-R046] Evaluate capacity, recovery and distinct scale axes | S05 | awaiting-maintainer | 2 of 3 | Maintainer: confirm the source edition for the numeric examples; the service measurements are in docs/QUEUE-RECOVERY-84.md. |
| #85 [FZK-R047] Validate numerical refinement, optimizer assumptions and error budgets | S05 | awaiting-independent-review | 1 of 4 | Maintainer: name an independent learning-validity reviewer and have the review recorded in #423 and #427; the merge follows. |
| #86 [FZK-R048] Implement proof-carrying frozen-feature ridge statistics and solver certificates | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent cryptography reviewer for the merged ridge reference; the owner reports its criteria met. |
| #87 [FZK-R049] Implement fixed-factor private adapter aggregation | S05 | awaiting-external-research | 2 of 4 | Maintainer: approve a licensed small backbone to measure, or decide that the synthetic one is enough; cryptography review follows. |
| #88 [FZK-R050] Specify heterogeneous adapter eligibility and hidden-state sensitivity | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent privacy reviewer for the sensitivity treatment; the owner reports the criteria met as a reference. |
| #89 [FZK-R051] Compile one robust aggregate under the declared privacy boundary | S05 | awaiting-independent-review | 2 of 4 | Maintainer: name an independent cryptography reviewer and have the review recorded in #415; the merge follows. |
| #90 [FZK-R052] Add tiny neural classifier reference and proof workloads | S05 | awaiting-maintainer | 0 of 4 | Maintainer: choose one licensed public dataset for the utility comparison; cryptography review of #415 follows. |
| #91 [FZK-R053] Evaluate a small language-model adaptation and private-retrieval path | S05 | awaiting-external-research | 2 of 4 | Maintainer: approve one licensed small transformer checkpoint and a machine to run it on. |
| #92 [FZK-R054] Specify preference, distillation and synthetic-data release experiments | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent privacy reviewer and have the review recorded in #415; the merge follows. |
| #93 [FZK-R055] Design self-supervised and multimodal correspondence experiments | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent learning-validity reviewer and have the review recorded in #415; the merge follows. |
| #94 [FZK-R056] Define graph and recommendation privacy and proof fixtures | S05 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent privacy reviewer and have the review recorded in #415; the merge follows. |
| #95 [FZK-R057] Evaluate time-series and edge learning under uneven resources | S05 | awaiting-external-research | 2 of 3 | Maintainer: provide two physical edge devices with different resources and allow their use. |
| #96 [FZK-R058] Bound feasibility claims for diffusion, world models and interactive agents | S05 | awaiting-independent-review | 0 of 4 | Maintainer: name an independent learning-validity reviewer and have the review recorded in #426; the merge follows. |
| #97 [FZK-R059] Version big-data snapshots and preprocessing lineage | S02 | awaiting-independent-review | 3 of 5 | Maintainer: name the authority for the trusted data inventory. Proof overhead is unmeasured, because no proof covers preprocessing. |
| #98 [FZK-R060] Implement private-join and entity-contribution bounds | S02 | awaiting-independent-review | 3 of 4 | Maintainer: name an independent reviewer for the private-join bounds. |
| #100 [FZK-R062] Measure compact summaries, cached witnesses and amortization | S02 | needs-integration | 1 of 3 | Merge #422, which measures the three criteria; S02 then checks them on main. Proof amortization stays open. |
| #101 [FZK-R063] Verify retained-set deletion and model removal transitions | S02 | needs-integration | 2 of 4 | Maintainer: merge #422 and name an external reviewer; S03 then adds the client deletion command for the decided purge rule. |
| #102 [FZK-R064] Reproduce private contribution valuation and reward limitations | S02 | needs-integration | 2 of 4 | Merge #422, which states reward recipients, credentials and payment visibility (criterion 2); an external review follows. |
| #103 [FZK-R065] Separate learning gains from count, diversity and label quality | S05 | awaiting-maintainer | 1 of 4 | Maintainer, with S01: decide whether a protected mode without proofs should exist; that arm of the criterion cannot run today. |
| #104 [FZK-R066] Prepare sector-specific replication manifests and one runnable pilot | S05 | awaiting-independent-review | 3 of 4 | Maintainer: record the rights and domain review that #286 left open; the owner reports the three criteria met. |
| #105 [FZK-R067] Test whether stronger privacy and verification actually unlock data | S05 | awaiting-external-research | 2 of 5 | Maintainer: decide whether the study with consenting participants may start. It needs an institution roster, ethics or legal authorization and a design reviewer; no launch is authorized. |
| #106 [FZK-R068] Benchmark certified time to quality on heterogeneous hardware | S05 | awaiting-external-research | 0 of 3 | Maintainer: provide two physically different machines and allow their use; S05 then runs #418 on them. |
| #107 [FZK-R069] Obtain independent review for the concrete security and arithmetic claims | S04 | awaiting-independent-review | 1 of 4 | Maintainer: name one independent cryptography reviewer for packet v4 in #411, and confirm main 4d7fb55 as the commit to review. |
| #108 [FZK-R070] Publish a claim-linked evidence report back to the book | S04 | awaiting-independent-review | 1 of 3 | Wait for the independent review in #107 and the experiment results of the research issues; none of the 23 claims has a scientific run. |
| #109 [CI-14] Create a versioned numerical-golden-vector generator | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #110 [CI-15] Add proof authenticity and fake-receipt fail-closed gate | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #111 [CI-16] Add protocol fault-injection and deterministic replay CI | S04 | needs-integration | 0 of 5 | Merge #399, then link the hosted run on main and ask for the review disposition. |
| #112 [CI-17] Add state-machine model checking and concurrency stress | S04 | needs-integration | 0 of 5 | Merge #399, then link the hosted run on main and ask for the review disposition. |
| #113 [CI-18] Create the transcript-disclosure regression harness | S04 | needs-integration | 3 of 5 | Merge #419, which makes the harness detect a private value that a role prints and classifies every run file. |
| #114 [CI-19] Add theorem-bound DP parameter verification | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #115 [CI-20] Build a scientific experiment-matrix planner and quota gate | S04 | needs-integration | 0 of 5 | Merge #399, then link the hosted run on main and ask for the review disposition. |
| #116 [CI-21] Add counterexample-first benchmark validity tests | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #117 [CI-22] Implement big-data snapshot and streaming lineage CI | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #118 [CI-23] Add dataset/model provenance and leakage release gates | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #119 [CI-24] Create matched model-outcome experiments with subgroup results | S05 | needs-integration | 0 of 5 | Merge #414 and #418; S04 then updates src/fzkml_ci/evidence_gates.py to use the matched protected arm, and the review against the prerequisites is recorded. |
| #120 [CI-25] Publish book-claim coverage and evidence portal | S04 | awaiting-maintainer | 4 of 5 | Maintainer: check the prerequisite comparison posted on the issue and reply there that it is reviewed, with any exception. |
| #149 Report which research CI gates have actually reached the default branch | S04 | needs-integration | 2 of 3 | Merge #399, which adds the CI-16 to CI-20 rows, then record one observation of main and close. |
| #190 [OS-01] Ratify the pilot profile protected-aggregation-v1-candidate and reject mismatched fixtures before scheduling | S01 | awaiting-maintainer | 1 of 2 | Maintainer: record DEC-1, which ratifies the pilot profile or names the change it needs. |
| #192 [OS-03] Persist proving and verifying parameters and resolve keys by relation and epoch | S01 | awaiting-maintainer | 2 of 3 | Maintainer: record DEC-5, which names who holds the keys and runs the setup. |
| #193 [OS-05] Bind snapshot, preprocessing and consent-policy digests into the pilot-a1 round state and receipt | S02 | needs-integration | 0 of 3 | Maintainer: decide whether to activate the v3 candidate in #402, after #392 is merged. |
| #195 [OS-07] Define how a protected-round ledger continues after an aborted disclosure reservation | S03 | needs-integration | 0 of 2 | Maintainer: merge #393 and decide whether the pilot adopts rule D and who may order a skip. |
| #196 [OS-08] Write the pilot data policy v0.1: consent-policy document, retention, deletion and correction of run artifacts | S02 | needs-integration | 2 of 4 | Merge #420 and #432. S02 then activates consent policy 0.4.0 with the named data-rights owner. |
| #197 [OS-09] Land the Session 02 privacy and data references on main from pinned revisions | S02 | awaiting-maintainer | 2 of 3 | Maintainer: accept the row of codex/s01/117-s02-lineage in the decision table on #240; nothing else is open here. |
| #204 [OS-16] Operator runbook and read-only run inspection, validated by a second operator | S03 | awaiting-maintainer | 1 of 2 | Maintainer: name a second operator to follow the runbook (DEC-10). |
| #208 [OS-20] Triage the six red Dependabot PRs and document the dependency-update procedure | S04 | awaiting-maintainer | 2 of 3 | Maintainer: decide #389 (defer ed25519-dalek 3.0.0); #371 then closes with that reason. |
| #213 [OS-25] Define the pilot-readiness review that gates multi-institution trials and scale claims | S04 | awaiting-maintainer | 2 of 3 | Maintainer: name the pilot's participants, reviewer, incident owner and recipient operators (DEC-5, DEC-6, DEC-10). |
| #217 [OS-29] Run two connected multi-process rounds and reject a broken chain | S03 | awaiting-independent-review | 2 of 4 | Maintainer: name a reviewer outside the implementing sessions, and accept one signed manifest per round in place of a rounds field. |
| #218 [OS-31] Add the multi-process round to the scheduled CPU lane and the gate inventory | S04 | awaiting-maintainer | 2 of 3 | Maintainer: accept the local seeded-defect run as the negative evidence, or authorize one hosted run of a seeded branch. |
| #219 [OS-32] Write a digest-bound publication policy for accepted-round evidence | S04 | awaiting-maintainer | 2 of 4 | Maintainer: decide whether model, denominator, accountant_root and timing stay unpublished, and name an approver who did not write the exporter (DEC-10). |
| #220 [OS-33] Bind model version, optimizer and initialization identifiers into the round and define promotion | S01 | awaiting-maintainer | 2 of 3 | Maintainer: name the person who may approve a model promotion. |
| #221 [OS-34] Auditor walkthrough: verify one round receipt and one export bundle from documentation only | S04 | awaiting-maintainer | 2 of 3 | Maintainer: name a person outside the project to follow docs/AUDITOR-GUIDE-PILOT-A1.md on a clean machine. |
| #234 Operating-system delivery coordination epic (OS-26) | S04 | awaiting-maintainer | 1 of 3 | Maintainer: answer DEC-1, DEC-5, DEC-6 and DEC-10 in one comment here. |
| #237 OS-36 · Document pilot incident routing and severity | S03 | awaiting-maintainer | 1 of 3 | Maintainer: record DEC-5, which names the incident owner and contact; #404 adds a one-command exercise. |
| #240 [OS-21 follow-up] Re-pin the branch inventory to current main and record a maintainer decision per branch | S04 | needs-integration | 1 of 3 | Merge #403, then the maintainer accepts or changes each row's recommendation in one comment. |
| #241 [OS-24 follow-up] Run export-evidence on a real accepted round once the receipt, verifier, observer table and policy exist | S04 | needs-integration | 2 of 4 | Merge #395, then #219 needs an approver before the export can record an approval. |
| #243 [OS-10..17 follow-up] Replace fzkml-run stand-ins for OS-01, OS-03 and OS-28 and move run-level rejection codes to the registry | S03 | needs-integration | 3 of 4 | Maintainer: merge #394 and #398, after S01 has reviewed the new key kind. |
| #259 [S03 follow-up] Client retry cache, recipient forget after release, and a fault point inside reserve | S03 | needs-integration | 2 of 3 | Merge #432, which adds the client command that deletes a finished round's retry files. |
| #346 [S03 follow-up] Retired authority keys: same-second rotation overwrites, non-atomic key write, copies in derived setups | S03 | ready-for-implementation | 5 of 6 | S03: stop next-round from copying retired authority keys (decided 2026-12-23). Then test that a new setup holds none. |
| #391 Portable no_std verifier crate: interface and dependency rules | unassigned | awaiting-maintainer | 0 of 4 | Maintainer: accept the proposed crate interface and name an owner; #409 is a draft that waits for both. |

## Criteria that are not met yet

- **#5**, awaiting-maintainer: Named maintainers agree to their documented responsibilities and actual contact routes are available. The responsibilities are written down; the maintainer's confirmation that the contact routes work is not recorded.
- **#5**, awaiting-maintainer: CODE_OF_CONDUCT.md identifies an actual monitored enforcement route. A route is named; whether it is monitored needs the maintainer's confirmation.
- **#6**, awaiting-maintainer: Maintainers confirm that they can receive and manage a private report without exposing its contents publicly. SECURITY.md says that the receipt and access test is still pending.
- **#6**, awaiting-maintainer: Responsibilities and response expectations match actual maintainer capacity; no invented contact address or unsupported service promise is published. No turnaround is promised; the maintainer has not confirmed the stated responsibilities against actual capacity.
- **#9**, on-main-unverified: A future zkVM/Noir/Circom adapter can implement the same versioned relation without changing its meaning. The relation is specified apart from the backend. No second backend has tested that.
- **#9**, awaiting-maintainer: Also required: acceptance of the ADR. The ADR is still proposed.
- **#10**, branch-only: Rust formatting/Clippy and Python formatting, lint and configured type checks run on applicable source. On main, ruff and mypy cover a file list, not every Python file. #413 covers all tracked files.
- **#10**, awaiting-maintainer: CI fails on unexpected lockfile changes or unsupported toolchain versions; version upgrades occur through reviewed changes. Toolchain and lockfile drift fail CI. No review is recorded on version updates, and no approval is required.
- **#11**, awaiting-maintainer: Protected environments/ref policies are configured and verified; listing multiple CODEOWNERS is not treated as enforcing two distinct approvals. The environments endpoint is not readable from this session, so their protection is not verified.
- **#12**, branch-only: Every chapter and exercise has a planned work mapping and an explicit extraction status; all first-release claims have stable IDs, complete statements and assumptions. Remaining claims are visibly pending extraction rather than silently covered. The chapter and exercise mapping is on main. The first-release claim set is proposed in #411 and needs the maintainer's confirmation.
- **#13**, awaiting-independent-review: The issue's review tier includes EXTERNAL_REVIEW. No independent protocol review is recorded; the issue's last comment keeps it open for one.
- **#17**, branch-only: The v0.1 report covers the tiny proof, native/circuit conformance, negative cases, costs and limitations; later research issues can remain explicitly not run. R070 performs the broader scientific synthesis against the manuscript. The report has no cost figures for the tiny proof on main; #416 adds them. No v0.1 report is published.
- **#19**, branch-only: Control algorithm, initialization, splits, numerical semantics, privacy unit, release policy and resource budget when isolating proof overhead. #418.
- **#19**, branch-only: Specify repeated seeds, paired comparisons, uncertainty, missing runs and a useful-quality threshold before benchmarking. #418 has ten seeds with censoring rules; the threshold is on main.
- **#19**, branch-only: Include sample count, source diversity and expert-label quality as separate experimental factors. #414.
- **#19**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No learning-validity review is recorded, and nobody is appointed (DEC-10).
- **#20**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#21**, branch-only: Messages distinguish full state from delta and bind the declared initialization and model version. State v2 binds the value kind, model version and initialization, with refusal tests. The readiness table on main still lists this as remaining.
- **#22**, branch-only: Population sizes distinguish source sites, training clients, held-out sites, virtual clients and physical concurrent participants. #411 defines each population kind. The discrete-gaussian-2021 card has no counts, because only the abstract was read.
- **#23**, branch-only: Every unproved composition step is an explicit open obligation routed to external review. Two unproved steps, adaptive queries and refresh, have no ledger entry on main; #411 adds them.
- **#23**, awaiting-independent-review: M0 closes on the scoped standalone-proof argument and obligation ledger; aggregation and DP composition are extended as those features are implemented. This issue does not require a completed argument for every later research branch. The issue lets M0 close only after review; no independent review is recorded.
- **#24**, branch-only: docs/assurance.md states relevant adversaries, trust assumptions, permitted leakage, and the exact versions to which its claims apply. docs/assurance.md on main has no adversary, trust and leakage statement per profile; #411 adds it with specification digests.
- **#24**, branch-only: The statement links to the implemented protocol threat model when available and marks missing specifications explicitly. #411 lists the missing specifications.
- **#24**, branch-only: Each major claimed guarantee links to an evidence-registry entry with its evidence type and scope. #411 gives each assertion an evidence type.
- **#24**, awaiting-independent-review: Review and audit records include dates, versions, and inspectable artifacts; absent external audits are not implied to exist. No review or audit exists, and the page says so; the readiness table asks for an independently recorded disposition.
- **#25**, branch-only: RELEASING.md defines versioning, release authority, required sign-offs, supported versions, and changelog expectations. Supported versions are missing from RELEASING.md on main; #408 adds them.
- **#25**, branch-only: Each release manifest identifies the exact source commit, dependency state, build environment, test outcomes, and benchmark artifact locations. The manifest on main has no test outcomes; #408 adds them in manifest version 4.
- **#25**, branch-only: Release packages contain the licenses and notices applicable to their actual contents. The Rust standard library notices are missing on main; #408 adds them.
- **#25**, branch-only: Published reports include negative results, failed hypotheses, uncertainty, and known limitations alongside successful outcomes. Reports show failures and limitations but no uncertainty line; #416 adds it.
- **#25**, awaiting-maintainer: A pre-publication review checks reports and artifacts for private data, restricted assets, identifiers, and other material outside the approved publication scope. The preflight refuses to publish while the policy has no human approval.
- **#25**, branch-only: The release checklist consumes the reproducibility and CI evidence defined elsewhere in the project backlog without claiming that those checks replace protocol review or audit. The checklist does not yet consume the staged release evidence; #408 adds that step.
- **#26**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#30**, branch-only: Malformed or oversized Python inputs fail safely without panics crossing the FFI boundary or uncontrolled allocations. Input limits are tested on main. The panic test is in #405.
- **#31**, branch-only: Also required: the OS-04 checklist that a comment added on 7 December. #405 has the adapter and its three named negative cases. The checklist says that it changes no acceptance criterion.
- **#32**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#33**, awaiting-maintainer: Also required: decide where the independent review is recorded. The checklist does not ask for a review; earlier comments do. The maintainer can close on the checklist and leave the review to #107.
- **#34**, awaiting-maintainer: Also required: decide where the independent review is recorded. The checklist does not ask for a review; earlier comments do. The maintainer can close on the checklist and leave the review to #107.
- **#35**, awaiting-maintainer: Also required: decide where the independent review is recorded. The checklist does not ask for a review; earlier comments do. The maintainer can close on the checklist and leave the review to #107.
- **#36**, branch-only: Each required relation has a targeted negative case and a reference-function comparison. Three required relations have no targeted negative on main; #400 adds them.
- **#36**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#38**, branch-only: A failing fuzz seed or scenario emits a bounded reproducer that runs locally. The round lane does not retain a reproducer on main; #406 uploads and verifies one.
- **#38**, branch-only: Create an initial run manifest, persist completed measurements incrementally, and reconcile canceled, timed-out or runner-lost jobs from workflow metadata. An always-running upload step is an attempt, not a guarantee of artifact survival. The round lane does not retain its initial journal on main; #406 uploads it. The reconcile workflow is on main.
- **#39**, awaiting-maintainer: Security settings are checked explicitly rather than inferred from repository visibility. Read on 2026-12-23: secret scanning and push protection are on; Dependabot alerts are off, although they were on when read on 24 November.
- **#39**, awaiting-maintainer: A sample dependency update triggers the required CPU lane and requires review of protocol/numerical changes. #386 is merged and ran the required CPU lane; no review of its cryptographic effect is recorded.
- **#39**, branch-only: Dependency inventory includes transitive packages and records unresolved or incompatible license findings. One package licence is unresolved in the inventory on main; #413 resolves it.
- **#40**, awaiting-maintainer: Each dispatched run has a fixed source SHA, approved profile and visible resource cap; cancellation cleans up external resources. No dispatched run exists, so the source, cap and cleanup behaviour have not been observed.
- **#41**, awaiting-maintainer: An independent verifier checks repository identity, expected source/workflow policy and artifact digests. The verifier is on main; nothing has been released, so nobody has verified a real release.
- **#41**, branch-only: The release records its remaining experimental limitations and does not label an unattested or incomplete run as verified. #408 stages the release input and records test outcomes; an incomplete run cannot be labelled verified.
- **#42**, branch-only: Reports include memory, proof bytes, communication and failures alongside speed, with unavailable measurements marked explicitly. #416 adds proof bytes in result schema 1.2.0 and marks each missing measurement with its reason.
- **#42**, branch-only: Setup amortization and cached/precomputed work are declared; a backend cannot exclude its expensive phase silently. The declaration is in the schema on main; #416 makes the producers fill it.
- **#43**, branch-only: The reproduction compares declared semantic outputs and distributions rather than requiring randomized proofs to have identical bytes. Semantic outputs are compared on main. #416 prints the timing distribution of four genuine proofs; none is declared yet, so none is compared.
- **#43**, awaiting-maintainer: A tagged report includes an artifact inventory, retention location/policy and a successful verification command. There is no tag. It depends on the policy approval in #17 and the release in #41.
- **#43**, branch-only: Unavailable third-party inputs lead to an explicit unreproducible status rather than a pass. #416 tests the UNREPRODUCIBLE status for a missing or changed input, tool and backend.
- **#44**, awaiting-independent-review: A rounded dense payload is bound separately from a low-rank norm claim; hiding and soundness assumptions are reviewed. The low-rank encoding is refused on main. The criterion asks for the review itself, and none is recorded.
- **#45**, awaiting-maintainer: Also required: decide where the independent review is recorded. The checklist does not ask for a review; earlier comments do. The maintainer can close on the checklist and leave the review to #107.
- **#46**, branch-only: The coordinating observer receives only the outputs allowed by the chosen protocol view. The observer table is on main; #419 also scans what the coordinator prints.
- **#46**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#47**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#48**, awaiting-maintainer: Also required: decide where the independent review is recorded. The checklist does not ask for a review; earlier comments do. The maintainer can close on the checklist and leave the review to #107.
- **#49**, missing: Recovery retains privacy-accounting evidence even when the user-facing round is marked failed. The final accounting record exists only for released rounds. S01 and S02 define it for failed ones.
- **#50**, awaiting-independent-review: Adversarial shares/masks, equivocation, range overflow and unauthorized reconstruction fail as required by the chosen theorem. The malformed cases are refused on main. The criterion refers to a theorem, and nobody independent has checked the match.
- **#50**, awaiting-maintainer: Also required: say whether a malicious coordinator is in scope. The present protocol does not cover one.
- **#51**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#52**, branch-only: Synthetic canary secrets do not appear in declared public logs/artifacts; the limits of this test are stated. The canary harness on main does not scan what roles print; #419 adds that.
- **#52**, branch-only: Trusted cluster, outsourced prover and collaborative prover have distinct declared witness views. docs and tables on main name the roles; #419 corrects one table that is out of date.
- **#52**, branch-only: Every external computing role is covered by an explicit trust, cryptographic or attestation assumption. #419 names the holder of every file that the runtime leaves.
- **#52**, awaiting-maintainer: Also required: decide whether the console and the receipt may show the weighted sum. Not recorded.
- **#52**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#53**, branch-only: Equal-norm opposing updates both pass the property relation while causing different learning outcomes. #415.
- **#53**, branch-only: Full-training-proof cases distinguish correct execution on harmful inputs from incorrect execution. #415.
- **#53**, branch-only: Reports separate validity, statistical utility, Byzantine tolerance and source authenticity. #415.
- **#53**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#54**, branch-only: The bound applies to the actual transmitted/released integer function, with explicit count and range assumptions. The bound for the released function is on main; #385 checks its tables against the Rust functions.
- **#54**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#55**, branch-only: Overflow, truncation, support and modulo effects are covered by the selected analysis or excluded configuration. #421 also refuses a modulus that can wrap.
- **#55**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#56**, branch-only: Seed grinding, reuse and retry policy are covered by the security design; unavailable honest entropy blocks the claimed guarantee. #421 adds a durable record that refuses reused entropy. The pilot adds no noise.
- **#56**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#57**, branch-only: Every output is classified as accounted release, justified post-processing, computationally hidden or explicitly unprotected. #421 classifies six observers with their own records.
- **#57**, branch-only: Failed/retried/recovery releases remain in the ledger and budget exhaustion blocks further protected release. The reference refuses an exhausted budget on main; #421 charges each observer before a release.
- **#57**, missing: Also required: a receipt field that names the list of unsupported claims. S03 adds it after #421 merges.
- **#57**, awaiting-maintainer: Also required: decide whether the operator and the auditor are protected observers. Not recorded.
- **#57**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#58**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#59**, branch-only: Weighting experiments report variance, coverage and resource/availability bias rather than assuming correction is free. #390 adds the matched-seed comparison and the weight-drift case.
- **#60**, branch-only: Construct a nonzero kernel vector and reject projected-bound-to-dense-bound inference. #387.
- **#60**, branch-only: Bind error-feedback and compressor randomness/version to sequential state when claimed. #387.
- **#60**, branch-only: Sensitivity is rederived for the actual transmitted update under each supported compression mode. #387.
- **#60**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#61**, branch-only: Confidence calculations match exact/reference values and assumptions. #387.
- **#61**, branch-only: Correlated scores from one trained model cannot be mislabeled as independent training runs. #387.
- **#61**, branch-only: Reports state tested attack, observer, power, sample count and inconclusive outcomes; no privacy-proof badge is generated. #387 keeps failed tests in the record.
- **#61**, awaiting-maintainer: Also required: decide who may register a real audit. All present runs are synthetic.
- **#62**, branch-only: Reproduce the small-group confidence example and missing-attribute/distribution-shift allowances. #387.
- **#62**, branch-only: Count repeated validation queries in the relevant observer ledger. #387.
- **#62**, branch-only: Distinguish a measured subgroup gap, a conditional confidence statement and a deployment fairness claim. #387 reports the assumptions, coverage and thresholds.
- **#62**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#63**, branch-only: Report wall time, aggregate work, peak live RAM/VRAM, disk, bytes and retries without double counting. #423, on CPU only.
- **#63**, branch-only: Cold/warm setup, batch latency and time to certified quality are separately labeled. #423; time to quality is in #418.
- **#63**, branch-only: Reproduce Amdahl and batch examples; optional noisy-host performance results do not become brittle PR pass/fail gates. #423.
- **#63**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#64**, branch-only: Include total witness/prove/verify/setup cost, memory, proof size and integration overhead. #425.
- **#64**, branch-only: Specialized property, full training, recursion and attestation modes are labeled as different assurances. #425.
- **#64**, branch-only: Backend selection is justified by measured workload/resource tradeoffs, with unsupported parameters excluded. #425.
- **#64**, awaiting-maintainer: Also required: accept an isolated crate with its own Cargo lock. Not recorded.
- **#64**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#65**, branch-only: Cryptographic and finite-field paths preserve exact semantics and are checked against independent reference vectors and adversarial cases. #425.
- **#65**, branch-only: Report end-to-end speed, memory and transfer effects on matched hardware. #425, on CPU only.
- **#65**, branch-only: GPU absence is a not-run condition; hosted CPU CI still exercises the reference and interface contract. #425 reports the GPU as not run.
- **#65**, awaiting-maintainer: Also required: accept an isolated crate with its own Cargo lock. Not recorded.
- **#65**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#76**, branch-only: Report peak RAM/VRAM, total I/O, storage, recomputation and latency. #423 and #424.
- **#76**, branch-only: Checkpoint replay preserves witness and state consistency. #424.
- **#76**, branch-only: The tested configuration states whether final proof output is actually ZK and which preprocessing is amortized. #424.
- **#76**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#77**, missing: Load tests report queue delay, peak outstanding work, rejection policy and tail latency. Measured for the stand-alone queue only, not for the live authority.
- **#77**, missing: Invalid/oversized proof floods remain within configured resource bounds without being counted as valid throughput. The live authority has no connection limit and no bounded queue. S01 registers two refusal codes first.
- **#78**, branch-only: Reject disconnected transitions, wrong sums, duplicate leaves, wrong verifying keys and missing data-availability obligations. #429.
- **#78**, branch-only: Account for per-step proving work and finalization rather than treating short output as constant total work. #429.
- **#78**, branch-only: State whether the raw intermediate object and final artifact are ZK, and under which composition assumptions. #429.
- **#78**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#79**, awaiting-maintainer: Also required: decide whether the protocol gets a 12-client profile. Not recorded.
- **#79**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#80**, branch-only: A completed-but-uncertified model cannot be released as certified. #396.
- **#80**, branch-only: Reproduce capacity and fixed-bad-step sampling detection calculations with sampling-without-replacement assumptions. #396.
- **#80**, branch-only: Report time to certified quality, staleness and excluded clients; sampled detection is never labeled complete execution proof. #396, labelled as a simulation.
- **#80**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No learning-validity review is recorded, and nobody is appointed (DEC-10).
- **#81**, branch-only: Each participant/worker witness view and corruption threshold are explicit. #428.
- **#81**, branch-only: The terminal binding/authentication obligation of any sumcheck reduction is identified and checked. #428.
- **#81**, branch-only: Report bandwidth, latency, preprocessing and protocol rounds alongside proving time; do not transfer a published overhead figure to a different network. #428, on one host.
- **#81**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#82**, branch-only: Inventory key ownership, decryption authority, collusion, witness visibility and authorized outputs. #426.
- **#82**, branch-only: Include interaction, preprocessing, precision and end-to-end cost. #426.
- **#82**, branch-only: Attestation is reported as a separate trust model; encrypted computation is not labeled ZK without its actual proof relation. #426 reports attestation as not run.
- **#82**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#83**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#84**, awaiting-maintainer: Reproduce payload, proof-traffic, verifier-work and queue-utilization examples from the full book assumptions. The examples are implemented with original values. The maintainer confirms the source edition.
- **#85**, branch-only: Separate certified unchanged classes from empirical unchanged classes. #427.
- **#85**, branch-only: Evaluate discrete feasible precisions and report accuracy, convergence, constraint cost and overflow margin. #423.
- **#85**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#86**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#87**, awaiting-external-resources: Compare quality, aggregate/proof cost and full backbone computation; adapter parameter count is not reported as total training work. Quality and byte counts are on main. The cost of a real backbone needs a licensed model.
- **#87**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#88**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#89**, branch-only: Specify zero-vector behavior, division-free cosine checks, integer ranges and payload binding. #415 proves the median. The cosine check is a reference only.
- **#89**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#90**, branch-only: CPU smoke tests use a genuinely proved small relation and exact/reference comparisons. #415.
- **#90**, branch-only: Any unsupported backward, optimizer, batch-normalization or preprocessing step is explicit. #415.
- **#90**, awaiting-maintainer: Matched public-data experiments report utility loss, full trace cost and protected/proof overhead. The data is synthetic. The maintainer chooses one licensed public dataset.
- **#90**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#91**, awaiting-external-resources: Measure held-out utility, numeric change, full backbone work, witness/proof resources and certified latency. Only a tiny bigram model is measured. A licensed small transformer and a machine are needed.
- **#91**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No cryptography review is recorded, and nobody is appointed (DEC-10).
- **#92**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#93**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#94**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No privacy review is recorded, and nobody is appointed (DEC-10).
- **#95**, awaiting-external-resources: Report invitation/completion/admission coverage under heterogeneous CPU/memory/network constraints. Schedules are modelled. Two different physical devices are needed.
- **#96**, branch-only: Distinguish training proof, sampling/inference proof, reward/environment authenticity and adaptive transcript privacy. #426.
- **#96**, branch-only: Measure or explicitly leave untested the full computation path, including repeated denoising or environment steps. #426.
- **#96**, branch-only: No model-family or safety claim is promoted from a toy result; expansion requires a concrete follow-up experiment specification. #426 specifies one bounded follow-up and does not run it.
- **#96**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#97**, awaiting-maintainer: Also required: name who is the authority for the trusted data inventory. Not recorded.
- **#97**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#98**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#100**, branch-only: Separate preprocessing, first-run and amortized cost, and report the actual number of reuse opportunities. #422 times preparation, first use and seven reuses apart.
- **#100**, on-main-unverified: Report exactness or approximation bounds, summary dimension and privacy of released statistics. The summary is exact and not private. S02 checks this criterion on main after #422 merges.
- **#101**, branch-only: Deletion effects on source snapshots, caches and privacy accounting are explicit. #422 records the effect on snapshots and accounting; #420 finds copies that a deletion missed.
- **#101**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#102**, branch-only: Reward recipients, credentials and payment visibility are explicit. The note on recipients, credentials and payment visibility is in #422.
- **#102**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#103**, awaiting-maintainer: Compare all four baseline arms and same-honest-trace controls where applicable. #418 runs three arms. The fourth, protected without proofs, is refused by the protocol; decide whether it should exist.
- **#103**, branch-only: Report site/time-held-out performance, calibration, groups, uncertainty and failed/underpowered findings. #431, on synthetic data.
- **#103**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No learning-validity review is recorded, and nobody is appointed (DEC-10).
- **#104**, awaiting-independent-review: Also required: the rights and domain review that #286 left open. Not recorded.
- **#105**, branch-only: Define causal estimand, assignment/comparison strategy, selection, attrition and interference risks. #414 accounts for clustering, attrition, missing outcomes and unequal participation.
- **#105**, awaiting-external-resources: Also required: an approved study with real institutions. No roster, ethics or legal authorization exists, and no institution was contacted.
- **#105**, awaiting-independent-review: Also required: the review tier of the issue includes EXTERNAL_REVIEW. No independent review is recorded, and nobody is appointed (DEC-10).
- **#106**, branch-only: Report time to certified quality, resource spend, accepted-population coverage and privacy budgets across matched arms. #418, for nine of ten seeds. The tenth is censored.
- **#106**, branch-only: Physical devices, virtual clients and scaled extrapolations are unmistakably separated. #418: one host and three simulated clients.
- **#106**, awaiting-external-resources: Include slow/failed clients, subgroup/source coverage and external evaluation rather than only successful-client throughput. External evaluation and slow physical clients need two different machines.
- **#107**, awaiting-independent-review: Reviewer scope and unresolved findings are public without exposing private data. Packet v3 on main covers relation v1. #411 adds packet v4 for relation v2, with nine questions. No reviewer is appointed.
- **#107**, awaiting-independent-review: Required remediation has targeted regression evidence. There are no findings yet, so there is nothing to remediate.
- **#107**, awaiting-independent-review: The release label states reviewed configuration and limitations; review is not generalized to unreviewed backends, models or settings. No release exists to label.
- **#108**, awaiting-external-resources: Every reported result links exact code/configuration, artifacts, hardware/data provenance and uncertainty or assumptions. All 23 claims have experiment status not-run, so there is no scientific result to link.
- **#108**, awaiting-independent-review: Separate CI conformance, empirical outcomes, mathematical derivations, security arguments and external review; never equate green CI with proof of privacy/security or universal model improvement. The evidence classes are kept apart; the external-review part is empty until #107 has a reviewer.
- **#109**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#110**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#111**, branch-only: Checked-in versioned specification and representative positive/negative synthetic fixtures. The CI-16 contract and fixtures are on #399, not on main.
- **#111**, branch-only: One locally reproducible command and CI workflow with bounded timeout/permissions/resources. The command and the workflow step are on #399.
- **#111**, branch-only: Schema-valid result includes source/ref/fixture IDs, raw outcomes, failures and meaningful limitations. The report schema is on #399.
- **#111**, branch-only: A deliberate mutation fails the relevant workflow; skipped, unsupported and canceled are never reported as passed. No hosted run on main exists; local mutation tests pass in #399.
- **#111**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#112**, branch-only: Checked-in versioned specification and representative positive/negative synthetic fixtures. The CI-17 contract, fixtures and nine native cases are on #399, not on main.
- **#112**, branch-only: One locally reproducible command and CI workflow with bounded timeout/permissions/resources. The command and the workflow step are on #399.
- **#112**, branch-only: Schema-valid result includes source/ref/fixture IDs, raw outcomes, failures and meaningful limitations. The report schema is on #399.
- **#112**, branch-only: A deliberate mutation fails the relevant workflow; skipped, unsupported and canceled are never reported as passed. No hosted run on main exists; local mutation tests pass in #399.
- **#112**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#113**, branch-only: A deliberate mutation fails the relevant workflow; skipped, unsupported and canceled are never reported as passed. A share printed to the coordinator's stderr is not detected, because the demo drops that output.
- **#113**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#114**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#115**, branch-only: Checked-in versioned specification and representative positive/negative synthetic fixtures. The planner, matrix and review binding are on #399, not on main.
- **#115**, branch-only: One locally reproducible command and CI workflow with bounded timeout/permissions/resources. The command, workflow step and execution budgets are on #399.
- **#115**, branch-only: Schema-valid result includes source/ref/fixture IDs, raw outcomes, failures and meaningful limitations. The report schema is on #399.
- **#115**, branch-only: A deliberate mutation fails the relevant workflow; skipped, unsupported and canceled are never reported as passed. No hosted run on main exists; the tests in #399 refuse a wildcard, a runaway product, a missing budget and a stale review.
- **#115**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#116**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#117**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#118**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#119**, branch-only: Checked-in versioned specification and representative positive/negative synthetic fixtures. #418.
- **#119**, branch-only: One locally reproducible command and CI workflow with bounded timeout/permissions/resources. #418 adds two seeds to the proof job.
- **#119**, branch-only: Schema-valid result includes source/ref/fixture IDs, raw outcomes, failures and meaningful limitations. #418.
- **#119**, branch-only: A deliberate mutation fails the relevant workflow; skipped, unsupported and canceled are never reported as passed. #418 refuses a mock proof mode, a dropped seed and a relabelled control.
- **#119**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. The maintainer records one review against #15, #19 and #103. S04 first updates src/fzkml_ci/evidence_gates.py after #418.
- **#120**, awaiting-maintainer: Work is reviewed against its listed prerequisite issues, not merely checked for passing unit tests. No review against the prerequisite issues is recorded by anyone other than the author.
- **#149**, branch-only: Accept a pinned default-branch revision and a small explicit inventory of gate entry points. Report the implementation path, workflow invocation and available hosted run/job evidence for each gate. Record the checkout SHA separately when GitHub tested a synthetic merge commit. The report and the entries for CI-14, CI-15 and OS-31 are on main; #399 adds the remaining gates.
- **#190**, awaiting-maintainer: Outcome: an accepted decision selects the pilot profile, and one parameter file fixes it. The file and its checks are on main. DEC-1 is not recorded.
- **#192**, awaiting-maintainer: Also required: DEC-5, which names who holds the keys and runs the setup. Not recorded.
- **#193**, branch-only: Outcome: a round is accepted only if the proof commits to a declared data binding. #402 has the candidate version 3, and #392 has the independent reference.
- **#193**, missing: Tests: the ledger, receipt and run refuse a changed or missing binding under version 3. Nothing implements version 3 in the ledger, the receipt or the run.
- **#193**, awaiting-maintainer: Also required: activate version 3. Not recorded.
- **#195**, branch-only: Outcome: a rule says how a ledger continues after an aborted disclosure. #393 implements rule D.
- **#195**, awaiting-maintainer: Also required: adopt rule D, and say who may order a skip. Not recorded.
- **#196**, branch-only: Outcome: a versioned data policy, and an exercise that deletes what the policy allows. Policy 0.3 and its exercise are on main. #420 has the draft of 0.4.0 with the decided rules.
- **#196**, branch-only: Also required: a command that deletes a client's retry files. #432.
- **#197**, awaiting-maintainer: Also required: the decision on one old branch, as docs/S02-REFERENCE-PORT.md states. What is left on that branch belongs to #118 and #119. S02 is asked whether this still blocks the issue.
- **#204**, awaiting-maintainer: Outcome: a person who did not write the code completes a run from the runbook and diagnoses a failure. The kit is ready. Nobody is named (DEC-10).
- **#208**, awaiting-maintainer: Each open Dependabot PR is merged, superseded or closed with a recorded reason. The six original PRs have recorded dispositions. #386 merged on 23 December 2026 as 4d7fb55 and replaced #372. #371 waits for the maintainer's decision on #389.
- **#213**, awaiting-maintainer: The maintainer signs the complete checklist. Participants, authorizations, reviewer, incident owner and rollback approval are blank, so the validator exits 1 as intended.
- **#217**, awaiting-maintainer: Also required: accept one signed manifest per round in place of a rounds field. Not recorded.
- **#217**, awaiting-independent-review: Also required: GOVERNANCE.md asks for a qualified reviewer independent of the author. No protocol review is recorded, and nobody is appointed (DEC-10).
- **#218**, awaiting-maintainer: A second run on a branch with one seeded verifier mutation fails. Reproduced locally on 2026-12-23 with the job's own commands, which both exit 1. No hosted run shows it: the hosted job runs only on main.
- **#219**, awaiting-maintainer: Every cell of the public column is decided. DEC-9 publishes the model, release_id and roots. The table still marks the model value, denominator, accountant_root and timing as undecided; none of them is exported.
- **#219**, awaiting-maintainer: An identified approver signs the policy digest. No approver is named, and DEC-10 is open.
- **#220**, awaiting-maintainer: Also required: a person who may approve a promotion. Nobody is named.
- **#221**, awaiting-maintainer: A named outside person records a walkthrough. Nobody has done the walkthrough.
- **#234**, missing: All stage exits are reached. Fifteen operating-system issues are open.
- **#234**, awaiting-maintainer: Every maintainer decision is recorded. DEC-1, DEC-5, DEC-6 and DEC-10 have no maintainer record.
- **#237**, awaiting-maintainer: A maintainer-approved contact, severity classes and runbook sections. They are written; the contact (DEC-5) and the classes are not approved.
- **#237**, branch-only: The route is exercised with a synthetic incident. #404 runs the technical steps. The report itself needs an approved contact.
- **#240**, branch-only: The inventory is pinned to current main. #383 pinned it to an earlier revision; #403 re-pins it and adds a recommendation for every row.
- **#240**, awaiting-maintainer: Every row has a maintainer decision. Every decision is still undecided.
- **#241**, branch-only: Bundles written under an earlier schema version stay verifiable. #395 verifies each bundle under the version that it declares.
- **#241**, awaiting-maintainer: An approval is recorded only for an identified approver. No approver is named (DEC-10).
- **#243**, branch-only: **OS-03 (#192):** switch these to `Parameters::write/load`, OS-03's key-file header, and key resolution by relation and epoch: Proof keys and headers are on main; #398 adds the header for encryption key files.
- **#259**, branch-only: Part 1: a stopped client sends the same bytes again, and its files have a deletion rule. The retry cache is on main and tested. #432 adds the deletion command.
- **#346**, missing: Derived round setups follow the decision above about retired keys. A test checks that `next_round_setup` / `next-round` output contains no `authority.retired-*` file, or exactly what the decision allows. Decided on 23 December: a new setup gets no retired key. Not implemented yet.
- **#391**, awaiting-maintainer: The maintainer accepts or amends the interface and decides on `rand`. The interface is a proposal in #409.
- **#391**, missing: `crates/fzkml-core/tests/verify_cli.rs` and the vectors pass unmodified; `scripts/validate`, `validate-language` and `validate-aggregation` pass. The crate does not exist.
- **#391**, missing: The feature-resolved graph for `x86_64-unknown-none` has no `std` feature and no host or C-build dependency, and CI checks it. The crate does not exist.
- **#391**, missing: The verifier owner (S01) has reviewed the change. There is no change to review yet.
