# FZK-R060: ideal plaintext three-organization join reference

This #98 continuation is based directly on merged PR132 head
026e03597a0fb69296ed9c15599168d5581a4079. The existing join_reference.py and
data_lineage.py are unchanged and hash-pinned by the fixture. This artifact is
an **ideal plaintext reference**, not private PSI, a protected implementation,
a membership/completeness proof, or a differential privacy mechanism. No new
manuscript numerical values or scientific claim status are introduced.

## Universe, adjacency and maxima

Each of three organizations supplies an ordered table for one canonical person:
0,1 or2 rows with values in {-1,+1}. The seven organization sequences include
both (-1,+1) and (+1,-1); deterministic source-row-ID selection order matters.
Their Cartesian product is343 complete entity states,127 missing at least one
organization. Rows at A/B/C use three different source aliases mapped by one
FIXED PUBLIC mapping to synthetic:p0. All values are cm, all row IDs are unique,
and the public cohort has four canonical entities including empty slots.

Run each state with no background and with an unchanged second person. For
add/remove adjacency compare the complete person's state across ALL three
organizations with that person's rows absent. This yields686 comparisons,
including the empty-state identity cases. For replacement compare every ordered
pair of343 states per background:235298 comparisons, including identity pairs.
There are234612 ordered nonidentity pairs. These are exhaustive within THIS
finite universe, not enumeration of every input accepted by the general helper
(which allows up to8 rows per entity/organization and larger integer values).
Each row-table release is also checked against a direct scalar Cartesian-product
formula independent of Row decoding. Raw catalogs, pair-difference histograms,
maximizing witnesses and exact bounds are retained.

Join combinations are selected locally within canonical entity, deterministically
ordered, capped at K=2, and each selected three-row sum is clipped to [-C,C],
C=3. Pad absent slots with zero; release sum/W for fixed PUBLIC W=8. An entity
contributes at most KC/W=3/4 in absolute value; removing it changes no other
entity's slots. Replacement is bounded by2KC/W=3/2 by the triangle inequality.
Those are derived conditional bounds, not estimates fitted to observed maxima.
Both backgrounds attain maximum add/remove3/4 and replacement3/2 in the finite
check. The unchanged-person background checks that no global selection cap
displaces unrelated entities. Finite agreement does not itself prove DP or a
cryptographic protocol's soundness.

## Multiplicity, missing correspondence and caps

| Positive rows at A/B/C | Raw joined combinations | K2 retained / discarded | Output |
| --- | --- | --- | --- |
| 1/1/1 | 1 | 1/0 | 3/8 |
| 2/1/1 | 2 | 2/0 | 3/4 |
| 2/3/1 | 6 | 2/4 | 3/4 |
| 2/3/0 | 0 | 0/0 | 0 |

Identical payloads with distinct source-row IDs are legitimate duplicate-bearing
rows and multiply the relational join. Repeating the SAME (organization,row-ID)
is rejected, not silently deduplicated. Caps apply AFTER canonical mapping and
after joining; per-organization row limits alone do not bound join multiplicity.
A cap sweep K1/2/4 retains1/2/4 of six combinations and discards5/4/2. The existing
policy requires W=4K, so all three saturated-person outputs are3/4: this sweep
changes cap AND denominator, not an isolated-cap experiment at fixed W.

A deliberately split privacy-unit map counts two aliases for one person as p0
and p1, giving3/2. Mapping both back to one canonical entity gives3/4. This is a
comparison of DIFFERENT policies/functions, not a counterexample to the
fixed-mapping theorem. Personhood/canonicalization is an external assumption,
not something exact string equality or the plaintext join authenticates.

Missing organization correspondence produces no complete three-way tuple and
zero contribution; that is not evidence that the intended population is empty
or complete. Existing equal/opposite binary laws have identical marginals but
opposite predictors, with cross-world prediction error1; the report retains
this missing-alignment example. No unpaired-marginal learner can identify which
of those two declared joint laws generated the observations from marginals alone.

## Roles and conditions a protected implementation must enforce

The trusted operator sees all identifiers, raw rows, multiplicities, dropped
combinations and slot values. The authorized analyst functionality exports only
aggregate, policy digest and assurance label; operator diagnostics are stripped.
The fixture catalogs deliberately contain PUBLIC SYNTHETIC operator observations,
not production analyst outputs. The policy hash is not a hiding commitment;
metadata/outputs can leak. Recipient/purpose strings in this Python helper are
trusted caller declarations, not cryptographic authentication. Unauthorized
recipient and missing private-PSI backend cases are explicitly rejected.

A future protected implementation must enforce:

1. Authenticated source/row identities, units/schema, consent/authorization scope,
   and a consistent, externally authorized canonical person mapping across ALL
   organizations. Prevent one person acquiring independent quotas through aliases.
2. The same fixed mapping, public roster/cohort, clip C, cap K, selection order
   and denominator W on both sides of the declared whole-entity adjacency.
   Changes to private denominators, matching policy or population do not inherit
   this bound automatically.
3. Entity-local deterministic selection and cap after join; zero padding; actual
   clipping; removal/replacement of every row/alias for the changed person and
   no displacement/change to other persons. Data-dependent selection/abort or
   metadata paths need separate analysis.
4. Distinct evidence for matching correctness, authorized output, committed-set
   membership and completeness relative to an authorized inventory. None implies
   real source truth, rights, real-population completeness or personhood.
5. A secure join/commitment/proof protocol with reviewed observer/transcript,
   setup and leakage assumptions. Exact clean sums and policy checks alone are
   not zero knowledge or differential privacy; a DP claim needs a mechanism,
   privacy unit, accountant and full-transcript/retry analysis.

## Reproduce and remaining acceptance gaps

Fixture: tests/vectors/synthetic/join-exhaustive-v1.json.
Result schema: schemas/s02-ideal-join-run-1.0.0.json.
From this checkout with the existing locked Python environment:

```
PYTHONPATH=.:src .venv/bin/python -m unittest discover -s tests -p test_s02_join_exhaustive.py -v
PYTHONPATH=.:src .venv/bin/python scripts/run_s02_join_exhaustive.py --output .tools/fresh-join.json
```

Use a fresh output path. The runner records source SHA/dirty status, fixture and
reference hashes, exact catalogs/histograms/witnesses and explicit ideal-plaintext
classification. No performance or cryptographic cost is measured. Original public
synthetic input, no dataset/model download, GPU, network or native proof backend.

Covered #98 reference slice: duplicate multiplicity, cross-organization canonical
entity handling, missing-correspondence example, conditional entity bounds and
role-separated declared output. Remaining: actual PSI/protected join and secure
source/canonicalization/authorization enforcement, membership/completeness proof,
source truth/rights assumptions, independent derivation/security/leakage review
and any new manuscript-specific source review. Keep #98 open for integration and
review; no scientific/DP/production or book status is promoted by these checks.
