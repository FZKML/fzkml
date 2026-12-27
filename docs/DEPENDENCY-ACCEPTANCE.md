# Cryptographic dependency acceptance

A dependency bump that compiles, or that passes tests which make their own keys and
signatures, does not show that old evidence still verifies or that a circuit is unchanged.
This suite compares a build with values written by an earlier build. It can show a
difference. It cannot show that a library is secure, so the review in `GOVERNANCE.md` and
#107 still applies.

| Question | Check | Where |
| --- | --- | --- |
| Same public keys and signatures? | RFC 8032 section 7.1 tests 1 to 3, byte for byte | `tests/acceptance/ed25519.rs` |
| Wrong key, message or changed signature refused? | other keys, another message, all 512 single-bit changes; six kinds of receipt signature; another signer's signature | both files |
| One signature per message? | `S + L` refused | `tests/acceptance/ed25519.rs` |
| Small-order keys refused? | an identity key accepts any message under plain `verify`; the strict check and the library refuse it | both files |
| Old receipts still valid? | four signed receipts, at key epochs 3 and 4, before and after an authority hand-over, with pinned release and certificate IDs | `tests/dependency_acceptance.rs` |
| Malformed proofs refused? | wrong length; per element: value above the modulus, both flags, identity with leftover bits, negation, identity; exchanged elements; a point outside the subgroup | `tests/dependency_acceptance.rs` |
| Malformed keys refused? | header, version, key ID, length, the same point errors, a point outside the subgroup | `tests/dependency_acceptance.rs` |
| New proofs work? | new setup, three witnesses, new signatures; old and new keys refuse each other's proofs (release build) | `tests/dependency_acceptance.rs` |
| Same relation compiled? | pinned digest of A, B and C, variable counts, public inputs and the full assignment for a fixed witness, for three circuits | `src/constraint_identity.rs` and the tests of each circuit |
| Same public inputs? | the compiled inputs equal the verifier's vector, in order; a proof is refused when any of them changes | in-crate tests, `tests/dependency_acceptance.rs` |
| Known advisories? | minimum version and the affected feature stays off (GHSA-h586-79f8-86p4) | `tests/test_dependency_acceptance.py` |

Paths are under `crates/fzkml-core/`, except the last row. The pins are in
`specs/dependency-acceptance-v1.json`, the receipts in `specs/vectors/receipts-v2/`.

```sh
cargo test --locked -p fzkml-core --test dependency_acceptance
cargo test --release --locked -p fzkml-core --test dependency_acceptance
cargo test --locked -p fzkml-core --lib pinned_constraint
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_dependency_acceptance.py -v
```

## Accept a new version

1. Run the four commands with the new version. The Python test fails on purpose: the
   version is not in `accepted_versions` yet.
2. Read what changed between the two published versions, and say so in the PR.
3. If a constraint digest changed, stop. Keys of the old relation no longer match the
   circuit, so this is a new relation with new key epochs, which needs a recorded decision
   (`docs/OS-27-CONTEXT-STATE-V2.md`). Do not edit the digest to make the test pass.
4. Never regenerate old receipts. They are the evidence that is being tested.
5. Add the version to `accepted_versions` in the same PR, with the inventory files that
   `docs/DEPENDENCY-UPDATES.md` lists.

## Try a candidate version

`tests/acceptance/ed25519.rs` needs only `ed25519_dalek`, so a version that this workspace
cannot build yet can be tried alone. In an empty directory with the file under `tests/`:

```toml
[package]
name = "candidate"
version = "0.0.0"
edition = "2024"
[lib]
path = "empty.rs"
[dependencies]
ed25519-dalek = "=3.0.0"
```

Result on 2026-12-23: all six tests pass with 2.2.0 (rustc 1.85.1) and with 3.0.0 (rustc
1.97.0), the four historical certificate signatures included. This covers signing and
verification of existing bytes only. #371 also changes `rand_core` and the minimum Rust
version, and the rest of the suite has not run with it.

## Not covered

- HPKE packets have their own vectors (`tests/test_packet_vectors.py`).
- The circuits in `fzkml-models` are not pinned.
- Randomness quality, timing and memory erasure cannot be seen in fixed vectors.
- A fault that was already in the build that wrote the vectors is preserved, not found.
  Only the RFC 8032 values and the curve constants come from outside this code.
