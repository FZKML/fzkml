# Benchmark, release and scheduled CPU integration audit

Audited main **`1a8192fb1552ae4e124ef305841e81f540079d43`** on 2026-12-01,
before editing. No shared workflow, validator, native implementation, schema,
dependency, policy approval, branch protection, tag or release is changed.

| PR | Reachability/content result |
| --- | --- |
| #68 | Original 221b1c1 is not an ancestor after rewritten history. Its benchmark helper and release workflow are byte-identical on main. Later #122 adds publication guards to release.py and replaces the old research matrix with current tiers. Do not reimport the old workflow. |
| #122 | 49a6f96 is an ancestor; merged through ad31b45. Its CI/research/release infrastructure is present. |
| #130 (s01) | Original 29093c6 is not an ancestor, but evidence_gates.py, scripts/ci-evidence and its fixture match byte-for-byte; rewritten merge 49a6f96 is reachable. |
| #140 | 71df3b0 remains open/unmerged and is not an ancestor. CI14/15 remain a separate maintainer integration, not assumed present. |

## #42 — Benchmark policy and CI-21

The qualified entry point already runs in main's CPU workflow:

```sh
mkdir -p reports/integration-audit
./scripts/ci-evidence --output "$PWD/reports/integration-audit/ci21"
```

With pinned tools/locked dependencies, this returned 0 on clean exact main and
executed 26 synthetic gates plus three actual bounded public arithmetic proofs.
The matched benchmark case returned **diagnostic**, not a winner or regression
verdict. The gate uses Session 01's `matched_benchmark`, which calls the original
`benchmark.compare`; no duplicate validator was added. The first output attempt
had an I/O error because the output parent did not exist; that log remains local.
Creating the parent above resolved it without changing the validator.

The existing deliberate rejection was also invoked directly:

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.evidence_gates --binary target/debug/fzkml-contract --mutation benchmark-scope
```

It returned 1 with `matched-benchmark: expected diagnostic, observed unmatched`.
The unequal statement reports `unmatched-scientific-workload`. Missing planned
attempts report `raw-attempt-ledger-incomplete`; retained timeout/failure reports
`failed-or-censored-attempt`; undeclared warmup/exclusion reports
`undeclared-exclusion`. All three are inconclusive without distributions.

| Dimension | Existing policy and qualified gate |
| --- | --- |
| Workload identity | Equal statement/relation, numerical/security/parameter identities, model/dataset versions, workload policy and hardware; backend names may differ. Security equivalence remains reviewed, not established by matching strings. |
| Setup versus online | Exact agreement on phase availability, setup amortization, cache, warmups and quality threshold. Declared measured phases must have measurements. Setup includes compile/precomputation; no hidden setup exclusion. |
| Failed/incomplete work | Preserve raw failures/retries/exclusions. CI-21 requires the exact planned single-attempt ledger, successful quality and only declared warmups; otherwise no qualified comparison. The low-level helper's successful-sample distributions/failure count are not a bypass. |
| Scope of acceptance | Synthetic timing inputs are controlled fixtures. Component phases/resources are explicitly unavailable. No new CPU speed measurement, universal additive-total check, calibrated strict threshold, or global fastest claim. |

The documentation now distinguishes the stricter CI-21 entry point from its
lower-level statistical helper. Producer phase/resource instrumentation and cost
boundaries still need review; the validator cannot prove their truth.

## #41 — Local release verification fixture

Reused `tests/test_ci_research.py::proof_fixture` with dummy artifact bytes,
the independently observed main SHA as the declared expected source, and a
`v0.0.0` **label only**. No Git tag was created. These are made-up successful
metadata records and fixture approval booleans: no real proof, built library,
human approval, release or attestation is asserted by this fixture.

The existing `inventory` and `verify(..., attest=False)` paths checked exact
file-set, regular-file/size limits, per-artifact SHA256, repository/workflow
constants, expected commit/tag and result-to-manifest source equality.

| Local case | Actual outcome |
| --- | --- |
| Consistent synthetic candidate | Byte integrity and declared-source consistency passed; still unattested and synthetic |
| Changed synthetic library bytes | `release-digest-mismatch` |
| Wrong independently expected source | `release-source-policy` |
| Changed result source, then correctly rehashed that file in the manifest | `results-source-mismatch` |
| Missing source.tar.gz | `release-extra-file` (the existing generic file-set mismatch code) |
| Schema 1.1 publication approval false | `publication-review-pending`; no inventory approval was invented |

The public CLI also returned 1 for the missing-artifact fixture before reaching
attestation calls:

```sh
./scripts/release-evidence verify reports/integration-audit/release/missing-artifact --tag v0.0.0 --commit 1a8192fb1552ae4e124ef305841e81f540079d43
```

Added regression tests for missing-artifact rejection before attestation and
source substitution that survives a recomputed file digest. They use the same
explicitly synthetic fixture; no mock attestation is counted as hosted evidence.
The production CLI has no digest-only bypass flag and was not reported as having
verified a real release.

Still not run, and required for a real release: actual reviewed publication
approval; protected tag
and default-branch ancestry; release-evidence environment authorization; real
library/manifest attestations, signature/issuer and trusted GitHub workflow/run
identity; expected source digest/ref and denial of self-hosted runners; publication
and independent retrieval. Local header equality cannot prove that dummy library
or archive bytes were built from that commit. Trusted hosted build provenance and
independent cryptographic/algorithmic review remain distinct requirements.

## #38 — Actual main-branch CPU tiers and evidence

Integration is **already present**. No replacement or duplicate workflow is
needed. `research.yml` runs the nightly-adversarial profile daily 03:17 UTC or
main-only no-input dispatch; `language.yml` has a fixed two-profile main
integration matrix and Monday 04:43 UTC/explicit weekly dispatch. `reports.yml`
is protected publication, not the bounded research lane.

| Tier | Existing bound/security controls |
| --- | --- |
| Nightly | ubuntu-24.04; 15-minute job; one 600-second profile repetition; 2 runtime pool settings; 1 MB input; fixed concurrency group; contents-read only |
| Weekly | ubuntu-24.04; 15-minute job; three 240-second repetitions; 2 runtime pools; fixed weekly concurrency; contents-read only |
| Main integration | 30-minute jobs; reviewed `[integration, protocol-invariants]` matrix; max-parallel 1; profile budgets 900/120 seconds; contents-read only |
| Reconciler | 5-minute job; contents/actions-read only; trusted main upstream guard; reads API job metadata, never executes/downloads run artifacts |

Actions are SHA-pinned; checkout credentials are not persisted. Default token
permissions are empty, with per-job read permissions. Runtime numerical pool
limits do not separately cap Cargo build workers/every OS thread. Initial/final
operational journals have 7-day retention; reconciliation has 14. Public scientific
upload requires its separate artifact-tree/publication guard. Always-running
upload is best effort, not a cancellation/runner-loss survival guarantee.

### Observed hosted receipts

All runs below use exact main SHA 1a8192f. Artifact ZIP hashes were matched to
GitHub's reported digests before inspecting one bounded JSON member; nothing
downloaded was executed.

* [Nightly 46433734428](https://github.com/FZKML/fzkml/actions/runs/46433734428)
  (2026-11-30) succeeded. Initial journal 15386561761 has repetition not-started;
  final journal 15386307001 records one completed 145.965156154-second operation,
  matching profile/run/attempt/source. Initial, final and evidence uploads exist,
  expiring 2026-12-07. The additional three model trials are explicitly reference-only;
  their `reports/models` manifest is not in the uploaded `research/` tree.
* [Weekly 46458551274](https://github.com/FZKML/fzkml/actions/runs/46458551274)
  failed at **Validate bounded public artifact tree**; scientific evidence upload
  skipped. Retained journal 15397058326 nonetheless records all three command
  repetitions completed (98.761847109, 1.016488358, 1.016371235 seconds). Those are
  operational command durations, not isolated proving benchmarks. The current
  producer emits approved=false and policy human approval is null; publication
  authorization is missing. The hosted CLI logs only a generic validation error,
  so the failure is not mislabelled as a cryptographic failure. No unapproved raw
  proof-results artifact was downloaded or published.
* [Main integration 45717479131](https://github.com/FZKML/fzkml/actions/runs/45717479131)
  passed `integration`, failed the deliberately unavailable `protocol-invariants`
  profile, and skipped weekly. The protocol implementation remains the exact
  missing dependency; a skipped weekly branch is not a completed experiment.
* [Nightly reconciler 46434262094](https://github.com/FZKML/fzkml/actions/runs/46434262094)
  succeeded, but its artifact 15386577226 is **inconclusive** with
  `unknown-without-journal`, even for upstream successful job 141900022755. The
  actual upstream job ID matches the nightly job. The JSON itself does not repeat
  upstream run/attempt/SHA/profile: preserve the API/artifact-name/journal join.
* [Skipped reconciler 46636246005](https://github.com/FZKML/fzkml/actions/runs/46636246005)
  has a skipped job and no executed steps. It is not evidence of reconciliation
  or successful repetitions. Replaying its API metadata through the existing
  reconciler returns inconclusive/unknown. The same holds for success/failure/
  cancelled/timed-out/skipped metadata without a journal; test coverage now
  explicitly includes skipped conclusions.

### Verification after a future reviewed landing

No workflow diff is needed in this PR. After any separate reviewed workflow or
profile change, run `./scripts/validate`, inspect the actual default-branch
workflow blob/SHA, then inspect the next scheduled run (or a maintainer-approved
bounded dispatch). Match the real event/source/run/attempt/profile; download only
bounded allowlisted JSON artifacts before expiry; verify ZIP/server digests and
journal schema; inspect failed/skipped steps and metadata-only reconciliation.
Never turn missing journals, an unavailable protocol, rejected publication or a
successful reconciler job into successful scientific evidence. Do not weaken
the guard to manufacture a green weekly run. CI14/15 landing remains with #140.

Local audit materials are in `reports/integration-audit/`; their digest inventory
and hosted references are [recorded here](ci-integration-audit.json). Raw timing/
proof/portal candidates and logs remain local. Scientific claim statuses,
publication policy approval and release/archive authorization are unchanged.
