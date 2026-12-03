# Evidence integrity status

Audited default branch revision
`9b2550023ec84f68c9ea703f0a7304e4c535830c`. Main CPU run 47107245797
passed on the same checkout. The workflow's validate job executed the five
named transcript reference tests. The branch protection API listed
`governance` and `dco` as required contexts. The gate called
`required-cpu` is a workflow job.
[Main CPU run](https://github.com/FZKML/fzkml/actions/runs/47107245797),
[validate job](https://github.com/FZKML/fzkml/actions/runs/47107245797/job/144256197771).

| Issue | Observed status and main reachability | Open acceptance |
| --- | --- | --- |
| #18 | Typed public-tree, report and artifact controls are on main. The local synthetic nested, escaped JSON, rendered and archived rejection tests passed in the new draft. #173 remains open with a passing CPU job and failed DCO for its inspected head. | Land reviewed negative tests and validate the real protected upload path with authorized artifacts. [#173](https://github.com/FZKML/fzkml/pull/173) · [CPU](https://github.com/FZKML/fzkml/actions/runs/47107107017/job/144255717440) · [DCO](https://github.com/FZKML/fzkml/actions/runs/47107107101/job/144255717771) · [Privacy draft #188](https://github.com/FZKML/fzkml/pull/188) |
| #41 | Main has the version 1 release verifier and #172 synthetic mismatch tests. The local version 2 draft rejects rehashed archive, locked inventory and relation substitutions. GitHub shows no published release or tagged evidence workflow run. | Review the hosted proof producer handoff, obtain digest-bound approval and verify genuine attestations and independent retrieval. [#172](https://github.com/FZKML/fzkml/pull/172) · [#188](https://github.com/FZKML/fzkml/pull/188) |
| #43 | Main's CPU job passed contract-only reproduction. Local fresh pinned checkout passed the genuine proof, numerical comparison and queue experiment below. | Hosted clean reproduction of those workloads and approved long-term archive retention. [Main validate job](https://github.com/FZKML/fzkml/actions/runs/47107245797/job/144256197771) |
| #113 | Five bounded transcript reference cases ran on main. Synthetic publication canaries run locally in #188. | Real protocol participant/log/recovery views and complete disclosure inventory. Main's protocol-invariants job failed while the selected profile declared its adapter unavailable. The weekly research job was skipped in the same push workflow. [Protocol failure](https://github.com/FZKML/fzkml/actions/runs/47107245608/job/144256197401) · [Weekly skip](https://github.com/FZKML/fzkml/actions/runs/47107245608/job/144256199605) |
| #118 | Main has the earlier synthetic lineage/release gates. Checkpoint digest drift and redistribution negatives at `c8681b5` live in #147. CPU passed, and DCO failed for the inspected head. | Reviewed integration, production checkpoint/dataset provenance and measured leakage coverage. [#147](https://github.com/FZKML/fzkml/pull/147) · [CPU](https://github.com/FZKML/fzkml/actions/runs/46549570860/job/142309101953) · [DCO](https://github.com/FZKML/fzkml/actions/runs/46549570748/job/142309101105) |
| #119 | Main has baseline synthetic comparison/reporting. Seed, split and subgroup checks at `9fd7294` live in #150. CPU passed, and DCO failed for the inspected head. | Reviewed integration and matched measured outcomes with quality, failures and uncertainty. [#150](https://github.com/FZKML/fzkml/pull/150) · [CPU](https://github.com/FZKML/fzkml/actions/runs/46551926653/job/142317199518) · [DCO](https://github.com/FZKML/fzkml/actions/runs/46551926756/job/142317198606) |
| #120 | Maintainer merged the historical portal in #153. This follow-up links current main reference execution to the five named historical tests and separates implementation, reachability, Actions, evidence, review and publication. | Review the follow-up and remaining evidence mappings. Eighteen claims still lack execution evidence and all 23 await independent review. [Merged #153](https://github.com/FZKML/fzkml/pull/153) · [Portal](claim-evidence-v1/portal.html) |

The independent scope packet #163, reusable gate reporter #174 and capability
inventory #178 are separate open PRs. Their draft evidence remains attached
to its own revision. The protected reports job is pending, and the proposed
publication policy still has null human approval.
[Review packet #163](https://github.com/FZKML/fzkml/pull/163) ·
[Reachability #174](https://github.com/FZKML/fzkml/pull/174) ·
[Capabilities #178](https://github.com/FZKML/fzkml/pull/178) ·
[Protected reports](https://github.com/FZKML/fzkml/actions/runs/47107245675).

## Clean-checkout reproduction

From a fresh detached checkout of the audited SHA with pinned Python
3.11.14, uv 0.9.11 and Rust 1.85.1, run the workloads in order. This run
started without a build directory or virtual environment, used caches for
locked dependency archives, and checked that tracked files stayed clean.

```sh
git checkout --detach 9b2550023ec84f68c9ea703f0a7304e4c535830c
export CARGO_BUILD_JOBS=2 RAYON_NUM_THREADS=2
uv sync --locked
./scripts/assurance proof
./scripts/assurance golden
./scripts/queue-recovery run --output "$PWD/reports/integrity-repro/queue"
```

The local host was an Apple M3 Pro on macOS 26.5.2 build 25F84, arm64,
12 logical CPUs and 18 GiB of RAM. GitHub tested on hosted Ubuntu. Local
workflow IDs are null. The following digests index local receipts, whose
raw runtime measurements and unapproved result bundles remain local.

| Workload | Observed result | Local receipt SHA-256 |
| --- | --- | --- |
| CI-15 genuine CPU proof | Fresh 128-byte proof verified. Public output 9 matched. Ten invalid zero-exit receipts rejected. | `245a9f7a3e7c11f557b1b72f2089bc9c48a304fa25b1d9d3f564a87382b011c4` |
| CI-14 independent numerical comparison | 1,040 rounding values, 7 signed cases and 36 batches checked. Six invalid batches and five invalid signed inputs rejected. All three deliberately divergent native cases rejected. | `aaedd43b9a3870d49879ce67d89f46976ea93a22c17ccbb47e753a61be2788c7` |
| #84 queue and local restart experiment | All 72 scheduled verification jobs verified. Three abrupt pre-commit exits left zero releases. Each fresh-process retry completed one release with a stable receipt. | `499ecb33ab9d450f18b173916f1cc34bd4b4569578413236038f848487b5de19` |

The proof and numerical functional outcomes match the bounded main lane.
Fresh keys and proof bytes vary. The historical queue baseline and rerun
both had peak depths 11 in every burst and 0 in every steady repetition.
Steady runs missed no deadlines. Burst misses changed from 3, 1 and 2 to
6, 6 and 6. Burst drain changed from 119.260, 108.217 and 110.823 ms to
200.946, 178.113 and 183.889 ms. Steady drain changed from 9.967, 9.256
and 13.069 ms to 17.164, 15.902 and 17.939 ms. No hard process timeouts
occurred. The revision and workspace lock differ, and CPU contention and
frequency were uncontrolled. These timings describe two local observations.
[Historical queue receipt](https://github.com/FZKML/fzkml/blob/fe6b29374b967c65da785e7625b0d5e6eedd8728/assets/public/queue-recovery-84/attempt-02/run.json).
