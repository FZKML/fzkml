# Prospective institutional access study: review protocol 1.1.0

Status: ready for methodological/governance review, **not approved or ready for
recruitment**. Extends PR #128's adoption-1.0.0 without changing its primary
composite estimand. The machine plan remains planned, observations=[], claimed
effect=null, recruitment_authorized=false. No institution, contact or real data
is represented by the synthetic reporting rehearsal. This protocol is an
original design, not a new manuscript-derived result.

## Question, population and institution-level assignment

Among eligible institutions that consent to study follow-up before assignment,
what is the intention-to-treat difference in the probability of an authorized,
actually delivered, validated novel contribution by day90 under a verified-
protected offer versus a locality-only offer? The secure-aggregate offer is a
separate secondary contrast. Offers are bundles of governance, cost, privacy and
verification capabilities; the design does not isolate the effect of ZK alone.

Before assignment, the study team must freeze an eligible-institution frame,
candidate contribution definition, baseline access/novelty inventory, institution
size bands and readiness strata. Eligible institutions have authority to consider
one scoped candidate contribution and no prior authorization for that same
contribution to this study's learning process. Report approached, eligible,
nonconsenting and excluded counts/reasons. The estimand concerns consenting
eligible institutions, not a representative population or all unavailable data.

The assignment unit is one independently authorizing institution. Sites under a
shared authorizing body count as one unit; no patient, employee or record-level
assignment. Freeze institution-to-unit mapping before randomization. Shared
authority between proposed units is a design problem to resolve before launch.
Stratify by sector, size and baseline access readiness, using prespecified
coarsening if needed. Within each frozen stratum, use complete blocks of six,
two institutions per offer, so each has assignment probability1/3. Resolve small
strata/remainders before the roster is frozen, not by excluding units after
outcomes. An independent allocator generates and records a concealed random seed
after consent/roster freeze; freeze offer versions and publish a commitment to
the assignment procedure before exposure. No random institutional assignment
has occurred here; the six reporting records are deterministic synthetic inputs.

Analyze assignment, not receipt/compliance. Keep each assigned denominator,
including technical failure, cost-driven refusal, nonadherence and withdrawal
to the extent approved aggregate assignment accounting may lawfully be retained.
Do not re-randomize refusals, replace withdrawn units or condition the primary
comparison on willingness, transfer or protocol completion.

## Primary outcome and authorization gate

The primary endpoint remains the preregistered composite Y=A*T*V by day90:

- A: documented organizational **and** applicable legal authorization for the
  exact dataset representation, purpose, roles, computation, retention and
  permitted outputs offered. A willing researcher, study consent, signature by
  an unauthorized person, contract negotiation or a dataset hash is insufficient.
  An authorized institutional reviewer checks scope and effective date using
  an evidence checklist frozen before assignment. Day0 is assignment; decisions
  after day90 do not count for the primary endpoint.
- T: that authorized contribution actually reaches the permitted learning
  process, with an auditable scope-matched receipt by day90. This is not a
  requirement to export raw data contrary to the locality-only offer: local
  authorized processing can qualify, but a promise or unconsumed file cannot.
  Freeze equivalent contribution/receipt semantics across offers before launch.
- V: validation that this received contribution meets the predeclared data
  quality/novel-information rule relative to the fixed baseline inventory.
  Freeze representation, duplicate/entity overlap rules, minimum usable content
  and validation roles before launch. A supplied commitment proves none of these
  facts by itself. Inability to validate V is missing, not a positive outcome.

The authorization component A is reported separately as the authorization
outcome, with documentary evidence/date. It is not substituted for primary Y.
Willingness, consent, A, T, V, usable training contribution, held-out learner
utility and beneficiary outcomes remain distinct. No public-benefit, generative-
data utility or causal model-quality conclusion follows from an access receipt.
Those hypotheses require separate observations/designs (#103 and #104).

## Consent, refusal, withdrawal and privacy

Before randomization, provide a reviewable information/consent form describing
follow-up, random assignment, all offer capabilities/costs, data roles, retention,
withdrawal options, complaints/contact routes and output policy. Study consent
does not authorize use of a dataset or consent on behalf of data subjects.
Obtain each separately required approval; no draft form or fixture certifies it.
No deceptive promise of ZK, DP, anonymity or security is permitted. Pin offers to
reviewed deployed protocol capabilities, not planned capabilities (#13/#21/#52).

Participation and transfer remain voluntary. Record refusal/cost/technical reasons
without inferring motives from missing responses. Stop future study contact/data
collection on withdrawal and respect the approved outcome-retention choice;
do not infer continued consent from an old receipt. With retained-outcome
permission, record permitted evidence as of its date; otherwise remove restricted
outcomes from analysis and mark missing, not zero. Any required destruction,
retention obligations or inability to erase past disclosures must be explained
in the reviewed consent/retention plan before recruitment. Coded assignment
denominators or aggregate counts can be retained only under that approved plan;
the synthetic tokens here do not establish anonymity or lawful retention.

Institution names, authorizers, contacts, authorization documents, refusal details,
candidate data and linking keys belong in an access-controlled study inventory.
Outcome adjudicators receive minimal necessary evidence with assigned offer
masked when feasible; unmasking/deviations are recorded. Reviewers predefine
safe aggregate releases, small-cell handling and the observer/release ledger
(#57). The public schema introduced here accepts only synthetic records, with
zero observed institutions and no claimed effect; it cannot publish real records.

## Missing outcomes, analysis and interpretation

Record each component as known true, known false or unknown. Known refusal or
failure of A or T makes Y=0; a false V requires actual transferred-data validation.
All components true makes Y=1. Otherwise Y is missing. Nonresponse, withdrawn
outcome permission or uncompleted novelty review never silently become zero.
Retain assigned units in analysis where approved; report missingness by arm,
stratum, reason and component. Willingness has no role in constructing Y.

Primary intended analysis: stratum-standardized ITT risk difference verified-
protected minus locality-only, with fixed weights N_h/N from the assigned roster.
Equal allocation within each stratum makes the arm-weighted risks equivalent to
pooled arm risks. Report each arm's assigned/positive/zero/missing counts and
authorization component separately. With missing outcomes, report worst-case
identification bounds: arm[k/n,(k+m)/n], difference[lowerZ-upperL,upperZ-lowerL].
These are missing-data bounds, not95% confidence intervals; do not headline a
completer-only estimate. Prespecify sensitivity to differential missingness using
stratum/arm-specific unknown-success rates over[0,1], without assuming missing
at random as a factual finding. Report withdrawal-retention sensitivity.

Before launch, independently review and lock a stratum-conditioned randomization
inference procedure and95% uncertainty interval for the one primary contrast,
with two-sided alpha0.05, attainable sample size, budget and minimum useful risk
difference. Complete enumeration or a fixed-seed, prespecified Monte Carlo budget
must respect the actual assignment; do not substitute row-level independence.
The secure-aggregate contrast and willingness/utility/benefit endpoints are
secondary/exploratory unless a multiplicity plan is separately frozen. The new
reference implements counts and worst-case bounds only, not inference or power.

List collaboration/network exposure before assignment; units sharing authority
must be combined. Document offer contamination, vendor/common-governance changes,
cross-arm knowledge and deviations during follow-up. Primary analysis remains
by assignment; predeclared network-exposure/leave-cluster-out sensitivity is
descriptive if exposure violates the no-interference assumption. Report selection,
consent, attrition, interference, cost and capability limitations with every result.
No effect is established by the deterministic dry run.

## Review gates, synthetic rehearsal and open criteria

Outstanding prerequisites: accountable study owner and institutional/ethics/privacy
review; frozen lawful frame and eligibility/contribution/novelty rules; approved
consent/withdrawal/retention and adjudication forms; versioned functioning offers
and equivalent receipt semantics; feasibility and powered N/minimum-effect/
inference/resource plan; pre-recruitment registry lock and separate maintainer
authorization for outreach. These are exact review actions still required;
recruitment, contact, random assignment and real outcomes remain pending.

Run the closed synthetic report/schema rehearsal:

```sh
PYTHONPATH=.:src uv run --locked python -m specifications.data_outcomes.adoption_report --output OUTPUT.json
```

Six fake assigned units cover completed access, authorization refusal, authorized
nontransfer, withdrawal without outcome retention and missing novelty validation.
Each arm has two assigned units. Primary (positive,zero,missing) counts are
locality(1,1,0), secure-aggregate(0,1,1), verified-protected(1,0,1).
Rate bounds are[1/2,1/2],[0,1/2],[1/2,1]; contrast bounds[0,1/2]. Authorization
positives are1,1,2 respectively. These are synthetic accounting checks, not
effect estimates. Mutations test duplicate/missing/reassigned records, unauthorized
transfer, withdrawal retention, forged summaries and claims of real recruitment.

#105 disposition: causal design/selection/attrition/interference and separated
outcomes are specified for review; real consented authorized contributions and
causal analysis remain unexecuted. Public-benefit/generative claims remain
hypotheses. Keep #105 open until review, launch authorization and substantive
prospective evidence exist. No merge, outreach or approval is delegated to S03.
