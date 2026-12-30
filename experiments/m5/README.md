# M5 synthetic model workloads

Ten genuine Groth16 proofs over four small relations, and independent exact
references for issues #88 to #95 and the harmful-update cases of #53. Every input is
an original synthetic integer under Apache-2.0. No manuscript value, external
dataset or model weight is used.

The relations and references were first published in
[#129](https://github.com/FZKML/fzkml/pull/129) and
[#160](https://github.com/FZKML/fzkml/pull/160) on branches that never reached `main`.
Their constraints are unchanged from #160 (`f055006`). The `eligibility` relation is new here. The branch choices and committed
bytes became function arguments so that tests can falsify them. `workloads.py` is byte-identical,
because `experiments/s06_edge_process` pins its digest.

## Reproduce

```sh
cargo test --release --locked -p fzkml-core --lib model_workloads
cargo build --release --locked -p fzkml-core --bin fzkml-m5-proof
uv run --locked python experiments/m5/run.py --repetitions 3 --output RUN.json
uv run --locked python experiments/m5/run.py --check RUN.json
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_s05_model_workloads.py -v
```

The required `proof` job runs the Rust tests in release mode, with real proofs. The
`validate` job runs the Python tests, which check the retained run and its mutations
but generate no proof. `--check` generates no proof and does not reverify one: proof bytes
are not stored. It requires the run to match the current source files.

## What is proved

The public statement is a 32-byte SHA-256 commitment and the output. The commitment
covers an 8-byte relation tag, a fresh secret 32-byte blinding and one byte per input
(the value minus its lower bound). The circuit ties each byte to the wire it uses.

| Relation | Private input | Public output | Bounds |
| --- | --- | --- | --- |
| `median` | five ordered updates of two integers | coordinate-wise median | coordinates in [-4,4], squared norm at most 16 |
| `inference` | four weights, one feature | score of a width-two ReLU network | weights in [-4,4], feature in [-2,2] |
| `train` | four weights, one feature, one label | all four weights after one step | also label in [-1,1] |

| `eligibility` | initial state and, for each of three clients, message kind, declared initial state, weight, eligibility per component, local update and hidden state | kind, initial state, and a numerator and eligible weight per component | local update and hidden state in [-4,4], their sum's squared norm at most 16, weights 1 to 3, eligible weight at least 1 |

The network has no bias, batch normalization, preprocessing or optimizer state. The
loss is `(score-label)^2/2`, `ReLU'(0)=0`, and the step is the gradient divided by four,
rounded to nearest with ties to even. All four gradients use the old weights.

| Case | Issue | Output |
| --- | --- | --- |
| `median-retained` | #89 | `[1,0]` |
| `median-opposing-positive`, `median-opposing-negative` | #53 | `[3,2]`, `[-3,-2]` |
| `inference-retained` | #90 | `[-2]` |
| `train-retained` | #90 | `[-2,3,0,3]` |
| `train-zero-relu` | #90 | `[0,1,2,1]` |
| `train-clean-label`, `train-flipped-label` | #53 | `[1,1,-1,1]`, `[2,0,-2,0]` |
| `eligibility-delta`, `eligibility-full-state` | #88 | `[0,1,-2,6,2,-5,3]`, `[1,1,-2,4,2,1,3]` |

For every case the verifier must reject each changed output, a changed commitment, a
malformed proof, a truncated proof, another key and an earlier case's proof.

The tests also give a prover inconsistent private witnesses: a wrong ReLU branch, a wrong
sort order, an update over the norm bound, an input outside its range, and committed bytes
that differ from the computed input. The circuit refuses each one. Removing any of those
constraints makes a test fail.

**Who sees what.** One prover sees every update, weight, feature, label and blinding.
The verifier sees the commitment and the exact output. There is no protected
aggregation, roster authentication or differential privacy here. The setup is local
and unreviewed, so whoever ran it could forge proofs.

## Heterogeneous eligibility (#88)

The next state of a component is its numerator divided by the weight of the clients that
are eligible for it. The proof enforces these rules, and a test breaks each one:

- **One message kind.** Every client uses the public kind, and a delta release adds the
  public initial state. A delta release cannot be relabelled as a full state.
- **One initial state.** Each client's declared initial state equals the public one.
- **No padding.** An absent component carries no value and no weight, and each component
  needs at least one eligible client. The fixture gives `[3,-5/3]`. Padding with zeros and
  dividing by every client's weight would give `[2,-7/4]`, which is refused.
- **Hidden state counts.** The norm bound covers the local update plus the carried-over
  hidden state. In the fixture, changing one client's hidden state alone moves the release
  by 4/3 while its local update is unchanged. A record-level bound that ignores hidden
  state would report no change. The whole-client squared L2 bound is 256/9.

One of three clients is excluded from each component. The largest influence share is 1/2
for the first component and 2/3 for the second, so exclusion concentrates influence.

For a full-state message, the norm bound limits the state itself, not its change from the
initial state.

The public inputs of all four relations are only the commitment and the output. No session,
round, relation or key identifier is bound, so a valid proof can be reused in another round. Use
in a protocol needs a context digest as a public input, which would be a new relation.

Eligibility bits, weights and hidden state are private inputs that nothing authenticates.
A client could declare a false hidden state. Binding them to a roster and to the previous
round needs an authenticated state protocol.

## Valid but harmful (#53)

- **Opposing updates.** Two cohorts differ in one client, whose update is `(3,2)` or
  `(-3,-2)`. Both have squared norm 13 and both proofs verify. Against the target
  `(3,2)`, squared error goes from 13 to 0 or to 52.
- **Flipped label.** Two training steps differ only in the label. Both are executed
  correctly and both proofs verify. Held-out loss goes from 31/2 to 2 with the clean
  label and to 54 with the flipped one, which also gets 0 of 4 signs right. Presenting
  the clean output for the flipped input is rejected: that is a wrong execution.

| Question | Answer from these runs |
| --- | --- |
| Validity: does the output follow from the committed input? | Proved for each case |
| Statistical utility | Measured on four synthetic rows only |
| Byzantine tolerance | Not established; the median moves between extremes when two of five clients already oppose it and a third changes |
| Source authenticity | Not established; nothing binds a label or update to a real record or client |

## Robust aggregate (#89)

- **A sum is not enough.** `[-2,-2,0,2,2]` and `[-2,-2,-2,2,4]` both sum to 0 and have
  medians 0 and -2.
- **Sensitivity.** For each coordinate, at least three updates reach the median's
  magnitude in its direction. Two such sets of three among five must intersect, so one
  update dominates both coordinates and the median stays in the radius-4 disk. Replacing
  one update therefore moves it by at most 8 in L2, and 10 in L1. Both are attained.
  These bounds calibrate noise for the median itself; no noise is added.
- **Geometric median.** If a fraction `1-a` of points lies within `r` of `g`, with
  `a<1/2`, any geometric median lies within `2(1-a)r/(1-2a)` of `g`. The scalar case in
  the reference has distance 1 and bound 8/3. The proved function is the coordinate-wise
  median, not this one.
- **Cosine gate.** `cosine >= 1/2` is checked without division as `d >= 0` and
  `4d^2 >= |u|^2|r|^2`. A zero update or zero reference is refused. The gate compares with
  a public reference and discloses no pairwise distance. It is a native reference only
  and is not in the circuit.

## References without a proof (#91 to #95)

| Issue | Executed | Not covered |
| --- | --- | --- |
| #91 | Rank-one correction to a frozen bigram head, entity-disjoint holdout, allow-list retrieval with a canary | Transformers, GPU, certified latency, private retrieval, retrieval completeness |
| #92 | Majority preference, clipped cohort-logit transfer, a generator that copies its canary | Preference alignment at scale, privacy calibration |
| #93 | Two worlds with identical marginals and opposite best predictors; swapped and absent pairs | Learned encoders, negative sampling, a proof of paired training |
| #94 | Two silos, two-edge user cap, refused cross-silo join, top-one ranking for unseen users | Trained embeddings, neighborhood completeness, any graph privacy guarantee |
| #95 | Seasonal forecast, later-time holdout, two modeled availability schedules | Physical devices, network transport, control or safety |

Observers, privacy units and releases for each are in [contract-v1.json](contract-v1.json).

## Retained run

[observed-x86_64.json](observed-x86_64.json) holds three repetitions from a clean checkout,
with raw phase times. Medians, with the range in parentheses:

| Relation | Constraints | Setup s | Witness and proof s | Verify ms | Proofs |
| --- | ---: | --- | --- | --- | ---: |
| `median` | 40,048 | 3.65 (3.52-3.89) | 1.21 (1.16-1.53) | 2.09 (1.88-2.45) | 9 |
| `inference` | 39,589 | 4.01 (3.83-4.26) | 1.78 (1.18-1.94) | 3.03 (1.94-3.30) | 3 |
| `train` | 39,912 | 4.95 (3.31-5.00) | 1.70 (1.17-1.85) | 2.97 (2.11-3.64) | 12 |
| `eligibility` | 80,501 | 8.13 (8.00-9.51) | 2.46 (2.12-2.84) | 2.30 (1.87-3.00) | 6 |

Each proof is 128 bytes. This is one shared 4-CPU cloud host that was also running short unit tests, so the
numbers describe that host and are not a performance claim. `approved` is false.
