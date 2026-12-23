//! Building blocks shared with the hosted prover, ledger and recipients in `fzkml-core`,
//! which must encode, hash and check exactly as the verifier does. Not a stable interface.
#[cfg(feature = "hosted")]
pub use crate::credential::sign;
pub use crate::credential::{validate_contribution_with, verify_signature};
pub use crate::keys::{MAX_KEY_FILE, canonical, compressed, local_name};
pub use crate::profile::hex_id;
pub use crate::proof::{
    context_field, context_scalar, decode_point, encode_point, field, verify_proof,
};

use crate::{ContractError, Result};
use alloc::vec::Vec;
use serde::Serialize;

pub fn ensure(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(ContractError(code)) }
}
pub fn encoded<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    serde_json::to_vec(value).map_err(|_| ContractError("canonical-json"))
}
