# Independent review packet v4

This packet asks one independent cryptography reviewer to answer nine questions about the
`pilot-a1` protocol at main `4d7fb55ca82ac1a9bb759664344aa2558548bf4a`. **No review has taken
place, and no reviewer is appointed.**

[Packet v3](../fzk-r069-v3/README.md) covers relation v1 at an older commit. The runtime on
main now uses relation v2, so v3 no longer describes the code that runs. v3 stays unchanged.

## Scope

- Relation `fzkml-protected-aggregation-v2`, pinned by
  [the profile](../../specs/profiles/pilot-a1.json) and
  [the relation file](../../specs/aggregation-v2.json).
- Three clients, three recipients, threshold two, one host, synthetic inputs.
- At most one recipient colludes. The coordinator is honest but curious. The issuer and the
  ledger authority are trusted.
- Not in scope: differential privacy, distributed deployment, physical role separation, side
  channels, availability and the learning claims.

## Reviewer profile

The reviewer needs experience with Groth16 and R1CS, finite-field arithmetic, Rust
cryptography and protocol composition. The reviewer has not written this code and declares
any conflict of interest. Another AI session is not an independent reviewer.

## Questions

### 1. Circuit matches arithmetic

Do the constraints accept exactly the outputs of the specified local step, including rounding ties, negative values and range limits? Is any witness value or remainder left unconstrained?

- Start at: `crates/fzkml-core/src/aggregation/crypto.rs` (`fn generate_constraints`), `crates/fzkml-core/src/aggregation/crypto.rs` (`pub fn local_update`)
- Existing tests: `crates/fzkml-core/tests/numeric_vectors.rs`, `crates/fzkml-core/src/aggregation/tests.rs`
- Known limit: PR #400 adds direct negatives for three relations. At this candidate no targeted test shows that they are needed.
- Obligations: M0-NUMERIC, M0-ARGUMENT

### 2. Public inputs bind context

Does every field of Context v2 and State v2 reach the proof through the 248-bit context scalar, in one canonical encoding? Is truncation to 31 bytes acceptable for the claimed binding?

- Start at: `crates/fzkml-core/src/aggregation/crypto.rs` (`pub fn verify`), `crates/fzkml-core/src/aggregation/mod.rs` (`pub struct Context`)
- Existing tests: `crates/fzkml-core/src/aggregation/v2_tests.rs`
- Known limit: The scalar is a truncated SHA-256 value. No written argument states the resulting security level.
- Obligations: M0-ARGUMENT

### 3. Commitments and second generator

Is the derivation of H sound, and are subgroup, identity and canonical-point checks complete? Do the commitments stay hiding when a client retries or fails?

- Start at: `crates/fzkml-core/src/aggregation/crypto.rs` (`pub struct Witness`), `crates/fzkml-core/src/aggregation/roles.rs` (`pub fn contribute`)
- Existing tests: `crates/fzkml-core/src/aggregation/tests.rs`
- Known limit: H uses try-and-increment with a random-oracle assumption. It is not an RFC 9380 suite.
- Obligations: M0-COMMIT, M0-ENTROPY

### 4. Setup and key identity

Who can know the setup trapdoor, and does each verifier refuse a key of another relation, epoch or parameter set?

- Start at: `crates/fzkml-core/src/aggregation/crypto.rs` (`pub fn setup`), `crates/fzkml-core/src/aggregation/keys.rs` (`pub fn resolve`), `crates/fzkml-core/src/aggregation/keys.rs` (`pub fn revoke`)
- Existing tests: `crates/fzkml-core/tests/keys_cli.rs`
- Known limit: One operator generates the parameters. Whoever ran the setup could forge proofs. Key custody (DEC-5) is not decided.
- Obligations: M0-SETUP

### 5. Shares match proved payload

Is the share that a recipient opens always a share of the value that the proof covers? Does the aggregate share cover exactly the frozen accepted set?

- Start at: `crates/fzkml-core/src/aggregation/roles.rs` (`pub fn receive`), `crates/fzkml-core/src/aggregation/roles.rs` (`pub fn aggregate`), `crates/fzkml-core/src/aggregation/durable.rs` (`pub fn observe_sum`)
- Existing tests: `crates/fzkml-core/src/aggregation/tests.rs`, `crates/fzkml-core/src/aggregation/admission_tests.rs`
- Known limit: Hidden collusion of two recipients breaks privacy and is not detected.
- Obligations: M0-PAYLOAD, M0-AGGREGATE

### 6. Roles and authentication

Can a credential, acknowledgment, permit or packet be replayed in another round, role, session or epoch?

- Start at: `crates/fzkml-core/src/aggregation/roles.rs` (`pub fn issue`), `crates/fzkml-core/src/aggregation/envelope.rs` (`pub fn verify_envelope`), `crates/fzkml-run/src/transport.rs` (`pub fn serve`)
- Existing tests: `crates/fzkml-core/tests/verify_cli.rs`, `crates/fzkml-run/tests/roles.rs`
- Known limit: All roles run on one host under one user. The transport is a local socket without encryption of its own.
- Obligations: M0-AUTH

### 7. One release under crashes

Can a crash, retry, rollback or second writer cause two different releases for one parent, or a release that the ledger does not record?

- Start at: `crates/fzkml-core/src/aggregation/durable.rs` (`pub fn reserve`), `crates/fzkml-core/src/aggregation/durable.rs` (`pub fn finish`), `crates/fzkml-core/src/aggregation/durable.rs` (`pub fn skip`), `crates/fzkml-run/src/commit.rs` (`pub fn drive_release`)
- Existing tests: `crates/fzkml-core/src/aggregation/durable_tests.rs`, `crates/fzkml-core/src/aggregation/continuation_tests.rs`, `crates/fzkml-run/tests/demo.rs`
- Known limit: The authority is trusted not to restore an old database. Two ledgers under one key each verify alone.
- Obligations: M0-UNIQUENESS, M0-RECOVERY

### 8. Receipt and chain

Does an accepted receipt, or a chain of two, imply exactly what docs/OS-29-RECEIPT-CHAIN.md states, for a verifier that trusts only the anchors?

- Start at: `crates/fzkml-core/src/aggregation/receipt.rs` (`pub fn verify_receipt`), `crates/fzkml-core/src/aggregation/receipt.rs` (`pub fn verify_chain`), `crates/fzkml-core/src/aggregation/durable.rs` (`pub fn verify_authority_chain`)
- Existing tests: `crates/fzkml-core/src/aggregation/chain_tests.rs`, `crates/fzkml-run/tests/chain.rs`, `crates/fzkml-core/tests/skip_chain_cli.rs`
- Known limit: The separate verifier shares its Rust code with the producer. The independent check is the Python model of S02.
- Obligations: M0-EXTRACTION, M0-UNIQUENESS

### 9. Observer views

Does any role, file or log show more than the observer table allows? Is the exact weighted sum an acceptable disclosure for three clients?

- Start at: `crates/fzkml-run/src/canary.rs` (`pub fn find`)
- Existing tests: `tests/test_observer_views.py`
- Known limit: The pilot adds no noise and claims no differential privacy. With known weights the released model limits the weighted sum to at most denominator + 1 values.
- Obligations: M0-DP

## Reproduce

Use a clean checkout of the candidate with the pinned toolchain.

```sh
git checkout 4d7fb55ca82ac1a9bb759664344aa2558548bf4a
./scripts/validate-aggregation
./scripts/demo-multiprocess
```

The hosted runs listed in [the packet](packet.json) passed at this commit. They show that the
tests ran. They do not answer the questions above.

From a checkout that contains this packet, check its digests and starting points:

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.pilot_review_packet
```

## What the reviewer returns

1. For each question: confirmed, refuted or not decided, with the reasoning.
2. For each finding: severity, source path, how to reproduce it and the affected assumption.
   Use the fields of [the finding template](../fzk-r069-v2/finding.template.json).
3. One signed disposition for this exact commit, with the reviewer's identity, conflicts, date
   and remaining obligations. Use the fields of
   [the disposition template](../fzk-r069-v2/disposition.template.json).

A fix needs a new commit, a regression test and a second look by the reviewer. A review of
this commit does not cover later changes to the listed files.
