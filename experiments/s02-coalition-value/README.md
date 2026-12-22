# One misreported coalition value

The baseline is the existing public synthetic additive game v(S)=|S|/3 from
PR #141's uniform-surrogate test. Its roster, original complete table and grand
coalition are treated as fixed and trusted. This fixture replaces only v(AB),
from 2/3 to 5/6. No manuscript inputs, real credentials or payouts are used.

For member i of an intermediate coalition S of size k, the misreport adds
δ whenever a random ordering has S as its first k players and i at position k.
There are (k−1)!(n−k)! such orderings. For an outsider i, δ is subtracted
when S is the first k players and i immediately follows. There are k!(n−k−1)!
such orderings. Divide both counts by n!. For S=AB and δ=1/6, the predictions
are +1/36, +1/36 and −1/18. Their sum is zero because the empty and grand
coalition values stay fixed. Verification of the arithmetic does not establish
that the reported utility is true. The wrong-label negative assumes the
receiver has a trusted declaration of which coalition the report belongs to.

```sh
PYTHONPATH=.:src python scripts/s02_coalition_value.py --output /tmp/s02-coalition-value.json
PYTHONPATH=.:src python -m unittest discover -s tests -p test_s02_coalition_value.py -v
```

The report contains both exact tables and both allocations. The controlled
counterexample shows that false intermediate inputs can redistribute even a
fixed total. Detecting misreporting requires independent utility provenance and
authorization. Observable exact allocations can reveal utility information.

The AB report raises a coalition's joint value, so it models A and B colluding:
each gains 1/36 and C loses 1/18. This fixture does not detect or prevent
collusion. Doing so needs credential and ownership semantics (#47), and
replicated identities are a separate limitation of exact Shapley values
(`valuation_examples` in `specifications/data_outcomes/reference.py`: one
entity split into two players moves from 1/2 to 2/3).
