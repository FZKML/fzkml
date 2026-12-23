# Proof systems, exact kernels, joint proving and recursion on small relations (#64, #65, #78, #81)

An isolated crate with its own lock. It is not a workspace member, and no project crate,
wheel, image or release depends on it. It adds 35 crates that the project does not
otherwise use, among them GM17 and Marlin at arkworks 0.3, which is old and unaudited. The
lock is inventoried in
[`compliance/experiment-dependencies.json`](../../compliance/experiment-dependencies.json),
and the governance check compares the two. CI does not build the crate.

```sh
cd experiments/s05_backends
cargo build --release --locked --features parallel
cp target/release/fzkml-backend-bakeoff /tmp/bakeoff-parallel
cargo build --release --locked
cp target/release/fzkml-backend-bakeoff /tmp/bakeoff-serial
cd ../..
uv run --locked python experiments/s05_backends/run.py \
  --serial /tmp/bakeoff-serial --parallel /tmp/bakeoff-parallel --output RUN.json
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_s05_backends.py -v
```

[observed-v1.json](observed-v1.json) holds three repetitions of every case from a clean
checkout of `a4788bf`, on a shared 4-CPU Intel Xeon at 2.1 GHz. Values below are medians.
All setups are local and seeded, which is unsafe outside an experiment.

## Same relation, three proof systems (#64)

Every backend loads the same explicit R1CS rows and assignment for `x[1] = w[0]`,
`x[i+1] = x[i]^2 + w[i]`, `x[N] = y` over BN254 Fr. The digest of those rows and `y` must
match across backends. Each backend also has to reject a wrong `y` and a proof made from a
changed word. Sizes are two below a power of two, so none is rounded up to a larger domain.

N = 4,094, one thread:

| System | Setup, s | Prove, s | Verify, ms | Proof, bytes | Key, bytes | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Groth16, arkworks 0.5 (project) | 0.468 | 0.377 | 1.5 | 128 | 296 | 16.6 |
| Groth16, arkworks 0.3 | 0.529 | 0.451 | 1.8 | 128 | 296 | 15.9 |
| GM17, arkworks 0.3 | 0.651 | 0.546 | 3.1 | 128 | 328 | 19.6 |
| Marlin, arkworks 0.3 | 0.734 universal + 1.386 index | 2.568 | 4.9 | 743 | 693 | 47.8 |

Witness construction is part of proving in every row. Compare proof systems within
arkworks 0.3. The two Groth16 rows show what the library version alone changes.

The systems do not give the same assurance:

| System | Setup | Assurance |
| --- | --- | --- |
| Groth16 | Secret randomness per circuit | Knowledge soundness and zero knowledge. Proofs can be re-randomized |
| GM17 | Secret randomness per circuit | Adds simulation extractability, so a proof cannot be altered into another |
| Marlin | One universal secret setup, then a public index per circuit | Knowledge soundness and zero knowledge in the random-oracle model |

**Selection.** Groth16 at arkworks 0.5 stays the best fit for the project's fixed small
circuits: it is lowest on time and proof size here. It needs a new trusted setup whenever
the circuit changes. Marlin would remove that, at 5.7 times the proving time and 3 times the
memory of Groth16 on the same library version. GM17 costs 1.2 times the proving time.

Integration cost: GM17 and Marlin have no arkworks 0.5 release, so the project's circuits
would have to be ported back to 0.3. Not compared: full training, recursion and attested
execution. They are different assurances and have no admitted backend or hardware here.

## Exact parallel kernels (#65)

Setup, proving and verification take 98% of a protected round, so the change is to the
multi-scalar multiplication and FFT kernels behind them. The `parallel` feature turns on
arkworks' own rayon versions. The serial build stays the reference.

With the same seed, both builds must give **byte-identical proving keys and proofs**. They
do, at N = 16,382:

| | Serial | Parallel, 4 CPUs | Change |
| --- | ---: | ---: | ---: |
| Setup, s | 2.051 | 0.637 | 3.2 times faster |
| Prove, s | 1.404 | 0.488 | 2.9 times faster |
| CPU, s | 4.86 | 5.32 | 9% more |
| Peak RSS, MiB | 51.3 | 58.8 | 15% more |

End to end, the project's unmodified three-client round falls from 2.12 s to 1.03 s, or
2.05 times faster. Amdahl's law predicts 2.05 from the phase times. Messages stay at about
35 KB, and nothing about the relation, numbers or privacy changes.

The project does not enable the feature. That would add rayon to the main lock, which needs
its own dependency review. On a machine where several clients prove at once the gain would
shrink, because they would share the same cores.

No GPU was available, so no accelerator path was run.

## Joint proving from a shared witness (#81)

Three processes hold replicated shares of the witness and jointly make one ordinary Groth16
proof of the same relation. No party holds the witness. `src/bin/collaborative.rs` is a small
construction written for this comparison. It has not been reviewed.

```sh
uv run --locked python experiments/s05_backends/collaborative.py --output /tmp/collaborative.json
```

**What each role sees**

| Role | View |
| --- | --- |
| Dealer | The whole public synthetic witness. It also runs the trusted setup |
| One party | Two of three additive components of every private value, two of three seeds, the opened proof |
| Two parties together | The whole witness |
| Verifier | The proof, `y` and the verifying key |

Privacy holds against **one passive corrupt party**, given private, authenticated channels.
The run uses plain TCP on one host, so it provides neither. A party that deviates can make the
proof fail, and this design cannot say which party it was.

**What binds the result.** Groth16 has no sumcheck, so there is no reduction whose last
evaluation still needs authenticating. The equivalent last step is the pairing check of the
opened proof against `y` and the key. Every party runs it. A share changed at any party, or a
wrong `y`, fails it. A sumcheck-based system would also have to open its final evaluation
against an authenticated commitment. That is not implemented here.

**Cost.** Medians of three runs on 4 CPUs. Joint time is the slowest party's:

| N | Added delay per round | Single prover, s | Joint, s | Ratio | Peak per party, MiB | Dealer sends |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,022 | 0 | 0.106 | 0.223 | 2.1 | 6.0 | 0.39 MB |
| 4,094 | 0 | 0.337 | 0.560 | 1.7 | 13.9 | 1.57 MB |
| 16,382 | 0 | 1.252 | 2.237 | 1.8 | 45.6 | 6.29 MB |
| 1,022 | 10 ms | 0.107 | 0.194 | 1.8 | 6.0 | 0.39 MB |
| 1,022 | 50 ms | 0.118 | 0.211 | 1.8 | 6.0 | 0.39 MB |

There are two rounds, one to agree seeds and one to open the proof. The parties exchange 864
payload bytes in total at every size. Seed agreement takes about 1 ms plus the added delay.
Setup (0.14, 0.42 and 1.83 s) and dealing the shares come on top. At N = 1,022 the runs vary
by more than the 10 ms delay adds, so that ratio does not show a delay effect.

Joint proving hides the witness from each prover. It does not make proving faster: every party
does close to twice the single prover's work. The delay is a sleep before each receive, not a
real network, and no bandwidth limit was tested. These ratios do not carry over to another
protocol or network.

A corrupted share gives a proof that every party rejects. A missing party stops the run with
no proof. Both are kept in `collaborative-observed-v1.json`.

## One proof that checks other proofs (#78)

`src/bin/recursion.rs` builds a real two-layer certificate. Each leaf is a Groth16 proof over
BLS12-377 of one private step in a running sum. The root is a Groth16 proof over BW6-761 whose
circuit runs the leaf verifier on every leaf and joins their states.

```sh
uv run --locked python experiments/s05_backends/recursion.py --output /tmp/recursion.json
```

A leaf proves: the state after equals the state before plus a private value below 128, and the
public digest commits to that value, its slot and the context. The root's public values are the
context, the first and last states, and one digest per leaf in slot order. The leaf verifying
key and the slot numbers are constants of the root circuit.

**What is refused**

| Change | Refused by |
| --- | --- |
| Disconnected states, a duplicate leaf, a wrong sum, a wrong digest, mixed contexts | The root circuit has no valid witness |
| A leaf proof under another verifying key, or an altered leaf proof | The root circuit has no valid witness |
| A wrong final state for a finished root proof | The pairing check |
| A leaf whose data object nobody holds, or digests in another order | The outside verifier, before the pairing check |

Data availability cannot be proved by the root. The verifier has to hold or fetch the object
behind each digest, so that check stays outside the circuit.

**Cost.** Medians of two runs with the parallel kernels on 4 CPUs:

| | 2 leaves | 4 leaves |
| --- | ---: | ---: |
| Leaf constraints, each | 554 | 554 |
| Root constraints | 78,261 | 153,499 |
| Setup: leaf circuit, once | 0.07 s | 0.08 s |
| Setup: root circuit | 15.7 s | 34.0 s |
| Prove all leaves | 0.14 s | 0.28 s |
| **Finalize: prove the root** | **16.7 s** | **30.0 s** |
| Verify: root / every leaf directly | 29 ms / 6 ms | 30 ms / 13 ms |
| Proof bytes: root / all leaves | 288 / 384 | 288 / 768 |
| Peak memory | 0.9 GiB | 1.8 GiB |

The short root proof is not free. It costs over 100 times more proving than the leaves
themselves, and the cost grows with the number of leaves. For these sizes, checking every leaf
directly is faster too. Extending both lines, the root would verify faster from about ten
leaves. That is an extrapolation and was not run. The public values still grow by one digest
per leaf.

**Zero knowledge.** Every proof uses fresh blinders. The leaf proofs and middle states are
private witnesses of the root, so they stay hidden if Groth16 is zero knowledge over BW6-761
and its setup was honest. The first and last states and the digests are public. A digest hides
its value only through its random blind. If the leaf proofs are also published, then
the middle states are public as well. Soundness of the tree needs both setups to be honest and
Groth16 to be knowledge sound at both layers.

This is one fixed tree shape. It is not incremental: a new round needs a new root proof, and
another number of leaves needs a new root setup. The leaf relation is a small example and not
the project's own protocol relation, which is over BN254 and has no matching outer curve here.

The retained runs used `ark-crypto-primitives` 0.5.0. The lock has since followed the project to
0.5.1. Every Rust test here passes on it, and the timings were not repeated.
