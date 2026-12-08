# Bounded language adaptation, retrieval and transfer

This #91 and #92 experiment uses an original smoothed bigram model published
with the Apache-2.0 repository. Its checked-in 10×10 count weights regenerate
from six literal synthetic pretraining sequences with add-one smoothing.
The dataset is original synthetic Apache-2.0 material. The tokenizer is
`space-exact-v1` with ten fixed tokens and explicit rejection of unknown words.
The manifest and raw report pin the exact weights and fixture hashes.
The model is deliberately a CPU language reference with next-token scoring.

The frozen feature table supplies normalized next-token scores. A rank-one
context gate activates for solar, wind and hold. Three of four clients each
take one exact rational update at rate 1/2 for a ten-coordinate head, using
eight eligible training pairs in total. The coordinator aggregates by the
eligible pair count and clips and renormalizes the resulting scores. Complete
sequence strings are separated from the held-out set. Common transitions
recur by design. There are 20 held-out next-token targets.

| Diagnostic | Baseline | Adaptation or transfer |
| --- | ---: | ---: |
| Top-1 on held-out sequences | 10/20 | 13/20 |
| Mean Brier score on held-out sequences | 50227/66248 | 14957253/21199360 |
| Student Brier score on five held-out targets | 9/10 | 61409/86528 |
| Synthetic member minus matched control probability | 0 | 1/8 |

The student takes one averaging step from uniform toward each of two released
teacher distributions. It ranks two of three fixed preference pairs correctly.
The third preference fails and remains in the report. A synthetic token repeated
twice in one client's local corpus gains relative to a matched unseen control.
The probe measures score exposure for that fixture. It supplies no privacy
budget or bound on extraction.

The local retrieval reference filters by the trusted synthetic principal before
ranking with token-set Jaccard similarity. The response exposes an allowed
document ID to its requester. The reference denies the unknown principal and
unknown token, and the same query can retrieve an owned document while returning
nothing across owners. This fixture uses local trusted policy labels. A real
service needs authenticated identities, access control and an evaluation of
queries, returned IDs, document text, embeddings, timing and output observers.
The raw report declares which artifacts are visible. Public teacher targets
contain deliberately synthetic values only. No generated text or new
synthetic-data release pipeline is exercised.

The model, training, student, retrieval and observer checks execute as plain
Python operations. Their proof status is unproved and the native integration is
unsupported. The proof relations in #129 and #171 have different statements.
Witness construction, proof cost, certified latency, distributed privacy,
GPU experiments and broader model utility remain open. No manuscript inputs
are used.

```sh
python experiments/m5_s03_language/run.py
```

The [raw observation](observation-v1.json) retains exact scores, hashes, budgets
and local CPU and peak traced Python allocation.
