# Portable verifier (`fzkml-verifier`)

`crates/fzkml-verifier` holds the contribution-envelope verifier (OS-02) as a
`no_std` + `alloc` library: bytes in, verdict out. `fzkml-core` and the
`fzkml-verify` binary use it, so each check has one implementation. It is **not** a
second, independent verifier.

It exists so that another system can link the verifier without the prover, the SQLite
ledger, HPKE and the file system. The first such user is
[FZKML/fzkml-os](https://github.com/FZKML/fzkml-os) (KOS-313, KOS-314). Nothing here
depends on that repository.

## Interface

```rust
verify_envelope(profile_bytes, keys: &impl KeySource, round_bytes, envelope_bytes)
    -> Result<Accepted, ContractError>
```

`ContractError` carries a code from `specs/rejection-codes-v1.json`. `KeySource`
supplies the registry and, by name, one verifying-key file. It is a callback, not two
byte arguments, because the rejection order says when each is read: an envelope refused
for its profile must be refused whether or not a registry exists. `KeyBytes` implements
it for keys already in memory. `key-file-io` means the caller could not supply an input;
it is not a verdict on the envelope.

## What is where

| In `fzkml-verifier` | In `fzkml-core` |
| --- | --- |
| Envelope and round decoding, the 65,536-byte bound, the rejection order | `verify_envelope` with a key directory |
| Profile, `Context`, `State`, `Contribution`, `Credential` and their identities | Prover, circuit, `Parameters`, packets, recipients |
| Key-file format, registry rules, key resolution | Key setup, proving-key files and their permission checks |
| Point, scalar and proof decoding; the Groth16 and Ed25519 checks | Ledger, receipts, HPKE, demos, binaries |

The `hosted` feature adds key directories on disk, Ed25519 signing and credential
issuing, and makes the module `primitives`, the inner steps of the checks, public.
`fzkml-core` turns it on. It needs `std` and is off by default. Without it `primitives`
is private, because one of its functions takes the proof check from the caller.

The receipt verifier is not in the portable crate: its record types are still defined
beside the ledger in `durable.rs`.

## Rules

- No file, path, clock, process, environment or random source in the default build. The
  verifier does not check `expires_at` against a clock; the authority does, at admission.
- The verifier keeps no state, so it cannot see a replay. The caller must refuse a
  credential serial it has already accepted.
- Every dependency has default features off.
- `ark-std` 0.5 links `rand` even without `std`. The graph has no `getrandom`, so there
  is no operating-system randomness, and the verifier calls no generator. The maintainer
  accepted this on 2026-12-23 (#391).

- An envelope is not turned into a `serde_json::Value`. Within the 65,536-byte bound a
  hostile one could otherwise take 6.1 MiB of heap, or 84 KiB of stack when nested.
  The other inputs (profile, registry, round, keys) are trusted and have no such rule.

`scripts/check_portable_verifier.py`, run by `scripts/validate`, checks the dependency
graph and type-checks the crate for `x86_64-unknown-none`.

## Building for a target without SSE

```sh
RUSTFLAGS='--cfg curve25519_dalek_backend="serial"' \
  cargo build --release --locked -p fzkml-verifier --features force-soft \
  --target x86_64-unknown-none
```

`force-soft` selects the portable SHA-256 code; the development profile does not compile
for this target without it. The `curve25519-dalek` backend is a `cfg`, not a feature, so
the final build has to set it. Newer Rust releases warn that `memchr`, which `serde_json`
uses, enables SSE functions on such a target and will be refused in a future release.

A clean build and dependency graph do not show what a final image links. That needs the
image's own link map.
