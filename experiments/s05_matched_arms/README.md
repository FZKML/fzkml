# Matched local, federated and protected arms (#119, #106)

The CI-24 outcome workload, run through three arms on the same records:

- **L** trains on client 1's record only.
- **F** averages three clients' local steps in the clear.
- **Z** does the same computation through the existing protected aggregation. Each
  contribution carries a genuine Groth16 proof, three recipients hold shares, and two of
  them release the sum. Each release is the next round's parent in one ledger.

The fourth preregistered arm, **P** (protected without proofs), cannot run: recipients and
the ledger refuse a contribution without a valid proof.

`fzkml-matched-arms` only calls the public aggregation API. No relation, protocol or
ledger code changes.

## Reproduce

```sh
cargo build --release --locked -p fzkml-core --bin fzkml-matched-arms
uv run --locked python experiments/s05_matched_arms/run.py --quick
uv run --locked python experiments/s05_matched_arms/run.py --output RUN.json
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_s05_matched_arms.py -v
```

`--quick` runs two seeds for two rounds. The runner recomputes every model in Python and
fails if one protected round differs. The unit tests check the retained run and its
mutations but generate no proof.

## Plan

[plan-v1.json](plan-v1.json) fixes ten seeds, six rounds, the quality bound, the censoring
rule and two controls. It was committed and pushed in `c5dd57c`, before the planned run.
The bound and the round budget were chosen after looking at the plain arithmetic of the
CI-24 seeds 17, 23 and 41, which are not in this plan. Seeds 0 and 1 had also been run for
two rounds with `--quick`. The run therefore measures cost and equality. It is not a blind
test of learning quality.

## Result

[observed-v1.json](observed-v1.json), one run from a clean checkout:

| | L | F | Z |
| --- | ---: | ---: | ---: |
| Seeds that reach the useful quality within six rounds | 5 of 10 | 9 of 10 | 9 of 10 |

- **Equality.** Z equals F in all 60 rounds.
- **Time to certified useful quality.** Median 6.76 s over the nine seeds that reach it
  (5.36 to 10.76 s). Seed 2 never does and is censored at 12.82 s, so the median describes
  only the seeds that succeeded.
- **Proving.** Median 0.55 s per proof over 180 proofs (0.46 to 0.87 s). Key setup took
  0.63 s once and is not in the times above.
- **Traffic.** About 207 KB of logical application messages per six-round seed.
- **More rounds can hurt a group.** For seed 5, group B's error falls to 0 by round six
  while group A's rises to 16. The bound was met at round three and then lost.
- **A harmful label still proves.** With client 3's label at 32, every proof is valid. After
  two rounds the errors are 12 and 28 for groups A and B, against 0 and 16 without it.
- **A missing client stops the round.** The attempt ends as `accepted-set-incomplete`. The
  first release stays valid and 1.13 s of work is lost.

## Limits

One process on one shared 4-CPU host plays every role in turn, so times are sequential.
There are three simulated clients and no independent physical participant. No network,
parallel, energy or heterogeneous-hardware time was measured. The records are synthetic
integers, and each client reuses its single record every round. The release discloses the
exact weighted sum, and there is no differential privacy. `approved` is false.
