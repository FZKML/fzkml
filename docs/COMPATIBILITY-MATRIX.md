# Protocol compatibility matrix

`specs/compatibility-matrix-v1.json` lists which protocol versions and identities work
together on `main`, and the rejection code for each combination that does not. It is a test
record. It activates and approves nothing, and passing it is not a security review.

## What is supported

One family: Context v2 with State v2, relation `215c455b…`, profile `66be16a2…`, model
`pilot-a1-scalar` version 1, optimizer `sgd-rne-v1`, `fzkml-receipt-v1`. Inside it, two
epochs vary **independently**:

| | first authority key | second authority key, after a signed hand-over |
| --- | --- | --- |
| proof-parameter epoch 3 | accepted | accepted |
| proof-parameter epoch 4 | accepted | accepted |

Each cell is a genuine signed receipt with three genuine proofs
(`specs/vectors/receipts-v2/`). Each of the 12 contributions is also accepted by the
contribution verifier. `key_epoch` counts Groth16 parameter sets. An authority hand-over
does not change it, and new parameters do not change the authority key.

## How combinations are covered

| Test | Cases |
| --- | --- |
| Full product of Context version, State version, profile, relation and key epoch | 1,800; 5 pass (v2 everywhere, epoch 3 or higher), the rest give the first code in `context_order` |
| Every key against every relation and epoch | 63; each of three keys resolves for its own pair only; also unknown and revoked keys |
| One changed context field, at four boundaries | `context_rows` |
| One changed envelope, receipt or anchor field | `envelope_rows`, `receipt_rows`, `anchor_rows` |
| Repeated fields and trailing bytes | in the test, since JSON values cannot hold them |

The other fields (model, optimizer, initialization, credential, recipient, receipt version,
encoding) are changed one at a time from genuine evidence, not in every combination.

The four boundaries are the decoded context, the profile gate for a round file, the
contribution verifier and the receipt verifier. `accept` at an early boundary means that it
cannot see the change. For example, a context naming another issuer is well formed; the
contribution verifier refuses it with `envelope-context-mismatch`, and the receipt verifier
with `untrusted-issuer`. No row is accepted by either verifier.

Key epoch 5 or higher is a valid number in a context, but no key is registered for it, so
nothing can be verified under it.

## Historical relation v1

v1 evidence (key epochs 1 and 2) stays valid **only** with the v1 profile and a v1 build.
`specs/vectors/historical-v1/` holds genuine v1 evidence. This build refuses it as it
stands, with either profile, and when relabelled:

| v1 item presented as v2 | Result |
| --- | --- |
| proof and contribution in a v2 envelope | `envelope-context-mismatch` |
| the same, with its context ID changed too | `authentication-failed` |
| key named by a v2 envelope | `key-epoch-mismatch` |
| key file with a forged v2 header, and the old proof for a v2 context | the proof does not verify: the context is a public input |

The other direction needs the old build:

```sh
uv run --locked python scripts/check_historical_verifier.py
```

It builds both verifiers and gives each the evidence of both relations. On 2026-12-23 all 26
verdicts were as expected: 11 accepted, each by the build of its own relation, and 15
refused. It takes about three minutes and needs the Git history, so no required lane runs it.

**Correction needed in the registry.** `specifications/protocol-v1.json` says to verify v1
evidence with the build at `cb35906`. That commit pins the same relation file, but it has no
`fzkml-verify` binary and no key-file, envelope or receipt format, so it cannot read this
evidence. `9449a75`, the last commit before Context/State v2, can. The registry's digest is
pinned in several approved or proposed records, so this change is left to the maintainer.

The v1 receipts were written on 2026-12-23 by the unchanged library of `9449a75`, because no
signed v1 receipt had been kept. The v1 envelope, round and keys are copies of the files
committed then.

## Version 3

The candidate for #193 is not active. Version 3 contexts and states, and the fields it would
add, are refused here. If it is approved, it needs a new relation ID, new key epochs, a new
column in this matrix, and its own frozen evidence.

## Run it

```sh
cargo test --locked -p fzkml-core --test compatibility_matrix
```

To add a row, write the expected code from the specification first, then run the test.
