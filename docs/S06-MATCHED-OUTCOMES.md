# CI-24 model outcome interface

The exact subgroup evaluator reproduces the synthetic holdout rule from
[#150](https://github.com/FZKML/fzkml/pull/150) at `49fdbf4ec8fb55d18058d9bdeafd70ea1d40b9b6`.
It returns integer group counts and absolute-error sums for a supplied
integer weight. It binds them to ordered held-out IDs, group labels, features,
targets and the fixed scale-16, nearest-even evaluation rule. Test weights 2
and −2 give A/B error sums 4/20 and 12/28 with denominators 2/2. A missing
denominator or duplicate row rejects instead of reporting error zero.

```sh
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_s06_matched_outcomes.py -v
```

S04's shared gate should evaluate each completed, authenticated model output
against the expected held-out digest and compare the recomputed group sums and
counts. A report with a correct digest and fabricated nonnegative sum must
fail. Admit a pair only when the population and split digests, prescribed
seed and normalized training/attempt budget match exactly. Preserve failed,
incomplete and unsupported arms before pairing. A missing pair is
inconclusive because the survivor subset can change a subgroup estimate.
Keep signed model/output provenance with the producer and shared result
schemas with S08. Use the selected #148 cell's existing mismatch and
interruption negatives as separate integration evidence.
