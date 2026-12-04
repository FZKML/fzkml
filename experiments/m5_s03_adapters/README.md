# Federated adapter update comparison

This CPU fixture addresses #87, #88 and #89. Five synthetic clients fit a single
update to a two-output, three-input frozen linear layer. Each client has three
one-hot training rows. Four separately constructed held-out feature vectors
measure mean squared error per output. The dense learner fits six entries. The
fixed-factor learner directly fits two coefficients over the shared public
rank-one factor `[1,0,0]`. Both start at the same frozen model, use a zero
correction, and take one exact mean-gradient step with learning rate 3 on half
squared error. Every training forward pass executes the six frozen multiplications.
The heterogeneous experiment admits all five updates to row 0 and three to row
1. Public weights are [1,2,1,2,1], and the accepted weight masses are 7 and 3.

The contaminated arm replaces one client's local labels. Every submitted
update still meets the norm-8 acceptance bound. Compare the eligibility-weighted
mean with an unweighted coordinate median taken over the eligible values of
each coordinate. The coordinator in this fixture sees all cleartext messages.
An opaque sum cannot implement that median, and the median provides neither
confidentiality nor a DP guarantee. The fixed mask and synthetic state tags
are declared policy inputs. Authentic eligibility and persistent state lineage
would require a deployed protocol.

| Represented update | Uplink bytes | Clean mean MSE | Clean median MSE | Contaminated mean MSE | Contaminated median MSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense 2×3 | 65 | 1/3136 | 0 | 611/896 | 0 |
| Fixed rank one | 25 | 1975/3136 | 5/8 | 6845/6272 | 5/8 |
| Heterogeneous rank one | 21 | 17795/28224 | 81/128 | 125605/56448 | 81/128 |

The baseline frozen model's MSE is 21/8. The smaller payload loses task utility
where the fixed factor excludes true coordinates. Eligible sparsity worsens
the contaminated mean in this fixture. The median resists the one tested label
change. It does not establish adversarial robustness for other attacks or
cohorts. Each encoded payload uses one byte for a mask and two little-endian
bytes per coefficient, ties-to-even at quantum 1/8. The reference decodes all
payloads and retains their exact bytes and error relative to unquantized
aggregation. The byte counts exclude packet headers, policy metadata, proofs,
keys and server messages. Peak traced Python allocation excludes native heap,
and CPU time measures this reference process.

[PR #171](https://github.com/FZKML/fzkml/pull/171) measured a separate native
two-client, rank-one proof. [PR #129](https://github.com/FZKML/fzkml/pull/129)
measured a separate five-vector clipped coordinate-median proof. This run
invokes neither proof backend. Its wider adapter shape, masking and comparison
require an appropriately bound statement, transport and independent review.
The common-factor weighted aggregate and eligible masked result are checked
against the existing exact references from #127. No manuscript inputs are used.

From the repository root, run:

```sh
PYTHONPATH=src python experiments/m5_s03_adapters/run.py
```

The retained [raw observation](observation-v1.json) records the clean calculation
commit and actual CPU and memory measurements. Timing and allocations vary.
