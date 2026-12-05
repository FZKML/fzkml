//! OS-05 (#193) known answers independently reproduced by Session 02 #256.
//! Source: 9c590977ed77e7cacb7e1cee034ff40ca6a0ff93, tests/test_state_v2.py.
use fzkml_core::aggregation::{
    Round, State, hex, pilot_consent_policy_digest, synthetic_fixture_digests,
};

#[test]
fn complete_state_bytes_and_ids_match_python_known_answers() {
    let expected_bytes = r#"{"version":2,"sequence":0,"model_id":"pilot-a1-scalar","model_version":"1","model":0,"optimizer":"sgd-rne-v1","momentum":null,"error_feedback":null,"preprocessing":[201,158,66,217,102,19,24,133,213,116,129,239,146,252,195,53,188,138,37,226,3,155,106,127,77,113,200,75,40,223,251,243],"initialization":[32,50,25,94,79,214,175,41,159,94,202,233,31,174,2,118,216,254,162,104,65,70,243,17,114,142,245,122,17,210,225,112],"local_steps":1,"policy":[137,251,110,24,152,209,150,91,244,209,217,252,193,30,62,254,3,205,63,106,73,191,102,83,110,15,49,114,146,136,55,215],"snapshot":[58,183,18,23,113,185,26,58,142,13,45,253,61,201,217,9,111,120,69,57,109,217,194,131,175,221,125,168,74,159,130,241],"value_kind":"full-state"}"#;
    assert_eq!(
        serde_json::to_vec(&State::new(0)).unwrap(),
        expected_bytes.as_bytes()
    );
    let cases = [
        (
            -32,
            "c65fb74d122e71fc883d5c9fa3c538baa6ff278e95dd5e693fe02b799c892157",
        ),
        (
            0,
            "3727786b7f8a05b67297c2da33ee95501408468968ffd756822651d2aae32b01",
        ),
        (
            8,
            "59301f868323b5c7bd143060caf613aa8c53e25b65a8d66b0f651297a098ff9d",
        ),
        (
            9,
            "949a80f44fc97a753faf749508077c96bba5d7817a93f5240801addb0bf9836d",
        ),
    ];
    for (model, expected) in cases {
        assert_eq!(hex(&State::new(model).id().unwrap()), expected);
    }
    let (preprocessing, snapshot) = synthetic_fixture_digests().unwrap();
    assert_eq!(
        hex(&preprocessing),
        "c99e42d966131885d57481ef92fcc335bc8a25e2039b6a7f4d71c84b28dffbf3"
    );
    assert_eq!(
        hex(&snapshot),
        "3ab7121771b91a3a8e0d2dfd3dc9d9096f7845396dd9c283afdd7da84a9f82f1"
    );
    assert_eq!(
        hex(&pilot_consent_policy_digest().unwrap()),
        "89fb6e1898d1965bf4d1d9fcc11e3efe03cd3f6a49bf66536e0f3172928837d7"
    );
}

#[test]
fn frozen_context_matches_python_known_answer() {
    let round: Round =
        serde_json::from_str(include_str!("../../../specs/vectors/pilot-a1/round.json")).unwrap();
    assert_eq!(round.key_epoch, round.context.key_epoch);
    assert_eq!(round.context.parent, State::new(8));
    assert_eq!(
        hex(&round.context.id().unwrap()),
        "664f5906edd390c81568af14a6e9bdfd2d487b7cc58b5c8df2230cc573c3a9bc"
    );
}
