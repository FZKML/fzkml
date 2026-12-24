use crate::{Context, Credential, Id, Result, hash};
use alloc::vec::Vec;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Contribution {
    pub context: Id,
    pub credential: Credential,
    pub weight: u32,
    pub output: Vec<u8>,
    pub coefficient: Vec<u8>,
    pub data: Vec<u8>,
    pub child_state: Id,
    pub proof: Vec<u8>,
    pub signature: Vec<u8>,
}
impl Contribution {
    pub fn nullifier(&self, context: &Context) -> Result<Id> {
        hash(
            "admission-nullifier-v1",
            &(
                context.session,
                context.round,
                context.issuer,
                self.credential.serial,
            ),
        )
    }
    pub fn body(&self) -> Result<Id> {
        hash(
            "signed-contribution-v1",
            &(
                self.context,
                &self.credential,
                self.weight,
                &self.output,
                &self.coefficient,
                &self.data,
                self.child_state,
                &self.proof,
            ),
        )
    }
    pub fn child(&self, context: &Context) -> Result<Id> {
        hash(
            "complete-client-child-v1",
            &(
                context.parent.id()?,
                self.context,
                &self.output,
                context.parent.local_steps,
                &context.parent.optimizer,
                &context.parent.momentum,
                &context.parent.error_feedback,
                context.parent.preprocessing,
                context.parent.initialization,
                context.parent.policy,
                "full-state",
            ),
        )
    }
}
