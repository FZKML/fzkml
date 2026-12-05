# Language implementation and evidence

This branch implements #9/#27/#29/#30/#31 on top of PR #67's locked CPU and
result-schema foundation. It does not close related research #26/#28 or claim
agreement with a private manuscript. The candidate relation is deliberately small
and independently reviewable; architecture/security review remains required.

## Reproduce on Linux

Use Rust 1.85.1, Python 3.11.14 and uv 0.9.11, as specified by the CI foundation.
From the repository root run:

```sh
uv sync --locked --group ml
./scripts/validate
./scripts/validate-language
```

The second command builds the Rust checked/debug path and runs its tests. The
language command checks debug and release CLIs against 261 accepted and 11 rejected
independent vectors plus 1,040 signed rounding cases, checks constrained witnesses
against the Python oracle's expected results, runs release proof tests, and builds
three deliberate rounding/endianness/range mutants. All must be detected. Mutants
use a separate target directory and cannot replace the actual CLI or wheel.
Failure records include a minimal rounding case or a greedily shrunk canonical
batch; this is a counterexample reducer, not a proof of global minimality.

The language command then builds a wheel with maturin 1.8.3, checks its Rust
dependency notices, installs it in a clean virtual environment without dependencies,
runs a synthetic smoke case, installs it in the locked ML environment, and runs
eight binding/oracle/PyTorch tests and the phase profile. Linux is the initial CI
support target; a local macOS arm64 build is supplementary evidence, not a claim
of universal wheel support. No package is published by this change.

## Python API and ownership

`CanonicalBatch(data: bytes)` validates exactly 84 immutable bytes through Rust.
`evaluate()` returns the exact integer aggregate. `ResearchSession()` owns one
fresh local keypair; `prove(batch)` returns a typed `ProofResult` with integer
output, proof bytes, contract version, verifying-key digest, and timings.
The session separately exposes `parameters_id`, the digest of its complete public
proving parameters; it is distinct from `key_id`, the verifying-key digest.
`verify(batch, result)` checks the same statement and session. The compiled
contract digest is exposed so a stale wheel cannot silently pass new fixtures.

PyBytes lengths are checked before copying: 84 input bytes and 128 proof bytes.
No arbitrary vectors, tensor shapes or caller-provided serialized keys are allocated
by Rust. Invalid bytes/ranges return ValueError; wrong Python types return TypeError
(or OverflowError for non-i64 output); backend panics are contained and converted
to RuntimeError. Diagnostics contain static codes, not input values. The API does
not print inputs, witnesses, proof randomness, or setup trapdoors. Current scenario
inputs are all public, but callers should still avoid logging future private data.

One batch crosses per operation. Owned Rust byte copies and immutable keys outlive
GIL release during setup/proving/verification. Native calls can be issued from
Python threads; the caller controls concurrency and memory spent on multiple
sessions. There is no per-element FFI loop or service-level resource scheduler.
The PyTorch profile temporarily changes process-wide deterministic settings and
restores them and the CPU RNG state; serialize it with other PyTorch work.

## Profiles and result schema

`reports/language-profile.json` records model/optimizer/preprocessor/dtype, fixture
seed, exact dependency/contract hashes, source commit and dirty state, platform,
thread count, key digest, proof size/validity, separate quality differences, and
phase times in seconds. Setup, training, conversion/copying, host witness generation,
proving and verification have separate hooks. Backend proving includes its own
constraint synthesis and QAP witness mapping; no claim of isolating that internal
subphase is made. Fixture seeds never seed cryptographic randomness.

On GitHub CI, `reports/language-result.json` is additionally validated against the
shared result schema 1.0.0 from #15. Raw coarse-phase repetitions are retained and
summary metrics name their aggregation. Detailed conversion/witness phases and
quality differences remain in the companion profile; no incompatible experiment
schema replaces the shared contract. Local runs have no GitHub workflow identity
and produce only the local profile rather than invent a workflow run number.

The workflow runs on small PR CPU inputs and weekly on the default branch, where
an additional 2,048 seeded valid cases exercise the release path. It has
read-only permissions, no secrets, no cache sharing and no artifact publication.
Logs contain only the fixed original public synthetic profile. Release artifact
publication remains the separate CI release workstream; no public raw data or
restricted models are adopted here.

## Actual local evidence and limits

On 2026-11-24, the macOS arm64 prototype passed its initial Rust arithmetic,
constraint-mutation and proof-key/public-input rejection tests; debug/release
oracle conformance; all three deliberately broken Rust variants; wheel license
bundle checks; and all eight Python integration tests. One local profile verified
a 128-byte proof and produced integer aggregate 9 (0.5625) versus floating
aggregate 0.5546875: absolute difference 0.0078125, with zero input-quantization
error for that representable fixture. Timings are machine-specific, single-run
measurements; the retained profile and CI logs are the evidence, not these values
as a performance promise. The uncommitted local profile is explicitly marked dirty.

No accelerator is proposed. This profile cannot establish scalability, privacy,
learning utility, constant-time execution, cryptographic strength, or production
setup quality. Independent review of relation constraints, no-wrap reasoning,
backend/setup assumptions, dependencies, and API boundaries remains necessary.

## S05 conformance review on main

The [hosted integration job][main-language] executed `./scripts/validate-language`
through `./scripts/research run integration` on
`d09f9d54cf502c07e517cec61a3e43f4c216cf69`. The retained integration journal
reports one completed repetition in 494.598 seconds and has SHA-256
`3cdd03148cd6575ea6e1037bde6189e3fd31c4bb7b7efb84d83032f729aaa5dc`.
That entry point requires the build, clean installed wheel smoke, CLI and
constrained-witness comparisons, mutation detection, and adapter tests. The
weekly 2,048-case language lane was skipped in this run. That lane is distinct
from the separately executed native parser campaign in [#271][parser].

The scalar contract is `fzknum-1.0.0`, SHA-256
`87d097bb7c7af37def94289290fb53e996fc63094144150bc4b1e7112a8b50c0`.
The `numeric-v1` fixture SHA-256 is
`454af1102b6eff77c878b9012600320bdb25c797447ff067c716ea9242d693b8`.

| Issue | Verified evidence | Remaining review or integration |
| --- | --- | --- |
| #26 | The [M0 arithmetic ledger](../specs/m0/relation-v0.1.md) reproduces the pinned worked example and checks alternative remainders, signed ties, input bounds and an illustrative field alias. The no-wrap bound covers the proposed layout's delta, norm and bit checks. | Review the arithmetic layout and source interpretation. Complete the canonical M0 field/serialization and constraint review with #13/#21. |
| #27 | The [scalar contract](../specs/NUMERIC-CONTRACT.md) gives the signed encodings, rounding, rejection rules and field bounds. The independent Python vectors and public conformance gate execute on main. | Review the scalar field argument and versioned interface against #26 and the exact computation being claimed. |
| #28 | `reference.numeric.evaluate` on `w=8`, `x=(16,-8,24)`, `y=(16,-16,8)` and counts `(1,2,1)` independently returns predictions `(8,-4,12)`, gradients `(-8,-6,6)` and updated states `(10,10,6)`. Their weighted sum is 36, denominator 4, and output 9, equal to the centralized count-expanded mean. The contract rejects empty, disallowed and zero-count inputs. | Review the scoped scalar fixture and the #14/#20/#26 prerequisites. See [#124][s02-vectors] for the separate S02 fixture lineage. |
| #29 | The pinned debug and release CLIs check 261 accepted, 11 rejected and 1,040 rounding cases. The rounding, byte-order and range mutants must each be detected. The conformance scripts report contract and fixture identity and retain mismatch reduction. | Review the conformance and version pins with the numerical prerequisites. The selected run supplies no weekly language receipt. |
| #30 | The hosted entry point builds the wheel, checks its dependency notices, installs it without dependencies in a clean environment, and executes the zero-output smoke. Typed API and CLI checks cover semantic agreement and malformed input boundaries. | Maintainer review of the FFI boundary and intended wheel support. |
| #31 | The CPU adapter tests check exact canonical bytes for the supported shape and reject unsupported operators, dtype and nonfinite or out-of-range values. The prior pinned profile records aggregate 9, float aggregate 0.5546875 and absolute difference 0.0078125 separately from proof validity and phase times. [Original language receipt][language-origin] | Review the supported adapter and phase profile under the declared configuration. |
| #34 | The [private circuit](PRIVATE-TRANSITION.md) is synthesized against 261 shared and 32 seeded Python-oracle cases. The Rust host and circuit use the declared scalar contract, including its signed rounding and integer-only boundary. | Review actual constraint coverage and the #26/#28/#29/#33 prerequisites. The M0 arithmetic example has no corresponding proof in this evidence. |
| #109 | `./scripts/assurance golden` passed on the main [conformance job][golden-run] and detected all three native-disagreement mutations. | Obtain a deliberate failing hosted-gate receipt or review disposition for that criterion, and review #10/#26/#27/#28. |
| #110 | `./scripts/assurance proof` passed on the main [proof job][proof-run]. The controller independently verified a genuine proof and refused ten invalid selections with producer exit zero. | Obtain a deliberate failing hosted-gate receipt or review disposition for that criterion, and review #33/#35/#37. |

[main-language]: https://github.com/FZKML/fzkml/actions/runs/47576711482/job/145851576919
[language-origin]: https://github.com/FZKML/fzkml/actions/runs/45305210993
[golden-run]: https://github.com/FZKML/fzkml/actions/runs/47576711536/job/145851576555
[proof-run]: https://github.com/FZKML/fzkml/actions/runs/47576711536/job/145851576880
[parser]: https://github.com/FZKML/fzkml/pull/271
[s02-vectors]: https://github.com/FZKML/fzkml/pull/124
