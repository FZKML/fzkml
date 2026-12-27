# Whole-domain check of the numeric contract (#26, #34)

The contract `fzknum-1.0.0` ([NUMERIC-CONTRACT.md](../specs/NUMERIC-CONTRACT.md)) has a finite
input domain. The specification, the Python oracle, the Rust host code and the constrained
circuit are therefore compared on all of it, where the shared vectors only sample it.

## Why two tables are enough

A batch has one weight, three clients and three counts. Each client's prediction, gradient and
update depend only on `(w, x, y)`. The output depends only on the three updates and the counts,
through one numerator and one divisor. So a batch result is fixed by:

| Table | Rows |
| --- | --- |
| Local update for every `(w, x, y)` | 65³ = 274,625 |
| Aggregate for every `(divisor, numerator)` that a valid batch reaches | 4,488 |

## What is compared

| Claim | How | Test |
| --- | --- | --- |
| Host equals oracle for every batch | SHA-256 of both tables, computed separately in Python and Rust | `numeric_whole_domain.rs::host_equals_the_oracle_on_every_local_update_and_aggregate` |
| The protected relation's `local_update` is the same function | compared for every `(w, x, y)` | same test |
| The circuit accepts the right result for every rounding a valid batch reaches | 4,809 batches in the real public-input circuit; together they perform all 3,035 local and 4,488 aggregate divisions. In every sixteenth batch of a thread, output ± 1 is refused | `numeric_whole_domain.rs::circuit_accepts_the_oracle_result_for_every_reachable_rounding` |
| The rounding constraints admit one result only | every numerator in the ledger, every divisor, every remainder, selector and gap, over the integers | `test_numeric_domain.py::test_rounding_constraints_admit_exactly_one_result` |
| Integer reasoning carries over to the field | interval derivation and no-wrap threshold | `test_m0_range_ledger.py`, and the range ledger of the contract |
| Float input is quantized as specified | every grid point, every tie and both neighbouring floats | `test_numeric_domain.py::test_quantization_at_every_grid_point_and_tie` |

The digests are in `specs/numeric-domain-v1.json`. Only the oracle writes that file:

```sh
python scripts/generate_numeric_domain_digests.py
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_numeric_domain.py -v
cargo test --release --locked -p fzkml-core --test numeric_whole_domain
```

A changed host rule fails the digest of the affected weight, which the message names.

## One result about the ledger

Local updates reach only [-34, 34]. The ledger states [-80, 80], which comes from treating the
weight and the rounded gradient as independent. The ledger is sufficient and stays as it is.
A narrower bound would change the circuit, and nothing needs it.

## Limits

- The circuit runs check that honest results satisfy the constraints. They are not proofs, and
  they do not search the full witness space.
- The uniqueness check restates the rounding constraints of `proof.rs` in Python. A reader has
  to confirm that the restatement matches the Rust source. Field values outside the integer
  ranges are excluded by the no-wrap argument, not by this test.
- The arithmetic inside the protected relation (`aggregation/crypto.rs`) uses the same `bound`
  and `rounded` gadgets but its own wiring. That wiring is tested on samples only.
- None of this is an independent review or evidence of cryptographic soundness (#36, #107).
