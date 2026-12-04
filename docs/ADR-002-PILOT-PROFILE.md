# ADR-002: Pilot profile pilot-a1 = protected-aggregation-v1-candidate

Status: proposed research decision (OS-01, #190). Open: DEC-1 (profile and privacy
label), DEC-6 (recipient operators) and DEC-7 (which relation digest is the
identifier) await the repository maintainer. This ADR records the defaults the
issue proposes; merging it does not record those decisions as taken.
Parent: #13. Overlaps #23 and #46 without changing their criteria.

## Decision

The first operating pilot uses registry profile `protected-aggregation-v1-candidate`
from `specifications/protocol-v1.json`, with the working label `pilot-a1`. One
machine-readable file, [`specs/profiles/pilot-a1.json`](../specs/profiles/pilot-a1.json),
fixes everything the registry entry does not: actor counts, thresholds, collusion
and availability bounds, trust in coordinator, issuer and authority, the numeric
encoding, the role-key rule, the release rule and the recipient-operator rule. It is
the single source for the pilot trust model; other areas cite it instead of
restating it.

The registry entry pins the file by SHA-256 (`pilot_profiles` in
`specifications/protocol-v1.json`) and `specifications/validate.py` fails on drift.
The Rust crate compiles the same bytes in (`fzkml_core::aggregation::PILOT_A1`)
and `Profile::load` accepts only those bytes.

`m0-two-feature-v0.1` (#13's four-client, two-feature text) is not replaced; it
stays a separate registry profile with stage `specified`.

## Rejection before work

`Profile::check(&Context)` covers what `Context` holds: version 1, three clients,
three recipients, one feature, `dense-rne-offset80-v1`, `sgd-rne-v1` (ties-to-even),
one local step, full state, no momentum or error feedback, parent model and
weights in range, collusion and unavailability bounds of one, and pairwise
distinct recipient, issuer and authority keys. `Profile::check_credential` adds the
credential-time rule: a client credential key is none of the recipient, issuer or
authority keys (client keys are not in `Context`; they arrive in `Credential`).
`Profile::context_from_json` rejects wrong role or feature counts before decoding.

All of these return `unsupported-profile` (registered in
`specs/rejection-codes-v1.json`). `Client::contribute` runs the check before any
proof, and `validate_contribution` runs it before any proof verification. These
two points are the only role-key reuse checks: the run manifest lists client
serials, not client keys. If S03 adds enrolled client keys to the manifest
(OS-10, #198), it calls the same function and returns the same code.

## Relation identifier (DEC-7, open)

Two digests describe `specs/aggregation-v1.json`:

| Digest | Rule | Role |
| --- | --- | --- |
| `relation_id` = `94ef9d86…afc6` | SHA-256(`protected-relation-v1` ‖ 0x00 ‖ serde_json string of the file text), `Parameters::relation_id()` | identifier used by code and key registry |
| `relation_file_sha256` = `7f0dd95e…a107` | plain SHA-256 of the file bytes | registry file pin (`implementation.sha256`) |

Recommended: keep the domain-separated `relation_id` as the identifier and the
plain digest as the file pin. The profile file records both, and
`validate.py` recomputes both from the same file. The maintainer has not yet
ruled on this; until DEC-7 is recorded this section is a recommendation.

## Reconciliation

| Item | Registry entry | pilot-a1 file | Code on this branch |
| --- | --- | --- | --- |
| Clients / recipients / threshold | in `specs/aggregation-v1.json` (3/3/2) | 3 / 3 / 2 | `Context` arrays of 3; `reconstruct` needs 2 |
| Colluding / unavailable recipients | prose | ≤1 / ≤1 | `Context::validate`, `Profile::check` |
| Coordinator, issuer, authority | prose | honest-but-curious / trusted / trusted non-rollbackable single writer | `Ledger` (single SQLite writer) |
| Numeric format | `fzknum-1.0.0` local step | fixed16, ties-to-even, inputs ±32, output ±80, full state | `local_update`, `State::validate` |
| Encoding | offset 80 | `dense-rne-offset80-v1` | `Context::validate` |
| DP | `unsupported` | `unsupported` | none |
| Recipient operators | none | DEC-6 wording (below) | not checkable in code |
| Observer views | generic views in `protocol-v1.md` | links S02-E1 `specs/privacy/observer-views-pilot-a1-v1.json` (not yet on main) | none |

Recipient-operator rule, in the wording of DEC-6: "Local synthetic round: roles may
be co-located on one host and no independence is claimed. Any multi-institution
run: three distinct operators, none of which operates a training client or the
coordinator. A recipient is always a separate role with its own key and is never
identified with a training client."

## Where contracts live

Contracts live in `specs/<name>-v<major>.json`; JSON Schemas live in
`schemas/<name>-<semver>.json`.

## Alternatives considered

- Pilot the M0 two-feature relation: rejected for now, no implementation exists.
- Pilot the joint private-transition profile: rejected; a joint prover learns all
  witnesses, which does not match a multi-client pilot.
- Put pilot parameters into `protocol-v1.json` directly: rejected; the registry
  stays generic and pins one file instead.

## Limitations

A research configuration. No production security, no DP, no robustness and no
independence between co-located roles is claimed. Aggregate privacy is
conditional on the collusion bound and on what the clean aggregate reveals. A
key-distinctness check does not show that two keys belong to different
institutions. This ADR does not reconcile the M0 rounding rule with the code and
changes no circuit, `specs/aggregation-v1.json`, `Context` or `State` (OS-27, #215).

Reproduce: `cargo test --release --locked -p fzkml-core --lib aggregation::tests::profile_`
and `PYTHONPATH=src uv run --locked python specifications/validate.py`.
