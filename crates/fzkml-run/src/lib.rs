//! Research-only operator run API and role processes for the pilot-a1 profile.
//! One host, one user, synthetic inputs. No production, multi-tenant or network claim.
//!
//! Modules: `api` (OS-10 (#198)), `commit` (OS-12 (#200) release worker), `roles` and
//! `transport` (OS-11 (#199)), `keys` (OS-17 (#205)), `ops` (OS-15 (#203)),
//! `demo` (OS-13 (#201)), `inspect` (OS-16 (#204)). `profile` adapts the pinned OS-01
//! (#190) profile to run-level codes.
//! `load` bounds the connections, waiting submissions and bytes of a role (#77).
//! `canary` derives test-only per-run client inputs (`fault-injection` builds).
pub mod accounting;
pub mod api;
pub mod canary;
mod client_retry;
pub use client_retry::{ClientForgetReport, forget_client};
pub mod commit;
pub mod demo;
pub mod inspect;
pub mod keys;
pub mod load;
pub mod ops;
pub mod profile;
pub mod roles;
#[cfg(test)]
mod seal_cost;
#[cfg(test)]
pub(crate) mod testkit;
pub mod transport;

pub use fzkml_core::ContractError;
use fzkml_core::aggregation::{Id, unhex};
use serde::Serialize;

pub type Result<T> = std::result::Result<T, ContractError>;

pub(crate) fn ensure(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(ContractError(code)) }
}
pub(crate) fn hash<T: Serialize>(domain: &str, value: &T) -> Result<Id> {
    fzkml_core::aggregation::hash(domain, value)
}
pub(crate) fn sign(key: &ed25519_dalek::SigningKey, body: Id) -> Vec<u8> {
    use ed25519_dalek::Signer;
    key.sign(&body).to_bytes().to_vec()
}
pub(crate) fn verify(key: [u8; 32], body: Id, signature: &[u8]) -> Result<()> {
    ensure(signature.len() == 64, "signature-length")?;
    let public = ed25519_dalek::VerifyingKey::from_bytes(&key)
        .map_err(|_| ContractError("credential-key"))?;
    let signature = ed25519_dalek::Signature::from_slice(signature)
        .map_err(|_| ContractError("signature-encoding"))?;
    public
        .verify_strict(&body, &signature)
        .map_err(|_| ContractError("authentication-failed"))
}
pub fn hex_id(text: &str) -> Result<Id> {
    unhex(text)?
        .try_into()
        .map_err(|_| ContractError("hex-encoding"))
}
