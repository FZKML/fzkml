# Session 05 operating-system handoff

Session 05 (S05) covers plan items OS-25 to OS-34 (#213 to #221) of the operating-system
issue plan. The first part was merged to `main` in pull request
[FZKML/fzkml#222](https://github.com/FZKML/fzkml/pull/222) (merge commit `93ca349`). The
second part, built once OS-13 (#201) reached `main` through #233, was merged in
[FZKML/fzkml#242](https://github.com/FZKML/fzkml/pull/242). The third part, after the
maintainer decisions of 2026-12-04 (DEC-2, 3, 4, 7, 8 and 9, recorded on #234), is on
branch `claude/quirky-maxwell-ozkdap`. Every OS item, its stage (1 to 5), owner, entry condition
and exit test is tracked in the coordination epic
[FZKML/fzkml#234](https://github.com/FZKML/fzkml/issues/234). The epic body is rendered
from `governance/os-epic-v1.json` into `governance/os-epic-v1.md` by
`scripts/check_os_epic.py --write`. Edit the JSON, not the issue body.

S05 adds templates, validators, specifications, design notes, tests, a CI lane and a
two-round demo option. Where a deliverable depends on files that other sessions own and
that are not on `main` (the S02 observer table, S01's registry entries), it is checked
against a proposed interface, and the dependency is recorded rather than assumed.

## Deliverables

| Issue | Plan ID | Files | Check |
| --- | --- | --- | --- |
| #213 | OS-25 | `governance/pilot-readiness-v1.json`, `scripts/pilot_readiness.py` | `scripts/check_governance.py --pilot-readiness governance/pilot-readiness-v1.json` (the empty template fails by design) |
| #214 | OS-26 | `docs/ADR-003-RUNTIME-SCOPE.md`, `governance/os-epic-v1.json`, `governance/os-epic-v1.md` | `scripts/check_os_epic.py [issue export]` |
| #215 | OS-27 | `specs/aggregation-v2.json`, Context/State v2 in `crates/fzkml-core/src/aggregation/`, `docs/OS-27-CONTEXT-STATE-V2.md` | `cargo test --release --locked -p fzkml-core aggregation::tests::v2`; `specifications/validate.py` |
| #216 | OS-28 | `specs/packet-encoding-v1.json`, `SealedPacket` (HPKE) in `aggregation/wire.rs`, recipient HPKE key files | `cargo test --release --locked -p fzkml-core sealed_packet`; `compile_fail` doctests |
| #217 | OS-29 | `aggregation/chain_tests.rs`, `verify_chain` in `aggregation/receipt.rs`, `fzkml-verify receipt --chain`, `fzkml-run demo --rounds 2`, `crates/fzkml-run/tests/chain.rs`, `docs/MULTIPROCESS-DEMO.md` | `cargo test --release --locked -p fzkml-run --features fault-injection --test chain`; `./scripts/demo-multiprocess DIR --rounds 2` |
| #218 | OS-31 | `ci/profiles/multiprocess-round.json`, `src/fzkml_ci/multiprocess.py`, job `multiprocess-round` in `.github/workflows/research.yml` | `tests/test_multiprocess_ci.py`; `./scripts/research run multiprocess-round && ./scripts/research verify-demo-report` |
| #219 | OS-32 | `ci/publication-policy-round-v1.json` (`proposed`, null approval) | `tests/test_round_publication.py` |
| #220 | OS-33 | `specs/models/`, `promotions/` (with the #148 candidate), `scripts/check_promotion.py`; model identifiers in the proved context (OS-27) | `scripts/check_promotion.py specs/models promotions`; `aggregation::tests::v2::unregistered_model_version_rejected_by_relation` |
| #148 | — | `experiments/s03_paired_cell/` (paired local/federated cell) | `experiments/s03_paired_cell/paired_cell.py check` |
| #221 | OS-34 | `docs/AUDITOR-GUIDE-PILOT-A1.md`, `evidence/auditor-walkthrough-v1.json` | `scripts/check_auditor_guide.py`, `tests/test_auditor_guide.py` |

`./scripts/validate` runs every Python check above except the #213 command: the template
fails until the maintainer completes it, so the validator's own tests in
`tests/test_governance.py` run instead. The Rust tests run in the CPU workflow.

## Interfaces with other sessions

- The accepted-round policy's public allowlist equals the OS-24 exporter's projection
  fields (`src/fzkml_ci/export.py`), and the policy forbids every field the exporter
  forbids. It binds the receipt schema, `receipt.rs` and `fzkml-verify.rs` by digest; only
  the observer table (S02-E1) is still pending, and a test fails once it lands unbound.
- The multiprocess-round lane runs `scripts/demo-multiprocess --rounds 2` in the ignored
  `.tools/multiprocess-ci` directory and uploads only a projection of its report
  (`research/demo-a1/demo-report.json`, #235). Weighted sums, receipts and the coordinator
  view stay internal. Each round is checked against the gate's own exact oracle.
- The auditor guide's four steps are runnable; the receipt steps use the OS-13 demo and
  `fzkml-verify receipt`, and the bundle step the synthetic stand-in round
  `ci/fixtures/export-round-pilot-a1-synthetic-v1`, not a protocol run.
- The readiness checklist copies its threat model from
  `specs/profiles/pilot-a1.json#/privacy/aggregate_privacy`, the condition the pinned
  profile states.
- New rejection codes from the chain verifier are in `specs/rejection-codes-v1.json`
  (required by `tests/test_rejection_codes.py`) and, with `unregistered-model`, in the
  request file `specs/run/rejection-codes-request-v1.json` for S01.
- `compliance/files.json`, `scripts/validate`, publication-policy digests and workflow
  digests are files the issues assign to S04. S05 edited them only for its own files.

## Decisions and what stays open

Decided on 2026-12-04 by the maintainer: DEC-4 (runtime in scope, ADR-003), DEC-7
(Context/State v2, implemented), DEC-8 (the `hpke` dependency, implemented), DEC-3 (#148
lands), DEC-9 (release audience at the default) and DEC-2 (the maintainer reviews; that is
not independent review). Still open: DEC-10, an approver who is not the producer's author,
keeps both publication policies `proposed` with null approval, the auditor walkthrough a
template and every promotion without an approver. The #148 result is a promotion
candidate that the only preregistered bound (MSE <= 0.05) rejects; another threshold is a
maintainer decision. Participants, reviewer and incident owner for the readiness
checklist, and the data-policy retention periods and rights owner, are not named. No
cryptographer has reviewed the v2 relation or the HPKE construction (#107).

## Limitations

A passing check shows that a record or template is consistent with its validator, not
that a pilot is ready, that a policy is approved or that a construction is secure. The v2 relation and the HPKE sealing are
implemented and tested but unreviewed, and the operator generates every recipient key. The
two-round chain shows order under one trusted, non-rollbackable authority on one host
with synthetic inputs, not global consistency or liveness, and nothing beyond two rounds.
A green multiprocess-round job shows the round ran on one runner; it is not a security or
privacy finding.
