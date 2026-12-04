# Branch content inventory (#209)

For every `codex/*` branch, and so for every pull request whose base is not
`main`, this records what content is not on `main`, which pull requests own the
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
  --revision d0d970b9973b52236965438ec5127a79a7c5b46c \
  --inventory ci/branch-inventory-v1.json
# full path lists per branch:
PYTHONPATH=src uv run --locked python -m fzkml_ci.branch_inventory branches \
  --revision d0d970b9973b52236965438ec5127a79a7c5b46c \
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
When the inventory was recorded `origin/main` had moved one merge (#163) to
`d0d970b9973b52236965438ec5127a79a7c5b46c`, so that revision is pinned.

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
SHAs, unsorted or duplicate issue numbers and a PR whose base is its own head.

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

## Result

Measured on the recorded clone (69 heads plus main, 584 paths on main, 84
commits of main history): `time` reports 0.48 s wall (0.40 s user) for the
command run directly with the project interpreter, and 0.50 s through
`uv run --locked`. Output:

main d0d970b9973b52236965438ec5127a79a7c5b46c: 69 branches, content compared by Git object id

| branch | head | status | absent | differing | superseded | PRs | base not main | base for | issues | decision | lands by | suggested owner |
| --- | --- | --- | ---: | ---: | ---: | --- | --- | --- | --- | --- | --- | --- |
| codex/s02/exact-math-references | aba28ea8009b | content-not-on-main | 121 | 13 | 26 | #124 merged | yes: #124 -> codex/language-contract-bindings | #126, #132, #142, #164, #167, #168, #169, #179, #180, #181, #185, #187 | #20, #28, #29, #54, #55, #56, #57, #58, #59, #60, #61, #62, #63, #85 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/protected-experiments | 45345c6b5b0d | content-not-on-main | 68 | 6 | 31 | #126 merged | yes: #126 -> codex/s02/exact-math-references | #162 | #80, #81, #82, #83 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/language-contract-bindings | cacc8d03f43c | content-not-on-main | 102 | 13 | 26 | #72 merged | yes: #72 -> codex/ci-foundation | #74, #75, #124, #129, #151, #158, #160 | #9, #26, #27, #29, #30, #31 | undecided | - | - |
| codex/s03/authoritative-research-registry | 1ef990362fd4 | content-not-on-main | 84 | 16 | 31 | #121 merged | yes: #121 -> codex/transcript-privacy-research | #125, #128, #131, #139, #141, #152, #154, #155, #156, #166, #182, #183, #184, #186 | #1, #12, #13, #14, #15, #16, #19, #21, #22, #23, #24, #25 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row; S03 (#148 cell) |
| codex/s03/77-admission-fixtures | 8f7ef8705173 | content-not-on-main | 52 | 14 | 31 | #154 merged | yes: #154 -> codex/s03/authoritative-research-registry | #161 | #35, #48, #49, #63, #77 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s01/117-s02-lineage | 6c69b99aa1fa | content-not-on-main | 0 | 4 | 2 | #143 merged | no | #147, #150 | #97, #99, #117 | undecided | - | OS-09 (#197) slice (S02) for the negatives under scripts/, specs/ci/, src/fzkml_ci/, tests/; S04 applies the scripts/validate and compliance/files.json lines |
| codex/s04/model-capacity | 6d832d6704d4 | content-not-on-main | 12 | 9 | 11 | #127 merged | yes: #127 -> codex/s04/research-ci | #133 | #84, #86, #87, #88 | undecided | - | - |
| codex/ci-foundation | 3806d0a99775 | content-not-on-main | 0 | 10 | 38 | #67 merged | yes: #67 -> codex/m0-governance-foundation | #68, #69, #72 | #9, #10, #11, #12, #14, #15, #16, #17, #18 | undecided | - | - |
| codex/ci-research-release | 71a6af568f41 | content-not-on-main | 15 | 16 | 34 | #68 merged | yes: #68 -> codex/ci-foundation | #71 | #37, #38, #39, #40, #41, #42, #43 | undecided | - | - |
| codex/history-witness-dp | 859c3128538d | content-not-on-main | 18 | 3 | 36 | #70 merged | yes: #70 -> codex/m0-scientific-specifications | - | #51, #52, #53, #54, #55 | undecided | - | - |
| codex/m0-governance-foundation | 782fa993ad8e | superseded-on-main | 0 | 0 | 22 | #66 merged | no | #67 | #1, #2, #3, #4, #5, #6, #7, #8 | undecided | - | - |
| codex/m0-scientific-specifications | f537ae6c65f2 | content-not-on-main | 18 | 3 | 36 | #69 merged | yes: #69 -> codex/ci-foundation | #70, #73 | #12, #13, #14, #15, #19, #20, #21, #22, #23 | undecided | - | - |
| codex/privacy-performance-research | 46161a8a0b82 | content-not-on-main | 15 | 16 | 34 | #71 merged | yes: #71 -> codex/ci-research-release | - | #21, #26, #33, #55, #60, #61, #62, #63, #64, #65 | undecided | - | - |
| codex/private-transition-proof | 9af2c3d46af3 | content-not-on-main | 1 | 9 | 26 | #75 merged | yes: #75 -> codex/language-contract-bindings | #123 | #32, #33, #34, #35, #36 | undecided | - | - |
| codex/protected-aggregation | cb3590648f3a | superseded-on-main | 0 | 0 | 29 | #74 merged | yes: #74 -> codex/language-contract-bindings | - | #44, #45, #46, #47, #48, #49, #50 | undecided | - | - |
| codex/s01/118-provenance | f1595ea159b6 | content-not-on-main | 0 | 3 | 19 | #147 merged | yes: #147 -> codex/s01/117-s02-lineage | - | #7, #18, #91, #118 | undecided | - | - |
| codex/s01/119-matched-outcomes | 49fdbf4ec8fb | content-not-on-main | 0 | 3 | 19 | #150 merged | yes: #150 -> codex/s01/117-s02-lineage | - | #119 | undecided | - | - |
| codex/s01/90-neural-reproduction | 12f9fcfc759f | content-not-on-main | 94 | 13 | 26 | #158 open | yes: #158 -> codex/language-contract-bindings | - | #90 | undecided | - | - |
| codex/s01/95-edge-availability | 80f935ec5b4e | content-not-on-main | 94 | 13 | 26 | #160 open | yes: #160 -> codex/language-contract-bindings | - | #95 | undecided | - | - |
| codex/s01/ci-evidence-gates | 29093c61a6d0 | superseded-on-main | 0 | 0 | 24 | #130 merged | yes: #130 -> codex/s04/research-ci | - | #116, #117, #118, #119, #120 | undecided | - | - |
| codex/s01/m5-model-workloads | 4205c94131dc | content-not-on-main | 10 | 10 | 26 | #129 merged | yes: #129 -> codex/language-contract-bindings | - | #89, #90, #91, #92, #93, #94, #95 | undecided | - | - |
| codex/s01/rust-core-zkproofs | b58b43e792bc | content-not-on-main | 1 | 6 | 30 | #123 merged | yes: #123 -> codex/private-transition-proof | - | #9, #26, #27, #29, #32, #33, #34, #35, #36, #45 | undecided | - | - |
| codex/s02/146-coalition-value | 1f44f03b788c | content-not-on-main | 68 | 16 | 31 | #186 merged | yes: #186 -> codex/s03/authoritative-research-registry | - | #102, #146 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row; OS-09 (#197) for S02 mathematics |
| codex/s02/59-completion-evidence | 4bd71ff5d1cf | content-not-on-main | 121 | 13 | 26 | #168 open | yes: #168 -> codex/s02/exact-math-references | - | #59, #81 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/59-matched-completion | ed3721bfb762 | content-not-on-main | 122 | 13 | 26 | #185 open | yes: #185 -> codex/s02/exact-math-references | - | #59 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/62-fairness-evidence | ba944eb98bfe | content-not-on-main | 121 | 13 | 26 | #169 open | yes: #169 -> codex/s02/exact-math-references | - | #62, #81 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/63-pipeline-unit-cost | c24e932f0c59 | content-not-on-main | 111 | 13 | 26 | #187 merged | yes: #187 -> codex/s02/exact-math-references | - | #63 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/81-collaborative-evidence | c16b6fe10560 | content-not-on-main | 117 | 13 | 26 | #167 merged | yes: #167 -> codex/s02/exact-math-references | - | #59, #62, #81 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/compression-trajectory | 9a8d54c830d5 | content-not-on-main | 119 | 13 | 26 | #180 open | yes: #180 -> codex/s02/exact-math-references | - | #60, #85 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/data-lineage | 22298f4624aa | content-not-on-main | 93 | 12 | 26 | #132 merged | yes: #132 -> codex/s02/exact-math-references | #159 | #96, #97, #98, #99, #100 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/four-reference-checks | 0645cecce166 | content-not-on-main | 104 | 13 | 26 | #164 merged | yes: #164 -> codex/s02/exact-math-references | - | #60, #80, #83, #96 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/he-mpc-costs | 1d635f3665eb | content-not-on-main | 80 | 6 | 31 | #162 open | yes: #162 -> codex/s02/protected-experiments | - | #82 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/join-exhaustive | cf8ba25c230e | content-not-on-main | 93 | 12 | 26 | #159 merged | yes: #159 -> codex/s02/data-lineage | - | #98 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/joint-release-observers | b5dbc1b25033 | content-not-on-main | 1 | 2 | 0 | #170 open | no | - | #58 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/multivariate-refinement | cb8c8e714b78 | content-not-on-main | 102 | 13 | 26 | #151 merged | yes: #151 -> codex/language-contract-bindings | - | #85, #100 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/observer-outcome-evidence | c80e3c3499d4 | content-not-on-main | 123 | 13 | 26 | #179 open | yes: #179 -> codex/s02/exact-math-references | - | #61, #62, #102 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/observer-privacy-reference | 14cb20ced8e0 | content-not-on-main | 121 | 13 | 26 | #181 merged | yes: #181 -> codex/s02/exact-math-references | - | #54, #58 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s02/snapshot-replay | 9133b0e0dbbc | content-not-on-main | 100 | 13 | 26 | #142 merged | yes: #142 -> codex/s02/exact-math-references | - | #97, #99, #117 | undecided | - | OS-09 (#197) for S02 mathematics |
| codex/s03/101-retained-recompute | 72a9b6de950b | content-not-on-main | 49 | 14 | 31 | #139 merged | yes: #139 -> codex/s03/authoritative-research-registry | - | #45, #57, #86, #97, #99, #101, #102, #105 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/102-shapley-reference | ad1b7c412757 | content-not-on-main | 49 | 14 | 31 | #141 merged | yes: #141 -> codex/s03/authoritative-research-registry | #144 | #13, #47, #54, #57, #62, #102, #103, #105 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/103-factorial-reference | 3ecab95dc71a | content-not-on-main | 49 | 14 | 31 | #144 merged | yes: #144 -> codex/s03/102-shapley-reference | - | #19, #20, #22, #59, #62, #63, #97, #98, #102, #103, #104, #105 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/115-matrix-binding | f3a942f58f9c | content-not-on-main | 49 | 14 | 31 | #152 merged | yes: #152 -> codex/s03/authoritative-research-registry | - | #15, #38, #40, #104, #115 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/79-topology-fixtures | d5d8ec614b94 | content-not-on-main | 63 | 16 | 31 | #155 merged | yes: #155 -> codex/s03/authoritative-research-registry | - | #46, #48, #54, #63, #79 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/assurance-refinement | ca8c0b64b2a6 | content-not-on-main | 52 | 14 | 31 | #161 merged | yes: #161 -> codex/s03/77-admission-fixtures | - | #46, #111, #112, #114 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/capability-arithmetic-history | df5400cf68db | content-not-on-main | 54 | 16 | 31 | #166 merged | yes: #166 -> codex/s03/authoritative-research-registry | - | #21, #34, #51 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/ci-assurance-contracts | 91445ba22f57 | content-not-on-main | 49 | 14 | 31 | #131 merged | yes: #131 -> codex/s03/authoritative-research-registry | - | #111, #112, #113, #114, #115 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/data-outcome-contracts | 62404a65f63d | content-not-on-main | 30 | 13 | 31 | #128 merged | yes: #128 -> codex/s03/authoritative-research-registry | - | #101, #102, #103, #104, #105 | undecided | - | - |
| codex/s03/industrial-replication-pilot | 8e984b47190c | content-not-on-main | 72 | 16 | 31 | #184 merged | yes: #184 -> codex/s03/authoritative-research-registry | - | #104 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/m4-scaling-contracts | 129f2ad72224 | content-not-on-main | 12 | 13 | 31 | #125 merged | yes: #125 -> codex/s03/authoritative-research-registry | - | #76, #77, #78, #79 | undecided | - | - |
| codex/s03/m5-adapter-comparison | e7bf3431e1a1 | content-not-on-main | 3 | 1 | 1 | #176 open | no | - | #87, #88, #89 | undecided | - | - |
| codex/s03/m5-family-references | a7a7f8b95530 | superseded-on-main | 0 | 0 | 2 | #177 merged | no | - | #93, #94, #95, #96 | undecided | - | - |
| codex/s03/m5-language-transfer | 140013d13fa5 | content-not-on-main | 4 | 1 | 1 | #175 open | no | - | #91, #92 | undecided | - | - |
| codex/s03/paired-outcome-pilot | f2786ab65d11 | content-not-on-main | 67 | 16 | 31 | #183 merged | yes: #183 -> codex/s03/authoritative-research-registry | - | #15, #103, #148 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/participation-sensitivity | 8e660c7dbd77 | content-not-on-main | 66 | 16 | 31 | #182 merged | yes: #182 -> codex/s03/authoritative-research-registry | - | #105 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s03/reference-adoption-review | b8efc7783e7d | content-not-on-main | 62 | 16 | 31 | #156 merged | yes: #156 -> codex/s03/authoritative-research-registry | - | #13, #23, #33, #52, #76, #78, #102, #103, #105 | undecided | - | S03 lands specifications/ci_assurance/**; S04 adds the workflow step, digest refresh and gate-inventory row |
| codex/s04/assurance-readiness | aee8b98b33c7 | content-not-on-main | 4 | 4 | 0 | #178 open | no | - | #21, #23, #24, #25 | undecided | - | - |
| codex/s04/ci-policy-provenance-lane | 020c0408005e | superseded-on-main | 0 | 0 | 11 | #172 merged | no | - | #38, #41, #42 | undecided | - | - |
| codex/s04/claim-evidence-report | 960164c10ba7 | superseded-on-main | 0 | 0 | 8 | #153 merged | no | - | #106, #108, #120 | undecided | - | - |
| codex/s04/cpu-result-summaries | 02ee1636220d | content-not-on-main | 2 | 8 | 1 | #173 open | no | - | #15, #17, #18 | undecided | - | - |
| codex/s04/crypto-arithmetic-review | d1c13c9308a8 | content-on-main | 0 | 0 | 0 | #163 merged | no | - | #107 | undecided | - | - |
| codex/s04/evidence-assurance | 468ef1a36a0c | content-not-on-main | 12 | 9 | 11 | #133 merged | yes: #133 -> codex/s04/model-capacity | - | #106, #107, #108, #109, #110 | undecided | - | - |
| codex/s04/evidence-integrity | 7e24d34929a1 | content-not-on-main | 1 | 7 | 1 | #188 open | no | - | #18, #41, #113 | undecided | - | - |
| codex/s04/gate-reachability | 9a0c08e2a022 | content-not-on-main | 6 | 2 | 0 | #174 open | no | - | #120, #149 | undecided | - | - |
| codex/s04/integrate-ci14-ci15 | 71df3b02d1a5 | superseded-on-main | 0 | 0 | 14 | #140 merged | no | - | #109, #110 | undecided | - | - |
| codex/s04/model-certificate-followup | 52ef76267128 | superseded-on-main | 0 | 0 | 9 | #171 merged | no | - | #43, #86, #87, #88 | undecided | - | - |
| codex/s04/portal-integrity | 8eb81fabf38b | superseded-on-main | 0 | 0 | 2 | #189 merged | no | - | #18, #41, #43, #113, #118, #119, #120 | undecided | - | - |
| codex/s04/queue-recovery-84 | c7092f02ad8f | superseded-on-main | 0 | 0 | 8 | #165 merged | no | - | #84, #106 | undecided | - | - |
| codex/s04/research-ci | 49a6f96a1b2c | superseded-on-main | 0 | 0 | 24 | #122 merged | no | #127, #130 | #10, #11, #15, #16, #17, #18, #37, #43 | undecided | - | - |
| codex/transcript-privacy-research | aa66cbdf4513 | content-not-on-main | 2 | 13 | 31 | #73 merged | yes: #73 -> codex/m0-scientific-specifications | #121 | #56, #57, #58, #59, #60 | undecided | - | - |

missing-head: 0; decisions undecided: 69

Summary: 69 branches, none `missing-head`; 1 `content-on-main`
(`codex/s04/crypto-arithmetic-review`), 11 `superseded-on-main`, 57
`content-not-on-main`; all 69 decisions `undecided`.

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
  2026-12-04; a branch that moves after that is compared at its pinned head
  until the inventory is re-recorded. The command never refreshes them.
- Paths deleted on the branch but present on main are not reported; the
  inventory is about content the branch would bring.
