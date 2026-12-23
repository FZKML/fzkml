# One inference, three ways to run it (#82)

A linear model scores one record: `3a - 2b + 5c + d + 7`, with every input between -16 and 16.
Each arm returns the same exact integer. The record is original synthetic data.

```sh
uv run --locked python experiments/s05_protected_inference/run.py --output /tmp/protected.json
```

- **Paillier** encrypts the record under the client's 2048-bit key. A helper that holds the
  weights computes on the ciphertexts. The code is recovered from the unmerged
  [PR 162](https://github.com/FZKML/fzkml/pull/162).
- **Secret sharing** splits the record between three worker processes. Each computes its share
  of the score alone. This works without messages between workers only because the weights are
  public to them and the model is linear.
- **Attested execution** was not run. There is no enclave hardware, quote verifier or trust
  root here.

## Who can see and do what

| | Paillier | Secret sharing | Attested execution, if available |
| --- | --- | --- | --- |
| Keys | The client holds the only secret key | None | Enclave keys, rooted in the hardware vendor |
| Who can open the score | The client | The client, with all three output shares | Whoever the enclave releases it to |
| Who sees the record | The client | The client. Any two workers together learn nothing. All three learn everything | The enclave, in the clear |
| Who sees the weights | The helper. Five well-chosen queries would reveal them to the client | Every worker | The enclave |
| Collusion that breaks privacy | None between client and helper to protect the record, because the client owns it | All three workers | The vendor, or a break of the enclave |
| Authorized output | The exact score | The exact score | The exact score |
| Wrong result noticed | **No** | **No** | Only through a separate check of what code ran |
| One party missing | No score | No score | No score |
| Rests on | Hardness of factoring large numbers, so not post-quantum | Private, authenticated channels, which this run does not provide | The vendor and the hardware |

None of these is a zero-knowledge proof. Neither arm that ran proves the score was computed
correctly. The run shows it: a ciphertext shifted by the helper decrypts to the score plus
one, and so does a shifted worker reply. Both are accepted.

## Cost

Medians over 15 inferences (3 records, 5 repetitions) on 4 CPUs:

| | Paillier | Secret sharing |
| --- | ---: | ---: |
| One-time key generation | 1.00 s | none |
| Protect the record | 390 ms | 0.03 ms |
| Compute | 102 ms | 0.03 ms, slowest worker |
| Send and receive | not measured, one process | 0.34 ms on one host, compute included |
| Recover the score | 99 ms | 0.01 ms |
| Payload | 2,560 bytes | 120 bytes |
| Message steps | 2, one each way | 2, one each way |
| Precision | Exact integers | Exact integers |

The shares arm is far faster, but it needs three workers that do not all collude, where
Paillier needs one helper. That is a different trust assumption, so the times are not a
ranking. Both use unreviewed Python. The Paillier arithmetic is not constant time.

A non-linear model would need multiplications between secrets, which brings extra rounds and
preprocessing to the shares arm and is impossible for Paillier alone. That is not measured.

An earlier comparison in PR 162 used one multiplication and a three-party joint proof. It
states that its joint proof of a supplied witness is not the same thing as a secure
evaluation, which is why this one evaluates the function directly.
