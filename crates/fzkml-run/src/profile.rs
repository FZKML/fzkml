//! pilot-a1 profile checks. STAND-IN for OS-01 (#190) `Profile::check(&Context)` and the
//! credential-time key check; replace with S01's function when it is on main. The values
//! mirror the parameters OS-01 lists for `specs/profiles/pilot-a1.json`.
use crate::{Result, ensure};
use fzkml_core::aggregation::Context;

pub const PROFILE: &str = "pilot-a1";
pub const REGISTRY_PROFILE: &str = "protected-aggregation-v1-candidate";

/// What `Context` holds: role keys pairwise distinct, counts, encoding and budgets.
pub fn check(context: &Context) -> Result<()> {
    ensure(context.validate().is_ok(), "unsupported-profile")?;
    let keys = [
        context.recipients[0],
        context.recipients[1],
        context.recipients[2],
        context.issuer,
        context.authority,
    ];
    for (i, a) in keys.iter().enumerate() {
        ensure(!keys[..i].contains(a), "unsupported-profile")?;
    }
    ensure(
        context.dimensions == 1
            && context.encoding == "dense-rne-offset80-v1"
            && context.max_corrupt_recipients == 1
            && context.max_unavailable_recipients == 1
            && context.max_contributions_per_entity == 1,
        "unsupported-profile",
    )
}

/// Credential-time rule: a client key is none of the recipient, issuer or authority keys.
pub fn check_client_key(context: &Context, key: [u8; 32]) -> Result<()> {
    ensure(
        !context.recipients.contains(&key) && key != context.issuer && key != context.authority,
        "role-key-reuse",
    )
}
