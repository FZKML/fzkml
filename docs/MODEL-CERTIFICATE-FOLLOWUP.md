# Ordered model certificate and reproduction follow-up

This pass handles #86, #87, #88, then #43. It reuses PR #127's exact reference,
genuine CPU producer, fixed public fixture, contract and closed companion/shared
result schemas. No shared workflow is edited. Current main was
`1a8192fb1552ae4e124ef305841e81f540079d43`, with successful CPU run 45717479071
and governance run 45717479101. PR #127's selected model files are byte-identical
on main despite rewritten ancestry; PR #133's assurance additions are absent and
PR #140 remains unmerged, with green CI. CI-14/15 integration is therefore a
separate pending dependency, not assumed available here.

## #86 — Ridge certificates

The declared fixture is `Z=[[1,0],[0,1]]`, `Y=(2,3)`, weights `(1,2)`, weight
mass 3, `lambda=1`, sum-loss objective. It computes `S=diag(1,2)`, `T=(2,6)`,
optional absolute-objective constant `q=22`, `W=(1,2)`, residual `(0,0)` and
objective 4. The reference certificate recomputes and binds the authorized
statistics digest (including record/feature/preprocessor/dataset lineage), model
digest, regularization, objective policy, residual matrix and squared residual.
Acceptance is `||R||F² <= max_residual_squared`; bounds are
`||R||F²/lambda²` and `||R||F²/(2lambda)` for sum loss. Weighted-mean scaling is
separate and already tested.

The native relation fixes two rows/two features/one label, weights 1 and 2,
integer features/labels in [-4,4], lambda=1, integer model coordinates [-8,8],
and exactly zero residual. Its ten outputs are
`[S00,S01,S11,T0,T1,lambda,W0,W1,R0,R1]` =
`[1,0,2,2,6,1,1,2,0,0]`. The verifier has 74 public Fr inputs excluding the
implicit constant: 32 context bytes, 32 commitment bytes and ten outputs.
It checks canonical public key/proof encoding, key digest and shape, exact
contract context, then Groth16 with those public inputs. The outer existing
Python loader additionally checks compiled program/contract/lock digests,
independent expected fixture outputs and all 15 required negatives. The supplied
key's external authorization remains an assumption. `q`, mass, raw-record
authenticity and a real feature extractor are not proved by this relation.

Added one missing exact reference case: `S=diag(0,1)`, `T=(0,1)`,
`lambda=2^-20`, condition number 1,048,577. The optimum is
`(0,1048576/1048577)`; adding 1 in the zero-data-curvature direction gives squared
residual `2^-40`. That exact cutoff accepts and `2^-40-2^-80` rejects. Parameter
error bound 1 and objective gap/bound `2^-21` are tight. This is reference-only;
it does not widen the native relation's lambda/model/residual domain.

Run source: `fdee1e167afb7fa59df9c244151ef05f65e6eb7a`. Nine ridge tests pass.
The existing default producer completed with a genuine 128-byte ridge proof,
75,818 constraints and 15 rejected negatives. It necessarily generates the
adapter proof too; this was retained, not skipped or relabelled.

## #87 — Fixed-factor aggregation

Fixed `A0=[[1,0]]`, `B1=(1,0)^T`, `B2=(1,2)^T`, weights `(1/2,1/2)` and
zero initialization give mean `B=(1,1)^T`, dense mean `[[1,0],[1,0]]`.
The public numerator is `(2,2)^T` with denominator 2. The native eight outputs
are `[sumB0,sumB1,denseNum00,denseNum01,denseNum10,denseNum11,clip²,denominator]`
= `[2,2,2,0,2,0,9,2]`, with 72 public Fr inputs excluding the implicit constant.
Each encoded integer coefficient is in [-4,4] and must also satisfy norm²<=9;
the supported domain is the intersection. The proof fixes two clients, 2x1 B,
rank-one A0, equal weights and exact integer products. It does not support an
arbitrary/zero-weight/empty-cohort relation.

The reference supports 1–8 clients and compatible matrices up to 8x8, with
128-bit-bounded exact rational entries and declared clipping/rounding policy.
Normalized weights may be zero. A zero-weight member still undergoes policy,
shape and delivered-bound validation. Weights `(0,1)` yield B2 and dense
`[[1,0],[2,0]]`; an invalid zero-weight member rejects. Empty cohorts reject
`adapter-cohort`; all-zero weights reject `normalized-public-weights `.
Exact coefficient aggregation and averaging separately rounded delivered dense
messages are different computations. Whole delivered norm C=3 gives squared
fixed-cohort replacement bounds 9 for equal weights and 36 for weights `(0,1)`.

Run source: `7bcf9523c3ff60684db3c16bb049f03cd3b90b04`. Eight adapter tests pass;
a fresh 128-byte adapter proof verified, 76,231 constraints and 13 negatives.
Its key differs from the prior run. One prover sees both contributions; the
verifier sees clean coefficient/dense numerators. Protected coefficient/vector
aggregation, authorized participant/key/data lineage, arbitrary shapes and real
model training/quality remain missing. This pass adds no quality experiment.

## #88 — Eligibility and metadata

The existing fixture represents compatible component participation as
`A=(2,None)`, `B=(4,8)`, masks `[(true,false),(true,true)]`, weights `(1,1)`.
Component masses are `(2,1)` and the result is `(3,8)`; padding absent values
with zero and using mass 2 everywhere incorrectly gives `(3,4)`.

| Case | Eligibility decision | Aggregation semantics | Sensitivity assumptions |
| --- | --- | --- | --- |
| Compatible rank-prefix proxy | Reference accepts under an externally established common component basis | None means absent; fixed masks select component means `(3,8)` | Fixed public cohort/masks/weights and whole-client norm C; squared replacement bound 4C² for this mask |
| Incompatible basis or absent basis ID | Fixed-factor policy gate rejects; heterogeneous API alone cannot authenticate basis | Policy IDs must match A/version/initialization/bounds | No valid release claimed for rejected inputs |
| Missing kind/initialization or inconsistent mask | Reject | No silent full-state/delta conversion or zero padding | No sensitivity certificate for rejected input |
| No eligible client for a component | Reject `empty-component-cohort` | No fallback denominator/output | New cohort policy requires a new analysis |
| Persistent hidden state | Changed/unbound token rejects; matching declaration supports only explicitly bounded client unit | Initialization-delta adds the declared initial state; no state authenticity proof | Whole-client C=16 gives squared bound 1024; record-level reuse is unsupported |

The pre-fix reference accepted matching empty initialization strings. A minimal
non-empty declaration guard now rejects this missing metadata. Seven eligibility
tests pass at `be6a7835b6caae50eadbe1d70a08442a01951aa3`; only missing checks were
added. The hidden-state counterexample still changes 2, not the invalid 2C/n=1/2
at C=1,n=4. No DP mechanism/accountant is supplied.

Exact missing dependency: an authenticated rank-to-common-basis/component map
and a proof binding masks, weights, initialization and hidden-state lineage.
`ComponentMessage` has no rank or basis identity fields. The compatible-rank row
is a component-mask proxy, not proof of general rank interoperability. Genuine
heterogeneous/protected aggregation remains unavailable; reference success does
not satisfy it.

## #43 — Fresh checkout and retention

With uv 0.13.17 installed from hash-locked `tools-requirements.txt`, Python 3.11.14
available and Rust 1.85.1 installed (`scripts/install-rust-toolchain`):

```sh
./scripts/reproduce-models
cat reports/model-clean/status.txt
```

The command requires clean source and a new output folder. It creates a detached
clone of the exact source SHA, a new Python environment, and a fresh Rust target
directory; it unsets external `CARGO_TARGET_DIR`. Source archives/package caches
may be reused under the lockfiles, but build products are not reused. It is not
a fresh OS/VM, an air-gapped build or a compiler-trust attestation. Cargo workers
and native Rayon/OMP/OpenBLAS pools are capped at 2; one native producer runs at a
time with its existing 240-second timeout. No workflow, GPU or paid service changes.

After the default genuine model workload, the checker requires matching recorded
and checked-out source SHA, a clean tree, Git-blob/file/record fixture identity,
contract/program/combined-lock digests and actual pinned tool versions. It uses
the existing closed model schema, cryptographically reverifies both canonical
proof/VK payloads, and checks standard 1.1 results against the companion manifest.
Only exact semantic outputs/negative outcomes must agree; fresh random key/proof
bytes and timing observations need not agree. Reference/mock/unrun states cannot
satisfy this reproduction gate.

The selected local directory retains `manifest.json`, `results.json`,
`verification.json`, `status.txt` and `reproduction.log`, plus source/environment/
build caches for inspection. Secret proving keys/blindings are not exported by
the native producer. Keep logs and raw scientific candidates local until the
existing digest-bound publication review/policy authorizes their distribution.
No automatic upload or approved producer/publication policy is created.

The clean run passed at **`8753e58332fd5f65db9584b4d6b9350a4bb5969a`**.
The fixture is `model-capacity-1.0.0`, SHA256
`0fa76ec2d6c6aa98f6095dce4f7d246aafc9ce8a435e7e7eb079b27671987584`.
Both genuine proofs and all 15/13 negatives passed. Their semantic outputs match
#87's recorded run, while both fresh keys and proof bytes differ. The selected
manifest/result copies match the verification inventory's exact byte digests.
A separate missing-uv probe exits 1 with `UNREPRODUCIBLE phase=tools`, identifying
`uv 0.9.11` as the missing dependency; it does not create a passing manifest.

The actual local review bundles are `reports/ordered/86/`, `87/`, `88/`, and
`43/`. Their file inventories, recorded source SHAs, semantic outputs and proof
identifiers are in [model-certificate-followup.json](model-certificate-followup.json).
Those paths explicitly denote local files, not GitHub artifact URLs. Raw timing,
proof payloads and logs remain local and unapproved for scientific publication.
No independent review or policy approval is inferred.

To check the retained clean bundle again with the pinned tools on PATH:

```sh
cd reports/ordered/43/source
UV_PROJECT_ENVIRONMENT=../environment PYTHONPATH=src uv run --locked python -m fzkml_models.reproduction --manifest ../manifest.json --results ../results.json
```

For a new run, check out the source SHA above and invoke `./scripts/reproduce-models`
with a new destination. The no-argument default retains the same files under
`reports/model-clean/`.
 PR diagnostics are not archival release evidence. Per RELEASING.md,
approved evidence must be copied to a selected protected-tag release archive for
the lifetime of the published claim. That maintainer approval/tag/archive,
external mirror/retrieval verification and independent review remain pending.
Missing tools, inputs or proofs yield a nonzero command and explicit
UNREPRODUCIBLE phase/status instead of success.
