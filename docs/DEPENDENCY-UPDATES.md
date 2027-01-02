# Dependency updates

How a dependency bump reaches `main` without failing for procedural reasons
(OS-20, #208; child of CI-07, #39). A green dependency PR says nothing about
cryptographic or numerical equivalence of a new library version; arkworks and
other protocol dependencies still need #107-style review. Cryptographic crates also need
the suite in [DEPENDENCY-ACCEPTANCE.md](DEPENDENCY-ACCEPTANCE.md).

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
| pip (`pyproject.toml`) | `pyproject.toml`, `uv.lock` (`uv lock` with uv 0.13.17), `compliance/ci-dependencies.json` (version, artifact hashes, licence files) | `uv sync --locked`: "The lockfile at `uv.lock` needs to be updated"; then `CI dependency inventory differs from uv lock` |
| Cargo | `Cargo.toml`, `Cargo.lock`, `compliance/rust-dependencies.json` (the file `scripts/check_ci_inventory.py` compares with `Cargo.lock`), and the generated `compliance/dependency-inventory.json` | `governance check failed: Rust dependency inventory differs from Cargo.lock` |

`Cargo.toml`, `Cargo.lock` and the compliance inventories have one editor
(Session 03, after DEC-8). An accepted Cargo bump is therefore handed to S03 as
a one-line request naming the crate, versions and the two compliance files
above; it is not merged from the bot branch.

`compliance/dependency-inventory.json` is generated from the locks and the reviewed
`compliance/*dependencies.json` files. Regenerate it after any lock or licence
change; `tests/test_ci_research.py` fails when the committed file differs from the
generator's output. A crate's `selected_license` is used only where its name and
version match the lock, and every other crate stays an `unresolved-license` finding:

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.inventory
```

Local check on a branch with one bump applied:

```sh
./scripts/validate
```

```sh
uv run --locked python scripts/check_governance.py
```

Deferred majors are listed as `ignore` rules in `.github/dependabot.yml`
(`ark-*` >= 0.6.0, `pyo3` >= 0.24.0, `sha2` >= 0.11.0, `rusqlite` >= 0.33.0,
`rand` >= 0.9.0, and the proposed `hpke` >= 0.14.0 and `ed25519-dalek` >= 3.0.0)
until the maintainer schedules the port (DEC-3). Removing an ignore rule is the signal that a port
is scheduled.

The Rust toolchain is pinned in seven places that move together:
`rust-toolchain.toml`, `rust-version` in `Cargo.toml`,
`scripts/install-rust-toolchain`, `scripts/validate`, `release.yml`,
`research.yml` and `src/fzkml_ci/review_packet.py`.
`tests/test_ci_research.py::PolicyTests::test_rust_toolchain_pins_agree` fails
when one of them changes alone. A dependency whose `rust-version` is above the
pin fails `validate`, `proof` and `conformance` at build time (as #232, #299 and
#313 did); there is no separate MSRV job.

### ed25519-dalek 3.0.0 (#371): evaluated 2026-12-23, deferral proposed

ed25519-dalek signs credentials, manifests, checkpoints and release certificates.

| Question | Finding |
| --- | --- |
| Does it fix a defect we have? | No. The 3.0.0 changelog lists no security fix. The diff of `src/verifying.rs` changes argument types and traits only. curve25519-dalek 5, which it pulls in, was not reviewed |
| Does it build on the pinned toolchain? | Not as proposed: Dependabot resolves sha2 0.11.3, which needs rustc 1.88 (pinned: 1.85.1). Holding sha2 at 0.11.0 resolves on 1.85.1 |
| What breaks then? | `SigningKey::generate(&mut OsRng)` no longer compiles, because `rand` 0.8 implements rand_core 0.6 and dalek 3 needs 0.10. There are 60 such calls, 15 of them in `demo.rs` and the `fzkml-run` sources |
| What enters the lockfile? | Second copies of sha2, digest, block-buffer, crypto-common and cpufeatures, and a third rand_core, because arkworks 0.5, rand 0.8 and hpke 0.13 stay on the old ones |

The port is small, but it changes how signing keys are drawn and would hold sha2
at a superseded release. Do it together with the toolchain move to 1.88 or later
that `sha2`, `hpke` and `rusqlite` already wait for, as S01 work with #107
review. Merging the `ignore` rule is the maintainer's deferral decision. An
ignore rule also suppresses security updates for 3.x; it does not affect 2.x.

## Security updates

An `ignore` rule also suppresses Dependabot security updates for the ignored
range. Before an `ignore` rule is added or kept, the maintainer reads the
repository's Dependabot alerts (Security tab, or
`gh api repos/FZKML/fzkml/dependabot/alerts`). An advisory against an ignored
range is handled by a patch-level exception to the rule or by a written reason
in this file, dated, naming the advisory and whether the affected API is
called.

Open item (2026-12-10): the `pyo3` >= 0.24.0 rule keeps pyo3 at 0.23.5. Advisory
RUSTSEC-2025-0020 is reported against pyo3 < 0.24.1 (`PyString::from_object`).
`grep -rn 'from_object\|PyString' crates bindings` finds no use in this
repository. `dependabot/alerts` returned 0 alerts on 2026-12-10, but the
advisory database could not be read from the session that wrote this, so the
maintainer confirms or rejects the advisory and records the outcome here
(DEC-3). No security-scanning tool for Cargo or pip runs in CI.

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

## Dispositions of the Dependabot PRs opened on 2026-12-04

Read the same way from the PR head check runs and job logs. Each row is a
proposal; the maintainer records the final decision on the PR.

| PR | Bump | Failing checks and cause | Proposed disposition |
| --- | --- | --- | --- |
| #230 | github/codeql-action `init` and `analyze` 4.39.4 → 4.39.5 (grouped) | validate, required-cpu: `workflow-review-required` (`ci/workflow-digests.json` not refreshed); dco: bot identity. All CodeQL analyses passed, so the grouped update works | Supersede: re-created in the S04 dependency-dispositions PR, both sub-actions pinned to `915412ff23e8b7659517e607487dbeae018f2934` (the `v4.39.5` tag commit, checked with `git ls-remote --tags`) with the `codeql.yml` digest refreshed; close #230 with a link once that merges |
| #231 | serde 1.0.228 → 1.0.229 (`fzkml-core`, `fzkml-run`) | governance, validate, required-cpu: `Rust dependency inventory differs from Cargo.lock` (`compliance/rust-dependencies.json` and `compliance/dependency-inventory.json` not regenerated); dco. The Rust tests passed (`fzkml-core` 51 tests) | Supersede by a request to the Cargo editor (S03): bump serde to 1.0.229 in `crates/fzkml-core/Cargo.toml`, `crates/fzkml-run/Cargo.toml` and `Cargo.lock`, regenerate both compliance inventories. Sequence it after #244, which also edits `Cargo.lock` and both inventories (hpke 0.13.0), so the lockfile changes once per review |
| #232 | sha2 0.10.8 → 0.11.3 (four crates) | validate, proof, conformance, required-cpu: `sha2@0.11.3 requires rustc 1.88`, and the workspace pins rustc 1.85.1; governance: inventory differs; dco | Close: not buildable on the pinned toolchain. It would also duplicate sha2, because `ed25519-dalek` 2 and `hpke` 0.13 (#244) depend on sha2 0.10. Proposed `ignore` rule `sha2` `>=0.11.0` until the maintainer schedules a toolchain bump to 1.88 or later and an S01 review of the RustCrypto 0.11 stack (#107) |

The proposed `sha2` rule is in `.github/dependabot.yml` in the same PR; merging
it is the maintainer's deferral decision, as for `ark-*` and `pyo3`.

## Dispositions of the Dependabot PRs opened on 2026-12-06

Read the same way from the PR head check runs and job logs. All three were
closed on 2026-12-07.

| PR | Bump | Outcome |
| --- | --- | --- |
| #297 | jsonschema-specifications 2024.10.1 → 2025.9.1 | Superseded by #304 (signed-off, with `uv.lock` and the inventories); on `main` |
| #298 | attrs 24.2.0 → 26.1.0 | Superseded by #303; on `main` |
| #299 | hpke 0.13.0 → 0.15.2 | Closed: hpke 0.15 declares rustc 1.87 and pulls sha2 0.11.3, which needs 1.88, and the workspace pins 1.85.1. Proposed `ignore` rule `hpke` `>=0.14.0` until the toolchain moves to 1.88 or later; merging the rule is the maintainer's deferral decision (DEC-3) |

## Dispositions of the Dependabot PRs opened on 2026-12-08

Read the same way from the PR head check runs and job logs, and each bump
tried locally on a branch from `main`. The maintainer decided all four.

| PR | Bump | Failing checks and cause | Disposition |
| --- | --- | --- | --- |
| #313 | rusqlite 0.32.1 → 0.43.0 | validate, proof, conformance, required-cpu: `libsqlite3-sys@0.40.0 requires rustc 1.88.0`, and the workspace pins rustc 1.85.1 (rusqlite 0.41 to 0.43 declare 1.89); governance: inventory differs; dco | Closed: not buildable on the pinned toolchain. `ignore` rule `rusqlite` `>=0.33.0` until the toolchain moves to 1.89 or later. 0.33 to 0.40 declare no minimum Rust version and were not tried |
| #314 | mypy 1.18.2 → 2.4.1 | every job: `uv.lock` not updated (`uv sync --locked`); dco | Superseded by #317: signed-off bump with `uv.lock`, the two new dependencies (librt 0.17.0, ast-serialize 0.13.1) and their licence texts. No source changes; every mypy target passes |
| #315 | rand 0.8.5 → 0.10.4 | validate, proof, conformance, required-cpu: E0432/E0425/E0599/E0277, because 0.10 removes `rand::RngCore` and `rand::rngs::OsRng` and its `rand_core` traits do not meet the `rand_core` 0.6 bounds of arkworks 0.5 (9 errors in the `fzkml-core` library, 14 in its tests, 1 in `fzkml-models`); governance: inventory differs; dco | Closed: rand 0.9 keeps those paths but already moves to `rand_core` 0.9, which `ed25519-dalek` 2 and arkworks 0.5 (`rand_core` 0.6) cannot use, so any move past 0.8 is a port of the randomness under them and `hpke`: S01 work with #107 review. `ignore` rule `rand` `>=0.9.0` |
| #316 | maturin 1.8.3 → 1.16.0 | every job: `uv.lock` not updated; dco | Superseded by #318: both pins (`pyproject.toml` dev group, `bindings/pyproject.toml` build-system) with `uv.lock`; licence texts byte-identical. maturin 1.16 adds a CycloneDX SBOM to the wheel; the extension module is byte-identical |

## Dispositions of the Dependabot PRs opened on 2026-12-12

Read the same way. #371 (ed25519-dalek 3.0.0) is evaluated in its own PR.

| PR | Bump | Failing checks and cause | Disposition |
| --- | --- | --- | --- |
| #369 | github/codeql-action `init` and `analyze` to 4.39.7 (grouped) | `ci/workflow-digests.json` not refreshed; dco | Superseded by #376; on `main` |
| #370 | types-pyyaml 6.0.12.20261122 → 6.0.12.20261217 | `uv.lock` not updated; dco | Superseded by #375; on `main` |
| #372 | ark-crypto-primitives 0.5.0 → 0.5.1 | governance, validate, required-cpu: `Rust dependency inventory differs from Cargo.lock`; dco. proof and conformance pass | Superseded by the signed-off PR that adds this row; see the advisory note below |
| #373 | referencing 0.35.1 → 0.37.0 | `uv.lock` not updated; dco | Superseded by #374; on `main` |

### Advisory GHSA-h586-79f8-86p4 (2026-12-23)

ark-crypto-primitives 0.5.0 `MultiPath::verify` accepted multi-proofs in which
only the first opening was valid. 0.5.1 fixes that and makes `Path::verify`
reject leaf indexes outside the tree.

- **Is the affected API called?** No. Both functions are in the `merkle_tree`
  module, which is behind the `merkle_tree` feature. `cargo metadata --locked`
  resolves only `crh`, `r1cs`, `snark`, `sponge` and their defaults for this
  crate, so the module is not compiled. The repository uses one item from the
  crate, `crh::sha256::constraints::Sha256Gadget`.
- **What changes in compiled code?** Nothing. The published 0.5.0 and 0.5.1
  archives differ only in `src/merkle_tree/`, its tests, and packaging metadata;
  the SHA-256 gadget is byte-identical, so the circuits are unchanged.
- **Why update?** A later change that enables `merkle_tree` would otherwise pick
  up the flawed verifier.

## Dispositions of the Dependabot PRs opened on 2026-12-23

#447 and #448 are Cargo updates, handled in one change by S03. Each row is a proposal;
the maintainer records the final decision on the PR.

| PR | Bump | Failing checks and cause | Proposed disposition |
| --- | --- | --- | --- |
| #447 | serde_json 1.0.145 → 1.0.157 | Inventories and licence files not updated; dco | Supersede by the signed-off change that adds this row |
| #448 | serde 1.0.229 → 1.0.230 | Same | Same; 1.0.229 of `serde`, `serde_core` and `serde_derive` is yanked from crates.io (index read on 2026-12-23) |

- **Toolchain:** the new versions declare Rust 1.71; the workspace pins 1.85.1.
- **New crate:** `serde_json` replaces `ryu` with `zmij` 1.0.23 (MIT) to print floats.
- **Output difference:** in a comparison of 313,570 encoded values, only floats of
  1e16 and above changed, from `1e16` to `1e+16`. Existing receipts and ledgers still
  verified, and their re-exported files were byte-identical.

The other PRs:

| PR | Bump | Failing checks and cause | Disposition |
| --- | --- | --- | --- |
| #449 | uv 0.9.11 → 0.14.0 | validate, proof, conformance, required-cpu: `unsupported-uv-version`; governance: `uv bootstrap hash differs from inventory`; dco | Open. This is a toolchain move, not a routine bump, and the maintainer decides it; see the advisory note below |
| #450 | jsonschema 4.23.0 → 4.26.0 | every job: `uv.lock` not updated; dco | Superseded by the signed-off PR that adds this row |

#450 also leaves `requirements-dev.txt` inconsistent. jsonschema 4.26.0 needs
`rpds-py>=0.25.0`, and that file pins 0.20.1. It is installed with `--no-deps`,
so no check reports this. The replacement moves rpds-py to 2026.9.1, the version
that `uv.lock` already holds. Check a change to that file with `uv pip check`.

### uv advisories (2026-12-23)

Three advisories cover the pinned uv 0.9.11. Version 0.13.4 fixes all of them.

| Advisory | Fixed in | What an attacker needs |
| --- | --- | --- |
| GHSA-pjjw-68hj-v9mw: uninstalling a wheel can delete files outside its environment | 0.11.6 | A malicious wheel that is installed and then removed |
| GHSA-4gg8-gxpx-9rph: an entry point can be written outside the environment | 0.11.15 | A malicious wheel that is installed |
| GHSA-hq85-5cpj-mr62: uv trusts a root whose intermediate keys were compromised | 0.13.4 | A position on the network path |

- **Exposure here:** low. Every artifact in `uv.lock` has a pinned SHA-256, and
  CI installs with `uv sync --locked`. A replaced package is refused, so an
  attacker would have to be in the lock file first. uv itself comes from pip with
  `--require-hashes`.
- **Not covered by that:** any uv command run by hand without the lock file.
- **Proposed move:** 0.13.17, the last 0.13 release, not 0.14.0 from #449. It is past
  the last fix, and 0.14.0 adds breaking changes that this repository does not need:
  a new cache layout, duplicate-entry checks in wheels and download size limits.
- **What the move changes:** `tools-requirements.txt`, `scripts/validate`,
  `scripts/reproduce-models`, `scripts/check_ci_inventory.py`, three modules under
  `src/`, the inventories and the uv licence text. `uv.lock` does not change. The
  three run schemas (`specs/models`, `ci/assurance`) accept both versions, because
  they also describe runs recorded with 0.9.11. `src/fzkml_ci/review_packet.py` keeps
  0.9.11: it reproduces an older commit with the tools that commit pins.
  `test_uv_pins_agree` fails when one of these files moves alone.
- **Archived study:** the retained run of `docs/QUEUE-RECOVERY-84.md` is bound to
  `tools-requirements.txt`. Its validator now lets the version and hashes in that file
  change, as it already does for crate versions. A new tool or option still fails.
- **Not merged without a decision:** the maintainer approves the toolchain move.
- **Checked again on 2027-01-01:** PyPI lists no known vulnerability for 0.13.17, and
  0.14.0 is the only newer release.
  `src/`, and three run schemas (`specs/models`, `ci/assurance`). Those schemas
  describe recorded evidence, so old runs must still verify after the move.

## Dispositions of the Dependabot PRs opened on 2026-12-29

Each row is a proposal; the maintainer records the final decision on the PR.

| PR | Bump | Failing checks and cause | Proposed disposition |
| --- | --- | --- | --- |
| #468 | rand 0.8.5 → 0.8.8 | governance: Rust inventory differs; validate, required-cpu: version not in `specs/dependency-acceptance-v1.json`; dco | Supersede by the signed-off change that adds this row |
| #469 | sha2 0.10.8 → 0.10.9 | Same | Same |

The published archives were compared (read on 2027-01-01):

- **sha2:** the source gains one optional feature, `force-soft-compact`, which this
  workspace does not enable. The code that compiles here is unchanged.
- **rand, security fix:** 0.8.7 checks a deserialized `UniformChar`. That needs the
  `serde1` feature, which is off here, so the repository was not exposed.
- **rand, behavior change:** when `ThreadRng` cannot reseed, it now panics; before, it
  went on with the old state. The only direct use here is `rand::random` for names of
  temporary files in `fzkml-run`. Keys, blinding values and proofs draw from `OsRng`.
- **rand, removed:** the `simd_support` feature, which is not used here.
- **Licences:** the texts are byte-identical.
