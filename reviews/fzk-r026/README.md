# Review packet: sensitivity of the released pilot-a1 function (FZK-R026, #54)

**Status: waiting for an independent reviewer.** Nobody has reviewed this derivation. The
people and sessions that wrote it cannot review it.

**Question for the reviewer:** is 200 the correct sensitivity of the weighted sum, and 34 that
of the model, for the function that the runtime releases?

**Not in question:** differential privacy. pilot-a1 adds no noise to its outputs, so a correct
sensitivity gives no privacy guarantee. Agreement between Rust and Python is test evidence. It
is not a proof of the bound.

## The claim

One client replaces its record (x, y). The parent w, the weights c and the other two records
stay the same.

| Output | Who sees it | Largest change |
| --- | --- | --- |
| Weighted sum S | coordinator and receipt holders | 200 |
| Model RNE(S, D) | everyone | 34 |
| Released or aborted | everyone | no number: a neighbour can turn a release into an abort |

RNE(n, d) is n/d rounded to the nearest integer, ties to even.

## Derivation without enumeration

A reviewer can check this part by hand. The code instead enumerates every input, so the two are
independent.

1. Without rounding, the update is u = w − (w·x²/16 − x·y)/64.
2. Take w = −a with a ≥ 0. Then u − w = (a·x²/16 + x·y)/64. For a fixed x, the extreme values
   of x·y are ±32|x|.
3. **Largest value:** |x| = 32 gives (64a + 1024)/64 = a + 16.
4. **Smallest value:** minimize a·t²/16 − 32t over t = |x| ≤ 32. If a ≤ 8, the minimum is at
   t = 32 and gives a − 16. If a > 8, it is at t = 256/a and gives −64/a.
5. **Width:** 32 if a ≤ 8, otherwise a + 16 + 64/a, which grows with a. The case w > 0 is
   symmetric: replace (w, y) by (−w, −y).
6. At a = 32 the width is 32 + 16 + 2 = 50. The extreme points are (−32, −32) and (−12, 32) or
   (−8, 32) for w = −32. No rounding step is inexact at (−32, −32) or (−8, 32).
7. The sum changes by at most c·50 ≤ 4·50 = **200**.
8. The model is RNE(S, D). A change of 200 with D = 6 is a change of 33⅓ before rounding, so at
   most **34** after it.

**Rounding.** The three RNE steps move u by at most 7/8 from step 1: the first by 1/2, times
|x|/16 ≤ 2, then the second by 1/2, both divided by 4, then the third by 1/2. That is
(1 + 1/2)/4 + 1/2. The width can therefore differ by at most 7/4. At a = 31 the closed form is
about 49.06, so rounding could in principle pass 50 there. Enumeration shows that it does not.
**This step rests on enumeration, not on the hand derivation.**

## Assumptions and where they are enforced

| Assumption | Enforced by | Kind of evidence |
| --- | --- | --- |
| x, y and w are in [−32, 32] | `bound` in the proof circuit, `aggregation/crypto.rs`; `local_update` refuses other inputs | test of the gadget at 33; test of the refusal |
| weights are in [1, 4] and public | `Context` validation and the pinned profile | tests |
| each accepted update equals `local_update(w, x, y)` | Groth16 relation | **assumes that the proof system and the circuit are sound**; not reviewed |
| one record per client and round | credential and ledger rules | tests; **the issuer is trusted** |
| all three clients contribute | `freeze` needs three contributions | tests |
| the decoded sum has no field wrap | `decode_sum` refuses E outside [0, 160D] | full table |

## What to check

1. Is the released function complete? Is there another output that depends on a private record?
   The observer list is in `specs/privacy/observer-runtime-pilot-a1-v2.md` once #419 is merged;
   until then see `specs/privacy/observer-views-pilot-a1-v1.json`.
2. Is replacing one record the right neighbour relation? Adding or removing a client is
   excluded because the roster and D are public.
3. Are steps 1 to 8 correct, including the rounding allowance?
4. Does `pilot_sensitivity.sensitivity` cover every case it claims? It uses that RNE is
   monotone; a test repeats selected cases without that shortcut.
5. Does the text avoid any claim that the assumptions do not support?

## Reproduce

Run these from a clean checkout. Record the commit, the tool versions and each exit code.

```bash
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_pilot_sensitivity tests.test_s02_sensitivity -v
```

```bash
cargo test --release --locked -p fzkml-core --test sensitivity_tables --test aggregate_decoding
```

```bash
cargo test --release --locked -p fzkml-core --lib -- decode_sum every_share_subset
```

### Last run by the authors

This run is not a review. It shows that the commands work on a recent `main`.

| Item | Value |
| --- | --- |
| Date and commit | 2026-12-23, `a45808feea5c709e2e37b47c97cde645e0b03143` |
| Tools | Python 3.11.14, uv 0.9.11, rustc 1.85.1, Linux x86-64 |
| First command | exit 0, 22 tests |
| Second command | exit 0, 4 tests: all tables, and complete rounds at the extreme records |
| Third command | exit 0, 3 tests: the full decoding table and every share subset |

The sensitivity code and tests did not change after commit `244bbae`.

## Record of the review

The reviewer fills this in and posts it on #54. Please leave no field out; write "none" where
that applies.

| Field | Value |
| --- | --- |
| Reviewer and affiliation | |
| Relation to the authors, conflicts of interest | |
| Commit reviewed | |
| Commands run and exit codes | |
| Answers to the five questions | |
| Findings, each with a severity | |
| Conclusion: accepted, accepted with changes, or not accepted | |
| Parts not reviewed | |
