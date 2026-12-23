# Valuation reference and visibility reconciliation, version 1.0.0

This #102 note reconciles PR #141 (merged at 4485e60 in the S03 lineage) with
PR #128's `FZK-R064-SPEC-001`. Its three existing tests already cover the exact
allocation, uniform-premise failure, replication gain and visible-payout attack.
No duplicate test or new valuation implementation is needed in this pass.

```sh
PYTHONPATH=.:src uv run --locked python -c 'import json; from specifications.data_outcomes.reference import valuation_examples; print(json.dumps(valuation_examples(), indent=2))'
PYTHONPATH=.:src uv run --locked python -m unittest -v tests.test_data_outcomes.DataOutcomeTests.test_shapley_source_table_and_replication tests.test_data_outcomes.DataOutcomeTests.test_surrogate_requires_uniform_premise tests.test_data_outcomes.DataOutcomeTests.test_visible_allocation_can_reveal_private_utility
```

## Exact finite results and assumptions

The complete eight-coalition table for declared players A,B,C is
u(empty)=0, u(A)=3/5, u(B)=2/5, u(C)=1/10, u(AB)=4/5, u(AC)=7/10,
u(BC)=7/10, u(ABC)=9/10. Inputs are pinned to the historical source inspection
already recorded by #128; current-edition migration and independent mathematical
review remain pending. This pass adds no newly book-derived value.

| Player | Exact Shapley | Original synthetic surrogate Shapley | Absolute error |
| --- | --- | --- | --- |
| A | 13/30 | 9/20 | 1/60 |
| B | 1/3 | 33/100 | 1/300 |
| C | 2/15 | 13/100 | 1/300 |

The existing surrogate adds eta=1/100 to each coalition containing A, subtracts
eta from each nonempty coalition without A and leaves empty unchanged. The
surrogate total is 91/100, so efficiency applies to its own table, not the
original grand utility9/10. Maximum error1/60 is greater than eta and below
2eta=1/50. The bound requires uniform absolute utility error over **every**
coalition, nonnegative normalized Shapley weights and fixed player semantics;
an average/sampled error or correctly executed surrogate does not prove it.
Exact enumeration has no Monte Carlo allocation error, but supplies no learner-
utility confidence interval or economic-fairness conclusion. Utility truth,
validation access and strategic misreporting are not authenticated here.

For an interchangeable-resource game u(S)=1 for any nonempty S, one entity's
allocation changes from1/2 with players(A,B) to2/3 with players(A1,A2,B), gain1/6.
New keys do not establish new contributors. Credentials, issuer trust, entity
caps, revocation/replacement and cross-role ownership/collusion need #47's
separately reviewed integration, not just the tuple's distinct player labels.

## Report and payment observer views

To recompute the surrogate column with the existing exact API and the same
already-published fixture table:

```sh
PYTHONPATH=.:src uv run --locked python - <<'PY'
from fractions import Fraction as F
from specifications.data_outcomes.reference import shapley, surrogate_bound
p = ("A", "B", "C")
u = {frozenset(s): F(v) for s, v in {
    "": "0", "A": "3/5", "B": "2/5", "C": "1/10", "AB": "4/5",
    "AC": "7/10", "BC": "7/10", "ABC": "9/10"}.items()}
eta = F(1, 100)
t = {s: v + (eta if "A" in s else -eta if s else 0) for s, v in u.items()}
print({k: str(v) for k, v in shapley(p, t).items()})
print({k: str(v) for k, v in surrogate_bound(p, u, t, eta).items()})
PY
```

`report-schema-v1.json` makes all of these `observations.valuation` fields visible
to **any reader of an exported report**. The current local report is unapproved;
this visibility inventory is not authorization to publish real private values.

| Visible field(s) | Disclosure / limitation |
| --- | --- |
| allocation.A/B/C | Each named logical player's full exact utility allocation; neither anonymized nor a private payout |
| original_entity_allocation, cloned_entity_allocation | Exact1/2 and2/3, disclosing the attack comparison |
| uniform_eta, allocation_error_bound, observed_reference_errors.A/B/C | Utility-error premise and per-player error; can leak additional score information for private inputs |
| payment_observer_counterexample | Explicit singleton attack: payout equals its private additive utility |
| payments_executed, economic_fairness | Constants0 and not-established; no currency amount or transfer is certified |

Surrogate allocations in the table above are derived outputs, not separate
fields in that existing report. The report exposes errors and original
allocations; it contains no credential proof, real recipient identity, payment
address, transaction ID, bank information, currency or real-payment receipt.
Logical A/B/C are not authorized beneficiaries. In a future system each
recipient sees its own payout, the payer may see all recipient/payout links,
issuers see credential metadata, and a public payment ledger or disputes can
add observations. Declare each view and retain it in #57's release ledger.
Hiding intermediate computation cannot hide what an authorized output reveals;
neither private valuation nor private payments is established by these tests.

## Acceptance disposition

- Allocation, conditional2eta bound and replication counterexample: exact finite
  outputs already checked by #141; source assumption review, real utility/CI,
  strategic reporting and credible compute/private-backend budgets remain open.
- Recipients, credentials and payment visibility: explicit specification and
  report field inventory above; real credential/private-evaluation/payment
  integration (#13/#47/#54/#57/#62) and independent privacy review remain open.
- Real payment/incentive deployment: zero executed, no separately authorized
  design or experiment supplied. Keep that gate closed and #102 open.
