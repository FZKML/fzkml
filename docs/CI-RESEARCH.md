# CPU and research lane contract

Local foundation checks use `./scripts/validate`. The mandatory CPU workflow
has foundation, genuine public/private/model proof, independent conformance and
registry jobs. `required-cpu` runs after any upstream outcome and requires every
mandatory job to succeed; skipped/cancelled/failed/timed-out jobs cannot satisfy
it. CPU jobs are bounded to 25 minutes (validate, proof) or 15 minutes
(conformance, registry); docs/CPU-LANES.md lists which job runs each part of
`./scripts/validate`. This describes the workflow gate, not activation of that
check in branch-protection settings.

The reviewed public-arithmetic adapter is available in `ci/proof-adapter.json`;
`./scripts/research proof` generates fresh CI-04 proof/conformance/negative
records. Core private-transition and fixed model proof commands are separate.
Metadata alone cannot establish genuine cryptography or an independent review.
CI-14/15 from PR #140 remain a separate pending integration as of main `1a8192f`.

## Current trusted CPU tiers

| Workflow/job | Entry/profile | Trigger | Limits |
| --- | --- | --- | --- |
| research.yml/nightly | nightly-adversarial | daily 03:17 UTC or no-input dispatch; main only | 15-minute job, one 600-second repetition, 2 runtime thread-pool settings, 1 MB input |
| language.yml/integration | integration | main push or integration dispatch | 30-minute job, one-profile matrix, max-parallel 1; profile timeout 900 seconds |
| language.yml/declared-unavailable | protocol-invariants (declared unavailable) | same trigger as integration | 30-minute job; reports the placeholder as unavailable, never as passed; profile timeout 120 seconds |
| language.yml/weekly | weekly-proof | Monday 04:43 UTC or weekly dispatch; main only | 15-minute job, three 240-second repetitions, 2 runtime thread-pool settings, 1 MB input |

Nightly and weekly profiles have separate fixed concurrency groups and do not
cancel an in-progress run. Dispatch accepts no arbitrary command, corpus or
profile; the integration workflow accepts only its two declared tiers. Runtime
pool environment limits do not independently cap Cargo build workers or every OS
thread. No GPU/self-hosted runner is selected. Profile allowlist code also caps
repetitions at 5, timeout at 900 seconds and input at 1 MB; no warmups are selected.

The protocol-invariants task remains explicitly unavailable and its inner
`./scripts/research run protocol-invariants` command still returns nonzero; it is
not a successful skipped experiment. Since OS-18 (#206, option A, pending explicit
maintainer approval of this wording under DEC-3) it runs in its own
`declared-unavailable` job instead of the integration matrix. That job concludes
successfully only when the inner command exits 1, the journal status is
`unavailable` and every repetition is `not-run`; any other result, including exit
0, fails it. The job summary and the reconciler print/record
`UNAVAILABLE — not run, not passed` (`reported_state:
unavailable-not-run-not-passed`). The job is not a CI-16/CI-17 gate, closes no
checkbox on #111 or #112, and must never be listed as passed in a gate
inventory. A green main run therefore means "no regression", not "protocol
invariants hold"; read the summary to see the unavailable profile. Nightly adds three separately labelled
reference-only model trials, whose local `reports/models` manifest is not in the
uploaded `research/` tree. Do not claim a retained model proof/performance bundle
from that step. Public report publication is a distinct protected workflow.

Approved public reports (`reports.yml`) start with an unprotected, read-only
`preflight` job (OS-23, #211): `python -m fzkml_ci.publication preflight` checks
the checked-in `ci/publication-policy.json` and exits 1 with
`publication-policy-human-review-pending` while `human_approval` is null, or with
`publication-producer-or-schema-drift` / `publication-policy-approval-drift`
when an approval no longer matches. The environment-gated `publish` job
`needs: preflight`, so the `public-reports` environment is requested only when
an approval exists and no run waits for a deployment review that cannot
authorize anything. Until a policy approver is named (DEC-10), every main push
therefore ends with a failed `preflight` and a skipped `publish`: an expected,
named red, not a regression.

The weekly lane (`language.yml/weekly`) produced the same underlying result.
On 2026-11-30 (46458551274) and 2026-12-07 (47863780256), its `Validate bounded
public artifact tree` step rejected the proof results with
`publication-review-pending` because they carry no publication approval. That
step now runs `classify-artifacts`. The step stays red for malformed evidence.
Valid but unapproved evidence is withheld: it is not uploaded, the step
succeeds, and the summary states the withholding. See
[research lane outcomes](CI-RESEARCH-OUTCOMES.md) for the three axes
(computation, journal validity, publication eligibility) and the codes.

Each run uploads an initial operational journal before execution. Journals are
atomically persisted with fsync after each transition. Raw command stdout is
discarded; failure emits a bounded profile/repetition reproducer. Always-running
summary/journal-validation steps attempt final retention, but uploads cannot be
guaranteed after runner loss or cancellation. Guarded public artifact validation
continues to reject unapproved scientific proof results; it is not an approval
bypass. Operational journals are uploaded separately from scientific candidates.
The `weekly` and `multiprocess-round` jobs also upload the failure reproducer on its
own, after `verify-reproducer` ties it to a failed repetition of that journal. A failed
round therefore leaves its journal and reproducer even though the report gate fails,
and a withheld weekly evidence tree no longer hides the reproducer. Neither file
contains command output, receipts or proof results.

The default-branch workflow_run reconciler has a 5-minute timeout, contents/actions
read permissions and no artifact execution/download. It records success, failure,
cancellation, timeout and skip conclusions without fabricating repetition data.
Without a journal it returns inconclusive/unknown even when the upstream job
succeeded. Reconcile v2 records the producer's run id, attempt, head SHA,
workflow and event, and the reconciling revision. It refuses metadata from
another run or attempt. Cancellation and an inferred timeout are reported as
separate terminations; see [research lane outcomes](CI-RESEARCH-OUTCOMES.md).
Diagnostics expire after 7 days; reconciliation after 14. Those durations are not
archival scientific retention. See [the integration audit](CI-INTEGRATION-AUDIT.md)
for actual hosted run IDs, artifact digests and remaining dependencies.

The GPU workflow has no GPU runner, provider credentials or provisioning code. It
fails after the protected `gpu-research` environment gate. A variable alone cannot
enable paid work. A later reviewed implementation must bind the default-branch
SHA and allowlisted profile; record provider, budget, maximum jobs/devices/time,
device/driver metadata, ephemeral isolation, scoped OIDC and provider-side TTL
cleanup that also survives cancellation/runner loss. Until those controls are
implemented and a maintainer authorizes the specific provider/budget, no GPU run
can occur. There is no GPU dependency in required CPU checks.

# Fair comparison policy

The qualified entry point is `./scripts/ci-evidence`, which invokes Session 01's
`fzkml_ci.evidence_gates.matched_benchmark`. It reuses the lower-level
`fzkml_ci.benchmark.compare` over the shared result schema, extended with
`benchmark` declarations (result 1.0.0 and 1.2.0; see [records](records.md)). Match relation/statement, numerical semantics,
security parameters, dataset/model versions, workload, quality threshold and
hardware. Backend identity may differ; unmatched proof statements cannot be ranked.
Security equivalence still requires human review. Declare warmups, cached work,
setup amortization, and all setup/compile, witness, proving, aggregation,
verification, transfer and total phases. Use setup for compilation; do not hide
precomputation. Mark unavailable/not-applicable phases explicitly. Declare peak
memory, proof size and communication, with reasons for unavailable values. Keep
failed, timed-out, excluded and retried repetitions in CI-04 records and count
resource use once. Do not average only successful runs without the failure count.

All shared-runner timing comparisons are diagnostic, with raw repetitions, sample
variance and failure counts. Strict regression thresholds require a separately
reviewed calibration on comparable hardware with a preregistered noise-aware
threshold, minimum repetitions and environment controls. No threshold is enabled
here. One circuit, model or machine cannot support a global fastest claim. The
policy supplies the CI side of FZK-R035/R036; it does not duplicate their experiments.


CI-21 additionally requires the exact planned repetition IDs, attempt 1, only
predeclared warmup exclusions and all attempts completed successfully with passed
quality. Missing attempts, retries, timeouts, failed quality and undeclared
exclusions are inconclusive and emit no comparison distribution. Unequal workload,
hardware or setup/cache/amortization policy is unmatched. Retain raw failed or
incomplete records even though they cannot satisfy this qualified comparison.

The lower-level compare helper can describe successful samples alongside failure
counts; that diagnostic alone does not satisfy CI-21. Do not use it as a bypass
for incomplete or survivor-only comparisons. Setup includes compile/precomputation;
online and total scope must be declared consistently. The validator checks phase
presence and matching declarations, not a universal additive total or the truth
of a producer's instrumentation. Reviewed cost boundaries and actual phase/resource
instrumentation remain obligations. The checked-in accepted comparison uses
controlled synthetic times and unavailable component phases, not CPU measurements.
