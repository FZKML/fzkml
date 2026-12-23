# Default-branch gate reachability

For #149, reproduce the checked-in observation from a checkout containing
the audited main revision and with the project’s locked tools installed.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.gate_reachability \
  --revision 167d1c300b0029c97c741ce0850c8b70148ddcfd \
  --inventory ci/gate-inventory-v1.json \
  --observations ci/gate-observations-167d1c3.json
```

Omitting `--observations` inspects the implementation blob and the exact
named workflow/job/step/command in the pinned tree, with hosted execution
marked unavailable. The command makes no network calls. The fixture tests
cover session-only, committed without workflow invocation, invoked without a
receipt, a synthetic merge checkout, a skipped step and confirmed execution.

Both CI-14 and CI-15 are reachable through the integration in PR #140.
The Actions API identifies the run as a push to main. The job logs separately
identify the actual checkout as the same SHA. The conformance and proof steps
both passed. This is a record of functional gate execution. The CPU run's
`required-cpu` job passed, while the branch protection API listed only
`governance` and `dco` as required contexts at inspection.
[Main CPU run](https://github.com/FZKML/fzkml/actions/runs/47098090522),
[CI-14 job](https://github.com/FZKML/fzkml/actions/runs/47098090522/job/144224325931),
[CI-15 job](https://github.com/FZKML/fzkml/actions/runs/47098090522/job/144224325883).

The subsequent main checkout `7a0f7457be694f066e08320f8fd134bfadeb8916`
also passed both gates. Supply that SHA with
`--observations ci/gate-observations-7a0f745.json` to inspect the newer run.
[CI-14 job](https://github.com/FZKML/fzkml/actions/runs/47103069025/job/144241560885),
[CI-15 job](https://github.com/FZKML/fzkml/actions/runs/47103069025/job/144241561264).

## Execution states and default-branch reachability

Pass `--default-ref origin/main` to also check that the pinned revision is in
main's history. A revision that is not, such as an open PR head, reports
`revision_on_default_branch: false` and every gate `not-on-default-branch`,
whatever receipts are supplied. Without `--default-ref` the report says that
reachability was not checked.

Each gate's `execution` is one of:

| Value | Meaning |
| --- | --- |
| `successful` | A receipt for this exact revision, accepted event and `main` has job and step `success`. |
| `failed` | The latest exact receipt has a failing job or step. |
| `cancelled` | The latest exact receipt was cancelled. |
| `skipped` | The latest exact receipt skipped the job or the gate step. |
| `waiting` | The latest exact receipt is queued or in progress (`job_status` other than `completed`). |
| `pending` | A scheduled gate with no receipt for this revision yet. It is never reported as passed. |
| `mismatched` | Receipts exist but none is for this revision. Each one names why: `source-commit-differs`, `synthetic-merge-checkout`, `event-not-accepted` or `not-default-branch`. |
| `unavailable` | A push gate with no receipt supplied. |
| `unverified` | The implementation file or the exact workflow step is missing at this revision. |
| `not-on-default-branch` | The revision is not in the history of `--default-ref`. |

Each inventory row also names its issue, the artifacts it writes, when it passes, when it
fails, what a success does not show (`limits`) and the prerequisite issues
(`prerequisites`). A renamed step lists its former name in `earlier_steps`, so receipts from
before the rename still count for the revision they ran on. An unnamed step has the name
Actions shows, `Run <command>`.

An inventory row may list `events`. The default is `["push"]`. The OS-31
multi-process round (#218) runs only on `schedule` and `workflow_dispatch`,
so a push receipt for it is `mismatched`, and before the next scheduled run a
new main revision reports it `pending`.

## Main `6bf5c64` (2026-12-08)

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.gate_reachability \
  --revision 6bf5c64463dd7bc508f8f199e00d532de09d4eb6 \
  --inventory ci/gate-inventory-v1.json \
  --observations ci/gate-observations-6bf5c64.json \
  --default-ref origin/main
```

All three gates report `successful`. The job logs record the checkout
`git log -1` as `6bf5c64463dd7bc508f8f199e00d532de09d4eb6` for each job.
[CI-14 job](https://github.com/FZKML/fzkml/actions/runs/48070260404/job/147490897872)
and [CI-15 job](https://github.com/FZKML/fzkml/actions/runs/48070260404/job/147490897457)
ran on the push. The [OS-31 job](https://github.com/FZKML/fzkml/actions/runs/48084056504/job/147539604594)
ran on the schedule. Its gate step logged `completed
source_sha=6bf5c64463dd7bc508f8f199e00d532de09d4eb6 rounds=2 models=9,10
mutations_rejected=10/10 chain_mutations=5` and uploaded artifact
`demo-report-1` with digest
`sha256:e675d8f4021f073b26bb3806498fac689eb9b9e0eb84e40d195d698f54cc6996`.

These receipts show that each gate step ran and exited zero on one hosted
runner at that revision. They are not evidence for a scientific, security or
privacy claim, and none of these jobs is a required status check.

## Main `2396e00` (2026-12-10)

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.gate_reachability \
  --revision 2396e0062305105eb61f170100f7de9fa0845972 \
  --inventory ci/gate-inventory-v1.json \
  --observations ci/gate-observations-2396e00.json \
  --default-ref origin/main
```

CI-14 and CI-15 report `successful` from the push run
[48442879786](https://github.com/FZKML/fzkml/actions/runs/48442879786)
([CI-14 job](https://github.com/FZKML/fzkml/actions/runs/48442879786/job/148798891356),
[CI-15 job](https://github.com/FZKML/fzkml/actions/runs/48442879786/job/148798891223));
both job logs fetch exactly `2396e0062305105eb61f170100f7de9fa0845972`. OS-31
reports `pending`: no scheduled research run had started at that revision when
this was recorded, and a push receipt cannot stand in for it. The `6bf5c64`
observations checked against this revision report every gate `mismatched` with
`source-commit-differs`, as designed. The same limits apply as above.

## Gate dispositions for CI-14 to CI-25 and OS-31

`ci/gate-inventory-v1.json` has a row for each gate that a hosted workflow step really
runs. A gate with two rows has a reference part and a part on the native binaries.
`limits` says what a success does not show. All CPU rows are in jobs that the required
`required-cpu` check aggregates; OS-31 runs only on the schedule.

| Gate | Hosted by | Open part |
| --- | --- | --- |
| CI-14, CI-15 | `scripts/assurance golden`, `proof` | none in the gate; prerequisite review is recorded in the issues |
| CI-16, CI-17 | `scripts/assurance contracts`; named native tests in `scripts/validate-aggregation` | reference traces are not replayed step by step against the ledger |
| CI-18 | `scripts/assurance contracts`; canary harness in `scripts/validate-aggregation` | three harness checks are `unsupported`, so its outcome is `incomplete` |
| CI-19, CI-22 | `scripts/validate` | theorem and native lineage review |
| CI-20 | `scripts/assurance contracts` | no approved matrix exists |
| CI-21, CI-23, CI-24, CI-25 | `scripts/ci-evidence` | synthetic inputs; nothing is published |
| OS-31 | `scripts/research verify-demo-report` | schedule and manual dispatch only |
| Recovery (five `RECOVERY-` rows) | native tests in `scripts/validate-aggregation`; queue tests in `scripts/validate` | one host; power loss and disk faults are not simulated |

The GPU lane (#40) and tagged release (#41) have no row: neither has a successful hosted
execution to observe. Rows added after a revision report `unverified` for that revision,
because its workflow does not contain the step.

## Main `4d7fb55` (2026-12-23)

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.gate_reachability \
  --revision 4d7fb55ca82ac1a9bb759664344aa2558548bf4a \
  --inventory ci/gate-inventory-v1.json \
  --observations ci/gate-observations-4d7fb55.json \
  --default-ref origin/main
```

[CPU run 51382895523](https://github.com/FZKML/fzkml/actions/runs/51382895523) is the push of
this commit. The log of each job shows `git log -1` as
`4d7fb55ca82ac1a9bb759664344aa2558548bf4a`.

| Result | Gates |
| --- | --- |
| `successful` | CI-14, CI-15, CI-18-native, CI-19, CI-21 to CI-25, and the five recovery rows |
| `unverified` | CI-16, CI-17, CI-18-reference, CI-20: their files or steps are not on `main` at this commit |
| `pending` | OS-31: no scheduled run of this commit yet |

OS-31 last passed on the schedule at `8218480285d685a6b10404e831a7b0cce1fa8163`
([job](https://github.com/FZKML/fzkml/actions/runs/51308818259/job/158502342168),
`ci/gate-observations-8218480.json`). Its log reports two rounds, 10 of 10 receipt mutations
refused and five chain mutations refused. Its artifact `demo-report-1` has digest
`sha256:b5690d3c9b3e0fdd496fa80e6b083f20029a0f3d784d6fec13901b6623f624d4` and expires on
2026-12-30.

`CI-18-native` succeeds as a step while its harness outcome is `incomplete`. The two are
different statements, and only the first one is recorded here.

## Pull request runs test a merge commit

On a `pull_request` event GitHub checks out `refs/pull/N/merge`, a temporary merge of the
head into `main`. `GITHUB_SHA`, and so the source commit in a receipt, is that merge commit
and not the head. The merge commit is never in the history of `main`, so the report names such
a receipt `synthetic-merge-checkout` and never counts it as a run of `main`.

Checked on 2026-12-23 by comparing Git trees:

- **Up-to-date head:** the merge commit has exactly the files of the head. This held for
  every open pull request that contained `main`.
- **Head behind `main`:** the tested files differ from the head as soon as the base GitHub
  merged with has moved. The head SHA alone then does not say what was tested.
- **After the merge:** for 133 of the 134 pull requests merged into `main`, the merge commit on
  `main` has the files of the final head. The exception, #302, reached `main` inside #306.

Branch protection requires an up-to-date branch, so a merged pull request has been tested on
the files that `main` receives. The commit ID still differs. Evidence for `main` therefore
comes only from the push or scheduled run of the `main` commit itself.
