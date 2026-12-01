# Transport adapter conformance fixtures, version 1.0.0

Original synthetic #79 fixtures extend PR #125's global-only release contract.
Run from the repository root:

```sh
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_m4_contracts -v
```

The reusable gate is `specifications.m4.reference.check_topology`. A successful
return means only that the declared preconditions permit a release in this model;
a `ValueError` means abort, with no eligible release. The function emits no
payloads, shares or releases. No adapter, threshold cryptography, authenticated
ledger or network is executed. Optional availability arguments default to all
online for compatibility with the original fixtures; an adapter must supply
observed, authenticated availability rather than rely on those defaults.

## Fixed inputs and routes

The logical roster is c0 through c11, each once, with synthetic integer values
1 through 12 and weight 1. Denominator=12; sum=78; exact mean=13/2. These are
original public engineering values under Apache-2.0, not manuscript goldens.

| Fixture route | Groups (in order) | Relays required online |
| --- | --- | --- |
| direct79-v1 | [c0,...,c11] | none |
| three-relay79-v1 | [c0,c1,c2,c3], [c4,c5,c6,c7], [c8,c9,c10,c11] | relay0, relay1, relay2 |
| rerouted79-v1 | [c0,c3,c6,c9], [c1,c4,c7,c10], [c2,c5,c8,c11] | relay0, relay1, relay2 |

Every route conserves the twelve distinct identities, weight total and global
sum. Tests recompute those quantities from the fixed contributions. Weights and
payload authenticity are assumptions of these inputs, not validated production
receipts. The third route is a separate preflight configuration with all relays
online, not a mid-round failover experiment. A backend must authorize and bind
its routing configuration without changing the logical accepted context.

All routes use the same three recipient slots, recipient0 through recipient2,
representing three distinct security principals. Any two available authorized
recipients meet the global reconstruction threshold; at most one recipient may
be corrupt across the entire topology. Relays do not count toward that quorum.
There is no per-relay threshold reset, per-subgroup release or smaller cohort.
The reference checks supplied slot names/counts and declared collusion count;
it does not authenticate principals or inspect share/key holdings across roles.

## Allowed views and expected recipient views

These are permitted views for the future protected adapter, not observed network
transcripts. All fixture plaintexts are public to the Python test process.

| Role | Direct fixture | Three-relay and rerouted fixtures |
| --- | --- | --- |
| Client ci | Own input and its declared routing/acknowledgment metadata | Same logical input; metadata for its assigned relay |
| Coordinator | Declared routing metadata, opaque protected payloads; one authorized global output after all gates pass | Same logical permissions; no clear subgroup or individual value |
| Relay j | No relay role | Routing metadata and opaque protected payloads for its group; no clear individual update or subgroup sum |
| Each online recipient | Its own share of the global aggregate under the proposed backend; authorized final global output only after all gates pass | Same global share/reconstruction policy, independent of route; no subgroup shares or outputs |
| Unavailable recipient | No newly delivered share or output during that attempt; previously retained material must still be inventoried | Same rule |

The executable role-view declarations are coordinator=[global-release], with
each relay=[routing-metadata, opaque-payloads]. These labels are bounds, not
measured observations. The gate also permits declared metadata/opaque labels at
the coordinator and an authorized global-release label at a relay; this fixture
does not grant relays that final output. `recipient_views` are specified above,
not simulated shares. Before release, global-release denotes a conditional
permission, not a value already sent. On abort there is no new authorized output;
metadata, rejection/timing signals and retained shares are not thereby erased.
Opaque labels do not establish hiding, zero knowledge or differential privacy.

## Release eligibility and failure fixtures

Test `test_route_changes_preserve_cohort_sum_and_global_threshold` exhausts all
eight availability subsets of the three recipients for each of the three routes.
The same four subsets pass (three pairs and the full triple), and the same four
fail (empty and three singletons). All twelve clients and all required relays
are online in that sweep; declared corrupt recipient count is one.

| State | Direct | Three-relay (including rerouted) |
| --- | --- | --- |
| All clients/required relays online, 2 or 3 authorized recipients online | Eligible under declared policy | Eligible under the identical policy |
| All clients/required relays online, 0 or 1 recipient online | Abort: global-recipient-quorum-not-met | Same abort |
| All clients/recipients online, relay1 unavailable | Not a direct-route dependency; no relays required | Abort: relay-partition-requires-abort; remaining eight clients cannot form a release |
| Any client unavailable, even with recipient quorum | Abort: partition-or-dropout-requires-abort | Same abort, even if relays are online |
| Declared corrupt recipients=2 | Reject: reconstruction-threshold-exceeded | Same reject |
| recipient0 plus relay0 used as recipient quorum | Reject: global-recipient-quorum-not-met | Same reject; role aliases cannot add a slot |
| Individual-update or subgroup-sum added to any declared operator view | Reject: unauthorized-relay-observation | Same reject |

Test `test_relay_unavailability_aborts_without_cohort_shrink` separately removes
each of the three relays while keeping all twelve clients and all recipients
available. Each attempt raises the relay-partition error, without changing the
input roster, views, relay set or recipient set. An unlisted relay is also
rejected in both topologies. Restoring the original all-online inputs passes a
new preflight; restart/replay handling and actual recovery are not implemented.
There is no silent route bypass, cohort shrink, renormalization or partial sum
release. The original changed/duplicate-roster and client-dropout checks remain.

The original `test_subgroup_outputs_expose_extra_information` compares values
1,...,12 with a second input that adds 1 to c0 and subtracts 1 from c4. Both
global sums are 78, but the contiguous relay sums are [10,26,42] and [11,25,42].
Those partials are test-process calculations, never authorized relay outputs.
The counterexample demonstrates extra deterministic disclosure beyond the same
global sum, not a neighboring-dataset DP theorem or cryptographic security proof.

## Adapter checklist and acceptance disposition

| Conformance obligation | Current evidence | Adapter evidence still required |
| --- | --- | --- |
| Compare global-only output with subgroup disclosure (#79 criterion 1) | Executed equal-global/different-subgroup counterexample and forbidden-view mutations | Capture all role transcripts, keys/shares, logs, rejected attempts and recovery; independently review the observer/collusion argument |
| Conserve roster, weights, sum and denominator through routing (criterion 2) | Exact twelve-client direct/contiguous/interleaved fixture checks; changed/duplicate roster rejected | Bind authenticated accepted ledger, proof/payload/weights and release receipt; reject forged sums, omissions and unavailable committed payloads using #48's backend |
| Preserve global threshold, collusion and dropout policy (criterion 3) | Identical recipient-subset gates; each relay outage and client dropout abort; corruption threshold and unauthorized slots reject | Integrate real distinct-principal keys/shares and protected payloads; inventory cross-role holdings and reconstruction; prove no output before quorum/completion and at most one durable authorized release |
| Use the supplied routes/views as adapter conformance inputs | Bounded in-process Python checks only | Bind session/context/routing, authenticate availability, enforce permissions on actual bytes and fence retries/restarts without changing cohort or release policy |
| Report full-path costs and failure behavior | No transport measurements | Record actual transfer bytes, retries, traffic metadata, cold/warm setup, latency, RAM/disk, exclusions, failure states and repetitions under #63; compare equivalent global output |
| Review privacy and release boundaries | Explicit proposed policy; no independent review | #46 protected vertical slice, #52 witness/log visibility, #54 exact released-function sensitivity and full-topology independent cryptographic/privacy review |

The topology contract is `FZK-M4-R041-CONTRACT-001`; its registry status remains
specified-reference-checks-only with empty claim IDs. The new checks supplement
the existing report; that report's hierarchy-rejection count covers only its
original cases. Use the unittest receipt for the new cases. A future integrated
run must include the issue's complete schema-validated evidence manifest; unit
success does not supply that transport experiment. Historical manuscript/source
locators and all scientific evidence statuses are unchanged. Keep #79 open for
the substantive integration, measurement and independent-review criteria above.
