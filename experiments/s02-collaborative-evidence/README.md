# #81 — Reconciled collaborative/trusted proving evidence

This independently reviewable continuation reads live #81 activity and reuses
PR #126's retained runs. It changes no proof, sampler or shared adapter. Original
head: 45345c6b5b0d222fe43979b90eaa4a8edec651dc; calculation source:
6ce9767228fe6d9755fd818dd70b47ef7eeb9e56; raw SHA-256:
208396ca57ed7661a18179b978eb76c3af79d7d90e435d393d5fc166322f58f8.
Base is integration snapshot7dc673aa3519bb2b82020fa189e7b85656e54d98.

## Same statement and workload

Both prover paths use the exact pinned multiplier R1CS, witness, zkey and
verification key: a=3, b=11, public output33, relation a*b=y modulo BN254 Fr.
The independently parsed witness is [1,33,3,11], one constraint, two private
inputs, one public output. The parser and raw digest checks reject a different
circuit/witness. Small chosen values establish the integer correspondence only
for this synthetic run; the circuit does not prove integer ranges or authenticate
original operands/model/data commitments. Public33 plus a known nonzero operand
reveals the other; this is not a general privacy-preserving application benchmark.

Current replay verifies the archive/binary, pinned upstream source files, zkey,
verification key, original manifest/public artifact hashes and all nine proofs
with the actual coCircom0.10 verifier. Changing public33 to34 must reject for each.
The setup and statement are matched; snarkjs0.7.5 singleThread and native REP3 are
*different implementations*, so no speedup ratio follows from their runtimes.

## Retained communication, memory and phase costs

These are historical measurements on the host recorded in PR #126. Memory is
per-worker process max RSS in bytes. Times are rounded to six decimal ms here;
full precision and kernel diagnostics are in the raw companion.

| REP3 delay/read | Rep | Dealer split ms | Online after split ms¹ | Framed bytes | RSS P0/P1/P2 bytes | Verify ms | Outcome |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |
| 0s | 0 | 5.468583 | 28.465542 | 2720 | 6864896/6815744/6848512 | 8.084542 | accepted |
| 0.005s | 0 | 4.583834 | 84.919458 | 2720 | 6782976/6897664/6815744 | 8.032292 | accepted |
| 0s | 1 | 5.172333 | 26.826667 | 2720 | 6815744/6864896/6864896 | 12.550959 | accepted |
| 0.005s | 1 | 6.270916 | 86.178042 | 2720 | 6881280/6848512/6930432 | 7.064750 | accepted |
| 0s | 2 | 11.517041 | 34.527417 | 2720 | 6864896/6864896/6799360 | 8.050792 | accepted |
| 0.005s | 2 | 4.484042 | 69.980250 | 2720 | 6815744/6832128/6832128 | 35.066875 | accepted |

¹ The online column is a **derived timer difference**: measured
proof-and-split wall time minus measured dealer split. It includes worker/relay
startup, IO and communication waiting, excludes subsequent verification and the
50ms relay drain, and is not isolated cryptographic compute time.

| Trusted legacy rep | Prover invocation ms (measured) | Communication | Prover RSS | Verification |
| --- | ---: | --- | --- | --- |
| 0 | 462.260042 | structural0 interworker bytes | unmeasured | accepted |
| 1 | 183.388500 | structural0 interworker bytes | unmeasured | accepted |
| 2 | 182.319292 | structural0 interworker bytes | unmeasured | accepted |

Legacy trusted invocation time includes module import, prove API and output
writes; these phases cannot be separated retrospectively. Zero trusted network
communication is a structural property of the local single-prover path, not a
measured network transfer. All6 REP3 and3 legacy trusted proofs were verified in
the original run and are reverified against the same key by this continuation.

The only new proof repeat is one trusted multiplier proof to fill the missing
single-process RSS measurement and expose module-load/prove/output phase timing.
Its controlled outputs, per-process time utility RSS and verification are stored
under fresh_trusted_repeat, with a newly retained public proof/output. Module
loading is measured separately; key/witness loading stays inside the prove API.
This one repeat does not backfill legacy missing RSS, calibrate variability,
replace the original three runs or establish a performance advantage.

Circuit-specific SRS/key generation and ceremony are **unmeasured**, not zero.
Dealer splitting is measured preprocessing. Prove API/worker invocation still
includes key loading/process overhead; no complete offline/online decomposition
of the underlying cryptographic protocol is claimed. TCP byte counts exclude
IP/link headers and offline share-file distribution. Six connections are not
six rounds. Protocol rounds/RTTs, joint live dealer/harness/cluster memory,
ceremony costs and real WAN behavior remain unmeasured. The injected5ms is delay
per relay read, not a calibrated RTT. No further collaborative repetition is
collected merely to repeat measurements already retained.

## Trust, participants and terminal binding

The pinned upstream core implements semi-honest protocols. The declared REP3
threshold is at most one passive corrupt worker, conditional on authenticated
private channels. Each worker receives two additive shares of each private
witness value; two workers can reconstruct the witness. The dealer/local harness
knows the whole public synthetic witness, shares/files and all local traffic.
The relay sees raw framed TCP. The verifier sees public33, proof and key.
Actual raw-loopback TCP supplies neither those private-channel guarantees nor
independent-machine isolation. Active security, attestation, ceremony assurance,
real-world inputs and independently reviewed protected deployment remain open.

Groth16 has a QAP/pairing terminal verification obligation, not a sumcheck
reduction. Here the actual pinned-key/public-output checks execute; local
sumcheck consistency alone is never used to authorize a proof. PR #126's separate
unbound-terminal sumcheck counterexample and missing/malformed-share failures
are retained as historical negative evidence, not rerun or promoted into a new
proof-system claim. Public field allowlisting is not a zero-knowledge audit.

## Reproduction and review boundary

Use the already pinned tools from scripts/bootstrap_s02_protected.py, or pass
an existing verified PR #126 tools directory. No tools are downloaded by this
runner. For a retained-only recheck:

```sh
PYTHONPATH=.:src .venv/bin/python scripts/reconcile_s02_collaborative.py --tools ../s02-protected-experiments/.tools --output /tmp/s02-81-check/run.json
```

To reproduce the one diagnostic trusted repeat, use a fresh output directory
and append --trusted-repeat. The child timeout is30s and inherited CPU limit10s
per process. No new distributed prove/network session or GPU job runs. Keys,
shares and arbitrary backend logs stay outside the committed evidence; only
public proofs/outputs and extracted measurements are retained. run.json records
historical and new source identities separately; EVIDENCE.md records exact hashes.

The existing PR #126 retained companion schema is validated. This new JSON is
an unapproved local reconciliation companion, not a replacement primary result
schema, security review or deployment approval. Issue #81 remains open for
unmeasured protocol phases/rounds, protected input/channel integration and review.
This PR is separate from #59 and #62. New commits await explicit continuation DCO
certification; prior authorizations are not extended automatically.
