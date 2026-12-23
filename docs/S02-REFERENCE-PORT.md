# Session 02 reference port to main (OS-09, issue #197)

This records which Session 02 privacy and data references were copied to main,
from which pinned revisions, and what was left behind. Porting changes
reachability only: no claim status, issue criterion or review state changes,
and independent mathematical review stays open on #54–#58, #98 and #100.

**Status.** All five reference topics are on `main` through PR #225
(merge `88415c51b4215ba3ad498ce42451590d2a6f2a18`). PRs #226–#229 merged into the
stack before #225. PR #261 (merge `31ee246e8cd0cd4b280d6a6870a469f4a54d36cb`)
then added the pilot-a1 released-function sensitivity calculation and its own
validation entry. On `main` `301d56cbc97da6090a3755f90a954dce71c9e184`, all 18
file digests below matched. The 13 copied files also matched the cited upstream
blobs. The 22 port tests and 13 pilot sensitivity tests passed with the pinned
`uv run --locked` invocations in `scripts/validate`.

**#197 is closed (2026-12-23).** The #117 lineage changes reached `main` in PR #143. The two
commits with content that are left on `codex/s01/117-s02-lineage` belong to #118 and #119, so no
decision about that branch under #240 leaves anything to port here. The separate #54 mathematical
review remains open.

## Pinned upstream revisions

| Name | Branch | Commit |
|---|---|---|
| U1 | `codex/s02/exact-math-references` (includes merged PR #181) | `aba28ea8009b72f88083c171c933ab4a80b28958` |
| U2 | `codex/s02/join-exhaustive` (PR #159) | `cf8ba25c230e442a54ae71586c5f6cd6ffb21a5b` |
| E1 | evidence revision cited on #54 and #55 | `8c3ed7b5b3be49165fa0215213d31069a9cac3d8` |
| E2 | PR #132 head cited on #98 and #100 (`codex/s02/data-lineage`) | `026e03597a0fb69296ed9c15599168d5581a4079` |

`privacy_reference.py` and `test_s02_privacy_reference.py` are byte-identical at
U1 and E1. `join_reference.py`, `summary_cache.py` and the upstream
`tests/test_s02_data.py` are byte-identical at U1 and E2. `data_lineage.py` and
`src/fzkml_transcript/` were already on main and are byte-identical to U1, so
nothing in them was touched.

## Ported files

"Copied" means byte-identical to the upstream file; its SHA-256 is the same
upstream and here. "Extracted" means the named test classes were copied
unchanged into a new file with new imports. "New" means written for this port.
"Last change" is the last upstream commit that touched the file.

| Topic | File | Kind | Upstream | Last change | SHA-256 (upstream = here for copied files) |
|---|---|---|---|---|---|
| Sensitivity | `python/fzkml_math/arithmetic.py` | copied | U1 | `387294fb` | `83763afae1b9acd34bd6b01d264b9b48ef30533d0b73fc183742694d8892302f` |
| Sensitivity | `python/fzkml_math/sensitivity.py` | copied | U1 | `01129d39` | `c1415fbe20135353446ea13f8801492f0905c65d93c3e51634e2464fb94ffc96` |
| Sensitivity | `tests/test_s02_sensitivity.py` | extracted `SensitivityTests` from `tests/test_s02_math.py`, plus new `test_rne_tie_parity_counterexample_reproduces` | U1 | — | `9fbd28a6621075235ecb1100ad58f1e05213f2860208789e0bd6929ecb935ecb` |
| Folded mechanism | `src/fzkml_protocol/__init__.py` | copied | U1 | `387294fb` | `28878ceb8d8330f76b450fa24cb5fadfec125a36c12e73f681ef9ec50ac15200` |
| Folded mechanism | `src/fzkml_protocol/geometric.py` | copied | U1 | `387294fb` | `7f3b07d727d0b33f322305ef4a31b8ab3ebd5076bb1db8c9badfae798596c3c6` |
| Folded mechanism | `src/fzkml_protocol/integer.py` | copied | U1 | `387294fb` | `3ff0cf009c79095aff3c977ec080735f879f97b555ea2d6dc9a6b923a9283651` |
| Folded mechanism | `python/fzkml_math/distributions.py` | copied | U1 | `387294fb` | `cc72ed667273deded48794531fa611d16c90da8c43e380d1c91f5190071dab14` |
| Folded mechanism | `tests/test_s02_folded_mechanism.py` | extracted two `PrivacyMathTests` cases from `tests/test_s02_math.py`, plus new `test_empirical_frequency_test_is_not_labelled_dp_proof` and `test_unsupported_sampler_rejected` | U1 | — | `5193e5558e9e9e3b50b6cd299adec60306deae39baba980bac68bf444480730e` |
| Observer composition (PR #181) | `python/fzkml_math/privacy_reference.py` | copied | U1 = E1 | `37aacad0` | `c708ee337091fea2ae3da5aafebc8ed9b9d927623edf183bae7c9fcb76881012` |
| Observer composition (PR #181) | `tests/test_s02_privacy_reference.py` | copied | U1 = E1 | `37aacad0` | `17f86908e01c4cd3fa011bd13565f96f08448e3f0e5a5ec05aea8148f56cb8fb` |
| Join | `python/fzkml_math/join_reference.py` | copied | U1 = E2 | `161f6023` | `234cc8d1cf28d28d9dd28b5c92974b27337004616a94074ef97a89b380b21dae` |
| Join | `python/fzkml_math/join_exhaustive.py` | copied | U2 | `802d5ef4` | `aa0d0b4d274856a84a5d312345fa3c84cd6eada8788bb007223ff94d2e7580e0` |
| Join | `tests/test_s02_join_exhaustive.py` | copied | U2 | `802d5ef4` | `07e59d540a2e49e9dce730ff510eb6d4b493afe331acd9a1f798af3ea99a07df` |
| Join | `tests/vectors/synthetic/join-exhaustive-v1.json` | copied; asset record copied from U2 `assets/manifest.json` | U2 | `802d5ef4` | `7cc1f8feb3d036800c1bfddcef16339fe7acc06ffa29245f68e1d32a301dd133` |
| Join | `tests/test_s02_join.py` | extracted `row` and `JoinTests` from `tests/test_s02_data.py` | U1 = E2 | — | `eaad422e09b26dc1bc6e6c860bc27b4f40f669dc49ac3d46422d6e20288b48f0` |
| Join | `tests/test_s02_join_golden.py` | new: the fixture's reference-file digest and golden-result checks from U2 `scripts/run_s02_join_exhaustive.py`, without its evidence writer | U2 | — | `328efc9b9a4e529319517d007415695f2f650ba76ebc54b6f41a40d61094fdfa` |
| Summaries | `python/fzkml_math/summary_cache.py` | copied | U1 = E2 | `161f6023` | `19ba35ec568fe9fb46c2d80090d1d464209776edfdde1a221943e3a5ebf621f0` |
| Summaries | `tests/test_s02_summaries.py` | extracted `SummaryTests` from `tests/test_s02_data.py` | U1 = E2 | — | `4c50c49b5f800a1f73922fa576161a52f11ab615611dd68779ea2171f424fdcf` |

`src/fzkml_protocol` is a new package on main. It sits outside the
`python/fzkml_math/` and `tests/` scope the issue names, but it holds the
folded sampler and fixed-slot query that the folded mechanism and observer
reference reuse, and it is new code, not an edit of a main file. The existing
`ruff check src`, `ruff format --check src` and `mypy src` lines of
`scripts/validate` already cover it and pass. The one existing file touched is
`assets/manifest.json`, which must list every file under `tests/vectors/`
(`scripts/check_governance.py`); `compliance/files.json` gained one record per
new file, reusing the upstream record where one existed.

## Research references for #60, #61 and #62

Copied after the five topics. "Copied" means byte-identical in the commit that adds the file.
Later commits changed `audit.py` and `evaluation.py`, so those two no longer match.

| Issue | File | Kind | Upstream | Blob |
|---|---|---|---|---|
| #60 | `src/fzkml_research/compression.py` | copied | U1 | `97601fab30ebd272c4879f1dd8cab438b85d850c` |
| #61 | `src/fzkml_research/audit.py` | copied, then extended | U1 | `37d5c56b7fc5a51009fc55e8e0b94ab30030a72c` |
| #61 | `src/fzkml_research/statistics.py` | copied | U1 | `a1813810c50a910312ecf9f02e6556e0da2ec297` |
| #62 | `src/fzkml_research/evaluation.py` | copied, then extended | U1 | `d2f303f985152b7c9c8776accb4dc97d1d9caf86` |
| all | `src/fzkml_research/__init__.py` | copied | U1 | `3201b03ab80ef8afed69e9e996232ab83bc40105` |
| #60 | `tests/test_s02_compression_trajectory.py` | copied | `fe2d27d2` (PR #180) | `3c0e60bca1156901e91317a046a310202c7e70c8` |
| #61, #62 | `tests/test_s02_observer_outcomes.py` | copied | `fe2d27d2` (PR #179) | `4b3ae915dbb9918fb1164ea94d5fdf566deef988` |
| all | `tests/test_s02_research_contracts.py` | extracted four classes from `tests/test_privacy_performance.py` | `6274a553` | — |
| all | `tests/test_s02_research_checks.py` | new | — | — |

What was added here:

- **Compression (#60).** An integer recurrence written from the definition covers every
  history of up to three rounds on a 13-point domain. `CompressionChain` matches it for every
  history of up to two rounds. The sent sum plus the residual equals the dense sum in each
  mode, and the sensitivity bound covers the largest difference.
- **Audits (#61).** `AuditRegistry` fixes every test of a family, its sample size and its
  calibration runs under one digest. `audit_family` refuses a changed registry, an
  unregistered or missing test and another sample size. Failed and unrun tests stay in the
  report. An exact calculation gives a family error above 5% for 50 null tests that each
  declare a count of one, and at most 5% with the registered count. The digest does not show
  when it was published, and how it is published is not decided.
- **Certificates (#62).** Every outcome reports ε, α, β, the noise bound, the denominator
  threshold 2b, the noisy denominators, the assumptions and the adjacency. The noise scale
  covers adding or removing one record. Replacing a record can change the counts by 4, not 2,
  so the certificate does not cover replacement.

These are reference calculations on synthetic inputs. The noise law is assumed, no training
run was audited, and independent review stays open on #60 and #62.

## Tests

All ported suites pass under the pinned environment:

```sh
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p 'test_s02_*.py' -v
```

22 tests: sensitivity 3, folded mechanism 4, observer composition 4, join 4 +
2 + 1, summaries 4. The three tests the issue names are
`test_empirical_frequency_test_is_not_labelled_dp_proof` and
`test_unsupported_sampler_rejected` (new, `tests/test_s02_folded_mechanism.py`;
no upstream test had these names) and `test_rne_tie_parity_counterexample_reproduces`
(new, `tests/test_s02_sensitivity.py`; it reproduces the original
w=1, states [1,1,2], weights [1,1,2] counterexample from the upstream
`python/README.md` with the `reference/numeric.py` oracle already on main).

Lint and strict typing pass on every ported file. Because main has no
`python/__init__.py`, mypy needs `--explicit-package-bases` and `.` on
`MYPYPATH`; the lines below are a request to S04 for `scripts/validate`:

```sh
S02_PORT="python/fzkml_math/arithmetic.py python/fzkml_math/sensitivity.py python/fzkml_math/distributions.py python/fzkml_math/privacy_reference.py python/fzkml_math/join_reference.py python/fzkml_math/join_exhaustive.py python/fzkml_math/summary_cache.py tests/test_s02_sensitivity.py tests/test_s02_folded_mechanism.py tests/test_s02_privacy_reference.py tests/test_s02_join.py tests/test_s02_join_exhaustive.py tests/test_s02_join_golden.py tests/test_s02_summaries.py"
uv run --locked ruff check $S02_PORT
uv run --locked ruff format --check $S02_PORT
MYPYPATH=.:src:bindings/python uv run --locked mypy --explicit-package-bases $S02_PORT
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p 'test_s02_*.py' -v
```

## Not ported

| Item | Reason |
|---|---|
| `python/fzkml_math/numeric.py` | Promoting it to the canonical oracle needs `reference/numeric.py` on main rewritten as a shim, which edits an existing main file. The counterexample test uses the existing oracle instead. |
| `python/__init__.py`, `python/README.md`, `python/reference-sources.json` | `python/__init__.py` changes how every existing `python.fzkml_math` module resolves; the README and source map describe the whole upstream tree, much of which is not ported. This document carries the provenance instead. |
| `python/fzkml_math/{collaborative,cost_accounting,costs,data_experiment_contract,datasets,pq_audit,private_v2,progress,protected,refinement,toy_generation}.py` and the rest of `src/fzkml_research/` | Outside the five topics the issue names; several feed M4 experiments or the private-transition v2 work. |
| The rest of `tests/test_s02_math.py` and `tests/test_s02_data.py` | Their other classes import modules not ported (row above). Only the topic classes were extracted. |
| `experiments/s02-observer-privacy/` (evidence record of #54/#55 at E1) and other `experiments/`, `evidence/s02/` records | Evidence, not reference code; its `source_commit` names an upstream revision, so it must be regenerated against a main commit rather than copied. |
| `scripts/run_s02_*`, `scripts/generate_s02_*`, `scripts/validate-s02*`, `schemas/s02-*` | Evidence writers, generators and their schemas are outside the S02 file scope of this issue (`python/fzkml_math/`, `tests/`). |
| The evidence records of PRs #179 and #180 | Their `source_commit` names an upstream revision. The test files themselves were copied later (see below). |
| #117 lineage negatives, `codex/s01/117-s02-lineage` head `6c69b99a` | The #117 change itself reached main in PR #143. The four commits on that branch that are not on main are #118 provenance and #119 matched-outcome work, and they edit existing main files (`specs/ci/evidence-gates-v1.md`, `src/fzkml_ci/evidence_gates.py`, `tests/test_ci_evidence_gates.py`). #197 does not ask for them; #240 decides about the branch. |

## Matched completion (#59)

Copied from `fe2d27d20a4d069201bc3e14d9dd5e82d6fc70c7` (PR #185):

| File | Kind | Upstream blob |
|---|---|---|
| `scripts/s02_matched_completion.py` | copied | `ae2c4d83b20c7e9ecaa592ddffc342f9957c347f` |
| `tests/test_s02_matched_completion.py` | copied | `06b85b6a1042bb4e4874d505c36860f6b0f382a2` |
| `experiments/s02-matched-completion/fixture-v1.json` | copied | `12873e845376877b6b09f9a6598b855122cc140b` |
| `experiments/s02-matched-completion/README.md` | copied, with a section added | `d20ed36dfa69857fb8fc72e2223c056ae60aeb4c` |

`run-v1.json` was regenerated from a commit based on main, because the upstream record names a
session-branch revision. `tests/test_s02_weight_drift.py` is new: it shows that capped and
self-normalised weights estimate something else, even with the correct probabilities.

## Limitations

Copying a file does not review it. The join is a trusted plaintext ideal
functionality, not PSI or a protected join. The folded-geometric checks are
finite exact laws and conformance tests, not a DP proof for any sampler,
entropy source or deployment; the CKS Lemma 29 theorem, sampler and observer
assumptions stay separate. Summary proof amortization remains not run.
