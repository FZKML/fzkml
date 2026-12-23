# Round cost, witness memory and precision (#63, #76, #85)

Three small measurements on one CPU host. All inputs are synthetic and public, and every
proof is a genuine Groth16 proof under a local setup. `approved` is false.

```sh
cargo build --release --locked -p fzkml-core --bin fzkml-aggregate-demo --bin fzkml-scaling
uv run --locked python experiments/s05_performance/run.py --quick
uv run --locked python experiments/s05_performance/run.py --output RUN.json
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_s05_performance.py -v
```

[observed-v1.json](observed-v1.json) keeps every raw repetition, from a clean checkout of
`9a6a0d1` on a shared 4-CPU Intel Xeon at 2.1 GHz. Figures below are medians of three. The
runner sets no speed threshold, so a slow host cannot fail a check.

An earlier run at `5a0af79` is replaced. It took the round's peak memory from `wait4`, whose
figure starts from the parent process. Peaks now come from the child's own `VmHWM`. That run
was also slower, with a median round of 3.02 s against 2.47 s here, which shows how much this
host varies.

## Round cost (#63)

The existing three-client protected round, one cold process each time:

| Phase | Seconds | Share of wall |
| --- | ---: | ---: |
| Setup (cold) | 0.872 | 35.3% |
| Three proofs | 1.518 | 61.5% |
| Verification | 0.047 | 1.9% |
| Reference calculation, witness inputs, envelope encoding, freeze and reserve, aggregation, release | 0.010 | 0.4% |
| **Whole process**, including start-up | **2.468** | |

- **What the fixture's phase names mean.** `train` times the public reference calculation of
  all three updates; each client's own fixed-point step runs inside `prove`, with circuit
  witness construction, commitments, signatures and shares. `witness` is only the private
  input and blinding. `prepare` is the authority's freeze and reserve step. No phase times
  float-to-fixed conversion.
- **Resources.** 2.43 s CPU, 22.8 MiB peak RSS, 180,224 bytes of ledger and 35.3 to 35.7 KB
  of logical messages. With a warm setup the round would take 1.60 s.
- **Amdahl.** Halving proving time would make the round 1.44 times faster. Free proving
  would make it 2.60 times faster. Free aggregation would not change it measurably.
- **Batching (analytical).** Sharing one setup lowers compute per proof from 1.38 s for one
  proof to 0.52 s for a hundred. If requests arrive every 0.5 s, filling that batch raises
  mean completion from 1.4 s to 76 s.
- **Retry.** `cost_with_retry` holds a first attempt killed after one second and the round
  that followed: 3.21 s of work and one retry, of which the killed attempt is 1.00 s. Its
  phase is unknown and labelled so.

`python/fzkml_math/cost_profile.py` is recovered from
[PR 71](https://github.com/FZKML/fzkml/pull/71). It refuses overlapping costs on one worker,
repeated cost ids and quality without an authorized release. Per-role process costs are in
[ROUND-COST.md](../../docs/ROUND-COST.md). Time to certified quality is measured by the
matched-arm experiment for #106.

## Witness memory (#76)

`fzkml-scaling chain` proves `x[i+1] = x[i]^2 + w[i]` over `N` private words. The three
strategies hold the words in memory, regenerate them, or stream them from a checkpointed
file. All of them prove the same public statement.

| N | Peak RSS, MiB: memory / recompute / file | Proving, s: memory / recompute / file |
| ---: | --- | --- |
| 64 | 3.6 / 3.7 / 3.7 | 0.024 / 0.023 / 0.022 |
| 256 | 4.8 / 4.7 / 4.8 | 0.064 / 0.060 / 0.061 |
| 1,024 | 8.6 / 8.7 / 8.7 | 0.228 / 0.207 / 0.271 |
| 16,384 | 88.0 / 87.8 / 87.7 | 2.696 / 2.680 / 2.591 |

**Streaming the witness saves no useful memory here.** The words need 128 KiB at N = 16,384.
The proving key and the prover's own vectors need about 85 MiB and stay in memory in every
strategy. Lower peak memory needs a prover that streams its key and polynomials, which
arkworks 0.5 Groth16 does not offer.

A checkpoint helps recovery instead. A process killed at word 10,240 resumes at word 8,192
and proves the same statement, regenerating half the words. The runner also checks that a
changed byte, a truncated file and a checkpoint from another session are refused.

- **Preprocessing.** The setup runs once per N and is reported separately. At
  N = 16,384 it costs more than one proof.
- **Zero knowledge.** The proof hides the words. The witness file and the checkpoint hold
  secret values in the clear, and the checkpoint is checked for integrity but not
  authenticated. It covers evaluation only, so a kill during proving restarts the proof.

## Precision (#85)

One step of the [two-parameter refinement](../s02-refinement/README.md), proved at each
scale. The circuit output must equal the Python reference.

| Scale | Constraints per step | Error after 24 steps | Derived error bound | Objective gap |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 381 | 0.709 | 8.323 | 0.1810 |
| 2 | 415 | 0.709 | 4.161 | 0.1810 |
| 4 | 449 | 0.709 | 2.081 | 0.1810 |
| 8 | 483 | 0.709 | 1.040 | 0.1810 |
| 16 | 517 | 0.334 | 0.520 | 0.0563 |
| 32 | 551 | 0.115 | 0.260 | 0.0109 |

Each doubling of the scale costs 34 constraints. From 1 to 8 that buys nothing, because
every update still rounds to zero. From 1 to 32 the circuit grows by 45% and the error falls
by 84%. This holds for one tiny fixed problem and is not a rule for other models.

## Not measured

There was no GPU, network transfer, recursive proof or second physical machine. These
circuits are experiments without a registered relation or an independent review.
