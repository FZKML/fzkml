//! Portable verifier for pilot-a1 contribution envelopes: bytes in, verdict out.
//!
//! `no_std` + `alloc`. Nothing here opens a file, reads a clock, starts a process or
//! draws randomness; the caller supplies every byte ([`KeySource`]). `fzkml-core` and its
//! `fzkml-verify` binary use this crate, so there is one implementation of each check.
//! It is not a second, independent verifier.
//!
//! It keeps no state. The caller must also refuse an expired credential and a serial it
//! has already accepted.
#![cfg_attr(
    not(feature = "hosted"),
    doc = "

The proof check cannot be supplied from outside:

```compile_fail,E0603
use fzkml_verifier::primitives::validate_contribution_with;
```"
)]
#![no_std]
extern crate alloc;

mod contribution;
mod credential;
mod envelope;
#[cfg(feature = "hosted")]
pub mod hosted;
mod keys;
/// The steps of the checks, for `fzkml-core` only. Some take part of a verdict from the
/// caller, so without `hosted` they are private: use [`verify_envelope`].
#[cfg(feature = "hosted")]
pub mod primitives;
#[cfg(not(feature = "hosted"))]
mod primitives;
mod profile;
mod proof;
mod state;

pub use contribution::Contribution;
pub use credential::Credential;
pub use envelope::{
    Accepted, ENVELOPE_VERSION, Envelope, MAX_ENVELOPE_BYTES, Round, verify_envelope,
};
pub use keys::{
    GROTH16_BACKEND, KEY_FILE_MAGIC, KEY_FILE_VERSION, KeyBytes, KeyHeader, KeyKind, KeyRecord,
    KeyRegistry, KeySource, KeyStatus, Verifier,
};
pub use profile::{PILOT_A1, PILOT_A1_REGISTRY_ID, Profile, hex};
pub use proof::relation_id;
pub use state::{
    CONTEXT_VERSION, Context, FIRST_V2_KEY_EPOCH, MODEL_REGISTRY, PARENT_RANGE, RegisteredModel,
    STATE_VERSION, State, pilot_consent_policy_digest, registered_models,
    synthetic_fixture_digests,
};

pub(crate) use primitives::{encoded, ensure};

use serde::Serialize;
use sha2::{Digest, Sha256};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ContractError(pub &'static str);
impl core::fmt::Display for ContractError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.0)
    }
}
impl core::error::Error for ContractError {}

pub type Id = [u8; 32];
pub type Result<T> = core::result::Result<T, ContractError>;
pub fn hash<T: Serialize>(domain: &str, value: &T) -> Result<Id> {
    let mut h = Sha256::new();
    h.update(domain.as_bytes());
    h.update([0]);
    h.update(encoded(value)?);
    Ok(h.finalize().into())
}
