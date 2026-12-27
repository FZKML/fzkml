# CPU lanes: what each required job runs

`./scripts/validate` is the canonical local entry point and runs every lane.
The CPU workflow (`.github/workflows/cpu.yml`, workflow name "CPU validation")
runs the same work across its four required jobs in parallel. `required-cpu`
passes only when all four succeed. The job names are unchanged.

| Job (check name) | Runs | Lanes of `./scripts/validate` |
| --- | --- | --- |
| `validate` | `./scripts/validate` with `FZKML_VALIDATE_SKIP="governance registry release"`, then `ci-evidence`, `build-public-report`, `reproduce --contract-only`, and the job summary | everything except the three skipped lanes |
| `proof` | genuine tiny-reference, private, model and CI-15 proofs, then `./scripts/validate-release` and `./scripts/validate-aggregation` | `release` |
| `conformance` | unchanged: conformance research profile and CI-14 goldens | none |
| `registry` | `./scripts/validate-registry` | `registry` |
| `required-cpu` | lists each job's result in its step summary and fails unless all four are `success` | none |
| `governance` (governance.yml, a separate required check) | its own governance, citation, governance-test and source-archive checks | `governance` (the same three checks) |

`FZKML_VALIDATE_SKIP` accepts only `governance`, `registry` and `release`.
`tests/test_cpu_lanes.py` requires each skipped lane to run in another job that
`required-cpu` needs (or, for `governance`, in the governance workflow). That step
must have no `if` and no `continue-on-error`. Every command of the old `validate`
job still runs in a required job. The table above is the whole map.

## Duplicated work found at 2396e00

| Work | Where it ran | Change |
| --- | --- | --- |
| `check_governance.py`, `check_citation.py`, `test_governance.py` | `validate` and the governance job | `validate` skips the governance lane in CI; the governance job, a required check, runs it |
| `check_research.py` and `specifications/validate.py` | `validate` (with `--check-report`) and `registry` | the registry job runs the registry lane: the `--check-report` superset and both registry test files |
| Release builds of the `fzkml-core` dependencies | `validate` (release lane and `validate-aggregation`) and `proof` (`s04-private`, `models`, `assurance proof`) | the release lane and `validate-aggregation` run in `proof`, which has already built them |
| `cargo build --release -p fzkml-assurance -p fzkml-core --bin fzkml-assurance --bin fzkml-contract` | `validate` release lane and `./scripts/assurance proof` in `proof` | now the same job; the second build is a no-op |
| `fzkml-core` unit tests | debug in `validate`, release in `validate-aggregation` | kept: the debug run checks debug assertions and overflow; it now builds at optimisation level 1 |
| Debug and release `fzkml-contract` | `validate` (`ci-evidence`) and `conformance` (`s04-conformance`) | kept: separate jobs, each needs its own binary |
| Toolchain install (about 10 s) | every job | kept: no cache is allowed (`privilege-or-cache-boundary`) |

The debug `cargo test` took 510 s of the old job's 1199 s. 409 s of that was the
`fzkml-core` unit tests: about 25 Groth16 tests that run at optimisation level 0.
`CARGO_PROFILE_DEV_OPT_LEVEL=1` changes code generation only. The dev profile
keeps `debug-assertions` and `overflow-checks` on, so the same
`cfg(debug_assertions)` test set runs (68 passed, 35 ignored in both). The 35
ignored tests already carry the existing "Groth16 proofs; runs in release
(scripts/validate-aggregation)" attribute.

## Measurements

Local replay, one job at a time from an empty `target/`: 4 vCPU, Rust 1.85.1,
uv 0.9.11, Python 3.11.14. Before is 2396e00, after is this branch. Seconds
exclude checkout and tool installation, which take about 25 s on a hosted runner
and are the same in every job.

| Job | Before | After | Change |
| --- | ---: | ---: | ---: |
| `validate` | 1199 | 323 | −876 |
| `proof` | 244 | 435 | +191 |
| `conformance` | 141 | 141 | unchanged (measured once) |
| `registry` | 1 | 11 | +10 |
| Elapsed (slowest job) | 1199 | 435 | −764 (−64 %) |
| Runner time (sum of jobs) | 1585 | 910 | −675 (−43 %) |

Before, `validate` broke down as: `./scripts/validate` 929 (debug `cargo test` 510,
`test_export.py` 118, `clippy` 60, `test_auditor_guide.py` 41), `ci-evidence` 38,
`validate-aggregation` 205, `reproduce` 18. After, `./scripts/validate` takes 281;
in `proof`, the release lane takes 77 and `validate-aggregation` 180.

The before `proof` replay overlapped other local work. Its `research run
tiny-reference` took 153 s, against 105 s in the after replay of the same
command, so `proof`'s +191 s may be understated by up to about 50 s.

**Regressions.** `proof` becomes the slowest job, at +191 s. `registry` gains 10 s
because it now also runs `test_research.py` and `test_specification_registry.py`.
No job's runner time regresses beyond these two, and the total falls by 675 s.
`proof`'s timeout rises from 15 to 25 minutes to match `validate`.

Hosted baseline, eight push runs on main (48297115192 to 48442879786):
`validate` took 740 to 1280 s. Five runs took 740–880 s and three took 1267–1280 s.
Its `./scripts/validate` step took 521–939 s and `validate-aggregation`
169–270 s. `registry` took 21–30 s, `proof` 138–223 s and `conformance` 123–136 s.
The first hosted run of this branch, run 48559155712, tested the pull-request
merge with main 0ed9153. That merge includes #364 and #296, so `fzkml-core` has
71 debug tests, 42 of them ignored. It is one sample:

| Job | Main run 48442879786 (2396e00) | Run 48559155712 (this branch) |
| --- | ---: | ---: |
| `validate` | 880 (`./scripts/validate` 630, `validate-aggregation` 192) | 396 (`./scripts/validate` 323) |
| `proof` | 178 | 448 (`validate-release` 62, `validate-aggregation` 205) |
| `conformance` | 124 | 136 |
| `registry` | 21 | 38 |
| `required-cpu` | 3 | 3 |
| Workflow elapsed | 888 | 457 |
| Runner time (sum of jobs) | 1206 | 1021 |

Hosted regressions: `proof` +270 s and `registry` +17 s. The total runner time
of 1021 s is below every one of the eight main runs (1094 to 1655 s).

## Failure and duration visibility

`scripts/validate-timing` is sourced by `./scripts/validate`, its lanes and
`validate-aggregation`. On exit it prints the result and the first failing
command with its line and exit status. It also lists the twelve slowest commands
with their seconds, in the job's step summary and on stderr. Command text is the
script's own line before expansion, so no variable value is printed. When an
`exit` ends the script without an error trap, the report names the last command
that started. `required-cpu` lists each job's result (`success`, `failure`,
`cancelled`, `skipped` or `missing`) and names every job that did not succeed.
GitHub shows each job's own duration.

## Test entry points

`scripts/check_test_entrypoints.py` reads `ci/test-entrypoints-v1.json`. Each
entry point must be invoked by the workflow job it names, in a step without `if`
or `continue-on-error`, and that job must be in `required-cpu`'s `needs`. The
check expands every `unittest discover -s tests -p …` pattern and
`unittest tests.…` module those entry points run. Every `tests/test_*.py` file
must be selected by a pull-request entry point, or be listed under `main_only`
with a reason. Every workspace package must be covered by a `cargo test` in a
pull-request entry point. Stale and missing `main_only` entries fail, and so
does a commented-out line. `tests/test_test_entrypoints.py` holds controlled
fixtures, including an orphaned test that must fail.

The same rule holds for lint, format and types. `scripts/validate` runs Ruff on the
whole tree and strict mypy on every directory that holds Python, and
`scripts/validate-language` type-checks the three files that import torch, which only
the main-push language tier installs. `tests/test_python_checks.py` asks both tools which
files those commands select and compares the result with `git ls-files`. A tracked `.py`
file that no command checks must be listed in `ci/python-check-exclusions-v1.json` with a
reason and the retained artifact that pins its digest. No file is excluded from Ruff;
the three `experiments/m5_s03_*/run.py` runners are excluded from mypy.

Nine files ran in no entry point at 2396e00. All passed when run, in about 3 s,
and `./scripts/validate` now runs them: `test_pilot_review_packet.py` (the same
line #353 adds), `test_pq_audit.py`, `test_report_context.py`, `test_s06_*.py`
(3) and `test_s07_*.py` (3). `test_language.py` and `test_private_transcript.py`
run only in the main-push language tier and are listed under `main_only`.

Test files added by open pull requests at the time of writing:

- **Covered by existing patterns.** `test_s02_*.py` files in #321, #323, #326, #348
  and #349 match `test_s02_*.py`. #276's `test_s07_certified_frontier.py` matches
  `test_s07_*.py`.
- **Wired in their own pull requests.** `test_locked_build.py` (#355),
  `test_numeric_edges.py` (#356), `test_packet_vectors.py` (#357) and
  `test_private_negatives.py` (#359) were run by no pull-request entry point
  (#356's only in the main-push language tier). Each of those pull requests now
  adds its own `./scripts/validate` line, at a distinct anchor. Merged together
  with this branch, #352, #353 and #323, the check passes.

## Rollout (maintainer only)

1. Review and merge this pull request after its CPU workflow run is green. It
   changes a reviewed workflow, so DEC-2 applies: the maintainer's review of the
   workflow and its `ci/workflow-digests.json` entry.
2. Merge or rebase the pull requests that add test files after it, each with its
   wiring line. Otherwise their `validate` job fails with
   `orphaned-mandatory-test`.
3. Confirm one green push run of "CPU validation" on main with the five job names
   above. Then add the `required-cpu` status check, from GitHub Actions, to main's
   branch protection or ruleset, keeping `governance`, `dco` and strict mode.
   Adding it before step 2 would block those pull requests.
4. Optional, separate decision: `cancel-in-progress: true` also cancels push runs
   on main (#353 records five). Limiting cancellation to pull requests is a
   workflow change for the DEC-2 reviewer.
