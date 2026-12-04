# Dependency updates

How a dependency bump reaches `main` without failing for procedural reasons
(OS-20, #208; child of CI-07, #39). A green dependency PR says nothing about
cryptographic or numerical equivalence of a new library version; arkworks and
other protocol dependencies still need #107-style review.

## Procedure per ecosystem

Every bump is a normal PR: each commit carries its author's `Signed-off-by`
(see [CONTRIBUTING.md](../CONTRIBUTING.md)). Dependabot's own commits fail `dco`
(its author and sign-off identities differ) and no bot exemption exists, so an
accepted bot change is re-created by a maintainer or session as its own
signed-off commit, and the bot PR is closed as superseded with a link.

| Ecosystem | Files that must change together | Check that fails otherwise |
| --- | --- | --- |
| GitHub Actions | the workflow file, `ci/workflow-digests.json` (and `ci/publication-policy.json` `producer_files` when `reports.yml` changes); for workflows checked by `check_workflow`, the `ACTIONS` allowlist in `src/fzkml_ci/workflow.py` | `workflow-review-required` in `test_pipeline.py`/`test_ci_research.py`; workflow changes need an eligible reviewer (DEC-2, GOVERNANCE.md) |
| `github/codeql-action` | `init` and `analyze` move together; `.github/dependabot.yml` groups them (`codeql-action`) | CodeQL aborts: "Loaded a configuration file for version 'X', but running version 'Y'" |
| pip (`pyproject.toml`) | `pyproject.toml`, `uv.lock` (`uv lock` with uv 0.9.11), `compliance/ci-dependencies.json` (version, artifact hashes, licence files) | `uv sync --locked`: "The lockfile at `uv.lock` needs to be updated"; then `CI dependency inventory differs from uv lock` |
| Cargo | `Cargo.toml`, `Cargo.lock`, `compliance/rust-dependencies.json` (the file `scripts/check_ci_inventory.py` compares with `Cargo.lock`), and the generated `compliance/dependency-inventory.json` | `governance check failed: Rust dependency inventory differs from Cargo.lock` |

`Cargo.toml`, `Cargo.lock` and the compliance inventories have one editor
(Session 03, after DEC-8). An accepted Cargo bump is therefore handed to S03 as
a one-line request naming the crate, versions and the two compliance files
above; it is not merged from the bot branch.

Local check on a branch with one bump applied:

```sh
./scripts/validate
```

```sh
uv run --locked python scripts/check_governance.py
```

Deferred majors are listed as `ignore` rules in `.github/dependabot.yml`
(`ark-*` >= 0.6.0, `pyo3` >= 0.24.0) until the maintainer schedules the port
(DEC-3). Removing an ignore rule is the signal that a port is scheduled.

## Dispositions of the open Dependabot PRs (2026-12-04)

Failing checks were read from the PR head check runs and job logs with
`gh api repos/FZKML/fzkml/commits/<sha>/check-runs` and
`gh api repos/FZKML/fzkml/actions/jobs/<id>/logs`. Each row is a proposal; the
maintainer records the final decision on the PR.

| PR | Bump | Failing checks and cause | Proposed disposition |
| --- | --- | --- | --- |
| #134 | types-pyyaml 6.0.12.20250915 → 6.0.12.20261122 | validate, governance, proof, conformance, registry, required-cpu: `uv.lock` not updated (`--locked`); dco: bot identity | Supersede: re-create with `uv lock` and the `ci-dependencies.json` entry in one signed-off PR; close #134 with a link |
| #135 | types-jsonschema 4.25.1.20251009 → 4.26.0.20261006 | same as #134 | Supersede as #134 (may share one PR) |
| #136 | pyo3 0.23.5 → 0.30.1 | validate/proof: `allow_threads` removed (E0599 in `fzkml-python`); governance: Rust inventory differs; dco | Close: deferred major (ignore rule added); a port is an S01 engineering task with numerical review |
| #137 | actions/attest-build-provenance 3.0.0 → 4.2.2 (`release.yml`) | validate/required-cpu: `workflow-review-required` (digest not refreshed); dco | Supersede after reviewer is named (DEC-2): one signed-off PR with the pin and `ci/workflow-digests.json`; major version, so read the action's release notes for permission or output changes first |
| #138 | ark-bn254 0.5.0 → 0.6.0 | validate/proof/conformance: arkworks 0.6 trait changes (E0277; 530 errors in `fzkml-core`, 172 in `fzkml-models` per #208); governance: Rust inventory differs; dco | Close: deferred major (ignore rule added); port is S01 work with cryptographic review (#107) |
| #157 | github/codeql-action/analyze 4.39.4 → 4.39.5 | analyze (all languages): version mismatch with `init`; validate: `workflow-review-required`; dco | Close: superseded by the grouped `codeql-action` update that moves `init` and `analyze` together |

Outcome after #223 merged (2026-12-04):

- #136 and #138 were closed by Dependabot at 09:33 UTC once the `ignore` rules
  for `pyo3` and `ark-*` reached `main`.
- #157 was closed by Dependabot as superseded by #230, the grouped
  `codeql-action` update that moves `init` and `analyze` together.
- #134, #135 and #137 are re-created as one signed-off change: both type stubs
  bumped in `pyproject.toml`, `uv.lock`, `compliance/ci-dependencies.json`,
  `compliance/dependency-inventory.json` and `compliance/files.json` (licence
  texts unchanged, byte-identical); `actions/attest-build-provenance` pinned to
  the v4.2.2 commit `4d101475d8b20a2381f78447822ac1eab6504dd8` with
  `ci/workflow-digests.json` refreshed. v4 is a wrapper over `actions/attest`
  v4.2.1; its `subject-path` input and the `id-token`/`attestations` write
  permissions are unchanged.
