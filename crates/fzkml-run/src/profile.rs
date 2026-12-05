//! pilot-a1 profile checks for the run API: thin adapters over the ratified OS-01 (#190)
//! `fzkml_core::aggregation::Profile`, which loads the pinned `specs/profiles/pilot-a1.json`.
//! The run keeps one code of its own, `role-key-reuse`, for a client key that equals a
//! recipient, issuer or authority key; every other mismatch is `unsupported-profile`.
use crate::{Result, ensure};
use fzkml_core::ContractError;
use fzkml_core::aggregation::{Context, Profile};

/// `profile_label` of `specs/profiles/pilot-a1.json`, carried in manifests and anchors.
pub const PROFILE: &str = "pilot-a1";
/// `registry_profile` of the pinned profile.
pub const REGISTRY_PROFILE: &str = "protected-aggregation-v1-candidate";

/// Everything `Context` holds, checked by the pinned profile (`Profile::check`), after
/// the context's own structural validation.
pub fn check(context: &Context) -> Result<()> {
    ensure(context.validate().is_ok(), "unsupported-profile")?;
    Profile::pilot_a1()?.check(context)
}

/// Credential-time rule (`Profile::check_client_key`): a client key is none of the
/// recipient, issuer or authority keys. A context the profile refuses stays
/// `unsupported-profile`; only the key rule is reported as `role-key-reuse`.
pub fn check_client_key(context: &Context, key: [u8; 32]) -> Result<()> {
    let profile = Profile::pilot_a1()?;
    profile.check(context)?;
    profile
        .check_client_key(context, key)
        .map_err(|_| ContractError("role-key-reuse"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use fzkml_core::aggregation::PILOT_A1;

    #[test]
    fn labels_are_the_pinned_profile_file() {
        let file: serde_json::Value = serde_json::from_str(PILOT_A1).unwrap();
        assert_eq!(file["profile_label"], PROFILE);
        assert_eq!(file["registry_profile"], REGISTRY_PROFILE);
        assert_eq!(
            Profile::pilot_a1().unwrap().registry_profile,
            REGISTRY_PROFILE
        );
    }

    #[test]
    fn ratified_profile_refuses_what_the_run_did_not_check() {
        // Values the pinned profile fixes: weight range, local steps, context version.
        let kit = crate::testkit::Kit::new();
        check(&kit.context).unwrap();
        let mut weights = kit.context.clone();
        weights.weights[0] = 0;
        let mut steps = kit.context.clone();
        steps.parent.local_steps += 1;
        let mut version = kit.context.clone();
        version.version += 1;
        for context in [weights, steps, version] {
            assert_eq!(
                check(&context).err(),
                Some(ContractError("unsupported-profile"))
            );
            // A profile mismatch is not reported as key reuse.
            assert_eq!(
                check_client_key(&context, [99; 32]).err(),
                Some(ContractError("unsupported-profile"))
            );
        }
        assert_eq!(
            check_client_key(&kit.context, kit.context.issuer).err(),
            Some(ContractError("role-key-reuse"))
        );
        check_client_key(&kit.context, [99; 32]).unwrap();
    }
}
