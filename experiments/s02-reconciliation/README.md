# Four bounded reference checks

This companion closes reporting gaps in #83 (current pins and the newer M5
source path) and #80 (explicit backpressure intervals). It reproduces the already
covered #96 and #60 cases without replacing their implementations. It changes no
shared numerical, compressor, scheduler, source-registry or protocol contract.
It is an original synthetic/reference diagnostic, not a security approval,
manuscript reproduction, deployed scheduler benchmark or proof-cost run.

## Source and reproduction

Live issues, comments and PR metadata were read on 2026-12-01. #96, #83, #80 and
#60 remain open. PRs [#124](https://github.com/FZKML/fzkml/pull/124),
[#126](https://github.com/FZKML/fzkml/pull/126),
[#132](https://github.com/FZKML/fzkml/pull/132) and
[#71](https://github.com/FZKML/fzkml/pull/71) are merged; no merge is performed by
this check. Their published heads are respectively `435561a614edc9e5092f8802b4d0e47d47c3de41`,
`45345c6b5b0d222fe43979b90eaa4a8edec651dc`,
`026e03597a0fb69296ed9c15599168d5581a4079` and
`46161a8a0b82652958a7cf87d6ff0ce94eb425a8`.

The inspected implementation/dependency snapshot is the fetched integration
head `7dc673aa3519bb2b82020fa189e7b85656e54d98` on
`codex/s02/exact-math-references`. It contains the earlier Python references and
the newer Rust M5 path. This is a named branch snapshot, not an assertion about
`main`, every later branch or a running deployment. The runner fails if any of
its 16 inspected source/configuration files differ from that snapshot. Its own
commit and exact file SHA-256 are recorded separately in the retained JSON.

From this evidence branch with the repository's Python 3.11.14 environment:

```sh
PYTHONPATH=.:src .venv/bin/python scripts/reproduce_s02_reconciliation.py --output /tmp/s02-reconciliation.json
```

For one row, append `--only 96`, `--only 83`, `--only 80` or `--only 60`.
`run.json` is the retained all-four run. Rational/model outputs are deterministic;
`measured_diagnostics`, platform and runner commit are provenance, not golden
timing values. The exact evidence-file hash is in `EVIDENCE.md`.

The calculation runs in one Python process with CPU limit 10 seconds and a
30-second wall alarm, no GPU, network, model training or external prover.
Sequential local Git reads establish provenance before timing. Diagnostics
measure each complete reference function, including its local trace/manifest
construction; imports, provenance and JSON output are excluded. Peak memory,
cryptographic proof costs and deployed full-path costs are not measured. These
single subsecond observations support no comparative speed claim.

## #96 — Denoising and interactive control

The complete workload and every intermediate are retained in `results.96`.
The source is PR #132's `python/fzkml_math/toy_generation.py` and
`experiments/s02-data/config-v1.json`, unchanged at the inspected snapshot.

* Denoising: one public 2x2 rational array `(1/2,-1/2,1,-1)`; untrained
  `epsilon(x)=x/4`; time indices 3,2,1; signal scales `(1,4/5,3/5,5/13)` and
  noise scales `(0,3/5,4/5,12/13)`. For each call, compute
  `clean=(x-noise[t]*epsilon)/signal[t]` and then
  `next=signal[t-1]*clean+noise[t-1]*epsilon`. The scale16 alternative rounds only
  each next state, nearest even; intermediates are exact Fractions. All three
  calls, twelve scalar pixel updates and zero training steps are counted.
  Values outside `[-4,4]` are rejected, with no wraparound.
* Metric/baseline: squared distance to the *declared zero target*, averaged over
  four pixels. Leaving the initial array unchanged gives MSE `5/8`. Exact
  final gain is `8687/4800`, MSE `75463969/36864000`; scale16 gives
  `(7/8,-7/8,29/16,-29/16)`, MSE `1037/512`. Both worsen this metric. This zero
  target is a diagnostic baseline, not a distributional image-quality metric.
* Control: integer state starts at3, actions are -1 toward zero, +1 from a
  negative state or0 at zero; transition `x+a`, reward `-(x+a)^2`, six steps,
  undiscounted return, reward unit `negative-squared-grid-position`. States
  after actions are `(2,1,0,0,0,0)` and rewards `(-4,-1,0,0,0,0)`, return -5.
  A newly reported no-action baseline on the same six-step simulator returns
  -54; the exact difference is49. All six actions/transitions/rewards are public.

The first unsupported denoising expansion is a trained predictor: training data,
weights and training verification are not specified by this fixture. The first
real-control boundary is accepting an observation or predicted event as an
authentic environment event with authenticated reward units. Training proof,
inference proof, environment authenticity, adaptive-transcript DP and real-world
safety are separate, unimplemented assurances. Existing tests already reject
truncated traces, wrong reward units and hallucinated events. No production
result field or redundant test is added. The existing follow-up manifest is
retained as **not run**: original geometric arrays, fixed small convolution,
at most16 pixels/four denoising steps/30 CPU seconds, full-path accounting and
explicit failure criteria. Its existence is not evidence that expansion works.

## #83 — Scoped post-quantum inventory

`results.83` reuses all six configurations/seven roles per configuration from
`s02-pq-inventory-1.0.0`. It adds the inspected M5 model-workload source as a
seventh configuration, without editing the original inventory or implementing a
replacement. Each row retains its threat model, primitive, assumption,
replacement plan and original source, and adds parameter/status information,
primary references and inspected-source links. Complete configuration identity
and Cargo package checksums are retained. The pins are:

| Primitive/path | Inspected parameters/pin | Scoped conclusion |
| --- | --- | --- |
| Public, private-v2, aggregation and M5 proofs | Groth16/BN254; ark-groth16/ark-bn254 0.5.0; compressed proof128 bytes; circuit-specific test/local SRS | Vulnerable under quantum discrete-log adversary; no inferred security bits |
| Aggregation commitments | ark-ed-on-bn254 0.5.0 BabyJubJub, Pedersen G/H, context-derived H, point32 bytes | Discrete-log binding is not PQ; generator/domain review is separate |
| Aggregation signatures, credentials, durable records | ed25519-dalek 2.2.0 strict Ed25519; key32/signature64 bytes | Quantum-vulnerable authentication; issuer/storage trust separate |
| Context/transcript/artifact digests | sha2 0.10.8, SHA-256 | Candidate hash primitive; property, domain and quantum-query analysis pending |
| Prior external collaborative configuration | co-circom 0.10.0, source97adcc06..., replicated three-party proof generation, BN254 Groth16, raw loopback TCP | Prior pinned reference only; no secure deployment transport or PQ stack |
| Paillier reference | n2048, g=n+1, ciphertext modulo n², 64 Miller-Rabin rounds | Quantum factoring breaks confidentiality; no authenticated evaluation/proof |
| Mixed ML-DSA proposal | No selected FIPS204 parameter set, key registry or implementation | Unsupported; replacing one signer leaves vulnerable proofs and other roles |

Threat: a quantum-capable adversary against retained proofs/commitments,
authentication and traffic; current corruption, issuer, availability and local
host assumptions remain distinct. Primitive definitions come from
[Groth](https://eprint.iacr.org/2016/260),
[the pinned BN254 implementation](https://docs.rs/ark-bn254/0.5.0/ark_bn254/),
[the pinned BabyJubJub implementation](https://github.com/arkworks-rs/algebra/blob/v0.5.0/curves/ed_on_bn254/src/lib.rs),
[RFC8032](https://www.rfc-editor.org/rfc/rfc8032),
[FIPS180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final),
[Paillier](https://doi.org/10.1007/3-540-48910-X_16) and
[FIPS204](https://csrc.nist.gov/pubs/fips/204/final). Quantum vulnerability follows
from applying [Shor's factoring/discrete-log result](https://arxiv.org/abs/quant-ph/9508027v2)
to the inspected constructions, rather than from measuring an attack. No field,
modulus or key length is presented as a security level.

All seven configurations fail the complete-stack PQ gate. Unknown credential,
signature, transport or artifact configurations remain unsupported; the mixed
proposal has no performance result. The current active *source* choices match
these inspected families, including M5's BN254/SHA-256 path. Active production
selection and hardware attestation are unknown. No unlisted deployment or branch
is certified. No proof/backend/transport was rerun for this inventory; original
PR #126 measurements remain historical, separately scoped baseline evidence.
The existing audit tests reject incomplete inventories and a false full-stack
claim with one non-PQ component. Specialized security review remains open.

## #80 — Two speculation settings

The common deterministic logical event tape is saved with a SHA-256: sixteen
parent-dependent halving updates, initial weight1, compute duration1/5 modeled
seconds, proof duration2 worker-seconds, eight independent proof workers, and
the first attempt at height4 fails once. Retries are valid. The *same logical
jobs and failure rule* are passed to existing windows1 and4. The simulator
hard-codes this profile; the runner asserts the source/profile and records it.

| Model result | window1 | window4 |
| --- | ---: | ---: |
| Accepted final height | 16 | 16 |
| Final weight / objective gap | 1/65536 / 1/8589934592 | same |
| Time to certified target (modeled seconds) | 187/5 | 58/5 |
| Rollbacks / discarded computations | 1 / 1 | 1 / 4 |
| Issued proof jobs / worker-seconds | 17 / 34 | 19 / 38 |
| Backpressure duration (modeled seconds) | 34 | 28/5 |
| Positive blocked next-event intervals | 17 | 6 |
| Contiguous blocked episodes | 17 | 4 |
| Blocked intervals with uncomputed work remaining | 16 | 6 |

Intervals are reconstructed from consecutive trace rows whose speculative depth
is at least the window. Their exact durations must sum to the original
`backpressure_seconds`; this assertion passes. Adjacent intervals form one
episode. The existing duration definition includes terminal draining at full
depth: window1 has one such interval at tip16. The diagnostic reports it
separately so the count is not mistaken for seventeen blocked admissions.
Window4 discards one in-flight computation before it issues a proof, so its four
discarded computations do not imply four additional proof jobs.

Certification heights remain monotone; ancestor closure, missing evidence,
wrong context/parent, withheld data and stale clients are covered by existing
Frontier tests. The common final target is reached only after simulated
certification. Boolean evidence cannot authorize a real release. Capacity
`min(5,8/2)=4` per modeled second and the original synthetic fixed-bad-step
without-replacement example (N16,bad1,samples4, detection1/4) are exact
calculations, not complete execution proofs. Existing exclusion cases retain
stale/unavailable clients, not a measured staleness distribution.

**Missing dependency:** the API has no exogenous timestamped-arrival trace
adapter. Internal admission/completion/retry event times differ by window.
Therefore this is not a fixed wall-arrival replay or deployed scheduler
comparison. Real proof/release checks, contention/network behavior, durable
consensus, full observer privacy and hardware throughput need integration and
deployed evidence. Faster modeled completion under this profile proves none of
those properties.

## #60 — Independent dense/compressed/error-feedback check

The live slot remains owned by the original s02 PR #71 work; the peer transcript
owner was notified before any potential shared edit. No shared file was edited.
The original PR #71 `CompressionTests` were rerun at published head
`46161a8a0b82652958a7cf87d6ff0ce94eb425a8`: all three pass. The consolidated
compressor is byte-identical (SHA-256 `4d7316609ac2197e8a96f084b3f9efcf2d051d02c9b899528fc90b66f5f77fbe`).
Its [existing derivation](https://github.com/FZKML/fzkml/blob/46161a8a0b82652958a7cf87d6ff0ce94eb425a8/specs/m3-m4/privacy-performance-v1.md)
already covers all three mathematical reference criteria; no competing
compressor or new theorem is submitted.

The additional independent hand case uses C1, d2 and two fresh updates
`g=(3/5,4/5)`, plus a separate history using `-g`. These are original synthetic
inputs, not the manuscript's worked example. Exact Fractions avoid rounding or
overflow. The dense input is already on the L2 unit boundary; the implementation
*checks* fresh admission rather than estimating a norm from the projection.

| Path | Emissions | Residual after second step | Bounds on one emission's replacement diameter, rounds0/1 |
| --- | --- | --- | --- |
| Dense, no compression/feedback | g | (0,0) | 2 / 2 |
| Top1 with feedback | (0,4/5), (6/5,0) | (0,4/5) | 2 / 4 |
| Top1 then postclip with feedback | (0,4/5), (1,0) | (1/5,4/5) | 2 / 2 |
| Random1 with public tape(0,1), feedback | (6/5,0), (0,16/5) | (0,-8/5) | 4 / 8 |

Order: admit fresh `||g||₂<=C`; add previous residual; compress; optionally
clip the *emitted coordinate* to `[-C,C]`; set
`r_next=g+r_prior-actual_emission`. The combined vector is not re-clipped.
Fresh clipping alone fails to keep the second top1 emission inside the radius1
ball. Postclip changes the residual recurrence using the actual clipped output.

The derived range bounds require zero initial residual, fixed policy/version,
dimension/C, declared round, model lineage and random tape, and admitted fresh
inputs on every step. For top1, `||Q(u)||₂<=||u||₂` and the residual norm is at
most `||u||₂`; triangle inequality gives `R_t<=tC` and replacement diameter
`2(t+1)C`. For random1, `Q(u)=d*u[J]*e[J]`, operator norm at most d and residual
operator norm at most `max(1,d-1)` give
`R_(t+1)<=max(1,d-1)*(C+R_t)` and diameter `2d(C+R_t)`.
Postclip's emitted radius is C regardless of history, yielding diameter2C.
Without feedback these become 2C, 2dC, 2C, respectively. These are conservative
triangle/range inequalities across two allowed equal-length histories, not tight
local sensitivity or DP theorems. Each explicit opposite-history distance is
computed and checked against its bound; that finite observation is not the
general derivation. Unbiasedness is not claimed for the fixed tape.

An encoder `[1,0]` has exact nonzero kernel `(0,1)`; scaling by100 still projects
to zero. Projected-to-dense inference is rejected. Existing tests also reject
replayed state, changed lineage/version and exhausted randomness. Remaining
gaps are cryptographic sequential-state enforcement, the exact add/remove
absence map, all observer-visible indices/residuals/timing/repeated releases,
and independent privacy/security review (#26/#45/#54/#57 dependencies).

## Verification and contribution status

Local targeted selection: 15 tests discovered, 14 passed and one optional
external-runtime test skipped because that runtime is absent in this worktree.
The initial sandboxed attempt could not bind the relay's loopback socket; the
authorized loopback rerun passed. Separately, all three original PR #71
compression tests passed. The new runner's assertions, Ruff/format and strict
mypy pass. These are actual local checks, not hosted CI receipts. A fresh
reconciliation is needed if inspected source hashes/pins change.

No new certification is inferred from earlier PR authorizations. The contributor explicitly certified and authorized this continuation and
regenerated evidence under DCO 1.1; all new commits carry the authorized
Signed-off-by trailer. Existing signed history is preserved. No private manuscript text/export, new
third-party code/dependency, scientific claim promotion or merge is introduced.
