# Research lane outcomes: three separate axes

This page describes how the scheduled and main-branch research lanes
(`research.yml/nightly`, `language.yml/integration` and `language.yml/weekly`)
and the `research-reconcile.yml` reconciler report what happened. It is an
operational contract only. Nothing here makes a scientific, security or privacy
claim. No publication approval exists: `ci/publication-policy.json` is still
`proposed` with `human_approval: null`.

## The three axes

Each lane records three things separately, both in machine-readable JSON and in
the human job summary:

| Axis | Values | Source |
| --- | --- | --- |
| Computation | journal status (`completed`, `failed`, `unavailable`, ...) plus one status per repetition (`completed`, `failed`, `timed-out`, `cancelled`, `not-run`, ...); `unknown-without-journal` when the journal is missing or invalid | `research/journal.json` |
| Journal validity | `valid`, `invalid:<code>`, `missing` | the journal validator |
| Publication eligibility | `eligible`, `withheld:<code>`, `not-applicable`, `malformed:<code>` | the bounded public-tree validator |

The three axes are independent. A run whose proof computation completed can
still be withheld from publication, and a valid journal says nothing about
publication.

- `not-applicable`: the tree holds only the operational journal and reproducer
  files: no result rows (`proof-results*.json`) and no proof receipt
  (`proof-check.json`). Integration and nightly trees are in this state.
- `eligible`: every result row has `publication_review.approved: true` **and**
  `python -m fzkml_ci.publication preflight` passes, which means the policy is
  approved by a named human and producer and schema digests have not drifted.
  A row's own boolean alone is never enough.
- `withheld:<code>`: the tree is structurally valid, but either a row is not
  approved (`publication-review-pending`) or the policy preflight fails
  (`publication-policy-human-review-pending`, `publication-producer-or-schema-drift`,
  `publication-policy-approval-drift`, ...). A verified proof receipt without
  result rows beside it, as left when a weekly repetition fails after the
  receipt was written, has no approval of its own and is withheld as
  `proof-receipt-review-pending`.
- `malformed:<code>`: any structural or provenance failure, for example
  `journal-artifact-allowlist` (an unexpected file), `stale-journal-proof-results`
  (a result row bound to another source commit or run), `initial-journal-required`
  (no journal) or a schema code.

Codes are fixed identifiers. Records never echo file contents.

## What is red and what is withheld

| Publication state | Step `Validate bounded public artifact tree` | Evidence upload |
| --- | --- | --- |
| `malformed:<code>` | fails (red), after writing the outcome record | not uploaded |
| `withheld:<code>` | succeeds, and the summary says the evidence was withheld | not uploaded |
| `not-applicable` | succeeds | uploaded (journal-only tree, as before) |
| `eligible` | succeeds | uploaded |

The step runs `./scripts/research classify-artifacts --outcome research-outcome.json`.
It writes `research-outcome.json` (profile, source SHA, workflow run, attempt,
the three axes, `upload` and a `limitations` list), appends a section to
`$GITHUB_STEP_SUMMARY`, and writes `publication=<state>` and
`upload=true|false` to `$GITHUB_OUTPUT`. The `Upload evidence tree` step runs
only when the step succeeded **and** `upload == 'true'`. The `Upload outcome
record` step uploads `research-outcome.json` (artifact `outcome-<profile or
job>-<attempt>`, 7-day retention) whenever the file exists, including after a
malformed result.

`./scripts/research verify-artifacts` keeps its strict meaning. It succeeds only
for `eligible` or `not-applicable` trees. It now also refuses rows set to
`approved: true` while the policy is unapproved. The tree validator checks the
allowlist and size of every file first, in sorted order, then parses each file,
then binds result rows to the journal's source and run. Publication is checked
last. A malformed tree therefore reports its own code, never
`publication-review-pending`.

The declared-unavailable placeholder (`protocol-invariants`) keeps its explicit
wording, `UNAVAILABLE — not run, not passed`. It is never reported as success or
as a pass.

## Reconcile v2

`./scripts/research reconcile` reads metadata only. It never downloads or runs
artifacts. Its inputs are the attempt-scoped jobs list, the run attempt
(`actions/runs/$RUN_ID/attempts/$ATTEMPT`) and the producer workflow file. Only
the run fields it reads (id, attempt, head SHA, name, path, event, status,
conclusion) are kept; free text such as the head commit message is dropped
before validation, so a long or tab-containing commit message cannot abort
reconciliation. The
workflow file is fetched read-only through the contents API at the producer's
`head_sha` and parsed as data with `yaml.BaseLoader`. The expected run id,
attempt and SHA come from the `workflow_run` event. The workflow keeps the
permissions `contents: read` and `actions: read`.

The output is `version: 2` with:

- `provenance.producer`: workflow name, path, event, `run_id`, `run_attempt`,
  `head_sha`, status and conclusion.
- `provenance.reconciliation`: `revision` (`git rev-parse HEAD` of the
  reconcile checkout, which is `main`, not the producer SHA), plus `run_id` and
  `run_attempt` of the reconcile run (`local` outside Actions).
- Binding: reconcile refuses with `reconcile-provenance-mismatch` if the run's
  id, attempt or `head_sha`, or any job's `run_id`, `run_attempt` or `head_sha`,
  differs from the event. A rerun's attempts 1 and 2 are each bound to their own
  attempt.
- One record per job: id, name, status, conclusion, `elapsed_seconds`,
  `timeout_minutes` (from the producer workflow, matched by `name:` or job key,
  with a matrix suffix such as ` (integration)` stripped), `termination`, the
  three axes from step metadata, `reported_state` and
  `repetitions: unknown-without-journal`.
- `status: inconclusive`, because metadata alone never establishes a result.
  There is also a `producer_outcome` summary (run conclusion, jobs per
  termination, failed jobs) and a `limitations` list. A human summary is
  appended to `$GITHUB_STEP_SUMMARY`.

`termination` is one of `completed`, `cancelled`, `timed-out-inferred`,
`in-progress`, `skipped` or `unknown`. The value `timed-out-reported` is
reserved for a literal `timed_out` API conclusion, which this repository's
history has never shown. Step-derived axes are as follows.

- Computation comes from the `Execute ...` step: `completed(success)`,
  `completed(failure)`, `cancelled`, `skipped`, `in-progress` or
  `not-in-metadata`. For the declared-unavailable job that step succeeds only
  when the placeholder was not run, so its computation is `unavailable-not-run`
  (or `declared-unavailable-check-<step state>`), never `completed(success)`.
- Journal comes from `Validate operational journal separately` plus the journal
  upload: `valid-retained`, `missing` (either step not successful),
  `in-progress` or `not-in-metadata`.
- Publication comes from `Validate bounded public artifact tree` plus the
  evidence upload: `published`, `withheld` (gate succeeded, upload skipped,
  outcome record uploaded), `malformed (code in outcome record)` (gate failed,
  outcome record uploaded), `gate-failed (code not in metadata)` for runs from
  before this change, or `in-progress`. Only an `Upload outcome record` step
  that succeeded counts as a retained record: otherwise a failed gate is
  `gate-failed (no outcome record)` and a skipped evidence upload is
  `withheld (outcome record missing)`. For `multiprocess-round` it comes from
  the demo-report gate plus its upload: `projected-report-published` or
  `projected-report-missing`.

Upload steps are now named (`Upload initial journal`, `Upload operational
journal`, `Upload outcome record`, `Upload evidence tree`, `Upload public demo
report`). Historic unnamed `Run actions/upload-artifact@<sha>` steps are
attributed to the closest preceding validation step, so older runs still
classify. A declared-unavailable job keeps `unavailable-not-run-not-passed`
(success) or `declared-unavailable-check-<conclusion>`. A cancelled job is never
upgraded to success, even when every step succeeded.

### Limits of timeout inference

GitHub reports a job that hits `timeout-minutes` with conclusion `cancelled`,
the same value as a concurrency or manual cancellation. `timed-out-inferred`
means only that a cancelled job's elapsed time reached the producer's
`timeout-minutes`. It is an inference from timestamps, not a confirmation.
Confirmation would need check-run annotations ("The job has exceeded the
maximum execution time of ..."). Reading those requires `checks: read`, which
the reconciler does not hold. Granting it is a maintainer decision. If a job
has no `timeout-minutes`, nothing is inferred; GitHub's default limit is not
assumed.

## Findings that led to this change (Nov 30 and Dec 7)

- The weekly runs of 2026-11-30 (run 46458551274, `1a8192f`) and 2026-12-07
  (run 47863780256, `585f740`) both failed at `Validate bounded public artifact
  tree` with `publication-review-pending`. The computation completed (three of
  three repetitions) and the journal validated and was uploaded in both. The
  producer (`scripts/s04_proof.py`, `result_bundle`) always writes
  `publication_review.approved: false`, so every successful weekly run ended red
  while its evidence was correctly withheld. On Nov 30 the older error handler
  printed only a generic message. An offline reproduction at `1a8192f` shows the
  same code.
- The tree validator checked files in directory order and checked publication
  before the provenance binding. A wrong `source_commit` or an extra file could
  therefore be reported as `publication-review-pending`.
- A tree with bare `approved: true` rows passed while the policy was still
  proposed.
- The reconciler recorded no provenance. It reported timeouts and cancellations
  identically, stayed green for a failed producer, and could not attribute the
  unnamed upload steps.
- `research.yml/nightly` installed Rust with a raw `rustup` command instead of
  `source ./scripts/install-rust-toolchain`. It now uses the helper.

## What the next scheduled runs should show

These are expectations, not observations. The first hosted confirmation is
still pending.

- Weekly (`language.yml`, cron `43 4 * * 1`, next on Monday 2026-12-14): with
  the producer unchanged, the expected outcome is computation `completed`,
  journal `valid`, publication `withheld:publication-review-pending`, a
  successful public-tree step, no `evidence-weekly-<attempt>` artifact, and an
  `outcome-weekly-<attempt>` record. Reconcile should report the weekly job's
  publication as `withheld`.
- Nightly (`research.yml`, cron `17 3 * * *`): the expected outcome is
  publication `not-applicable`, an uploaded `evidence-nightly-<attempt>` journal
  tree, an `outcome-nightly-<attempt>` record, and Rust installed through the
  isolated helper. Locally, rustup 1.28.2 failed a self-update after installing
  into the helper's isolated `CARGO_HOME`. The hosted runner's rustup has not
  shown this in the jobs that already use the helper, so the first nightly is
  the confirmation.
- Publishing weekly evidence still requires a named human approval of
  `ci/publication-policy.json` (DEC-10) and the reviewed `reports.yml` path.
  This change does not add an approval route.
