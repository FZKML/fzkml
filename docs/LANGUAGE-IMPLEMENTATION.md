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

The language command then builds a wheel with maturin 1.16.0, checks its Rust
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
| #26 | The [M0 arithmetic ledger](#arithmetic-range-check-for-the-proposed-relation) reproduces the pinned worked example and checks alternative remainders, signed ties, input bounds and an illustrative field alias. The no-wrap bound covers the proposed layout's delta, norm and bit checks. | Review the arithmetic layout and source interpretation. Complete the canonical M0 field/serialization and constraint review with #13/#21. |
| #27 | The [scalar contract](../specs/NUMERIC-CONTRACT.md) gives the signed encodings, rounding, rejection rules and field bounds. The independent Python vectors and public conformance gate execute on main. | Review the scalar field argument and versioned interface against #26 and the exact computation being claimed. |
| #28 | `reference.numeric.evaluate` on `w=8`, `x=(16,-8,24)`, `y=(16,-16,8)` and counts `(1,2,1)` independently returns predictions `(8,-4,12)`, gradients `(-8,-6,6)` and updated states `(10,10,6)`. Their weighted sum is 36, denominator 4, and output 9, equal to the centralized count-expanded mean. The contract rejects empty, disallowed and zero-count inputs. Criterion 2 holds in this sense only: on all 261 `numeric-v1` vectors the output is the RNE of the count-weighted mean of the clients' rounded local updates. A single centralized gradient step, `w - RNE(sum(c_i*g_i) / (4*sum(c_i)))`, is a different computation and differs by 1 on 35 of the 261 vectors; for example `w=30`, `x=(18,-8,-23)`, `y=(21,-11,23)` and counts `(4,4,1)` give 26 federated and 25 centralized. `tests/test_numeric_edges.py` checks both counts with the oracle; this is a measurement over seeded vectors, not a proof. | Review the scoped scalar fixture and the #14/#20/#26 prerequisites. See [#124][s02-vectors] for the separate S02 fixture lineage. |
| #29 | The pinned debug and release CLIs check 261 accepted, 11 rejected and 1,040 rounding cases. The rounding, byte-order and range mutants must each be detected. The conformance scripts report contract and fixture identity and retain mismatch reduction. | Review the conformance and version pins with the numerical prerequisites. The selected run supplies no weekly language receipt. |
| #30 | The hosted entry point builds the wheel, checks its dependency notices, installs it without dependencies in a clean environment, and executes the zero-output smoke. Typed API and CLI checks cover semantic agreement and malformed input boundaries. | Maintainer review of the FFI boundary and intended wheel support. |
| #31 | The CPU adapter tests check exact canonical bytes for the supported shape and reject unsupported operators, dtype and nonfinite or out-of-range values. The prior pinned profile records aggregate 9, float aggregate 0.5546875 and absolute difference 0.0078125 separately from proof validity and phase times. [Original language receipt][language-origin] | Review the supported adapter and phase profile under the declared configuration. |
| #34 | The [private circuit](PRIVATE-TRANSITION.md) is synthesized against 261 shared and 32 seeded Python-oracle cases. The Rust host and circuit use the declared scalar contract, including its signed rounding and integer-only boundary. | Review actual constraint coverage and the #26/#28/#29/#33 prerequisites. The M0 arithmetic example has no corresponding proof in this evidence. |
| #109 | `./scripts/assurance golden` passed on the main [conformance job][golden-run] and detected all three native-disagreement mutations. | Obtain a deliberate failing hosted-gate receipt or review disposition for that criterion, and review #10/#26/#27/#28. |
| #110 | `./scripts/assurance proof` passed on the main [proof job][proof-run]. The controller independently verified a genuine proof and refused ten invalid selections with producer exit zero. | Obtain a deliberate failing hosted-gate receipt or review disposition for that criterion, and review #33/#35/#37. |

Added after the selected run, so its receipt does not cover them: the supplementary
oracle-generated `assets/public/numeric-v1-edges.json` (counts 0, 5 and 2^31 at each
client, an all-zero roster, client counts 0, 2 and 4, other header tags, and count-4
and negative-tie valid cases), checked by `crates/fzkml-core/tests/numeric_edges.rs`
and, against the CLI, by `tests/test_numeric_edges.py`; the contract's
[rejection-code table](../specs/NUMERIC-CONTRACT.md#rejection-codes); and three more
mutants in `scripts/mutation_conformance.py` (count range 0..4, big-endian counts,
divisor bound 1..15), each of which the existing conformance run must detect.

[main-language]: https://github.com/FZKML/fzkml/actions/runs/47576711482/job/145851576919
[language-origin]: https://github.com/FZKML/fzkml/actions/runs/45305210993
[golden-run]: https://github.com/FZKML/fzkml/actions/runs/47576711536/job/145851576555
[proof-run]: https://github.com/FZKML/fzkml/actions/runs/47576711536/job/145851576880
[parser]: https://github.com/FZKML/fzkml/pull/271
[s02-vectors]: https://github.com/FZKML/fzkml/pull/124

## Arithmetic range check for the proposed relation

This calculation supplements the pinned [M0 relation specification](../specs/m0/relation-v0.1.md).

These bounds apply to the specified integer arithmetic once each witness range
is enforced. Represent each signed integer by its unique residue modulo `p`.
For the rescale, `r` is an unsigned four-bit integer. Optional explicit
products and squares below allow a ledger for either circuit layout.

| Equality residual | Additional witness interval | Absolute residual bound |
| --- | --- | ---: |
| `A - W0*X0 - W1*X1` | | 1024 |
| `A + 8 - 16*Q - r` | `r ∈ [0,15]` | 1047 |
| `E - Q + Y` | | 96 |
| `Hj - E*Xj` | `Hj ∈ [-768,768]` | 1536 |
| `Hj + 8 - 16*Gj - r` | `r ∈ [0,15]` | 1559 |
| `W_next_j - Wj + Gj` | | 128 |
| `delta_j - W_next_j + Wj` | | 128 |
| `square_j - delta_j²` | `square_j ∈ [0,2304]` | 2304 |
| `n - delta_0² - delta_1²` or `n - square_0 - square_1` | `n ∈ [0,4608]` | 4608 |
| `n + slack - 4608`, if used for the norm cap | `slack ∈ [0,4608]` | 4608 |

For a range `[L,U]`, an unsigned range proof can use two Boolean bit strings
encoding `low` and `high`, each of width `ceil(log2(U-L+1))`, with
`low + high = U-L` and `value = L + low`. The greatest width here is 13.
The sum of the decoded strings is at most `2*(2^13-1) = 16382`, so the
absolute residual of the sum equality is at most 16382. When the sum equality
holds over the integers, `L + low` is in the intended interval and fixes the
value's unique field encoding. Interpreting a residue in that interval is
unambiguous because each interval is narrower than `p`.

Thus any prime `p > 16382` suffices for this layout's arithmetic equalities.
An integer residual divisible by `p` with magnitude less than `p` is zero.
This threshold is a sufficient inequality for the listed equations and bit
checks, independent of the modulus or security parameter of any chosen proof
system. Membership, commitments, serialization and the circuit that would
implement this layout require their own definitions and review.

The only divisor in this local relation is the fixed positive `16`. Any other
scale, noninteger input, input outside `[-16,16]` or remainder outside `[0,15]`
is outside the relation. Arithmetic uses exact integers with no clipping or
saturation. The norm check is an admission bound. Roster denominators belong
to a separate aggregation relation.

## Worked example and Exercise D.3 remainder check

The pinned MS20261124 source transcription is `chapter40-worked-step` in
[`source-inputs-v1.json`](../specifications/source-inputs-v1.json). The
known-answer inputs and positive trace come from this entry. The alternative
quotient/remainder pairs below are derived test cases implementing Exercise
D.3's requested change to one remainder.

For `A=96`, the shifted value is `104`. The unique admissible pair is `(6,8)`.
Pairs `(7,-8)` and `(5,24)` both satisfy the equality, but violate the remainder
interval. With only that interval omitted at prediction, the resulting model
can be `(5,5)` or `(7,4)` instead of `(6,5)`. At the interval's own edges,
`(v,q,r)=(7,0,15)` and `(8,1,0)` pass, and `(7,1,-1)` and `(8,0,16)` fail.

Run from the repository root with a standard Python interpreter:

```sh
python3 - <<'PY'
import json
from fractions import Fraction
from math import floor
from pathlib import Path

source = json.loads(Path('specifications/source-inputs-v1.json').read_text())
vector = next(v for v in source['vectors'] if v['id'] == 'chapter40-worked-step')
fixture = vector['input']
assert fixture['scale'] == 16 and fixture['features'] == 2
assert fixture['selected_records'] == 1 and fixture['learning_rate'] == 1
assert fixture['bias'] is False
assert vector['rounding'] == 'nearest-ties-toward-positive-infinity'

def rounded(n):
    return floor(Fraction(n, 16) + Fraction(1, 2))

def check_input(values):
    return all(type(z) is int and -16 <= z <= 16 for z in values)

def remainder_ok(n, q, r):
    return 0 <= r < 16 and n + 8 == 16 * q + r

def downstream(x, y, w, q):
    e = q - y
    g = [rounded(e * xi) for xi in x]
    return e, g, [wi - gi for wi, gi in zip(w, g)]

x, y, w = fixture['X'], fixture['Y'], fixture['W']
assert check_input([*x, y, *w])
a = sum(wi * xi for wi, xi in zip(w, x))
q = rounded(a)
e, g, next_w = downstream(x, y, w, q)
trace = dict(A=a, Q=q, E=e, G=g, W_next=next_w)
assert trace == vector['expected_trace']
assert remainder_ok(a, q, 8)
assert a + 8 == 16 * 7 - 8 == 16 * 5 + 24
assert not remainder_ok(a, 7, -8) and not remainder_ok(a, 5, 24)
assert downstream(x, y, w, 7)[2] == [5, 5]
assert downstream(x, y, w, 5)[2] == [7, 4]
assert remainder_ok(7, 0, 15) and remainder_ok(8, 1, 0)
assert not remainder_ok(7, 1, -1) and not remainder_ok(8, 0, 16)
assert [rounded(n) for n in (-24, -8, 8, 24)] == [-1, 0, 1, 2]
assert [round(Fraction(n, 16)) for n in (-24, -8, 8, 24)] == [-2, 0, 0, 2]
for n in range(-768, 769):
    q = rounded(n)
    assert remainder_ok(n, q, n + 8 - 16 * q)

assert check_input([-16, 16])
assert all(not check_input([z]) for z in (-17, 17, 1.0, float('nan'), float('inf')))
e, g, next_w = downstream([16, 16], -16, [16, 16], rounded(512))
assert (e, g, next_w) == (48, [48, 48], [-32, -32])
assert sum((wi - 16)**2 for wi in next_w) == 4608
alias_residual = 1 + 8 - 16 * (-1) - 8
assert alias_residual == 17 and alias_residual % 17 == 0
assert not remainder_ok(1, -1, 8)
print(trace)
print('rejected remainder -8/24 and -1/16; checked 1537 rescale numerators')
print('signed ties, input bounds, norm endpoint 4608 and small-field alias checked')
PY
```

This example uses the two-feature rate-1 relation. The deployed bounded
`fzknum-1.0.0` reference and circuit use one feature, rate `1/4` and nearest
ties-to-even. Their comparison evidence is recorded separately in the
[scalar conformance review](#s05-conformance-review-on-main).
