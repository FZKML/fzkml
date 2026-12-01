# Certificate composition conformance, version 1.0.0

This #78 follow-up uses PR #125's `FZK-M4-R040-CONTRACT-001` and transparent
`certificate`, `context`, `check_certificate_structure` reference functions.

```sh
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_m4_contracts -v
```

## One accepted composed tree

The parent context is session `synthetic:m4`, round1, parent `parent0`, model
`synthetic-model`, optimizer state `empty`, relation `integer-sum-v1`, parameters
`fixture-v1`, key `fixture-key`, accepted root `fixture-roster-root`, payload type
`weighted-numerator`, release `release1`, ordered roster [(c0,1),(c1,1),(c2,1),(c3,1)].
All are public fixture labels; no commitment, genuine key or authenticated parent
state is created. Every child carries this exact expected context.

| Child/parent node | Child statement / aggregation | Parent-state and order obligation |
| --- | --- | --- |
| Leaf c0 | value1, weight1, available=true, full context | Same parent0 and scope, first leaf |
| Leaf c1 | value2, weight1, available=true, full context | Same parent0 and scope, second leaf |
| Leaf c2 | value3, weight1, available=true, full context | Same parent0 and scope, third leaf |
| Leaf c3 | value4, weight1, available=true, full context | Same parent0 and scope, fourth leaf |
| Left branch | children[c0,c1], weighted sum3, total weight2 | Preserve depth-first ordered leaves[c0,c1] |
| Right branch | children[c2,c3], weighted sum7, total weight2 | Preserve depth-first ordered leaves[c2,c3] |
| Root | children[left,right], weighted sum10, total weight4, depth2, leaves4 | Exact depth-first order[c0,c1,c2,c3], every authorized leaf exactly once |

This is sibling aggregation for one accepted round, not sequential transitions
through four model states. It supplies one valid composed tree of contributions,
not a proved connected multi-round history. A sequential backend must additionally
constrain output-state/input-state edges, counters and authenticated base case.

## Fields an aggregate statement must carry

A genuine aggregate statement must bind the complete expected context above,
including ordered roster/weights and accepted root, together with numerator10,
denominator4, child/payload/proof identities, availability obligations, permitted
public release and authenticated base/parent. Encode these with a versioned,
canonical public-input layout; do not replace them with just the root sum or a
short certificate. Include policy, complete model/optimizer state and history
edges where the actual relation requires them.

The existing checker receives expected context out of band and compares every
leaf to it. Its returned diagnostic contains only sum, weight, depth, leaves,
proof_backend=not-integrated and zero_knowledge=not-established. It does **not**
serialize or authenticate that complete aggregate statement. Keeping the input
tree unchanged and rejecting scope mutations verifies the structural reference's
accepted history; shipping the numerical diagnostic alone loses those bindings.

| Conformance check | Executed evidence | Remaining genuine-backend criterion |
| --- | --- | --- |
| Parent and public scope intact | New `test_certificate_preserves_history_and_public_scope` checks valid (10,4,2,4), unchanged input tree and rejects mutation of each non-roster context field, including release, payload type, model, relation and session | Actual proof verification and authenticated public-input/parent binding (#35/#44/#51) |
| Ordered accepted set and weighted sum | Existing duplicate, omitted, misordered, wrong-weight and wrong-sum fixtures reject | Authenticated ledger, canonical statement encoding and payload availability receipts (#48) |
| Availability/base/depth | Missing availability annotation rejects; reference bounds traversal depth at4 | Availability boolean is not an attestation; authenticated base case, depth-dependent soundness and genuine leaf/recursive checks remain pending |
| Total work and finalization | Structural depth2/leaves4 observed; no proof work or proof bytes measured | Select/pin an existing scheme; record each step, retained state, recursive verification, compression/finalization, setup and all total costs (#63) |
| ZK and composition | Result and report explicitly cannot claim ZK | Distinguish raw intermediate object from final artifact; review setup/extraction/transcript/composition assumptions and actual final ZK transformation (#23) |

All three #78 acceptance criteria therefore remain substantive backend/evidence
obligations: actual rejection of invalid proofs/history/availability, full cost
accounting, and reviewed raw/final-artifact privacy and composition. The peer
standalone and aggregation PRs linked in issue comments are not an integrated
recursive backend for this tree. Keep #78 open; no backend is silently selected,
security proof inferred, manuscript mapping changed or independent review claimed.
