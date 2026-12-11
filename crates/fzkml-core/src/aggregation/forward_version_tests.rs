//! Forward direction of the Context/State v2 version check (OS-27 (#215), S01-024): a
//! v3-shaped object (`docs/OS-27-CONTEXT-STATE-V2.md`, prepared activation decision) is
//! refused by this v2 build. The backward direction (v1 refused) is in `v2_tests.rs`.
use super::tests::context_v2;
use super::*;

fn code<T>(result: Result<T>) -> &'static str {
    match result {
        Ok(_) => panic!("expected a rejection"),
        Err(error) => error.0,
    }
}

fn v2_context() -> Context {
    context_v2(
        State::new(8),
        [[11; 32], [12; 32], [13; 32]],
        [14; 32],
        [15; 32],
        [16; 32],
    )
}

#[test]
fn v3_versions_refused_by_v2_build() {
    let context = v2_context();
    context.id().expect("the v2 baseline is accepted");
    for version in [CONTEXT_VERSION + 1, u32::MAX] {
        let mut changed = context.clone();
        changed.version = version;
        assert_eq!(code(changed.id()), "unsupported-aggregation-model");
        let mut changed = context.clone();
        changed.parent.version = version;
        assert_eq!(code(changed.parent.id()), "unsupported-complete-state");
        assert_eq!(code(changed.id()), "unsupported-complete-state");
    }
}

#[test]
fn v3_fields_refused_by_v2_build() {
    let profile = Profile::pilot_a1().unwrap();
    let context = v2_context();
    let v2 = serde_json::to_value(&context).unwrap();
    assert_eq!(
        profile
            .context_from_json(&serde_json::to_vec(&v2).unwrap())
            .unwrap(),
        context
    );
    // v3 adds `schema` to State and `client_snapshot_root` to Context; each is an unknown
    // field here, with the v2 version number or with version 3.
    for version in [2, 3] {
        let mut with_root = v2.clone();
        let object = with_root.as_object_mut().unwrap();
        object.insert("version".into(), version.into());
        object.insert(
            "client_snapshot_root".into(),
            serde_json::to_value([0u8; 32]).unwrap(),
        );
        let mut with_schema = v2.clone();
        let parent = with_schema["parent"].as_object_mut().unwrap();
        parent.insert("version".into(), version.into());
        parent.insert("schema".into(), serde_json::to_value([0u8; 32]).unwrap());
        assert!(serde_json::from_value::<State>(with_schema["parent"].clone()).is_err());
        for shaped in [with_root, with_schema] {
            assert!(serde_json::from_value::<Context>(shaped.clone()).is_err());
            assert_eq!(
                code(profile.context_from_json(&serde_json::to_vec(&shaped).unwrap())),
                "unsupported-profile"
            );
        }
    }
}
