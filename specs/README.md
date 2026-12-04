# Protocol specifications

`numeric-contract-v1.json` and NUMERIC-CONTRACT.md define the implemented tiny exact
public-input relation. It is not a complete federated security protocol. New
specifications must define version, inputs, witnesses, computation, numeric
encoding, trust model, assumptions, and failures.

M0 version 0.1 specifications cover [deployment](m0/deployment-v0.1.md), the
[standalone relation](m0/relation-v0.1.md), [measurement](m0/measurement-v0.1.md),
[fixtures](m0/fixtures-v0.1.md), [capabilities](m0/capabilities-v0.1.md) and the
[security target/open obligations](m0/security-v0.1.md). These are reviewable
targets, not an implemented or independently reviewed protected protocol.

The operating pilot `pilot-a1` is fixed by [profiles/pilot-a1.json](profiles/pilot-a1.json)
and [ADR-002](../docs/ADR-002-PILOT-PROFILE.md); the registry pins its digest. Rejection
codes for the contribution path are listed once in
[rejection-codes-v1.json](rejection-codes-v1.json). Contracts live in
`specs/<name>-v<major>.json`; JSON Schemas live in `schemas/<name>-<semver>.json`.

Contribution envelope v1 ([contribution-envelope-v1.json](contribution-envelope-v1.json)) is
checked by `fzkml-verify contribution` against the pinned profile, a local key registry
([key-file-v1.md](key-file-v1.md), `fzkml-keys`) and a trusted round file; checked-in
synthetic vectors are in [vectors/pilot-a1](vectors/pilot-a1/manifest.json).
