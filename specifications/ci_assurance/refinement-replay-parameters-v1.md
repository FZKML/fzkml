# CI-16/17/19 reference follow-up, version 1.0.0

This original engineering follow-up to PR #131 is stacked on PR #154 at
725e5a4cb39397dec06d2b2ef7b89e49bd94d8f8. Its queue fixture inputs are reused
unchanged. No shared workflow, protected backend, scientific claim status,
manuscript mapping or shared scientific result/bundle schema is changed.

```sh
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_ci_assurance tests.test_m4_contracts -v
PYTHONPATH=.:src uv run --locked python -m specifications.ci_assurance.run --output /tmp/ci-assurance.json
```

## #112 / CI-17: bounded model and queue agreement

The original round model and queue describe different layers. A submission is
not yet an admitted verified contribution. Only a successful worker commit can
map to round `admit`; a canceled/rejected request cannot. The round's frozen
cohort requires both clients. Canceling one worker request alone does not mean
round timeout, consensus abort or permission to shrink that cohort.

Likewise queue `reserved` counts declared CPU work, whereas round `charged`
marks conservative possible-disclosure cost. Running cancellation retains CPU
work until the correct token finishes. Queued cancellation can release unused
work immediately. Neither action refunds a privacy charge after possible share
exposure. The two counters must not be equated by an adapter.

| Check | Bound / observed closure | Invariant and reference relation |
| --- | --- | --- |
| Original `rounds.explore` | 34 reachable states, 374 edges, fixed11-action alphabet; cap4096 states/depth12 | At most one cached authorized release; canonical two-client accepted history, frozen context/head, both shares and prior reservation required; charged cost survives possible-disclosure abort |
| New `completion.explore_completion` (subcase of ci17-concurrent) | 16 reachable states, 128 edges, fixed8-action alphabet; cap256 states | For two already-running requests: at most one successful commit return and matching payload-bound record per key; no terminal revival; correct running/reserved counters; cancellation and stale-token completion cannot commit |
| New concurrent completion checks | 36 recorded linearized operations across race and successful-completion traces, four worker threads | Every return/state is compared with the independent pure completion model under the reference's existing reentrant lock; only committed a/b map to c0/p0,c1/p1 in the round model and separate Authority |

Edge counts include self-loops and repeated/no-op actions. Both searches reach
finite closure, not just a depth-truncated prefix. Reduced exploration returns
inconclusive; it is never a pass. The original duplicate-release mutant still
produces an eight-event counterexample. A new mutant that returns success twice
without adding a map entry fails the completion bridge: map cardinality alone
would miss that bug. No new production implementation is substituted for a model.

Completion fixture policy is exactly #154's two-request case: workers2, waiting2,
work4, costs2 each; keys a/b with literal bytes b"payload-a"/b"payload-b". Setup
submits and starts both before exploration. The model's phases per request are
running, committed or cancelled, with a cancellation flag and commit count.
Actions per slot: cancel, correct-token finish with synthetic-valid=true,
stale-token finish(token0), and identical-byte retry. For each reachable state,
each edge is checked against a fresh queue replay of its shortest witness prefix.
These are independent transition rules, although both checks share constants
and their stated meaning; this is a refinement regression, not independent review.

| Operation order / #154 fixture | Expected agreement |
| --- | --- |
| Running cancel -> stale finish -> correct finish -> retry | No admission/commit; cost retained until correct completion, then released once; retry remains terminal |
| Correct finish -> cancel -> duplicate finish -> retry | One commit; already-committed, false completion and retransmission; no new work or second successful commit |
| Concurrent duplicate completions for both requests | At most one success per key and exactly the two payload digests in the successful case; cross/stale tokens cannot complete a different request |
| Only one request commits | Its one round admission is retained, freeze/release cannot complete; explicit round timeout aborts before disclosure without shrinking the cohort |
| Both requests commit | Alias their fixed payload digests to p0/p1; freeze, reserve, two shares and release/retry produce one cached release/charge in model and Authority |
| Queued cancellation / saturation | Existing unchanged #154 fixtures test refund-once/backpressure; these pre-start scheduler states are outside the new post-start completion graph |

The 36-operation concurrent exercise does not exhaust schedules or guarantee both
race outcomes occur; deterministic witnesses and finite edge coverage cover
both cancel/finish orders. The projection is a declared restricted mapping, not
equivalence of all queue and round operations. New submissions, unknown keys,
conflicting payloads, invalid-proof completion, scheduling/backpressure, arbitrary
worker counts/costs, real proofs, cross-host tokens and durability are outside
the completion graph. #154 covers some of those reference checks separately.
The original round model fixes two clients/two shares, a tiny payload alphabet,
one trusted authority/head and bounded versions; it proves no liveness, Byzantine
consensus, real storage recovery or unbounded-system property. #47/#48/#51 remain
integration/review prerequisites. The report preserves original round counts and
adds separately named completion counts and the exact queue-source SHA-256.

## #114 / CI-19: assumptions versus checked parameters

The unchanged `dp-geometric-v1.md` is a hash-bound **conditional original
proposition**, pending mathematical review. It is not a verified manuscript
theorem, formal proof or deployed privacy claim. `parameters.py` is unchanged.

| Assumption / configuration | Executable check | Evidence still required |
| --- | --- | --- |
| Fixed public three-slot cohort, integer scalar clip[-1,1], scale1, q17, residue-only query | Exact expected fields/types; finite `clipped_query` examples; unsupported cohort/query/scale/ring/output scope rejects | Actual trainer/preprocessor sensitivity, membership/selection and runtime query binding (#54) |
| Add/remove means zeroing one fixed slot (Delta1), replacement is one fixed slot (Delta2) | Supported adjacency/sensitivity match; enumerate every residue/allowed circular shift | Other privacy units, joins/multiplicity/hidden state and participation privacy require a different compatible argument |
| Finite cyclic geometric weights and ideal ticket map | Exact multiplicities sum766, every probability ratio checked as a Fraction; mismatched sampler or theorem digest rejects | A named sampler field does not establish secret uniform entropy, finite sampling implementation or distributed noise correctness (#55) |
| Fresh independent noise for new releases | New release/noise IDs cannot repeat; ratio composition checked | Unique strings do not prove fresh independent randomness or absence of correlations |
| Cached retransmission is identical output | Same release ID/noise instance and cache flag required; no new ratio charge | Metadata does not prove byte identity; bind actual cached bytes and durable outbox/ledger |
| Complete accounted view, no amplification | Only released-residue-only and amplification=none/factor1 accepted; full-transcript/subsampled/unbounded adjacency assumptions reject explicitly | Logs, clean sums, shares, rejected attempts, failures/recovery and other outputs require #57's complete observer argument |

Existing synthetic parameters pass: one-release ratio2, two fresh releases plus
one cached retransmission give composed ratio4 exactly at budget4; system_dp_established
remains false. Under the proposition's assumptions, ratios correspond to additive
epsilon; no approximate floating-point accountant or empirical-frequency privacy
proof is used. Replacement Delta2 gives ratio4 per fresh release, composed16 at
budget16. That supported synthetic variant also passes.

Reducing the add/remove budget to2 raises composed-privacy-budget-exceeded on the
second fresh release; the CLI exits1 and writes a closed failed record with
records=[], never stale success. A third fresh release instead exceeds the
reference's two-release resource cap, reference-release-budget; distinguish that
cap from privacy-budget exhaustion. False-cache, noise reuse and unaccounted
repeats retain their specific rejection tests. Unsupported assumptions are
surfaced by the local API's explicit error codes; the CLI intentionally emits a
sanitized generic rejection. None of these checks validates an actual entropy
source, sampler, full transcript or deployment privacy guarantee.

## #111 / CI-16: deterministic interruption/recovery replay

The runner now replays every existing trace twice from fresh Authority/State and
requires equality of the entire terminal State, not only release counts. No
fixture event/input is changed. The existing ci16-restart trace interrupts after
one admission, after cohort freeze, after one reserved share and after release;
it retransmits the release after recovery.

| Existing trace | Expected terminal bookkeeping on both runs |
| --- | --- |
| ci16-restart | released, version7, accepted[(c0,p0),(c1,p1)], shares[s0,s1], charged1, releases1; identical cached release identifier; another retry changes nothing |
| ci16-dropped-share | aborted-possible-disclosure, version6, shares[s0], charged1, releases0, no cached output; no charge refund |
| ci16-timeout | aborted-before-disclosure, version2, charged0, releases0, no cached output |

The separate engineering schema adds optional replay-runs/version/terminal-state
hash/cache fields and completion counters, preserving old1.0 reference records'
original scope. New runs always emit the new fields. The terminal hash identifies
canonical JSON state bytes, not authenticated storage or a cryptographic proof.
The cached identifier is synthetic `release_bytes(accepted)`, not a protected
aggregate. Local reference runs retain null workflow IDs and publication=false.

A real #46/#48/#49 adapter must emit, in canonical linearized order:

1. Context/head/version selection and trusted recovery floor, binding actual
   session/parent, roster policy, proof relation/key, numeric profile and payloads.
2. Verified admission/commit receipts with unique logical request/nullifier,
   immutable payload digest and genuine verifier outcome; retries/conflicts must
   be classified. Raw submit/enqueue events cannot become admitted contributions.
3. Accepted-set freeze: canonical ordered identities/weights, denominator, root,
   actual delivered-payload availability and context binding.
4. A durably committed possible-exposure reservation **before** any share or
   other potentially revealing output; record failures without refunding exposure.
5. Per-share delivery/receipt/drop/timeout events with sender/recipient, sequence,
   context/payload binding and observer/exposure classification.
6. Atomic release/outbox commit with authorized release ID, exact output digest,
   cache/noise identity and release/budget ledger; duplicate/recovery sends must
   reference the same bytes rather than produce a new release.
7. Crash/interruption, authenticated checkpoint/transaction recovery, actual
   version floor and recovered accepted set/outbox/reservations; stale/replayed
   state must reject. Preserve aborted/partial-disclosure records and costs.

Bind those richer native receipts through a reviewed projection to the fixture's
four-string events; do not drop scope or treat labels as signatures/evidence.
The reference ignores unsupported/premature actions under its declared policy;
an adapter must classify the corresponding native failures and prove the mapping
appropriate. JSON snapshot restore assumes latest authenticated atomic storage
and external anti-rollback authority; it is not a real killed-process/database
test. Keep #111 open until native adapter, recovery and release evidence/review
exist, #112 open for implementation/consensus refinement and #114 open for the
actual mechanism/observer/theorem obligations above. Shared workflow integration
remains with s04; this pass reuses existing readonly bounded test discovery.
