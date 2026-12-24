//! Hosted front end of the portable envelope verifier (`fzkml-verifier`, OS-02).
use super::{Accepted, Result};
use fzkml_verifier::hosted::KeyDirectory;
use std::path::Path;

/// `fzkml_verifier::verify_envelope` with the registry and key files in directory `keys`.
pub fn verify_envelope(
    profile_bytes: &[u8],
    keys: &Path,
    round_bytes: &[u8],
    envelope_bytes: &[u8],
) -> Result<Accepted> {
    fzkml_verifier::verify_envelope(
        profile_bytes,
        &KeyDirectory(keys),
        round_bytes,
        envelope_bytes,
    )
}
