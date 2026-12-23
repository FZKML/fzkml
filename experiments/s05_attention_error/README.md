# Fixed-point error of one attention head (#85)

How far can rounding move the output of one small attention head, and how should a bit budget
be split? This is a transparent reference calculation on original synthetic data. It is not a
circuit, and no proof was made.

```sh
uv run --locked python experiments/s05_attention_error/run.py
```

One query of width 4 attends to 4 tokens with 2 output classes. Scores are divided by 2, the
square root of the width. Inputs, scores, weights and outputs are rounded to nearest, ties to
even. The exact side uses rationals, with 50-digit exponentials.

## The bound

Let `s` be the scale of the data, `t` the scale of the weights and `h = 1/(2s)`. Assume every
entry of the query, keys and values lies in [-1, 1].

1. Rounding both factors moves each product by at most `2h`. Four products, halved, move a
   score by `4h`. Rounding the score adds `h`, giving `5h`.
2. If every score moves by at most `d`, the softmax weights move by at most `d` in total
   absolute value. Rounding four weights adds `2/t`.
3. Values have size at most 1, so the output moves by that much, plus `h` for rounding the
   values and `h` for rounding the output.

The output error is therefore at most **`7/(2s) + 2/t`**.

## Results

200 random heads, with both scales equal:

| Scale | Bound | Largest error seen | Class proven unchanged | Class seen unchanged | Bits to range-check |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 0.688 | 0.172 | 0 | 190 | 156 |
| 32 | 0.172 | 0.043 | 82 | 198 | 220 |
| 128 | 0.043 | 0.012 | 170 | 200 | 284 |
| 1024 | 0.0054 | 0.0017 | 196 | 200 | 380 |
| 4096 | 0.0013 | 0.0003 | 198 | 200 | 444 |

- **Proven and seen are different counts.** A class is proven unchanged only when its margin
  is more than twice the bound. At scale 128 no class changed, yet only 170 of 200 are proven.
- **Precision allocation.** For an error of at most 1/32, scale 128 for data with 1024 for
  weights needs 296 bits. The cheapest single scale, 256, needs 316. The search covers every
  pair of powers of two from 8 to 4096.
- **Overflow.** The largest integer at scale 4096 is 2^26, far inside signed 64-bit range.
- **Outside the assumption.** With entries up to 8 instead of 1, the error at scale 64 reaches
  0.103 against a bound of 0.086. The bound does not cover such inputs.

Bits to range-check stand in for constraint cost. Measured constraint counts for the training
step at scales 1 to 32 are in the separate scaling experiment for the same issue. Error growth
over many training steps, and the optimizer counterexamples, are in
[`s02-refinement`](../s02-refinement/README.md).
