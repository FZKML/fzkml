# M5 synthetic model workloads

This slice covers FZK-R051 through FZK-R057. The literal fixtures are original
and public. The run contract names the observer, privacy unit and release for
each workload. The run record binds the inputs and implementation files by
digest and records the proof phase times and outcomes. These fixtures do not
use numerical values taken from the manuscript.

## Reproduce

Run from the repository root with Rust 1.85.1, uv 0.9.11 and Python 3.11.14.
The repository pins Rust in `rust-toolchain.toml` and Python in
`.python-version`. With rustup, install the pinned toolchain using
`bash scripts/install-rust-toolchain`. Install the reviewed uv version with
`python3 -m pip install --require-hashes -r tools-requirements.txt` if needed.

```sh
uv sync --locked --python 3.11.14
cargo test --release --locked -p fzkml-core --lib model_workloads::tests
cargo build --release --locked -p fzkml-core --bin fzkml-m5-proof
uv run --locked python -m unittest discover -s experiments/m5 -p test_workloads.py
m5_run=$(mktemp -d "${TMPDIR:-/tmp}/fzkml-m5.XXXXXX")
uv run --locked python experiments/m5/run.py --output "$m5_run/result.json"
uv run --locked python experiments/m5/run.py --check "$m5_run/result.json"
printf '%s\n' "$m5_run/result.json"
```

The default binary is `target/release/fzkml-m5-proof` under this checkout.
If Cargo uses a different target directory, supply its release binary with
`--binary` on the generation command. The binary runs the median, inference,
and SGD relations in one child process. The Rust tests also check that
forcing an active ReLU at zero or an incorrect updated weight makes the
circuit unsatisfiable. The Python runner compares the public output of each
executed proof with its independent reference before writing the JSON report.

The report records the whole child process peak RSS and separate setup,
witness-and-proving, and verification timings from monotonic clocks in the
binary. `--check` validates the report schema, source digests, and reference
agreement against the current checkout. It neither generates nor
cryptographically re-verifies the proofs. The report omits the proof bytes,
keys, and commitment openings. For a historical report use a checkout
whose files match the recorded source digests. The checked-in
`observed-arm64.json` came from a dirty tree. Its `source_head` is the
parent revision, and PR #129's commit `4205c94131dcc364b6482838982c46ff19a6d3a0`
contains the matching bytes for every hashed file.

## #89 · Clipped coordinate median

Five ordered private vectors have two signed integer coordinates in
`[-4,4]`, with squared norm at most 16. Both coordinates go through a fixed
sorting network. A comparator selects a permutation of its two operands
and proves that their ordered difference is in `[0,8]`. The public result is
the middle value in each sorted column. Permuting equal values has no effect
on the result. The clip check validates the supplied payload; the circuit
does not attest to its origin or compute it from a raw update.

The SHA-256 preimage is the eight ASCII bytes `FZKM5MD1`, a fresh secret
32-byte blinding, and ten bytes obtained by adding 4 to the coordinates in
row-major order. Each shifted byte is constrained equal to its arithmetic
wire. The separate neural circuits use the same construction with different
tags. A verifier must obtain its expected root and circuit-specific key from
a trusted source. The joint prover sees all updates. The verifier receives
the root and aggregate. There is no secure aggregation transport or roster
authentication in this workload. Hiding relies on secret fresh high-entropy
blindings and the modeled hash and proof assumptions.

- **Sum-only limitation.** The scalar lists `[-2,-2,0,2,2]` and
  `[-2,-2,-2,2,4]` both sum to zero and have medians 0 and −2.
- **Replacement sensitivity.** In two dimensions, at least three vectors
  match or exceed each coordinate's median magnitude in its median sign
  direction. The two sets must intersect. Thus the median lies in the
  radius-(C) ball. Its L2 sensitivity is at most (2C), and the reference
  reaches it by replacing one ((-4,0)) with ((4,0)) when the four other
  inputs split evenly between the extremes. The integer radius-four disk has
  maximum L1 norm 5, so the same argument gives an L1 bound of 10, attained
  by opposite ((3,2)) and ((-3,-2)) medians. As a calibration target,
  independent two-sided geometric noise on each coordinate with mass
  proportional to `exp(-epsilon * abs(k) / 10)` gives an output-only
  likelihood ratio at most `exp(epsilon)` under fixed-roster replace-one
  adjacency. Noise, transcript privacy and composition are outside this run.
- **Geometric median.** Let an inlier fraction (1-alpha) lie within distance
  (r) of (g), with (alpha<1/2). For any (z) at distance (D) from
  (g), each inlier's distance to (z) minus its distance to (g) is at
  least (D-2r). Each outlier contributes at least (-D). By optimality
  at a geometric median, the sum is nonpositive, which yields
  (D <= 2(1-alpha)r/(1-2alpha)). The scalar special case in the reference
  has distance 1 and bound 8/3. The proved estimator is the coordinate
  median described above. For other geometric median estimators and
  secure averaging constructions, see [Pillutla, Kakade and Harchaoui](https://arxiv.org/abs/1912.13445v2).
- **Public cosine threshold.** Given a public reference (r) and private
  (u), the reference accepts cosine at least (1/2) when both squared
  norms lie in `[1,16]`, (d=u·r>=0) and (4d²>=||u||²||r||²).
  The respective products are bounded by 1024 and 256. Both zero-vector
  cases reject. This gate is a separate reference calculation. A deployment
  would need to bind its result to the same committed payload in its own
  relation and account for leakage from the decision. No pairwise distances
  are disclosed or computed by the median relation.

## #90 · Neural inference and one-example SGD

The network takes one signed integer feature, applies two ReLU units, and
returns one linear score. In the ordered weights `(a,b,c,d)`, the first layer
uses `(a,b)` and the score uses `(c,d)`. The hidden preactivations are
`(a*x,b*x)`, the activations are their maxima with zero, and the score is
`c*h0+d*h1`. There are no biases.

| Relation | Committed witness inputs | Public output and relation |
| --- | --- | --- |
| Inference | `[a,b,c,d,x]`, tag `FZKM5IF1` | One signed score. The circuit constrains both ReLU branches and the score. |
| One-example SGD | `[a,b,c,d,x,y]`, tag `FZKM5TR1` | All four updated weights `[a',b',c',d']`. The circuit constrains the forward pass, squared-loss derivative, backpropagation through both layers, rounded step, and each update. |

In both relations the other public input is the 32-byte SHA-256 commitment.
The preimage is the eight-byte relation tag, a fresh secret 32-byte blinding,
and one byte per input in the table's order. Each input byte encodes the
integer minus its declared lower bound, and the circuit binds it to the
same range-checked wire used by the arithmetic. The verifier needs the
expected commitment and the prepared key for the intended relation from a
trusted source. These runs use separate, local Groth16/BN254 setups. The
joint prover sees the full witness. The circuits do not link the inference
commitment to the SGD commitment or authenticate data or model lineage.

The inputs use ordinary integers with unit scale. Each previous weight is
in `[-4,4]`, the feature in `[-2,2]`, and the training label in `[-1,1]`.
The SGD relation differentiates `(score-y)^2/2` with `ReLU'(0)=0`. All
gradients use the previous weights. Each update subtracts the gradient
divided by four, rounded to the nearest integer with ties to even. The
score and intermediate products use exact integer arithmetic.

| Value | Integer bound |
| --- | --- |
| Each hidden preactivation | −8 through 8 |
| Each activation | 0 through 8 |
| Score and residual magnitudes | 64 and 65 |
| Each gradient magnitude | 520 |
| Rounded gradient magnitude | 130 |
| Each next weight magnitude | 134 |

The range and arithmetic gadgets keep the relevant integer equation
residuals below 2^17 and hence below the BN254 scalar modulus. SHA-256 uses
a separate Boolean gadget. The next-weight range is wider than the input
range, so a verified update does not by itself establish an admissible
next step.

The synthetic fixture starts at `[1,1,-2,1]` with feature 2 and training
label 1. The independent Python reference obtains hidden activations
`[2,2]`, score −2, residual −3, gradients `[12,-6,-6,-6]`, rounded steps
`[3,-2,-2,-2]`, and updated weights `[-2,3,0,3]`. The runner checks the
public score and all four updated weights. The class-wise holdout scores
and exact-rational rounding comparison are Python diagnostics. The
classifier predicts positive at score zero. The integer update gets one
of three held-out signs right and the rational update gets three of three.

The tested training relation is one SGD step on one committed example.
Batching, epochs, chained state, data preprocessing, batch normalization,
biases, momentum, Adam, and other optimizer state are outside this relation.
The holdout evaluation is outside the circuit. Matched public-data utility
and end-to-end trace costs, protected execution overhead, and independent
review remain open.

## #91–#95 · Reference experiments

| Issue | Executed synthetic experiment | Open evidence |
| --- | --- | --- |
| #91 | Fit one rank-one correction to a frozen two-token bigram head, compare exact and quantized corrections on an entity-disjoint holdout, measure host CPU token predictions, and test a separate authorization-first retrieval allow-list with a synthetic canary. | Transformer and GPU experiments, proof resources, certified latency, zero-knowledge retrieval or retrieval completeness. |
| #92 | Execute a bounded majority preference, teacher/student cohort-logit transfer with clipping and a minimum cohort size, and a naive generator that emits a unique synthetic canary. | Real preference alignment and privacy calibration. The isolated canary test gives one observed leakage case. |
| #93 | Run two binary worlds with identical marginals, opposite optimal predictors, a swapped alignment and an absent modality. Authorized exact paired truth tables score 2/2. The best deterministic marginal-only rule guarantees 1/2 over the two worlds. | Learned embeddings, negative sampling, retrieval quality at scale and a proof of paired training. |
| #94 | Enforce a two-edge user cap in two synthetic silos with a declared item vocabulary, reject duplicate and unauthorized edges, and evaluate top-one recommendation for users absent from the training split. Item embeddings are fixed public inputs. | Trained embeddings, negative sampling, aggregation or neighborhood completeness proofs, and any user-, node- or edge-level privacy claim. |
| #95 | Fit a seasonal profile to separate training entities and earlier event times, compare per-source horizon errors with persistence, and replay two synthetic availability schedules. | Physical edge measurements, network transport and control or safety guarantees. |

The paired evaluation uses held-out copies of the same finite synthetic worlds
to evaluate identifiability. The recommendation support edge for each held-out
user is distinct from its evaluation target. The forecast history and target
windows are disjoint across cutoffs.

For #95, both schedules invite the same four evaluation clients and use the
same seasonal fit and persistence baseline. Training uses ticks 0–7 from
`tr0` and `tr1`. Evaluation uses ticks 8–17 on different clients, with
cutoffs 11 and 15 and horizons 1 and 2. The forecast errors and host process
CPU nanoseconds are measured once per client on the common split. The CPU
timer covers scoring both forecasters and excludes fitting and transport.

The original `staggered` schedule remains the top-level participation view.
`intermittent` starts north later and south earlier, while coast is offline.
The 12 ms deadline, compute delays, 4 ms network delay, and 48-byte minimum
memory requirement are simulated. Each schedule records completion, on-time
admission, and a missed deadline for any invited client without an admitted
result. Late completions are counted separately from clients that never
complete. Payload bytes describe local serialization without transport
headers or a send. Neither schedule changes the training data or forecasts.

## Recorded CPU diagnostic

One release-mode run on macOS arm64 with Rust 1.85.1 is in
[observed-arm64.json](observed-arm64.json). The proof process peak RSS was
171,720,704 bytes. Each verifier rejected a changed
output, changed commitment and malformed proof. The timing is a single host
observation and excludes compilation and network execution.

| Relation | Constraints | Setup (s) | Witness and proving (s) | Verification (ms) | Bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Inference | 39,589 | 1.354 | 0.596 | 1.054 | 128 |
| Median | 40,048 | 1.423 | 0.604 | 1.728 | 128 |
| Train | 39,912 | 1.399 | 0.602 | 1.010 | 128 |
