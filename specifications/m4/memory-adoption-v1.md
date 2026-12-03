# Memory backend adoption checklist, version 1.0.0

This #76 follow-up uses PR #125's original public synthetic reference and
`FZK-M4-R038-CONTRACT-001`. No real prover is integrated. Run:

```sh
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_m4_contracts -v
PYTHONPATH=.:src uv run --locked python -m specifications.m4.run --output OUTPUT.json
```

## Adoption checks and current coverage

| Obligation | Existing fixture / verified result | Real backend adoption requirement |
| --- | --- | --- |
| Statement identity | For each N=64,256,1024 all three modes reproduce one witness SHA-256 and `digest({relation:synthetic-witness-hash-v1,n:N,witness:expected})` | Bind the actual relation, public-input ordering, model/data/preprocessor/parameters, numeric profile and verification key; compare identical statements and security configurations |
| Witness lifecycle | Record i is `((i*6364136223846793005+17) mod 2^64)` encoded as eight little-endian bytes; no private data | Declare which role generates, retains, transfers, recomputes and deletes witness/commitments/randomness; protect outsourced worker views under #52 |
| Checkpoint version | New resume fixture includes `checkpoint_version=synthetic-prefix-v1` inside the hashed trusted context; changing it rejects | Pin checkpoint wire/schema/backend/toolchain versions and explicit compatible migrations; the generic reference has no wire decoder or migration implementation |
| Trusted restored state | N=64, sequence1, offset32, transcript position32, exact committed prefix; reconstructed hash plus records32..63 equals uninterrupted witness digest | Bind parent/model/optimizer state, transcript/challenges, RNG state, commitments/openings and availability; obtain expected version/sequence/state from authenticated authoritative storage |
| Replay/corruption | Wrong sequence, statement, context/version/program/parameters/witness/randomness/position and truncated prefix/file reject | Authenticate integrity, prevent rollback across restart/hosts, atomically persist latest state and recover after real termination; unkeyed hashes do not authenticate a checkpoint |
| Challenge independence | Regeneration uses the same deterministic original input, never later challenges | Show that recomputation restores committed inputs and randomness without challenge adaptation |
| Public output / finalization | Reference proof outcome=not-run; no ZK claim | Separate intermediate object, opening checks, compression and final ZK transformation; verify actual final proofs under stated assumptions |

`test_memory_strategies_bind_one_statement` now checks all nine existing cases
and their cost/null fields. `test_checkpoint_resume_matches_uninterrupted_reference`
adds only a missing deterministic prefix-resume check and context-version
mutations. It rehashes retained prefix bytes; it does not restore a serialized
hash object, prover transcript, private witness, optimizer or process. Existing
`test_checkpoint_replay_context_and_truncation` remains the replay/truncation test.

## Fair-comparison cost fields

For every N, preparation generates N records separately in every mode. Report
this work once per independent trial; do not silently amortize it. The comparison
below is exact application-level accounting, not physical I/O or prover cost.

| Mode | Additional generated records | Application read / write bytes | Peak temporary file bytes |
| --- | --- | --- | --- |
| RAM | N | 0 / 0 | 0 |
| Recompute | 2N (two passes) | 0 / 0 | 0 |
| File-backed | N | 8N / 8N | 8N |

Thus file sizes/read/write bytes are 512,2048,8192 for N=64,256,1024 respectively.
Total application I/O is reads+writes=16N in that mode; preparation, generation,
hashing, retained RAM and temporary storage must not be confused or double-counted.
`prepare_seconds` and `reference_compute_seconds` time separate scopes;
`peak_python_allocated_bytes` is the scoped tracemalloc peak including preparation,
not process RSS, device memory or a cluster-wide peak. Record these scopes and
their overlap before adding phase totals. One trial per configuration supplies no
variance, speedup, throughput or scalability evidence.

Backend reports must add: per-role live RSS/VRAM and host/device copies; physical
disk and network bytes/retries; temporary and persistent storage over the full
lifecycle; all recomputation and worker work; setup/key/commitment/preprocessing
cost, cold/warm reuse assumptions and amortization denominator; witness, per-step
prove/verify, compression/finalization and end-to-end wall time. Retain excluded
phases, failed trials, kill/resume time and repetitions with uncertainty. Compare
the same statement, outputs, hardware limits, security/setup mode and ZK status.

## Acceptance disposition

1. Peak RAM/VRAM, I/O, storage, recomputation, latency: application/file/work and
   Python allocator diagnostics are executed; true per-role RSS/VRAM, physical
   traffic and genuine prover costs are unmeasured (prerequisites #33 and #63).
2. Checkpoint witness/state consistency: deterministic prefix consistency and
   replay/version/context/truncation rejection pass; production authenticated
   state durability and real mid-prover kill/recovery remain required (#52/#33).
3. ZK and amortized preprocessing: reference declares no proof/ZK or shared setup;
   a backend must identify and review its actual proof/finalization/setup behavior.

Keep #76 open. Peer proof/profiling receipts linked in the issue do not establish
adoption of this memory lifecycle. Historical manuscript mappings and scientific
statuses are unchanged; no measured real-prover result is inferred here.
