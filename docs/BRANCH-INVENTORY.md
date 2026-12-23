# Branch content inventory (#209)

For every `codex/*` branch and, since 2026-12-23, every other branch on origin
except those still being worked on, this records what content is not on `main`, which pull requests own the
branch, which issues those pull requests reference, and the maintainer's
decision. Nothing is merged, re-targeted, closed or deleted, and no decision is
taken automatically: every row starts as `undecided`.

`main` history was rewritten ([CI-INTEGRATION-AUDIT.md](CI-INTEGRATION-AUDIT.md),
lines 9-11), so "is the branch head an ancestor of main" does not answer whether
its files reached main. The command compares **file content** instead: for each
pinned branch head it lists the tree with `git ls-tree -r` and compares the mode
and Git object id of every path with the pinned `main` tree.

## Run

```sh
git fetch --no-tags origin   # once, by hand: makes the pinned heads available locally
PYTHONPATH=src uv run --locked python -m fzkml_ci.branch_inventory branches \
  --revision 856853958433027fef00a1fdc4ea1f3e35be3eac \
  --inventory ci/branch-inventory-v1.json
# full path lists per branch:
PYTHONPATH=src uv run --locked python -m fzkml_ci.branch_inventory branches \
  --revision 856853958433027fef00a1fdc4ea1f3e35be3eac \
  --inventory ci/branch-inventory-v1.json --json
# schema check only (needs no Git objects):
PYTHONPATH=src uv run --locked python -m fzkml_ci.branch_inventory validate \
  --inventory ci/branch-inventory-v1.json
```

The command reads only the local object database. It runs `git rev-parse`,
`git ls-tree` and `git rev-list` with `GIT_NO_LAZY_FETCH=1`, never resolves a
branch name against a remote, and makes no network call; the table below was
reproduced byte for byte inside a network-less namespace (`unshare -rn`). It
exits 0 whenever the inventory is valid, including when heads are missing, and
2 for a usage error, an invalid inventory, `--revision` differing from the
inventory's `main_revision`, or a `main` revision that is not available locally.

The issue was written against `main` = `3ee01dd3972cb64d42e02a248655d9e7db48d968`.
It was first recorded at `d0d970b9973b52236965438ec5127a79a7c5b46c` (#209) and
re-pinned for #240 first to `ffebb22ae0a69234b146324c8c61b5311553e716` (merge of #242) and
then to `301d56cbc97da6090a3755f90a954dce71c9e184` (merge of #250), and on
2026-12-10 to `2396e0062305105eb61f170100f7de9fa0845972` (merge of #293), and on
2026-12-22 to `fa7a3431c3258eba992f6c8bc5d92e50286a90a4` (merge of #375), and on
2026-12-23 to `856853958433027fef00a1fdc4ea1f3e35be3eac` (merge of #384).

## Columns

| column | meaning |
| --- | --- |
| status | `content-on-main`: every path of the head is identical on main. `superseded-on-main`: no absent or differing content; some paths hold an object that is reachable from main's history but was since changed, moved or deleted on main. `content-not-on-main`: at least one absent or differing path. `missing-head`: the pinned head commit (or its tree) is not in the local object database; the row is still printed and its counts are `?`. |
| absent | paths on the branch that are not on main, whose object was never on main |
| differing | paths on both, with a different object on main, whose branch object was never on main |
| superseded | paths that are absent or differ on main but whose branch object is reachable from main's history (landed once, later changed); not counted as missing content |
| PRs | pull requests whose head is this branch, with state (`merged` means merged into that PR's base, which may not be main) |
| base not main | PRs of this branch whose base is not `main` (stacked) |
| base for | PRs, recorded in other rows, whose base is this branch |
| remote | `present`: the branch exists on origin and its current head is pinned. `deleted`: the branch was deleted on origin; the row keeps the head pinned at the previous recording, fetched by SHA (`git fetch origin <sha>`) |
| S04 recommendation | `retire`, `review-open-pr`, `land`, `keep-as-research-branch` or `maintainer-decides`, with a reason in the JSON (`recommendation.reason`). Recorded by S04 beside the decision; it never sets or implies one |
| issues | issue numbers referenced in the owning PRs' descriptions (pull request numbers removed); a starting point for the maintainer, not a closure claim |
| decision | maintainer-owned; see below |
| lands by | owner session that lands the content; required exactly when the decision is `land` |
| suggested owner | the owner the issue proposes for that content, if any; a suggestion, not a decision |

## Decisions

The maintainer edits `decision` (and `lands_by`) in
[`ci/branch-inventory-v1.json`](../ci/branch-inventory-v1.json); the command
only echoes them. Allowed values:

- `undecided` - not yet decided (every row at recording).
- `land` - port the absent/differing content to main; `lands_by` must name who
  lands it, so a decision is never left without an owner.
- `re-target-to-main` - change the open PR's base to main and land it there.
- `retire` - the branch's remaining content is not wanted on main; the branch
  may be deleted by the maintainer.
- `keep-as-research-branch` - keep the branch as a research record without
  landing it.

Validation (in `fzkml_ci.branch_inventory.validate_inventory`) rejects any other
value, a `land` row without `lands_by`, and `lands_by` on a row that is not
`land`, as well as unknown keys, duplicate branches or PR numbers, malformed
SHAs, unsorted or duplicate issue numbers, a PR whose base is its own head, and
a `review-open-pr` recommendation on a row with no open PR
(`review-open-pr-needs-open-pr`), so a stale snapshot fails until re-recorded.

Suggested owners recorded from the issue text: `specifications/ci_assurance/**`
→ S03, with the workflow step, digest refresh and gate-inventory row by S04
(every branch carrying that directory off main); the `codex/s01/117-s02-lineage`
negatives → the OS-09 (#197) slice (S02), with S04 applying the
`scripts/validate` and `compliance/files.json` lines (the four differing paths
are exactly `scripts/ci-evidence`, `specs/ci/evidence-gates-v1.md`,
`src/fzkml_ci/evidence_gates.py` and `tests/test_ci_evidence_gates.py`); S02
mathematics (`codex/s02/*` with content off main) → OS-09 (#197); the #148 cell
on `codex/s03/authoritative-research-registry` → S03.

## How the inventory was recorded

On 2026-12-04, once and outside the command: branch heads from
`git ls-remote origin` (all 69 `codex/*` heads; the six `dependabot/*` branches
are not included), pull request number, base, head and state from the GitHub
pulls API, and issue numbers from the owning pull requests' descriptions. The
seven rows named by the issue come first; the rest are in name order. The nine
open stacked PRs from the issue (#185, #181, #180, #179, #169, #168, #162,
#160, #158) sit on three bases, `codex/s02/exact-math-references`,
`codex/s02/protected-experiments` and `codex/language-contract-bindings`, which
are all minimum rows. #181 has since been merged into
`codex/s02/exact-math-references` (not main) and is recorded as `merged`. Several
branch heads moved after their own PR merged, because later stacked PRs were
merged into them; the `note` field says so and the pinned head is the current
one.

### Re-pin for #240 (2026-12-04)

Pinned `main` = `ffebb22ae0a69234b146324c8c61b5311553e716`. Heads came again from
`git ls-remote origin 'refs/heads/codex/*'` (26 heads), and PR number, base and
state from the pulls API (`state=all&head=FZKML:<branch>`); issue numbers are
carried over. Since the first recording:

- 43 of the 69 branches were deleted on origin. Their rows stay, with
  `remote: deleted` and the earlier head, which `git fetch origin <sha>` still
  retrieves; no pinned head is missing.
- 17 heads moved: six fast-forwards (stacked PRs merged into them) and eleven
  whose new head does not contain the old one (merges of `main` or of a rebuilt
  base). The `note` field records the earlier head.
- 13 PRs changed state from open to merged: #158, #160, #162, #168, #169, #179,
  #180, #185 into their stacked bases, and #170, #173, #174, #176, #188 into main.

Every deleted branch whose content is not on main has its head as an ancestor of
a live branch, which carries that content; the recommendation names it. No
content exists only on a deleted branch.

The recommendations follow fixed rules: no absent or differing content gives
`retire`; an open PR to main gives `review-open-pr`; a head contained in a live
branch gives `retire` (decide on the carrier); the remaining live roots were read
path by path and given `land` (with the suggested owner), `keep-as-research-branch`
(pre-rewrite foundations whose differing paths are earlier versions of files main
holds) or `maintainer-decides` (mixed-owner or unrequested content). They are S04
recommendations only. Every `decision` stays `undecided`, and nothing is merged,
re-targeted, closed or deleted by this record.

### Re-pin for #240 (2026-12-10)

Pinned `main` = `2396e0062305105eb61f170100f7de9fa0845972`, 531 commits after
the 2026-12-05 pin. Heads came from `git ls-remote origin 'refs/heads/codex/*'`
(42 heads), PR number, base and state from the pulls API
(`state=all&head=FZKML:<branch>`), and issue numbers for new rows from their
PRs' descriptions with pull request numbers removed; existing rows keep their
issue numbers. Since the 2026-12-05 snapshot:

- 20 `codex/*` branches were new and are added (S01 two, S02 two, S03 one, S04
  one, S05 one, S06 six, S07 five, S08 two). Every one has a single PR; all but
  #276 are merged, and `codex/s01/protocol-v2-baseline` has none.
- 7 rows recorded `present` were deleted on origin and keep their pinned heads:
  `codex/s02/62-fairness-evidence`, `codex/s02/compression-trajectory`,
  `codex/s02/he-mpc-costs`, `codex/s04/assurance-readiness`,
  `codex/s04/cpu-result-summaries`, `codex/s04/gate-reachability` and
  `codex/s01/ci22-import-inventory`.
- 3 heads moved (`codex/s03/m5-language-transfer`,
  `codex/s01/accountant-receipt-attestation`,
  `codex/s01/state-v2-rust-conformance`); the `note` field records the earlier head.
- 5 PRs recorded open are now merged: #175, #178 and #266 into main, #265 into
  `claude/s03-s02-requests`, #264 into `codex/s01/protocol-v2-baseline`. Their
  `review-open-pr` recommendations were replaced under the rules above: four
  rows have no absent or differing content (`retire`); the #264 head is an
  ancestor of the live `codex/s01/protocol-v2-baseline` (`retire`, decide on
  the carrier).
- `codex/s01/protocol-v2-baseline` carries #264, #270 and #271 and has no PR to
  main; two paths are absent from main and seven differ, so it is
  `maintainer-decides`. #276 is open against main, so
  `codex/s07/certified-frontier-reference` is `review-open-pr`.

Recommendations on unchanged rows are carried over. Every `decision` stays
`undecided`; nothing was merged, re-targeted, closed or deleted.

### Re-pin for #240 (2026-12-22)

Pinned `main` = `fa7a3431c3258eba992f6c8bc5d92e50286a90a4`, 228 commits after the
2026-12-10 pin. Heads came from `git ls-remote origin 'refs/heads/codex/*'` (the same 42
heads) and the state of #276 from the pulls API. Since the 2026-12-10 snapshot:

- No `codex/*` branch was added or deleted. One head moved: `main` was merged into
  `codex/s07/certified-frontier-reference` (#276, still the only open pull request), a
  fast-forward from `29e2ba541598`; the `note` field records it.
- One status changed: `codex/s08/assurance-review-pq` was `content-on-main` and is now
  `superseded-on-main`, because `main` has since edited files it shares.
- The path counts quoted in 37 recommendation reasons dated from earlier pins. They now
  give the counts of this pin, for deleted branches too. No recommendation value changed.

Every `decision` stays `undecided`; nothing was merged, re-targeted, closed or deleted.

### Re-pin for #240 (2026-12-23)

Pinned `main` = `856853958433027fef00a1fdc4ea1f3e35be3eac`. Heads came from
`git ls-remote --heads origin` (151 heads) and PR states from the pulls API.

- No `codex/*` head moved, and no recorded PR state changed.
- 92 `claude/*`, `cursor/*` and `dependabot/*` branches were added. All but four have no
  absent or differing content.
- 16 branches are left out because their work is unmerged and their heads still move:
  - `claude/bold-archimedes-ly6l7o`
  - `claude/exciting-mendel-bkk4gp-s02-193-binding-v3`
  - `claude/exciting-mendel-bkk4gp-s02-54-rust-table-pin`
  - `claude/exciting-mendel-bkk4gp-s02-59-completion`
  - `claude/exciting-mendel-bkk4gp-s02-research-recovery`
  - `claude/laughing-planck-edjamg-s03-195-skip-runtime`
  - `claude/laughing-planck-edjamg-s03-243-intern-registry`
  - `claude/laughing-planck-edjamg-s03-346-rotation-install`
  - `claude/s04-241-export-versions`
  - `claude/s04-80-certified-frontier`
  - `claude/s04-ark-crypto-primitives-0.5.1`
  - `claude/s04-ci-assurance-contracts`
  - `claude/s04-ed25519-dalek-3-deferral`
  - `claude/s05-certified-frontier`
  - `claude/s05-m5-proofs`
  - `claude/s05-outcomes`
- Recommendations changed for `codex/s01/117-s02-lineage` (`retire`, from the S02 check
  on #240), `codex/language-contract-bindings` and `codex/s01/protocol-v2-baseline`
  (`land`, by owner slice) and `codex/s04/model-capacity` (`keep-as-research-branch`).
  No row is left at `maintainer-decides`.
- Every deleted head with content off main is an ancestor of a live branch, so
  retiring the deleted rows loses nothing.

Every `decision` stays `undecided`; nothing was merged, re-targeted, closed or deleted.

### What the maintainer is asked to decide

One reply on #240 can settle all rows: accept the recommendations, or list exceptions.

| recommendation | rows | effect if accepted |
| --- | ---: | --- |
| `retire` | 169 | the maintainer may delete the 119 that still exist; no content is lost once the `land` rows are ported |
| `land` | 7 | the owner ports the named files in new pull requests to main; the branch itself is never merged |
| `keep-as-research-branch` | 5 | nothing; the branch stays as a record |
| `review-open-pr` | 3 | #276, #371 and #372 close when their replacements merge |

| `land` or `keep` row | what is only there | who ports it |
| --- | --- | --- |
| `codex/s02/exact-math-references` (land) | Five reference topics landed via #225 and the pinned pilot slice via #261. S02 should identify any residual reference paths that still require a main-target port under #197; retirement requires the maintainer disposition. | OS-09 (#197) for S02 mathematics |
| `codex/s02/protected-experiments` (land) | S02 protected-experiment results: 71 absent and 7 differing paths. Port through OS-09 (#197) by S02. | OS-09 (#197) for S02 mathematics |
| `codex/language-contract-bindings` (land) | Do not merge the branch: port its owner slices. src/fzkml_research is open as #387 (S02). The M5 neural workloads (experiments/m5, crates/fzkml-core/src/model_workloads.rs) are being ported by S05. The remaining S02 references go through #197. Retire once those ports land. | S02 and S05, by slice |
| `codex/s03/authoritative-research-registry` (land) | Do not merge the branch: port by directory. specifications/ci_assurance and its tests are on claude/s04-ci-assurance-contracts (S04). Left: specifications/m4, specifications/data_outcomes, specifications/conformance, claims/candidate-evidence-v1.json and two experiments. A paired-outcome port is in progress in S05. | S03 for contracts, S05 for outcomes |
| `codex/s03/77-admission-fixtures` (land) | Adds specifications/ci_assurance/completion.py and refinement-replay-parameters-v1.md to the registry branch. Both need specifications/m4, which is not on main. Land them after that directory, then retire. | S03 |
| `codex/s04/model-capacity` (keep) | 12 absent paths (ci/assurance, src/fzkml_assurance benchmark, reporting and worker, docs/assurance). No open issue asks for them, and main has its own benchmark policy and export code. Keep as a record rather than add a second implementation. | S04 |
| `codex/ci-foundation` (keep) | Pre-rewrite CI foundation: 0 absent, 10 differing paths that are earlier versions of files main now holds (cpu.yml, scripts/validate, validate.py, workflow digests). Base of merged #68, #69, #72 history; nothing to port. | - |
| `codex/ci-research-release` (keep) | 15 absent paths of the first M3/M4 profiling work (src/fzkml_research backends, kernels, profiling; experiments/m3-m4). Main uses later implementations. The raw observations are the reason to keep it. | - |
| `codex/m0-scientific-specifications` (keep) | Pre-rewrite M0 specifications: 15 absent and 3 differing paths; contains codex/history-witness-dp. main holds later versions of the M0 specifications. | - |
| `codex/s02/data-lineage` (land) | S02 data-lineage base (carries #159): 79 absent and 13 differing paths, largely shared with codex/s02/exact-math-references. Port through OS-09 (#197) by S02 together with that row. | OS-09 (#197) for S02 mathematics |
| `codex/transcript-privacy-research` (keep) | Base of #121 (registry stack): 2 absent and 13 differing paths in specifications/, claims/. Keep while codex/s03/authoritative-research-registry is undecided. | - |
| `codex/s01/protocol-v2-baseline` (land) | Two absent files: a Rust test of the Context/State v2 known answers shared with Python, and its note. The seven differing files are older than main. S01 checks whether aggregation/v2_tests.rs already covers those answers, ports the test if not, then retires the branch. | S01 |

## Current result

The 2026-12-23 snapshot contains 134 live origin branches and 50 retained deleted
heads. All 184 decisions are undecided.

main 856853958433027fef00a1fdc4ea1f3e35be3eac: 184 branches, content compared by Git object id

| branch | head | remote | status | absent | differing | superseded | PRs | base not main | base for | issues | S04 recommendation | decision | lands by | suggested owner |
| --- | --- | --- | --- | ---: | ---: | ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| codex/s02/exact-math-references | fe2d27d20a4d | present | content-not-on-main | 125 | 14 | 65 | #124 merged | yes: #124 -> codex/language-contract-bindings | #126, #132, #142, #164, #167, #168, #169, #179, #180, #181, #185, #187 | #20, #28, #29, #54, #55, #56, #57, #58, #59, #60, #61, #62, #63, #85 | land | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/protected-experiments | 850c7dca1bd3 | present | content-not-on-main | 71 | 7 | 49 | #126 merged | yes: #126 -> codex/s02/exact-math-references | #162 | #80, #81, #82, #83 | land | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/language-contract-bindings | c3f97c016a6a | present | content-not-on-main | 85 | 15 | 65 | #72 merged | yes: #72 -> codex/ci-foundation | #74, #75, #124, #129, #151, #158, #160 | #9, #26, #27, #29, #30, #31 | land | undecided | - | S02 and S05, by slice |
| codex/s03/authoritative-research-registry | 1ef990362fd4 | present | content-not-on-main | 63 | 17 | 43 | #121 merged | yes: #121 -> codex/transcript-privacy-research | #125, #128, #131, #139, #141, #152, #154, #155, #156, #166, #182, #183, #184, #186 | #1, #12, #13, #14, #15, #16, #19, #21, #22, #23, #24, #25 | land | undecided | - | S03 for contracts, S05 for outcomes |
| codex/s03/77-admission-fixtures | 8f7ef8705173 | present | content-not-on-main | 45 | 16 | 44 | #154 merged | yes: #154 -> codex/s03/authoritative-research-registry | #161 | #35, #48, #49, #63, #77 | land | undecided | - | S03 |
| codex/s01/117-s02-lineage | 6c69b99aa1fa | present | content-not-on-main | 0 | 3 | 94 | #143 merged | no | #147, #150 | #97, #99, #117 | retire | undecided | - | S02 for the two #119 functions |
| codex/s04/model-capacity | 6d832d6704d4 | present | content-not-on-main | 12 | 9 | 89 | #127 merged | yes: #127 -> codex/s04/research-ci | #133 | #84, #86, #87, #88 | keep-as-research-branch | undecided | - | S04 |
| codex/ci-foundation | 3806d0a99775 | present | content-not-on-main | 0 | 10 | 80 | #67 merged | yes: #67 -> codex/m0-governance-foundation | #68, #69, #72 | #9, #10, #11, #12, #14, #15, #16, #17, #18 | keep-as-research-branch | undecided | - | - |
| codex/ci-research-release | 71a6af568f41 | present | content-not-on-main | 15 | 16 | 74 | #68 merged | yes: #68 -> codex/ci-foundation | #71 | #37, #38, #39, #40, #41, #42, #43 | keep-as-research-branch | undecided | - | - |
| codex/history-witness-dp | 859c3128538d | deleted | content-not-on-main | 15 | 3 | 46 | #70 merged | yes: #70 -> codex/m0-scientific-specifications | - | #51, #52, #53, #54, #55 | retire | undecided | - | - |
| codex/m0-governance-foundation | 782fa993ad8e | deleted | superseded-on-main | 0 | 0 | 98 | #66 merged | no | #67 | #1, #2, #3, #4, #5, #6, #7, #8 | retire | undecided | - | - |
| codex/m0-scientific-specifications | f537ae6c65f2 | present | content-not-on-main | 15 | 3 | 46 | #69 merged | yes: #69 -> codex/ci-foundation | #70, #73 | #12, #13, #14, #15, #19, #20, #21, #22, #23 | keep-as-research-branch | undecided | - | - |
| codex/privacy-performance-research | 46161a8a0b82 | deleted | content-not-on-main | 15 | 16 | 74 | #71 merged | yes: #71 -> codex/ci-research-release | - | #21, #26, #33, #55, #60, #61, #62, #63, #64, #65 | retire | undecided | - | - |
| codex/private-transition-proof | 9af2c3d46af3 | deleted | content-not-on-main | 1 | 9 | 66 | #75 merged | yes: #75 -> codex/language-contract-bindings | #123 | #32, #33, #34, #35, #36 | retire | undecided | - | - |
| codex/protected-aggregation | cb3590648f3a | deleted | superseded-on-main | 0 | 0 | 65 | #74 merged | yes: #74 -> codex/language-contract-bindings | - | #44, #45, #46, #47, #48, #49, #50 | retire | undecided | - | - |
| codex/s01/118-provenance | f1595ea159b6 | deleted | superseded-on-main | 0 | 0 | 97 | #147 merged | yes: #147 -> codex/s01/117-s02-lineage | - | #7, #18, #91, #118 | retire | undecided | - | - |
| codex/s01/119-matched-outcomes | 49fdbf4ec8fb | deleted | content-not-on-main | 0 | 3 | 95 | #150 merged | yes: #150 -> codex/s01/117-s02-lineage | - | #119 | retire | undecided | - | - |
| codex/s01/90-neural-reproduction | 766b0710173b | present | content-not-on-main | 83 | 14 | 65 | #158 merged | yes: #158 -> codex/language-contract-bindings | - | #90 | retire | undecided | - | - |
| codex/s01/95-edge-availability | f055006ec2ac | present | content-not-on-main | 83 | 14 | 65 | #160 merged | yes: #160 -> codex/language-contract-bindings | - | #95 | retire | undecided | - | - |
| codex/s01/ci-evidence-gates | 29093c61a6d0 | deleted | superseded-on-main | 0 | 0 | 98 | #130 merged | yes: #130 -> codex/s04/research-ci | - | #116, #117, #118, #119, #120 | retire | undecided | - | - |
| codex/s01/m5-model-workloads | 4205c94131dc | deleted | content-not-on-main | 10 | 10 | 65 | #129 merged | yes: #129 -> codex/language-contract-bindings | - | #89, #90, #91, #92, #93, #94, #95 | retire | undecided | - | - |
| codex/s01/rust-core-zkproofs | b58b43e792bc | deleted | content-not-on-main | 1 | 6 | 49 | #123 merged | yes: #123 -> codex/private-transition-proof | - | #9, #26, #27, #29, #32, #33, #34, #35, #36, #45 | retire | undecided | - | - |
| codex/s02/146-coalition-value | 1f44f03b788c | deleted | content-not-on-main | 56 | 17 | 43 | #186 merged | yes: #186 -> codex/s03/authoritative-research-registry | - | #102, #146 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row; OS-09 (#197) for S02 mathematics |
| codex/s02/59-completion-evidence | 59e6af971c0b | present | content-not-on-main | 118 | 14 | 65 | #168 merged | yes: #168 -> codex/s02/exact-math-references | - | #59, #81 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/59-matched-completion | 5e5fb21e366f | present | content-not-on-main | 123 | 14 | 65 | #185 merged | yes: #185 -> codex/s02/exact-math-references | - | #59 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/62-fairness-evidence | 3ea304585b5d | deleted | content-not-on-main | 114 | 14 | 65 | #169 merged | yes: #169 -> codex/s02/exact-math-references | - | #62, #81 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/63-pipeline-unit-cost | c24e932f0c59 | deleted | content-not-on-main | 100 | 14 | 65 | #187 merged | yes: #187 -> codex/s02/exact-math-references | - | #63 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/81-collaborative-evidence | c16b6fe10560 | deleted | content-not-on-main | 106 | 14 | 65 | #167 merged | yes: #167 -> codex/s02/exact-math-references | - | #59, #62, #81 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/compression-trajectory | 213c25fa93b2 | deleted | content-not-on-main | 125 | 14 | 65 | #180 merged | yes: #180 -> codex/s02/exact-math-references | - | #60, #85 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/data-lineage | 22298f4624aa | present | content-not-on-main | 79 | 13 | 66 | #132 merged | yes: #132 -> codex/s02/exact-math-references | #159 | #96, #97, #98, #99, #100 | land | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/four-reference-checks | 0645cecce166 | deleted | content-not-on-main | 93 | 14 | 65 | #164 merged | yes: #164 -> codex/s02/exact-math-references | - | #60, #80, #83, #96 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/he-mpc-costs | ba070e6397b7 | deleted | content-not-on-main | 71 | 7 | 49 | #162 merged | yes: #162 -> codex/s02/protected-experiments | - | #82 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/join-exhaustive | cf8ba25c230e | deleted | content-not-on-main | 79 | 13 | 66 | #159 merged | yes: #159 -> codex/s02/data-lineage | - | #98 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/joint-release-observers | 3f33ef93d99a | present | superseded-on-main | 0 | 0 | 103 | #170 merged | no | - | #58 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/multivariate-refinement | cb8c8e714b78 | deleted | content-not-on-main | 85 | 15 | 65 | #151 merged | yes: #151 -> codex/language-contract-bindings | - | #85, #100 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/observer-outcome-evidence | c80e3c3499d4 | deleted | content-not-on-main | 110 | 14 | 65 | #179 merged | yes: #179 -> codex/s02/exact-math-references | - | #61, #62, #102 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/observer-privacy-reference | 14cb20ced8e0 | deleted | content-not-on-main | 108 | 14 | 65 | #181 merged | yes: #181 -> codex/s02/exact-math-references | - | #54, #58 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/snapshot-replay | 9133b0e0dbbc | deleted | content-not-on-main | 89 | 14 | 65 | #142 merged | yes: #142 -> codex/s02/exact-math-references | - | #97, #99, #117 | retire | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s03/101-retained-recompute | 72a9b6de950b | deleted | content-not-on-main | 42 | 16 | 44 | #139 merged | yes: #139 -> codex/s03/authoritative-research-registry | - | #45, #57, #86, #97, #99, #101, #102, #105 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/102-shapley-reference | ad1b7c412757 | deleted | content-not-on-main | 42 | 16 | 44 | #141 merged | yes: #141 -> codex/s03/authoritative-research-registry | #144 | #13, #47, #54, #57, #62, #102, #103, #105 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/103-factorial-reference | 3ecab95dc71a | deleted | content-not-on-main | 42 | 16 | 44 | #144 merged | yes: #144 -> codex/s03/102-shapley-reference | - | #19, #20, #22, #59, #62, #63, #97, #98, #102, #103, #104, #105 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/115-matrix-binding | f3a942f58f9c | deleted | content-not-on-main | 42 | 16 | 44 | #152 merged | yes: #152 -> codex/s03/authoritative-research-registry | - | #15, #38, #40, #104, #115 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/79-topology-fixtures | d5d8ec614b94 | deleted | content-not-on-main | 56 | 17 | 42 | #155 merged | yes: #155 -> codex/s03/authoritative-research-registry | - | #46, #48, #54, #63, #79 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/assurance-refinement | ca8c0b64b2a6 | deleted | content-not-on-main | 45 | 16 | 44 | #161 merged | yes: #161 -> codex/s03/77-admission-fixtures | - | #46, #111, #112, #114 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/capability-arithmetic-history | df5400cf68db | deleted | content-not-on-main | 47 | 18 | 42 | #166 merged | yes: #166 -> codex/s03/authoritative-research-registry | - | #21, #34, #51 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/ci-assurance-contracts | 91445ba22f57 | deleted | content-not-on-main | 42 | 16 | 44 | #131 merged | yes: #131 -> codex/s03/authoritative-research-registry | - | #111, #112, #113, #114, #115 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/data-outcome-contracts | 62404a65f63d | deleted | content-not-on-main | 23 | 15 | 44 | #128 merged | yes: #128 -> codex/s03/authoritative-research-registry | - | #101, #102, #103, #104, #105 | retire | undecided | - | - |
| codex/s03/industrial-replication-pilot | 8e984b47190c | deleted | content-not-on-main | 56 | 17 | 42 | #184 merged | yes: #184 -> codex/s03/authoritative-research-registry | - | #104 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/m4-scaling-contracts | 129f2ad72224 | deleted | content-not-on-main | 12 | 13 | 44 | #125 merged | yes: #125 -> codex/s03/authoritative-research-registry | - | #76, #77, #78, #79 | retire | undecided | - | - |
| codex/s03/m5-adapter-comparison | 025eefd9e81b | present | superseded-on-main | 0 | 0 | 167 | #176 merged | no | - | #87, #88, #89 | retire | undecided | - | - |
| codex/s03/m5-family-references | a7a7f8b95530 | deleted | superseded-on-main | 0 | 0 | 103 | #177 merged | no | - | #93, #94, #95, #96 | retire | undecided | - | - |
| codex/s03/m5-language-transfer | f2f8486d78cf | present | superseded-on-main | 0 | 0 | 130 | #175 merged | no | - | #91, #92 | retire | undecided | - | - |
| codex/s03/paired-outcome-pilot | f2786ab65d11 | deleted | content-not-on-main | 60 | 17 | 42 | #183 merged | yes: #183 -> codex/s03/authoritative-research-registry | - | #15, #103, #148 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/participation-sensitivity | 8e660c7dbd77 | deleted | content-not-on-main | 59 | 17 | 42 | #182 merged | yes: #182 -> codex/s03/authoritative-research-registry | - | #105 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/reference-adoption-review | b8efc7783e7d | deleted | content-not-on-main | 55 | 17 | 42 | #156 merged | yes: #156 -> codex/s03/authoritative-research-registry | - | #13, #23, #33, #52, #76, #78, #102, #103, #105 | retire | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s04/assurance-readiness | a728fd6eb917 | deleted | superseded-on-main | 0 | 0 | 192 | #178 merged | no | - | #21, #23, #24, #25 | retire | undecided | - | - |
| codex/s04/ci-policy-provenance-lane | 020c0408005e | deleted | superseded-on-main | 0 | 0 | 99 | #172 merged | no | - | #38, #41, #42 | retire | undecided | - | - |
| codex/s04/claim-evidence-report | 960164c10ba7 | deleted | superseded-on-main | 0 | 0 | 104 | #153 merged | no | - | #106, #108, #120 | retire | undecided | - | - |
| codex/s04/cpu-result-summaries | 6780c4327ede | deleted | superseded-on-main | 0 | 0 | 192 | #173 merged | no | - | #15, #17, #18 | retire | undecided | - | - |
| codex/s04/crypto-arithmetic-review | d1c13c9308a8 | deleted | superseded-on-main | 0 | 0 | 103 | #163 merged | no | - | #107 | retire | undecided | - | - |
| codex/s04/evidence-assurance | 468ef1a36a0c | deleted | content-not-on-main | 12 | 9 | 89 | #133 merged | yes: #133 -> codex/s04/model-capacity | - | #106, #107, #108, #109, #110 | retire | undecided | - | - |
| codex/s04/evidence-integrity | 675a9047b972 | present | superseded-on-main | 0 | 0 | 167 | #188 merged | no | - | #18, #41, #113 | retire | undecided | - | - |
| codex/s04/gate-reachability | 9fd13953a3c3 | deleted | superseded-on-main | 0 | 0 | 194 | #174 merged | no | - | #120, #149 | retire | undecided | - | - |
| codex/s04/integrate-ci14-ci15 | 71df3b02d1a5 | deleted | superseded-on-main | 0 | 0 | 99 | #140 merged | no | - | #109, #110 | retire | undecided | - | - |
| codex/s04/model-certificate-followup | 52ef76267128 | deleted | superseded-on-main | 0 | 0 | 97 | #171 merged | no | - | #43, #86, #87, #88 | retire | undecided | - | - |
| codex/s04/portal-integrity | 8eb81fabf38b | deleted | superseded-on-main | 0 | 0 | 103 | #189 merged | no | - | #18, #41, #43, #113, #118, #119, #120 | retire | undecided | - | - |
| codex/s04/queue-recovery-84 | c7092f02ad8f | deleted | superseded-on-main | 0 | 0 | 98 | #165 merged | no | - | #84, #106 | retire | undecided | - | - |
| codex/s04/research-ci | 49a6f96a1b2c | deleted | superseded-on-main | 0 | 0 | 98 | #122 merged | no | #127, #130 | #10, #11, #15, #16, #17, #18, #37, #43 | retire | undecided | - | - |
| codex/transcript-privacy-research | aa66cbdf4513 | present | content-not-on-main | 2 | 13 | 44 | #73 merged | yes: #73 -> codex/m0-scientific-specifications | #121 | #56, #57, #58, #59, #60 | keep-as-research-branch | undecided | - | - |
| codex/s01/accountant-receipt-attestation | 5e6da8fe918d | present | superseded-on-main | 0 | 0 | 154 | #265 merged | yes: #265 -> claude/s03-s02-requests | #269 | - | retire | undecided | - | Session 01 |
| codex/s01/ci22-import-inventory | 1dd8dbec28f2 | deleted | superseded-on-main | 0 | 0 | 191 | #266 merged | no | - | - | retire | undecided | - | Session 01 |
| codex/s01/state-v2-rust-conformance | c2a9cdd29a28 | present | content-not-on-main | 2 | 2 | 154 | #264 merged | yes: #264 -> codex/s01/protocol-v2-baseline | - | - | retire | undecided | - | Session 01 |
| codex/s01/detached-accounting-verifier | 59b34abdc771 | present | superseded-on-main | 0 | 0 | 154 | #269 merged | yes: #269 -> codex/s01/accountant-receipt-attestation | - | #194 | retire | undecided | - | - |
| codex/s01/protocol-v2-baseline | aa33cbf6ddd4 | present | content-not-on-main | 2 | 7 | 149 | - | no | #264 | - | land | undecided | - | S01 |
| codex/s02/os09-port-reconciliation | 5e3c3ff8c3c0 | present | superseded-on-main | 0 | 0 | 124 | #267 merged | no | - | #54, #117, #118, #119, #197, #234, #240 | retire | undecided | - | - |
| codex/s02/pilot-folded-conformance | 630e742161db | present | superseded-on-main | 0 | 0 | 123 | #268 merged | no | - | #55, #57, #234 | retire | undecided | - | - |
| codex/s03/runtime-v2-composition | 2614308f5bc4 | present | superseded-on-main | 0 | 0 | 130 | #272 merged | no | - | #49, #111, #112, #195, #204, #217, #237, #243, #259 | retire | undecided | - | - |
| codex/s04/ci23-provenance-port | 5150b3f5e49d | present | superseded-on-main | 0 | 0 | 121 | #275 merged | no | - | #118, #234 | retire | undecided | - | - |
| codex/s05/numerical-conformance-evidence | adf698bf4137 | present | superseded-on-main | 0 | 0 | 114 | #284 merged | no | - | #26, #27, #28, #29, #30, #31, #34, #109, #110 | retire | undecided | - | - |
| codex/s06/coalition-value | 5605aa169077 | present | superseded-on-main | 0 | 0 | 149 | #285 merged | no | - | #102, #146 | retire | undecided | - | - |
| codex/s06/edge-process | c676a9bde72c | present | superseded-on-main | 0 | 0 | 136 | #290 merged | no | - | #95 | retire | undecided | - | - |
| codex/s06/numerical-refinement | 49ae44125a87 | present | superseded-on-main | 0 | 0 | 114 | #287 merged | no | - | #85 | retire | undecided | - | - |
| codex/s06/outcome-semantics | 39ae6a6aff4a | present | superseded-on-main | 0 | 0 | 136 | #289 merged | no | - | #119, #148 | retire | undecided | - | - |
| codex/s06/robust-neural-vectors | 4cb9b698c0c2 | present | superseded-on-main | 0 | 0 | 114 | #288 merged | no | - | #89, #90 | retire | undecided | - | - |
| codex/s06/study-feasibility | 0f764957f5ba | present | superseded-on-main | 0 | 0 | 114 | #291 merged | no | - | #105 | retire | undecided | - | - |
| codex/s07/certificate-structure-reference | 2f162a5228b6 | present | superseded-on-main | 0 | 0 | 117 | #282 merged | no | - | #78 | retire | undecided | - | - |
| codex/s07/certified-frontier-reference | bc2cd554797e | present | content-not-on-main | 3 | 1 | 32 | #276 open | no | - | #80 | review-open-pr | undecided | - | S05 (#80) |
| codex/s07/measurement-map | fc41c8530b3b | present | superseded-on-main | 0 | 0 | 120 | #277 merged | no | - | #42, #63, #216, #236 | retire | undecided | - | - |
| codex/s07/relay-topology-reference | a1907dd6ef1d | present | superseded-on-main | 0 | 0 | 120 | #280 merged | no | - | #79 | retire | undecided | - | - |
| codex/s07/witness-checkpoint-reference | db53b988c25a | present | superseded-on-main | 0 | 0 | 114 | #281 merged | no | - | #76 | retire | undecided | - | - |
| codex/s08/assurance-review-pq | 116d735be60f | present | superseded-on-main | 0 | 0 | 112 | #293 merged | no | - | #21, #24, #83, #107, #234 | retire | undecided | - | - |
| codex/s08/release-evidence-handoff | 57b22270629f | present | superseded-on-main | 0 | 0 | 151 | #292 merged | no | - | #25, #41, #43, #234 | retire | undecided | - | - |
| claude/dep-314-supersede | cd28a2febb00 | present | superseded-on-main | 0 | 0 | 113 | #317 merged | no | - | #208 | retire | undecided | - | - |
| claude/dep-316-supersede | 2d9d8438ef5e | present | superseded-on-main | 0 | 0 | 49 | #318 merged | no | - | #208 | retire | undecided | - | - |
| claude/dependabot-ignore-rusqlite-rand | 362c982ff2dd | present | superseded-on-main | 0 | 0 | 67 | #319 merged | no | - | #107, #208 | retire | undecided | - | - |
| claude/deps-attrs-26.1.0 | ffa9713fa2f4 | present | superseded-on-main | 0 | 0 | 149 | #303 merged | no | - | #208 | retire | undecided | - | - |
| claude/deps-jsonschema-specifications-2025.9.1 | 7c5b1410c95b | present | superseded-on-main | 0 | 0 | 149 | #304 merged | no | - | #208 | retire | undecided | - | - |
| claude/deps-serde-1.0.229 | 5071ea854378 | present | superseded-on-main | 0 | 0 | 138 | #305 merged | no | - | #208 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp | ec4bced3df22 | present | content-not-on-main | 0 | 3 | 138 | - | no | - | - | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-240-repin | 978122a105fb | present | superseded-on-main | 0 | 0 | 3 | #383 merged | no | - | #240 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-241-export-inputs | 7c5fe89d3e48 | present | superseded-on-main | 0 | 0 | 5 | #382 merged | no | - | #219, #241 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-26-range-ledger | 0ee498876871 | present | content-on-main | 0 | 0 | 0 | #384 merged | no | - | #26 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-346-authority-keys | c067ab14f24c | present | superseded-on-main | 0 | 0 | 10 | #381 merged | no | - | #346 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-cpu-gate | bab465b1eaae | present | superseded-on-main | 0 | 0 | 95 | #367 merged | no | - | - | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-pilot-a1 | 378d288a1bb3 | present | superseded-on-main | 0 | 0 | 141 | #224 merged | no | - | #107, #190, #191, #192, #193, #194, #195, #196, #215 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-admission-tests | 130a8dda6554 | present | superseded-on-main | 0 | 0 | 84 | #357 merged | no | - | #33, #35, #44, #47, #48, #107 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-canonical-points | fafc7bfc96fb | present | superseded-on-main | 0 | 0 | 69 | #330 merged | no | - | #35 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-chain-authority | 2745faf18814 | present | superseded-on-main | 0 | 0 | 136 | #300 merged | no | - | #217, #234 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-continuation-d | 23b7bf07824b | present | superseded-on-main | 0 | 0 | 102 | #296 merged | no | - | #195, #234 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-dco-clean-merge | d9d878f3a82e | present | superseded-on-main | 0 | 0 | 136 | #312 merged | no | - | #207 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-docs-profile | 761fa5a16991 | present | superseded-on-main | 0 | 0 | 76 | #354 merged | no | - | #190, #220 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-envelope-strict | 781f87e7b31f | present | superseded-on-main | 0 | 0 | 99 | #322 merged | no | - | #35, #190, #191, #192 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-keys-processes | dad140fff033 | present | superseded-on-main | 0 | 0 | 63 | #325 merged | no | - | #107, #192 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-locked-build | 59072aa66aa7 | present | superseded-on-main | 0 | 0 | 81 | #355 merged | no | - | #30 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-numeric-fixtures | bd09613c009a | present | superseded-on-main | 0 | 0 | 81 | #356 merged | no | - | #27, #28, #29, #107 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-numeric-proof | 61b2dba4b4ee | present | superseded-on-main | 0 | 0 | 86 | #358 merged | no | - | #26, #27, #29, #107, #215 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-numeric-vectors | b07422f35a3f | present | superseded-on-main | 0 | 0 | 63 | #331 merged | no | - | #34 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-packet-binding | f53b1a7f2d7f | present | superseded-on-main | 0 | 0 | 71 | #343 merged | no | - | #44, #107, #216 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-private-tests | 6f51fa9fcd16 | present | superseded-on-main | 0 | 0 | 88 | #359 merged | no | - | #30, #31, #32, #36, #107 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-receipt-conservation | 5483e5eef581 | present | superseded-on-main | 0 | 0 | 63 | #332 merged | no | - | #48 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s01-receipt-model-ids | 2d43a5a626b4 | present | superseded-on-main | 0 | 0 | 61 | #328 merged | no | - | #45, #148, #220 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-103-factorial-negatives | 0cc0b8b807dc | present | superseded-on-main | 0 | 0 | 13 | #380 merged | no | - | #103 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-114-gate-conditions | 08179ef76fdb | present | superseded-on-main | 0 | 0 | 18 | #377 merged | no | - | #54, #55, #57, #107, #114 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-195-skipped-rounds | af3be6afec56 | present | superseded-on-main | 0 | 0 | 14 | #379 merged | no | - | #194, #195, #196 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-58-cross-round | 5b08869eb774 | present | superseded-on-main | 0 | 0 | 18 | #378 merged | no | - | #58, #59 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-folded-mechanism | 188b440049ab | present | superseded-on-main | 0 | 0 | 104 | #226 merged | yes: #226 -> claude/exciting-mendel-bkk4gp-s02-sensitivity | #227 | #54, #55, #58, #98, #100, #197, #209 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-join | a9f0f781a109 | present | superseded-on-main | 0 | 0 | 104 | #228 merged | yes: #228 -> claude/exciting-mendel-bkk4gp-s02-observer-composition | #229 | #54, #58, #98, #100, #197, #209 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-observer-composition | 9d9ef1f58d89 | present | superseded-on-main | 0 | 0 | 104 | #227 merged | yes: #227 -> claude/exciting-mendel-bkk4gp-s02-folded-mechanism | #228 | #54, #55, #58, #98, #100, #197, #209 | retire | undecided | - | - |
| claude/exciting-mendel-bkk4gp-s02-summaries | d44e4f75bd33 | present | superseded-on-main | 0 | 0 | 104 | #229 merged | yes: #229 -> claude/exciting-mendel-bkk4gp-s02-join | - | #54, #58, #98, #100, #197, #209 | retire | undecided | - | - |
| claude/focused-goodall-pmeakh | 5d0fb86c6440 | present | superseded-on-main | 0 | 0 | 190 | #223 merged, #239 closed | no | - | #111, #112, #200, #201, #206, #207, #208, #209, #210, #211, #212, #219 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-146-independent | dae0f8a62a2b | present | superseded-on-main | 0 | 0 | 51 | #326 merged | no | - | #102, #146 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-coverage-56-103 | 2ec6e254ac0d | present | superseded-on-main | 0 | 0 | 52 | #349 merged | no | - | #54, #55, #56, #58, #103, #107 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-data-policy | 9db84643c8a6 | present | superseded-on-main | 0 | 0 | 192 | #252 merged | no | - | - | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-deletion-effects-101 | 31e8fe7f39dd | present | superseded-on-main | 0 | 0 | 114 | #327 merged | no | - | #101 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-lineage-97-99 | 311e0173020e | present | superseded-on-main | 0 | 0 | 56 | #321 merged | no | - | #97, #99 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-lineage-check-117 | 2d2a2e8a8044 | present | superseded-on-main | 0 | 0 | 56 | #323 merged | no | - | #97, #98, #99, #117 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-outcomes-101-102 | a7639b28e872 | present | superseded-on-main | 0 | 0 | 73 | #348 merged | no | - | #47, #101, #102, #196 | retire | undecided | - | - |
| claude/laughing-planck-edjamg-s02-state-v2 | 896d7bd85f4c | present | superseded-on-main | 0 | 0 | 153 | #256 merged | no | - | #193 | retire | undecided | - | - |
| claude/quirky-maxwell-ozkdap | 1a477cf8891e | present | superseded-on-main | 0 | 0 | 155 | #222 merged, #242 merged, #244 merged | no | - | #107, #148, #195, #201, #213, #214, #215, #216, #217, #218, #219, #220, #221, #234, #235 | retire | undecided | - | - |
| claude/release-only-heavy-tests-179638932528650 | 60911b643731 | present | superseded-on-main | 0 | 0 | 190 | #238 merged | no | - | #200, #202 | retire | undecided | - | - |
| claude/s03-111-replay-provenance | d77f1a845a28 | present | superseded-on-main | 0 | 0 | 97 | #363 merged | no | - | #111 | retire | undecided | - | - |
| claude/s03-204-runbook-gaps | 4edb503e4741 | present | superseded-on-main | 0 | 0 | 69 | #342 merged | no | - | #204 | retire | undecided | - | - |
| claude/s03-204-walkthrough-kit | ca93ee34d776 | present | superseded-on-main | 0 | 0 | 49 | #337 merged | no | - | #204 | retire | undecided | - | - |
| claude/s03-217-51-chain-parent-release | 71c687a2f8e9 | present | superseded-on-main | 0 | 0 | 91 | #360 merged | no | - | #51, #217 | retire | undecided | - | - |
| claude/s03-217-chain-oracle | b695236ee829 | present | superseded-on-main | 0 | 0 | 61 | #336 merged | no | - | #217 | retire | undecided | - | - |
| claude/s03-217-rotation-between-rounds | edee54be99cb | present | superseded-on-main | 0 | 0 | 47 | #340 merged | no | #345 | #217 | retire | undecided | - | - |
| claude/s03-243-code-controls | f4df1f16418d | present | superseded-on-main | 0 | 0 | 71 | #335 merged | no | - | #243 | retire | undecided | - | - |
| claude/s03-259-accepted-retry | 570b39534f13 | present | superseded-on-main | 0 | 0 | 63 | #333 merged | no | - | #259 | retire | undecided | - | - |
| claude/s03-344-next-round-manifest | f2d63ad9ccf1 | present | superseded-on-main | 0 | 0 | 120 | #345 merged | yes: #345 -> claude/s03-217-rotation-between-rounds | - | #217, #344 | retire | undecided | - | - |
| claude/s03-346-rotation-files | 7de6c4ab0c1a | present | superseded-on-main | 0 | 0 | 71 | #347 merged | no | - | #346 | retire | undecided | - | - |
| claude/s03-49-duplicate-finish | 9f5517ee7834 | present | superseded-on-main | 0 | 0 | 55 | #341 merged | no | - | #49 | retire | undecided | - | - |
| claude/s03-49-k2-exposed-abort | 31113660d69c | present | superseded-on-main | 0 | 0 | 63 | #338 merged | no | - | #49, #204 | retire | undecided | - | - |
| claude/s03-50-duplicate-share | c589864bd5f0 | present | superseded-on-main | 0 | 0 | 94 | #362 merged | no | - | #50 | retire | undecided | - | - |
| claude/s03-51-equivocation | ea4c1e62bdfa | present | superseded-on-main | 0 | 0 | 69 | #339 merged | no | - | #51, #204 | retire | undecided | - | - |
| claude/s03-ci-research-outcomes | 15149cf06a4d | present | superseded-on-main | 0 | 0 | 104 | #366 merged | yes: #366 -> claude/s04-gate-timeout-2396 | - | - | retire | undecided | - | - |
| claude/s03-core-durable-tests | 6259edcd5d5c | present | superseded-on-main | 0 | 0 | 112 | #364 merged | no | - | #46, #112 | retire | undecided | - | - |
| claude/s03-k0-readonly-status | 6f483d54a5a3 | present | superseded-on-main | 0 | 0 | 56 | #334 merged | no | - | #204, #259 | retire | undecided | - | - |
| claude/s03-operator-docs-rollback | dff65412a44e | present | superseded-on-main | 0 | 0 | 92 | #361 merged | no | - | #204, #213, #237, #241 | retire | undecided | - | - |
| claude/s03-recovery-exercises | a616d4c4b6fe | present | superseded-on-main | 0 | 0 | 125 | #260 merged | no | - | #202, #203, #204, #234, #237, #243, #259 | retire | undecided | - | - |
| claude/s03-s02-requests | 8627df7be932 | present | superseded-on-main | 0 | 0 | 125 | #263 merged | no | #265 | #194, #195, #196, #234, #243, #259 | retire | undecided | - | - |
| claude/s04-benchmark-censoring | 79944fdffb81 | present | superseded-on-main | 0 | 0 | 115 | #324 merged | no | - | #15, #42, #116 | retire | undecided | - | - |
| claude/s04-dependency-dispositions | 1ee4e3987123 | present | superseded-on-main | 0 | 0 | 153 | #248 merged | no | - | #39, #208, #234 | retire | undecided | - | - |
| claude/s04-export-real-round | e4c9f8a4884a | present | superseded-on-main | 0 | 0 | 127 | #255 merged | no | - | #219, #221, #241 | retire | undecided | - | - |
| claude/s04-gate-evidence | 8ad496f214e5 | present | superseded-on-main | 0 | 0 | 117 | - | no | - | - | retire | undecided | - | - |
| claude/s04-gate-reachability | 5bc65ba4e0db | present | superseded-on-main | 0 | 0 | 117 | #320 merged | no | - | #120, #149, #218 | retire | undecided | - | - |
| claude/s04-gate-timeout-2396 | 19c56cdbaa89 | present | superseded-on-main | 0 | 0 | 33 | #351 merged | no | #366 | #149, #218 | retire | undecided | - | - |
| claude/s04-inventory-repin | e71f68ce9d07 | present | superseded-on-main | 0 | 0 | 125 | #245 merged | no | - | #149, #197, #209, #234, #240 | retire | undecided | - | - |
| claude/s04-inventory-repin-2396 | dfc0054bd24f | present | superseded-on-main | 0 | 0 | 71 | #350 merged | no | - | #240 | retire | undecided | - | - |
| claude/s04-lane-tests | c3bfee9d8644 | present | superseded-on-main | 0 | 0 | 75 | #353 merged | no | - | #37, #38, #43, #107 | retire | undecided | - | - |
| claude/s04-multiprocess-gate | 8bd77f659615 | present | superseded-on-main | 0 | 0 | 155 | #246 merged | no | - | #38, #217, #218, #234, #235 | retire | undecided | - | - |
| claude/s04-readiness-status | b55e72e3a391 | present | superseded-on-main | 0 | 0 | 190 | #254 merged | yes: #254 -> claude/s04-round-cost | - | #107, #196, #213, #236, #237 | retire | undecided | - | - |
| claude/s04-regression-tests | cbdb29d68c5c | present | superseded-on-main | 0 | 0 | 51 | #352 merged | no | - | #15, #17, #42, #109, #110, #116, #120 | retire | undecided | - | - |
| claude/s04-reports-release-gpu | 9c93a2d66a51 | present | superseded-on-main | 0 | 0 | 57 | #365 merged | no | - | - | retire | undecided | - | - |
| claude/s04-reproduce-prereqs | c28d7430330c | present | superseded-on-main | 0 | 0 | 114 | #329 merged | no | - | #43, #221 | retire | undecided | - | - |
| claude/s04-validate-timeout | 9ff7fb5fae8a | present | superseded-on-main | 0 | 0 | 192 | #262 merged | no | - | - | retire | undecided | - | - |
| claude/zen-allen-a73cbi | 25013521e33d | present | superseded-on-main | 0 | 0 | 77 | #368 merged | no | - | #5, #6 | retire | undecided | - | - |
| cursor/supersede-codeql-369-ee57 | e36785a8e0fd | present | superseded-on-main | 0 | 0 | 24 | #376 merged | no | - | #208 | retire | undecided | - | - |
| cursor/supersede-referencing-373-ee57 | e5b585650cf8 | present | superseded-on-main | 0 | 0 | 31 | #374 merged | no | - | #208 | retire | undecided | - | - |
| cursor/supersede-types-pyyaml-370-ee57 | 7d0fb4716b07 | present | superseded-on-main | 0 | 0 | 26 | #375 merged | no | - | #208 | retire | undecided | - | - |
| dependabot/cargo/ark-crypto-primitives-0.5.1 | fd3042ede580 | present | content-not-on-main | 0 | 3 | 67 | #372 open | no | - | - | review-open-pr | undecided | - | - |
| dependabot/cargo/ed25519-dalek-3.0.0 | 84dd262929e6 | present | content-not-on-main | 0 | 3 | 67 | #371 open | no | - | - | review-open-pr | undecided | - | - |
| dependabot/cargo/hpke-0.15.2 | e07e223459ff | present | content-not-on-main | 0 | 2 | 151 | #299 closed | no | - | #81, #82, #87, #91, #92, #96, #97, #105, #106, #107, #111, #112, #114, #120 | retire | undecided | - | - |
| dependabot/pip/attrs-26.1.0 | 549e0b388882 | present | superseded-on-main | 0 | 0 | 153 | #298 closed | no | - | - | retire | undecided | - | - |
| dependabot/pip/jsonschema-specifications-2025.9.1 | af6b731c9174 | present | superseded-on-main | 0 | 0 | 153 | #297 closed | no | - | #103, #105, #106, #107 | retire | undecided | - | - |

missing-head: 0; decisions undecided: 184

## Limitations

- Content equality does not show that code is invoked by a workflow, nor that a
  gate runs; that remains #149's job.
- Presence is per path and per object id. A file moved to another path on main
  is reported absent unless its object is also reachable from main's history;
  a small or empty file whose bytes happen to exist elsewhere in main's history
  is reported superseded.
- `differing` does not say which side is newer: a branch that predates later
  edits on main shows those paths as differing when its version never landed.
- Heads, PR states and issue references are a snapshot recorded on
  2026-12-23 for #240; a branch that moves after that
  is compared at its pinned head until the inventory is re-recorded. The command
  never refreshes them.
- A recommendation is S04's reading of the comparison, not a decision; the
  maintainer may decide otherwise for reasons the file contents do not show.
- Paths deleted on the branch but present on main are not reported; the
  inventory is about content the branch would bring.
