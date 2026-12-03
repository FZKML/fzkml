# Local #81 evidence receipt

Clean tested source: `79e7d153a509c63f95c7f9738024af0a68530795`. Historical retained run source:
`6ce9767228fe6d9755fd818dd70b47ef7eeb9e56`, PR head `45345c6b5b0d222fe43979b90eaa4a8edec651dc`.
Raw reconciliation SHA-256:
`c76892daf0f3b77657c23865b17a0e894a661b1800539c0a2d5ebb4637581021`.
Runner and external binary/entrypoint/key/source hashes are recorded in run.json.

All9 retained proofs accepted the actual pinned verifier and rejected public34.
Original raw companion schema and all retained artifact/hash/lock checks passed.
No new collaborative prove session was launched. The9 checks were repeated
without re-generating their proofs. This is functional evidence, not an
independent security review of the proof system, SRS or runtime.

Exactly one **complete instrumented** trusted repeat fills the missing RSS
measurement. An earlier sandbox attempt generated a proof that also verifies,
but `/usr/bin/time -l` could not read `kern.clockrate` (Operation not permitted),
returned1 and produced no RSS. It is an incomplete instrumentation attempt,
not a proof failure or successful timing repetition. Its files are retained
locally under ignored `.tools/s02-81-sandbox-instrumentation-failure`; they are
not silently folded into the complete sample. The same tiny repeat outside
the sandbox succeeded. No inference about security follows from that permission.

| New trusted repeat phase | Measured value |
| --- | ---: |
| Module setup | 0.018221415999999997 seconds |
| Prove API (includes key/witness reads) | 0.0951125 seconds |
| Public-output writes | 0.00029220800000000224 seconds |
| Whole Node prover process | 0.1422818749997532 seconds |
| Independent coCircom verification | 0.005592458001046907 seconds |
| Single Node prover max RSS | 100433920 bytes |
| Ceremony / joint live memory / protocol rounds | unmeasured |

Public proof SHA-256 `8e630c0133d468a8975d657801fe04d2eb8efbef9f780d6f4594c4ca77faad5a` and output SHA-256
`0327562ac0e86ecba365bd4a19df8d4fdc735811c34d8825f4b6c83f6d2fe2dd` are retained under public/. Output33 verifies; output34
rejects. The observed runtime is Nodev26.8.1; package snarkjs0.7.5,
singleThread:true, installed lock matches the committed lock. Comparison across
native REP3 and Node is not a speedup claim; new measurements never backfill
old missing fields. Process max RSS is not joint live memory.

Reproduce the retained checks with the README command; add --trusted-repeat and
use a fresh output directory for one new diagnostic measurement. On macOS the
time utility needs permission to read kernel resource information. CPU limit10s
per process, child wall timeout30s, fixed one-constraint synthetic workload,
no GPU or attestation, no private inputs/model/data or manuscript content.
Ruff/format and strict mypy pass. Shared adapter and original evidence unchanged.
This receipt is publication_approved=false, with DCO authorization pending.
