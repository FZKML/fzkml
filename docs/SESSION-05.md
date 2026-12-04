# Session 05 operating-system handoff

Session 05 (S05) covers plan items OS-25 to OS-34 (#213 to #221) of the operating-system
issue plan. The first part was merged to `main` in pull request
[FZKML/fzkml#222](https://github.com/FZKML/fzkml/pull/222) (merge commit `93ca349`). The
second part, built once OS-13 (#201) reached `main` through #233, is on branch
`claude/quirky-maxwell-ozkdap`. Every OS item, its stage (1 to 5), owner, entry condition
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
| #215 | OS-27 | `docs/OS-27-CONTEXT-STATE-V2.md` (design note; no v2 code) | `tests/test_os_protocol_notes.py` |
| #216 | OS-28 | `specs/packet-encoding-v1.json`; `compile_fail` doctests on `Packet` | `cargo test --release --locked -p fzkml-core --doc` |
| #217 | OS-29 | `aggregation/chain_tests.rs`, `verify_chain` in `aggregation/receipt.rs`, `fzkml-verify receipt --chain`, `fzkml-run demo --rounds 2`, `crates/fzkml-run/tests/chain.rs`, `docs/MULTIPROCESS-DEMO.md` | `cargo test --release --locked -p fzkml-run --features fault-injection --test chain`; `./scripts/demo-multiprocess DIR --rounds 2` |
| #218 | OS-31 | `ci/profiles/multiprocess-round.json`, `src/fzkml_ci/multiprocess.py`, job `multiprocess-round` in `.github/workflows/research.yml` | `tests/test_multiprocess_ci.py`; `./scripts/research run multiprocess-round && ./scripts/research verify-demo-report` |
| #219 | OS-32 | `ci/publication-policy-round-v1.json` (`proposed`, null approval) | `tests/test_round_publication.py` |
| #220 | OS-33 | `specs/models/`, `promotions/`, `scripts/check_promotion.py`; `model` in the run manifest (`crates/fzkml-run/src/api.rs`) | `scripts/check_promotion.py specs/models promotions`; `api::tests::manifest_with_unregistered_model_version_refused_at_start` |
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

## Open decisions

DEC-4 (runtime scope) is `undecided` in ADR-003, so the epic marks stages 3 to 5 blocked.
DEC-7 decides Context/State v2 (OS-27); until then the model identifiers and the profile
binding travel in the signed manifest, outside the proved context. DEC-8 (a new
dependency) gates the OS-28 seal/open code. DEC-9 (release audience) and DEC-10 (an
approver who is not the producer's author) keep the round policy `proposed` with null
approval and the auditor walkthrough a template. No independent reviewer is appointed for
the OS-27 note, the OS-28 construction or the research workflow job (DEC-2). Participants,
reviewer and incident owner for the readiness checklist, and a promotion approver, are
maintainer decisions.

## Limitations

A passing check shows that a record or template is consistent with its validator, not
that a pilot is ready, that a policy is approved or that a construction is secure. The
two-round chain shows order under one trusted, non-rollbackable authority on one host
with synthetic inputs, not global consistency or liveness, and nothing beyond two rounds.
A green multiprocess-round job shows the round ran on one runner; it is not a security or
privacy finding.
