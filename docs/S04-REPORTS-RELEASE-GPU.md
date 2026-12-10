# S04 audit: public reports, tagged evidence releases and disabled GPU

Scope: `.github/workflows/reports.yml`, `release.yml` and `gpu.yml` at main
2396e00. Everything here was checked locally with synthetic fixtures and local
git/bundle repositories. Nothing in this change requests an environment,
dispatches a workflow, creates a tag or release, attests or publishes. No
policy approval, reviewer identity or release lock is created or implied.

## Public reports (`reports.yml`)

**Observed.** The eight most recent `reports.yml` push runs on main all
concluded `failure`: 48442879868 (2396e00), 48434317673, 48407485772,
48399448468, 48381418078, 48320018748, 48315473043 and 48297115173. In
48442879868, preflight stopped with `publication-policy-human-review-pending`
and publish was skipped. That is the intended pending state, because
`ci/publication-policy.json` is `proposed` with `human_approval: null`. It
appeared as a red run on every push.

**Change.**
- `python -m fzkml_ci.publication preflight-outcome` classifies the policy. It
  writes `outcome=` to `$GITHUB_OUTPUT`:
  - `awaiting-human-review` (exit 0) only for the exact pending state: a
    structurally valid policy with `status: proposed`, a literal null
    `human_approval`, non-empty limitations, and current producer and schema
    digests;
  - `approved` (exit 0) only when the full existing `check_policy` passes;
  - everything else fails (exit 1) and writes no outcome. This covers a
    malformed or extra field, an unknown status, a proposal carrying an
    approval, an approved status with null approval, approval-digest drift,
    a stale producer or schema digest (proposed or approved), and an escaping
    or symlinked path.
- `publish` runs only when `needs.preflight.outputs.outcome == 'approved'`.
  Awaiting human review therefore never requests the `public-reports`
  environment and never uploads.
- Upload is gated on a new `check-receipt` step, not only on the regeneration
  check. The step re-derives everything from the approved policy, the run
  identity (`GITHUB_RUN_ID`, `GITHUB_SHA`) and the bytes in `dist/`:
  - receipt status and verifier;
  - policy digest, scope and approval identity;
  - producer and schema digests;
  - every public file digest;
  - the authorized results digest;
  - every row approved under `public:s04-public-synthetic-v1`, with an
    outcome in `allowed_outcomes` and a scenario in `allowed_scenarios`.
  Failed, skipped, not-run and inconclusive science stays publishable when
  the policy allows it, so negative outcomes remain visible.
- The strict `preflight` operation is unchanged and still exits 1 for the
  pending state.
- Publish timeout: 20 → 30 minutes. `validate` alone took 880 s in CPU run
  48442879786 at 2396e00. Install, tiny-reference and report generation come
  on top of that.

**Evidence.** `tests/test_s04_release_workflows.py`:
- `PreflightOutcomeTests`: 9 pending-state refusals, 3 approved-state
  refusals, and a CLI failure that writes no output.
- `ApprovedPathReceiptTests`: the approved path end to end on synthetic
  metadata and a synthetic approval, plus 11 receipt refusals.
- `ReportsWorkflowTests`.

`tests/test_s04_ci.py` now pins the conditional `publish`.

Local CLI on this branch:
- `preflight-outcome`: exit 0, `outcome=awaiting-human-review`.
- `preflight`: exit 1, `publication-policy-human-review-pending`.

**Limitations.**
- Hosted behaviour (a green run with publish skipped) is not observed until
  this lands on main.
- The approved path has never run on GitHub. No human approval exists.

## Tagged evidence releases (`release.yml`)

**Observed.**
- The workflow has never run. The repository has 0 tags and 0 releases.
- Its steps no longer matched the release CLI:
  - `build` was called with `--tag` only, but the CLI requires `--commit`,
    `--evidence-lock` and `--evidence-archive`, so argparse would fail.
  - The bundle is now the pilot set (no `libfzkml_core.rlib`), so the attest
    step named a missing file.
- `contents: write` sat in the same job as the toolchain, the crates and
  attestation.
- `gh release create` failed on any re-run once the release existed.
- The ancestry check ran on a depth-1 checkout. It relied on fetching `main`
  without `--unshallow`, with no named failure.
- The 15-minute budget also had to cover `validate`, which took 880 s alone,
  and the proof run (178 s).

**Change** (follows `docs/RELEASE-EVIDENCE-HANDOFF.md`, steps 3 and 4).
- `build` job:
  - Permissions: `contents: read`, `actions: read`, `id-token: write`,
    `attestations: write`. Runs in the `release-evidence` environment.
  - Full-history checkout. The tool install sources
    `scripts/install-rust-toolchain` instead of calling rustup directly, so
    the toolchain is isolated in `$RUNNER_TEMP` like every other workflow.
  - `python -m fzkml_ci.release_source` checks the tag source, then the
    reviewed lock is loaded from environment variable
    `RELEASE_EVIDENCE_LOCK` (named failure `release-evidence-lock-missing`).
  - Then: `release-evidence retrieve`; build the two pilot binaries; build
    the inventory and bundle; attest `manifest.json` and
    `fzkml-pilot.tar.gz`; run `release-evidence verify` (hosted attestation
    check).
  - Hands the manifest digest and artifact name to `publish`, and uploads
    the bundle as a 7-day artifact.
  - 30 minutes. A cold `--release` build of both pilot binaries took 106 s
    on 4 cores locally, with the crate registry already cached.
- `publish` job:
  - Permissions: `contents: write` and `actions: read` only. No id-token, no
    toolchain, no lock.
  - Downloads the artifact by name with `gh run download`, so no new action
    pin is needed. `python -m fzkml_ci.release_publish` then:
    - requires the manifest digest from `build` and every file digest in it;
    - finds any existing release, drafts included;
    - with no release: creates a draft, uploads, checks the hosted digests
      and publishes;
    - with an identical-subset draft: uploads only the missing assets, then
      publishes;
    - with an identical published release: succeeds without writing;
    - otherwise fails without writing: a different or extra asset, a
      published release missing an asset, or a missing hosted digest.
    It never uses `--clobber` and never deletes.
- Why split the permissions: `build` runs third-party code (cargo crates,
  build scripts) and so must not be able to change releases. `publish` runs
  no build code and receives only digests it re-checks.

**Dry-run record** (local fixtures; exit codes from the real CLIs, no API
call):

| Case | Fixture | Result |
| --- | --- | --- |
| Tag at tip | bundle clone, `v1.0.0` at main tip | exit 0, `tag_at_tip: true`, 0 behind |
| Older reachable tag | bundle clone, `v0.9.0` | exit 0, 2 commits behind |
| Unrelated history | orphan-root tag `v2.0.0` | exit 1, `release-tag-not-on-default-branch` |
| Shallow checkout | `--depth 1` clone | exit 1, `release-shallow-history` |
| No release yet | synthetic bundle | exit 0, `create-draft-upload-publish`, 3 uploads |
| Interrupted draft | draft holding `manifest.json` | exit 0, `upload-missing-publish`, 2 uploads |
| Re-run after publish | identical published assets | exit 0, `already-published-identical`, 0 uploads |
| Published, different bytes | one asset digest differs | exit 1, `release-asset-digest-mismatch` |
| Mismatched provenance | file changed after manifest | exit 1, `release-digest-mismatch` |
| Missing artifact | file removed from bundle | exit 1, `release-bundle-file-set` |

**Evidence.** `tests/test_s04_release_workflows.py`:
- `ReleaseSourceTests`: tag at tip, older tag, unrelated history, shallow
  clone, 6 identity mismatches, and the CLI.
- `ReleasePublishTests`: missing and mismatched files, 7 existing-state
  refusals, an interrupted upload then re-run then re-run with no writes,
  and a dry run that makes no subprocess call.
- `ReleaseWorkflowTests`: the permission split, the full-history checkout,
  and the attest subjects.

The existing `ReleaseTests` in `tests/test_ci_research.py` still cover the
lock, the archive, the approval receipt and the attestation refusals.

**Limitations and dependencies.**
- No hosted run, tag, release or attestation was produced.
- A release cannot succeed until three maintainer actions happen:
  - the publication policy is approved by an identified human;
  - `reports.yml` stages the `release-input-<sha>-a<attempt>` artifact
    (handoff step 1, which needs a proof run in the publish job — not part
    of this change);
  - a reviewer records the lock in the `release-evidence` environment
    variable `RELEASE_EVIDENCE_LOCK`.
- Release-asset `digest` values come from GitHub's REST API. If they are
  absent, publication fails closed (`release-asset-digest-unavailable`).
- Hosted timings for the new jobs are estimates from local timings.

## Disabled GPU (`gpu.yml`)

**Change.**
- The job no longer requests the `gpu-research` environment. A dispatch
  therefore cannot wait for an approval or expose environment secrets.
- It stays `workflow_dispatch` only, on the hosted `ubuntu-24.04` runner,
  with `contents: read`, one `run` step and `exit 1`.

**Evidence.** `GpuDisabledTests`:
- The workflow shape has no environment, service, container, secret,
  variable or self-hosted runner.
- The refusal script runs under `bash -e` with an empty environment and
  `PATH=/nonexistent`. It exits 1 with the exact message and creates no
  files. No provider is started.

**Limitations.** A GPU lane needs a reviewed provider, runner, budget and
security review. None is authorized.

## Commands

```sh
export UV_SYSTEM_CERTS=1
PYTHONPATH=.:src:tests uv run --locked python -m unittest \
  test_s04_release_workflows test_s04_ci test_ci_research test_pipeline
PYTHONPATH=src uv run --locked python -m fzkml_ci.publication preflight-outcome \
  --github-output "$(mktemp)"
uv run --locked python scripts/check_governance.py
```

## Maintainer-only items

- Independent review of these workflow changes. They are security-sensitive
  under GOVERNANCE.md, and DEC-2/DEC-10 record that no independent reviewer
  is appointed.
- Human approval of `ci/publication-policy.json`.
- Configuring the `release-evidence` environment: add the
  `RELEASE_EVIDENCE_LOCK` variable and protection rules. Optionally remove
  the now-unused `gpu-research` environment.
- Any workflow dispatch, tag, release or publication.
