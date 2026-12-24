//! #193: the inactive v3 data-binding candidate against S02's golden vectors.
//!
//! `python/fzkml_math/state_v3.py` writes the file from the agreed encoding, without this
//! crate. Only `aggregation::binding_v3` is covered. The runtime still proves v2, and the
//! file's v3 State and Context IDs have no Rust type to compare with yet.
use fzkml_core::ContractError;
use fzkml_core::aggregation::binding_v3::{
    FixedDataBinding, RosterMember, RoundScope, SnapshotDeclaration, admitted_roster_bytes,
    roster_snapshot_root,
};
use serde_json::Value;

type Id = [u8; 32];

fn vectors() -> Value {
    serde_json::from_str(include_str!(
        "../../../tests/vectors/synthetic/data-binding-v3-candidate.json"
    ))
    .unwrap()
}
fn text(value: &Value) -> &str {
    value.as_str().unwrap()
}
fn id(value: &Value) -> Id {
    let hex = text(value);
    assert_eq!(hex.len(), 64);
    std::array::from_fn(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap())
}
fn number(value: &Value) -> u32 {
    value.as_u64().unwrap().try_into().unwrap()
}
fn scope(value: &Value) -> RoundScope {
    RoundScope {
        issuer: id(&value["issuer"]),
        session: id(&value["session"]),
        round: number(&value["round"]),
    }
}
fn member(value: &Value) -> RosterMember {
    RosterMember {
        serial: id(&value["serial"]),
        weight: number(&value["weight"]),
    }
}
fn list(value: &Value) -> &Vec<Value> {
    value.as_array().unwrap()
}

#[test]
fn every_roster_case_gives_the_recorded_root_or_code() {
    let file = vectors();
    let (mut accepted, mut refused) = (0, 0);
    for case in list(&file["roster_cases"]) {
        let name = text(&case["name"]);
        let roster: Vec<_> = list(&case["roster"]).iter().map(member).collect();
        let declarations: Vec<_> = list(&case["declarations"])
            .iter()
            .map(|d| SnapshotDeclaration {
                scope: scope(d),
                slot: number(&d["slot"]).try_into().unwrap(),
                member: member(d),
                commitment: id(&d["commitment"]),
            })
            .collect();
        let unsalted: Vec<_> = list(&case["known_unsalted"]).iter().map(id).collect();
        let result = admitted_roster_bytes(
            scope(case),
            &roster.try_into().unwrap(),
            &declarations,
            &unsalted,
        );
        if case["expected_root"].is_string() {
            let root = roster_snapshot_root(&result.unwrap());
            assert_eq!(root, id(&case["expected_root"]), "{name}");
            accepted += 1;
        } else {
            let ContractError(code) = result.unwrap_err();
            assert_eq!(code, text(&case["expected_code"]), "{name}");
            refused += 1;
        }
    }
    assert_eq!((accepted, refused), (2, 11));
}

#[test]
fn fixed_digests_match_and_each_change_needs_a_new_genesis() {
    let file = vectors();
    let binding = |value: &Value| {
        FixedDataBinding::from_admitted(
            text(&value["approved_schema"]).as_bytes(),
            text(&value["canonical_dag"]).as_bytes(),
            id(&value["consent_policy_digest"]),
        )
    };
    let fixed = &file["fixed"];
    let genesis = binding(fixed);
    assert_eq!(genesis.schema, id(&fixed["schema"]));
    assert_eq!(genesis.preprocessing, id(&fixed["preprocessing"]));
    genesis.verify_genesis(&genesis).unwrap();
    let changes = list(&fixed["changes_need_new_genesis"]);
    assert_eq!(changes.len(), 3);
    for change in changes {
        assert_eq!(
            binding(change).verify_genesis(&genesis),
            Err(ContractError("data-binding-mismatch")),
            "{}",
            text(&change["name"])
        );
    }
}
