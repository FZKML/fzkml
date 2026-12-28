# What proof, protection and output noise each cost (#119, #106)

This extends the [matched arms](../s05_matched_arms/README.md) with an output-noise arm on the same
ten seeds, records, start, local step, rounds and held-out rows. The
[plan](plan-v1.json) was committed before the first run, with failure expected at three clients.

**No private system was run.** The noise is a transparent reference. In the runtime, five roles
still see the clean sum, so it gives them no privacy.

```bash
uv run --locked python experiments/s05_noise_arm/run.py --output RUN.json
```

`--check` recomputes the retained analysis. The model is one integer, so the law of every round
is computed. There is no sampling error.

## Noise

Share of the ten seeds expected to meet the useful quality after round 6. Without noise it is 0.70.

| Privacy loss per round, at most | Total, at most | 3 clients | 12 | 48 | 192 |
| --- | --- | --- | --- | --- | --- |
| 1 | 6 | 0.05 | 0.14 | 0.39 | 0.53 |
| 4 | 24 | 0.14 | 0.38 | 0.53 | 0.65 |
| 16 | 96 | 0.37 | 0.51 | 0.64 | 0.70 |

- With three clients, noise destroys usefulness at every cap tested. This includes a total of 96,
  which is too large to mean much as a guarantee.
- More clients recover it. Each copy repeats the same three records, so this is the effect of
  client count alone and says nothing about more varied data. Real clients would differ.
- "Useful in any round" is much higher (0.25 to 0.90). It should not be read as success: nobody
  could tell which round was the useful one without held-out data.
- Seeds differ widely. At 192 clients and a cap of 1, they range from 0.001 to 0.93.

## Proof and protection

Seconds per round, from the 60 recorded rounds of the matched arms. Roles ran in turn.

| Layer | Median | Range |
| --- | --- | --- |
| Prove and seal, three clients | 1.70 | 1.40 to 2.50 |
| Receive, verify and admit | 0.052 | 0.043 to 0.074 |
| Reserve and release | 0.010 | 0.007 to 0.016 |

Proving accounts for about 96% of these steps. It costs no quality: the proved arm releases the
same model as plain federation in every round. Noise is the reverse: a draw takes under a
millisecond in Python, and its cost is quality.

## Limits

- Proof verification is not separated from receiving, nor sealing from proving. Protection without
  a proof cannot be timed, because recipients refuse such a contribution.
- The runtime supports three clients. The larger cohorts exist only in this calculation.
- One integer weight and four held-out rows. Nothing here transfers to larger models.
- The caps are the mechanism's illustrative points, not a recommendation.
