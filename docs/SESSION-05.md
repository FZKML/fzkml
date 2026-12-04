# Session 05 operating-system handoff

Session 05 (S05) covers plan items OS-25 to OS-34 (#213 to #221) of the operating-system
issue plan. The work is in pull request
[FZKML/fzkml#222](https://github.com/FZKML/fzkml/pull/222) on branch
`claude/quirky-maxwell-ozkdap`. That PR closes none of these issues. Every OS item, its
stage (1 to 5), owner, entry condition and exit test is tracked in the coordination epic
[FZKML/fzkml#234](https://github.com/FZKML/fzkml/issues/234). The epic body is rendered
from `governance/os-epic-v1.json` into `governance/os-epic-v1.md` by
`scripts/check_os_epic.py --write`. Edit the JSON, not the issue body.

S05 adds templates, validators, specifications, design notes and tests. It adds no
runtime, protocol or cryptographic capability. Where a deliverable depends on files that
other sessions own and that are not on `main` (OS-01, OS-13, the S02 observer table), it
is checked against a proposed interface, and the dependency is recorded rather than
assumed.

## Deliverables

| Issue | Plan ID | Files | Check |
| --- | --- | --- | --- |
| #213 | OS-25 | `governance/pilot-readiness-v1.json`, `scripts/pilot_readiness.py` | `scripts/check_governance.py --pilot-readiness governance/pilot-readiness-v1.json` (the empty template fails by design) |
| #214 | OS-26 | `docs/ADR-003-RUNTIME-SCOPE.md`, `governance/os-epic-v1.json`, `governance/os-epic-v1.md` | `scripts/check_os_epic.py [issue export]` |
| #215 | OS-27 | `docs/OS-27-CONTEXT-STATE-V2.md` (design note; no v2 code) | `tests/test_os_protocol_notes.py` |
| #216 | OS-28 | `specs/packet-encoding-v1.json`; `compile_fail` doctests on `Packet` | `cargo test --release --locked -p fzkml-core --doc` |
| #217 | OS-29 | `crates/fzkml-core/src/aggregation/chain_tests.rs`, `docs/OS-29-RECEIPT-CHAIN.md` | `cargo test --release --locked -p fzkml-core --lib aggregation::chain_tests` |
| #218 | OS-31 | `ci/profiles/multiprocess-round.json`, `src/fzkml_ci/multiprocess.py`, `ci/proposed/research-multiprocess-job.yml` | `tests/test_multiprocess_ci.py` |
| #219 | OS-32 | `ci/publication-policy-round-v1.json` (`proposed`, null approval) | `tests/test_round_publication.py` |
| #220 | OS-33 | `specs/models/`, `promotions/`, `scripts/check_promotion.py` | `scripts/check_promotion.py specs/models promotions` |
| #221 | OS-34 | `docs/AUDITOR-GUIDE-PILOT-A1.md`, `evidence/auditor-walkthrough-v1.json` | `scripts/check_auditor_guide.py`, `tests/test_auditor_guide.py` |

`./scripts/validate` runs every check above except the #213 command: the template fails
until the maintainer completes it, so the validator's own tests in
`tests/test_governance.py` run instead.

## Interfaces with other sessions

- The accepted-round policy's public allowlist equals the OS-24 exporter's projection
  fields (`src/fzkml_ci/export.py`), and the policy forbids every field the exporter
  forbids. A test fails if the two drift apart.
- Step 4 of the auditor guide builds its export bundle from the synthetic stand-in round
  `ci/fixtures/export-round-pilot-a1-synthetic-v1`, not from a protocol run. The receipt
  steps stay pending until OS-13 (#201) lands, and the guide check fails once their
  commands exist.
- Proposed here and not yet agreed by their owners: the observer-table shape (S02-E1), the
  `demo-report.json` fields (OS-13, S03) and a `threat_model` field in the pilot profile
  (OS-01, S01).
- `compliance/files.json`, `scripts/validate`, publication-policy digests and the
  `ci-run` schema enum are files the issues assign to S04. S05 edited them only to
  register its own files.

## Open decisions

DEC-4 (runtime scope) is `undecided` in ADR-003, so the epic marks stages 3 to 5 blocked.
DEC-9 (release audience) and DEC-10 (an approver who is not the producer's author) keep
the round policy `proposed` with null approval and the auditor walkthrough a template.
No independent reviewer is appointed for the OS-27 note, the OS-28 construction or the
OS-31 workflow job (DEC-2).

## Limitations

A passing check shows that a record or template is consistent with its validator, not
that a pilot is ready, that a policy is approved or that a construction is secure. The
two-round chain tests are in-process evidence for ledger rules, not multi-process evidence.
