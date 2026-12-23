//! Issuer credentials, strict Ed25519 checks and the full contribution check.
use crate::primitives::decode_point;
use crate::{Context, ContractError, Contribution, Id, Profile, Result, ensure, hash};
use alloc::vec::Vec;
use ed25519_dalek::{Signature, VerifyingKey};
#[cfg(feature = "hosted")]
use ed25519_dalek::{Signer, SigningKey};
use serde::{Deserialize, Serialize};

#[cfg(feature = "hosted")]
pub fn sign(key: &SigningKey, body: Id) -> Vec<u8> {
    key.sign(&body).to_bytes().to_vec()
}
pub fn verify_signature(key: [u8; 32], body: Id, signature: &[u8]) -> Result<()> {
    ensure(signature.len() == 64, "signature-length")?;
    let public = VerifyingKey::from_bytes(&key).map_err(|_| ContractError("credential-key"))?;
    let signature =
        Signature::from_slice(signature).map_err(|_| ContractError("signature-encoding"))?;
    public
        .verify_strict(&body, &signature)
        .map_err(|_| ContractError("authentication-failed"))
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Credential {
    pub serial: Id,
    pub entity: Id,
    pub public_key: [u8; 32],
    pub first_round: u32,
    pub last_round: u32,
    pub signature: Vec<u8>,
}
impl Credential {
    #[cfg(feature = "hosted")]
    pub fn issue(
        issuer: &SigningKey,
        serial: Id,
        entity: Id,
        public_key: [u8; 32],
        first: u32,
        last: u32,
    ) -> Result<Self> {
        ensure(first <= last && last <= 1000, "credential-validity")?;
        let mut credential = Self {
            serial,
            entity,
            public_key,
            first_round: first,
            last_round: last,
            signature: Vec::new(),
        };
        credential.signature = sign(issuer, credential.body()?);
        Ok(credential)
    }
    fn body(&self) -> Result<Id> {
        hash(
            "issuer-credential-v1",
            &(
                self.serial,
                self.entity,
                self.public_key,
                self.first_round,
                self.last_round,
            ),
        )
    }
    pub fn verify(&self, context: &Context) -> Result<()> {
        ensure(
            self.first_round <= context.round
                && context.round <= self.last_round
                && self.last_round <= 1000,
            "credential-expired",
        )?;
        context.index(self.serial)?;
        verify_signature(context.issuer, self.body()?, &self.signature)
    }
}

/// Shared by in-process parameters and the verifier-only key (OS-03).
pub fn validate_contribution_with(
    context: &Context,
    c: &Contribution,
    verify: impl Fn(&Context, &Contribution) -> Result<bool>,
) -> Result<()> {
    context.validate()?;
    Profile::pilot_a1()?.check_credential(context, &c.credential)?;
    c.credential.verify(context)?;
    ensure(
        c.context == context.id()?
            && c.weight == context.weights[context.index(c.credential.serial)?]
            && c.child_state == c.child(context)?,
        "contribution-lineage-weight",
    )?;
    ensure(
        c.output.len() == 32
            && c.data.len() == 32
            && c.coefficient.len() == 32
            && c.proof.len() == 128,
        "contribution-size",
    )?;
    let _ = decode_point(&c.coefficient)?;
    verify_signature(c.credential.public_key, c.body()?, &c.signature)?;
    ensure(verify(context, c)?, "invalid-private-transition-proof")
}
