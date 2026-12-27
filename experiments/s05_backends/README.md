# Proof systems on one relation, and one exact kernel change (#64, #65)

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
