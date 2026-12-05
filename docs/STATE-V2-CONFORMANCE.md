# Rust data-binding handoff for Context and State v2

S01 follows #193 on the Context and State v2 implementation in #244.
The Rust tests pin the complete serialized state for model 0, state IDs for
models −32, 0, 8 and 9, the preprocessing, snapshot and policy digests, and the
frozen context ID. The expected values come from S02's independent model and
known-answer tests in #256 at `9c590977ed77e7cacb7e1cee034ff40ca6a0ff93`.

```sh
cargo test --release --locked -p fzkml-core --test state_v2_conformance
cargo test --release --locked -p fzkml-core --lib changed_data_binding_rejects_old_proof
cargo test --release --locked -p fzkml-run --lib resigning_changed_data_binding_does_not_replace_the_ledger_parent
```

The authority-signed manifest contains the full context, including its parent
state. The proof uses the context and complete-state identities. The manifest
repeats the relation, proof key, epoch, session, and model registry binding
(model ID, model version, optimizer and initialization). The checks require the
copies to agree. Operators, the coordinator key, enrollment validity, retired
issuers, and recipient key certificates are additionally checked through the
manifest and runtime. The proof binds the recipient public keys in the context.

Change one of `State.preprocessing`, `State.policy` or `State.snapshot`, and
both identities change. The old proof initially fails with `proof-context`.
Relabeling the contribution to the new context causes cryptographic verification
to return false. A modified manifest fails signature verification. Even after
resigning it, starting it against the original ledger head fails
`stale-parent` and creates no run. Reopening the ledger with the changed genesis
fails with `wrong-ledger-authority-or-genesis`.

The snapshot digest in v2 is a public digest of the whole synthetic fixture.
The preprocessing digest describes the synthetic identity transform. The
consent policy digest is pinned to the policy history. The synthetic snapshot
provides neither per-client hiding nor evidence of dataset membership. Schema
has no field in the v2 state.

## Field decision for a future relation

To make a schema change alter the proved state identity, add
`State.schema_digest: [u8; 32]` for the SHA-256 of the approved schema bytes.
Add `Context.snapshot_commitments: [[u8; 32]; 3]` in canonical
`Context.clients` order, using the S02 hiding commitment contract. The receipt
already carries the complete context. Decide how the state snapshot root
commits to that roster and commitments before defining the relation. Adding
these fields changes canonical state or context bytes, their IDs, and the
public statement. It needs a new relation ID, key epoch and vectors. Old proofs
remain verifiable under the old relation. This handoff also leaves the
missing-binding and unsalted-snapshot acceptance tests open for the new contract.
