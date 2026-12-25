# Security and scientific assurance statement

Version: S03 assurance 1.1.0. Scope: `specifications/protocol-v1.json`, its named
relation profiles and the exact source/evidence records in `claims/`. The
statement is a proposed policy/specification, not an external audit or approval.

The [protocol threat contract](../specifications/protocol-v1.md) lists roles,
static coalition assumptions, permitted views, trusted setup/key/state services,
abort/recovery behavior and unsupported conditions. Candidate implementation
profiles are separately versioned: transparent numeric conformance, a joint
private-witness transition and protected aggregation have different disclosure
boundaries. A result from one does not establish another profile's guarantee.

## Profiles, adversaries and permitted leakage

Each row applies only to the exact file named by its digest. No row is a claim about
another profile, and none has an independent review.

| Profile and version | SHA-256 of the specification | Adversary considered | Trusted | Permitted leakage |
| --- | --- | --- | --- | --- |
| `m0-two-feature-v0.1`, [relation](../specs/m0/relation-v0.1.md); specified, no backend | `61fc98b1c0cc1ac95244db018d17a3ff14cdd5308ddc7f48e7f5cee778f3a4e2` | A prover submitting a false transition; a verifier trying to learn the witness | Setup, key registration | Statement, commitments, acceptance bit, dimensions, timing, identity, metadata |
| `fzknum-1.0.0`, [contract](../specs/numeric-contract-v1.json); transparent arithmetic | `87d097bb7c7af37def94289290fb53e996fc63094144150bc4b1e7112a8b50c0` | A prover submitting a false transition | Groth16 setup for the fixed circuit | Everything: records and updates are public inputs |
| `fzk-private-1.0.0-candidate`, [contract](../specs/private-transition-v1.json) | `def1e6e093e5897a99f572b8674a78e88af978f67a63fd2187f1913da6ce23ab` | A prover submitting a false transition; a verifier trying to learn the witness. The joint prover sees every witness | Setup; the caller supplies the expected context | Output state, commitments, context, timing |
| `protected-aggregation-v1-candidate`, [relation](../specs/aggregation-v2.json) | `bd5192eed652219c622aea4f3d840838d0045086e14caf9ffca3819dc6fd12ce` | Honest-but-curious coordinator; at most one of three recipients colluding and one unavailable; no robustness against harmful but valid updates | Issuer; one non-rollbackable authority; key custody; host and transport | Clean aggregate, weights, roster, commitments, acceptance and failure metadata; the coordinator also sees the weighted sum |

The implemented threat model of the last row is the
[pilot-a1 profile](../specs/profiles/pilot-a1.json), and the
[pilot observer table](../specs/privacy/observer-views-pilot-a1-v1.json) lists what each
role sees, field by field. Both describe one synthetic round on one host.

Missing specifications: adaptive corruption, refresh and erasures, recursive
composition, a complete-view differential-privacy mechanism, transport between hosts,
and a multi-operator deployment. The open work is listed in the
[obligation ledger](research/security-obligations.json).

## Assertions and their evidence

The evidence types are: **specification** (a stated requirement), **mathematical
argument** (derived, not checked by a proof kernel), **implementation test**,
**empirical evaluation**, **external audit** and **open hypothesis**. The status is the
registry's own. No row has an empirical evaluation or an external audit.

| Assertion | Registry entry | Evidence type | Status | Limitation |
| --- | --- | --- | --- | --- |
| Local transition target | `FZK-MS20261124-C07-REL-001` | specification | specified | M0 two-feature target; implementation evidence must name the distinct actual scalar relation |
| Local transition target, manuscript form | `FZK-MS20261124-C40-REL-001` | specification | specified | Same target; not the implemented relation |
| Commitment binding and hiding | `FZK-MS20261124-C04-SEC-001` | specification | planned | Conditional requirement; setup, entropy and implementation review remain open |
| Standalone proof security | `FZK-MS20261124-C05-SEC-001` | specification | planned | Conditional requirement; extraction and implementation review remain open |
| Payload and composition binding | `FZK-MS20261124-C14-SEC-001` | specification | planned | No full-system simulation or universal composition proof |
| State agreement and history | `FZK-MS20261124-C73-MATH-001` | mathematical argument | specified | Valid certificates do not by themselves prevent forks or establish freshness |
| Transcript accounting reference | `FZK-MS20261124-C47-LEDGER-001` | implementation test | tested | Synthetic declared-cost ledger; no deployed DP service |
| Gaussian geometry | `FZK-MS20261124-C75-GEOMETRY-001` | mathematical argument | specified | Exact analytic scope; no discrete sampler or adaptive-training theorem |
| Gaussian geometry reference code | `FZK-MS20261124-C75-REFERENCE-001` | implementation test | tested | Reference scope only |
| Benefit from more diverse or better-labelled data | `FZK-MS20261124-C77-HYP-001` | open hypothesis | planned | No learning outcome is established |
| Time and resources to a useful certified quality | `FZK-MS20261124-C80-HYP-001` | open hypothesis | planned | Preregistered evaluation not run |
| Adoption | `FZK-MS20261124-C80-ADOPT-001` | open hypothesis | planned | No adoption outcome is established |
| Private-transition witness privacy | No registry entry | implementation test | not claimed | Genuine proofs and mutation tests run in CI; hiding, setup and constraint review are open |
| Protected-aggregation confidentiality and conservation | No registry entry | implementation test | not claimed | Holds only under the trust column above and is limited by what the clean aggregate reveals |

The full IDs, assumptions, observer, privacy unit, source version, numerical
semantics, limitations and validation references are machine-readable in the
registry and traceability overlay. The validator distinguishes authored status,
test execution, empirical replication, formal-checker evidence and independent
review. Mathematical derivation/source inspection is not an independently checked
formal proof. An unsuccessful attack does not certify DP. Green CI establishes
only its named conformance checks and cannot confer cryptographic security,
production readiness, useful learning or truthful data.

Review history: source inspections on 2026-11-24 are recorded with document
revision, export digest, locators and limitations in `docs/research/`. Existing
hosted test observations are pinned to their run and source commit. There is no
formal proof/kernel artifact, independent protocol/privacy review or external
audit in the current catalog. Such records must include exact date, version,
scope, reviewer/checker, immutable artifacts and remaining assumptions before
their evidence category can be reported. Required independent review is governed
by `GOVERNANCE.md`; no merge or audit approval follows from this statement.

The [capability and release readiness inventory](ASSURANCE-READINESS.md)
records scoped implementation, main inclusion, CI execution and review
status separately.

Its pins are historical: they name the revision each observation was made at. Protocol
v2 (`specs/aggregation-v2.json`), the pilot profile and the observer table are on main,
but their reviewer dispositions are not recorded. The independent review packets cover
only the candidate each one pins ([packet v3](../reviews/fzk-r069-v3/README.md)), and no
reviewer is appointed.
