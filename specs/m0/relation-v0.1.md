# Standalone local transition relation, version 0.1

Status: specified target for #13/#23; implementation belongs to #26/#28/#33.
The source is Chapter 40's worked-example prose and §43.1. Native equations in
that section are separately indexed as pending-source-review. The equations
below are an original explicit engineering definition, not a transcription or
verification of the omitted native equation objects.

For one two-feature example, let encoded input be `(X0,X1,Y)`, initial model
`(W0,W1)`, scale `S=16`, no bias, SGD rate 1, and no optimizer memory. Define
integer rounding `rnd16(v)=floor((v+8)/16)`, ties toward positive infinity,
including negative inputs. Compute:

```text
A = W0*X0 + W1*X1
Q = rnd16(A)
E = Q - Y
G0 = rnd16(E*X0); G1 = rnd16(E*X1)
W0_next = W0-G0; W1_next = W1-G1
delta = W_next-W
```

For each rescale, enforce `v+8=16*q+r` with integer `0<=r<16`.
This is the rounded analytical squared-loss gradient. It does not differentiate
the rounding operator. No sigmoid, floating point, minibatch reduction, clipping
branch or stochastic rounding is included. Reject if the exact encoded delta
has squared norm greater than `2*48^2`; this is an admission predicate, not a DP
sensitivity or robustness result. All bounds below are enforced for every
permitted witness, not inferred from a successful example.

Public instance: protocol/relation version, sid, round, client authorization,
policy digest, model version, key epoch, canonical parameter digest, input-model
commitment, dataset snapshot commitment, selected-record index and output-delta
commitment. Witness: the selected record, its authorized opening/membership
path, the model opening, intermediate integers and commitment coins. Enforce
that all commitment openings and selection checks refer to these same values.
The dataset selection rule is the lexicographically first training record in the
registered split for that client. M0 proves this single selected-record step;
it does not prove processing every record in the snapshot.

Range contract: `|Wj|,|Xj|,|Y|<=16`, `|A|<=512`, `|Q|<=32`,
`|E|<=48`, `|Gj|<=48`, `|W_next_j|<=64`, `|delta_j|<=48`.
Reject inputs outside the domain. For a future field circuit, each signed
integer must have one canonical bounded encoding. The absolute residual bounds
for the dot, rescale, residual, gradient-rescale and update equations are at
most 1024, 1047, 96, 1559 and 128 respectively. A prime larger than 1559
excludes nonzero modular aliases for these equalities under those bounds.
The additional norm equality needs its own residual/no-wrap ledger (including
the `2*48^2` bound); the five bounds alone do not cover that new predicate.
No production modulus or cryptographic security level is selected here.

An independent exact arithmetic implementation must first reproduce the
readable example `(X,Y,W)=((16,-8),4,(8,4))`, producing
`(A,Q,E,G,W_next)=(96,6,2,(2,-1),(6,5))`, and then test negative ties,
remainders -1 and 16, extreme permitted values and modular aliases. These
expected values are specification examples; no proof/backend run is asserted.
The integer contract, canonical serialization and complete circuit range ledger
must be approved before claiming implementation conformance.

## Arithmetic range check for the proposed relation

These bounds apply to the specified integer arithmetic once each witness range
is enforced. Represent each signed integer by its unique residue modulo `p`.
For the rescale, `r` is an unsigned four-bit integer. Optional explicit
products and squares below allow a ledger for either circuit layout.

| Equality residual | Additional witness interval | Absolute residual bound |
| --- | --- | ---: |
| `A - W0*X0 - W1*X1` | | 1024 |
| `A + 8 - 16*Q - r` | `r ∈ [0,15]` | 1047 |
| `E - Q + Y` | | 96 |
| `Hj - E*Xj` | `Hj ∈ [-768,768]` | 1536 |
| `Hj + 8 - 16*Gj - r` | `r ∈ [0,15]` | 1559 |
| `W_next_j - Wj + Gj` | | 128 |
| `delta_j - W_next_j + Wj` | | 128 |
| `square_j - delta_j²` | `square_j ∈ [0,2304]` | 2304 |
| `n - delta_0² - delta_1²` or `n - square_0 - square_1` | `n ∈ [0,4608]` | 4608 |
| `n + slack - 4608`, if used for the norm cap | `slack ∈ [0,4608]` | 4608 |

For a range `[L,U]`, an unsigned range proof can use two Boolean bit strings
encoding `low` and `high`, each of width `ceil(log2(U-L+1))`, with
`low + high = U-L` and `value = L + low`. The greatest width here is 13.
The sum of the decoded strings is at most `2*(2^13-1) = 16382`, so the
absolute residual of the sum equality is at most 16382. When the sum equality
holds over the integers, `L + low` is in the intended interval and fixes the
value's unique field encoding. Interpreting a residue in that interval is
unambiguous because each interval is narrower than `p`.

Thus any prime `p > 16382` suffices for this layout's arithmetic equalities.
An integer residual divisible by `p` with magnitude less than `p` is zero.
This threshold is a sufficient inequality for the listed equations and bit
checks, independent of the modulus or security parameter of any chosen proof
system. Membership, commitments, serialization and the circuit that would
implement this layout require their own definitions and review.

The only divisor in this local relation is the fixed positive `16`. Any other
scale, noninteger input, input outside `[-16,16]` or remainder outside `[0,15]`
is outside the relation. Arithmetic uses exact integers with no clipping or
saturation. The norm check is an admission bound. Roster denominators belong
to a separate aggregation relation.

## Worked example and Exercise D.3 remainder check

The pinned MS20261124 source transcription is `chapter40-worked-step` in
[`source-inputs-v1.json`](../../specifications/source-inputs-v1.json). The
known-answer inputs and positive trace come from this entry. The alternative
quotient/remainder pairs below are derived test cases implementing Exercise
D.3's requested change to one remainder.

For `A=96`, the shifted value is `104`. The unique admissible pair is `(6,8)`.
Pairs `(7,-8)` and `(5,24)` both satisfy the equality, but violate the remainder
interval. With only that interval omitted at prediction, the resulting model
can be `(5,5)` or `(7,4)` instead of `(6,5)`. At the interval's own edges,
`(v,q,r)=(7,0,15)` and `(8,1,0)` pass, and `(7,1,-1)` and `(8,0,16)` fail.

Run from the repository root with a standard Python interpreter:

```sh
python3 - <<'PY'
import json
from fractions import Fraction
from math import floor
from pathlib import Path

source = json.loads(Path('specifications/source-inputs-v1.json').read_text())
vector = next(v for v in source['vectors'] if v['id'] == 'chapter40-worked-step')
fixture = vector['input']
assert fixture['scale'] == 16 and fixture['features'] == 2
assert fixture['selected_records'] == 1 and fixture['learning_rate'] == 1
assert fixture['bias'] is False
assert vector['rounding'] == 'nearest-ties-toward-positive-infinity'

def rounded(n):
    return floor(Fraction(n, 16) + Fraction(1, 2))

def check_input(values):
    return all(type(z) is int and -16 <= z <= 16 for z in values)

def remainder_ok(n, q, r):
    return 0 <= r < 16 and n + 8 == 16 * q + r

def downstream(x, y, w, q):
    e = q - y
    g = [rounded(e * xi) for xi in x]
    return e, g, [wi - gi for wi, gi in zip(w, g)]

x, y, w = fixture['X'], fixture['Y'], fixture['W']
assert check_input([*x, y, *w])
a = sum(wi * xi for wi, xi in zip(w, x))
q = rounded(a)
e, g, next_w = downstream(x, y, w, q)
trace = dict(A=a, Q=q, E=e, G=g, W_next=next_w)
assert trace == vector['expected_trace']
assert remainder_ok(a, q, 8)
assert a + 8 == 16 * 7 - 8 == 16 * 5 + 24
assert not remainder_ok(a, 7, -8) and not remainder_ok(a, 5, 24)
assert downstream(x, y, w, 7)[2] == [5, 5]
assert downstream(x, y, w, 5)[2] == [7, 4]
assert remainder_ok(7, 0, 15) and remainder_ok(8, 1, 0)
assert not remainder_ok(7, 1, -1) and not remainder_ok(8, 0, 16)
assert [rounded(n) for n in (-24, -8, 8, 24)] == [-1, 0, 1, 2]
assert [round(Fraction(n, 16)) for n in (-24, -8, 8, 24)] == [-2, 0, 0, 2]
for n in range(-768, 769):
    q = rounded(n)
    assert remainder_ok(n, q, n + 8 - 16 * q)

assert check_input([-16, 16])
assert all(not check_input([z]) for z in (-17, 17, 1.0, float('nan'), float('inf')))
e, g, next_w = downstream([16, 16], -16, [16, 16], rounded(512))
assert (e, g, next_w) == (48, [48, 48], [-32, -32])
assert sum((wi - 16)**2 for wi in next_w) == 4608
alias_residual = 1 + 8 - 16 * (-1) - 8
assert alias_residual == 17 and alias_residual % 17 == 0
assert not remainder_ok(1, -1, 8)
print(trace)
print('rejected remainder -8/24 and -1/16; checked 1537 rescale numerators')
print('signed ties, input bounds, norm endpoint 4608 and small-field alias checked')
PY
```

This example uses the two-feature rate-1 relation. The deployed bounded
`fzknum-1.0.0` reference and circuit use one feature, rate `1/4` and nearest
ties-to-even. Their comparison evidence is recorded separately in the
[language implementation](../../docs/LANGUAGE-IMPLEMENTATION.md).
