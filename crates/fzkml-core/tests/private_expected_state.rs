//! Proof-level checks that a genuine proof is accepted only under the verifier's
//! independently trusted `ExpectedTransition` (S01-073), plus end-to-end rejection
//! of substituted relation/contract identifiers (S01-069). Public synthetic fixture;
//! one local Groth16 setup. Conformance evidence only, not a security proof.
use fzkml_core::{Batch, ContractError, private::*};

fn honest() -> Batch {
    Batch {
        w: 8,
        x: [16, -8, 24],
        y: [16, -16, 8],
        counts: [1, 2, 1],
    }
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "four private Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn genuine_proof_for_other_opening_or_model_state_is_refused_under_expected() {
    let session = PrivateSession::setup().expect("setup");
    // S01-068: the verifying key expects exactly the 101 Statement-derived fields.
    assert_eq!(session.public_field_count(), 101);
    let batch = honest();
    let input = batch.encode().expect("encode");
    let context = Context::synthetic(session.key_id(), batch.counts);
    let original = session.prepare(&input, context.clone()).expect("prepare");
    let expected = original.precommit();
    let original_proof = session.prove(original).expect("prove");
    assert!(
        session
            .verify(&expected, &original_proof.bytes)
            .expect("verify")
    );

    // (a) Same batch and context, fresh opening: only the two commitments differ.
    let reopened = session.prepare(&input, context.clone()).expect("prepare");
    let reopened_statement = reopened.statement();
    assert_eq!(reopened_statement.context, expected.context);
    assert_ne!(
        reopened_statement.model_commitment,
        expected.model_commitment
    );
    assert_ne!(reopened_statement.data_commitment, expected.data_commitment);
    let reopened_expected = reopened.precommit();
    let reopened_proof = session.prove(reopened).expect("prove");
    assert!(
        session
            .verify(&reopened_expected, &reopened_proof.bytes)
            .expect("verify"),
        "control: genuine proof under its own statement"
    );
    assert!(
        !session
            .verify(&expected, &reopened_proof.bytes)
            .expect("verify"),
        "proof for another opening accepted under the original commitments"
    );

    // (b) Wrong initial model state w = 9 (output 10) under the same context.
    let wrong = Batch { w: 9, ..batch };
    let prepared = session
        .prepare(&wrong.encode().expect("encode"), context)
        .expect("prepare");
    assert_eq!(prepared.statement().output, 10);
    let own = prepared.precommit();
    let proof = session.prove(prepared).expect("prove");
    assert!(
        session.verify(&own, &proof.bytes).expect("verify"),
        "control: genuine proof under its own statement"
    );
    assert!(
        !session.verify(&expected, &proof.bytes).expect("verify"),
        "proof for another initial model state accepted"
    );
    // Only the model commitment would differ if the data commitment were reused:
    // check each commitment comparison on its own with a hand-made expectation.
    let mut model_only = expected.clone();
    model_only.data_commitment = own.data_commitment;
    assert!(!session.verify(&model_only, &proof.bytes).expect("verify"));
    let mut data_only = own.clone();
    data_only.data_commitment = expected.data_commitment;
    assert!(!session.verify(&data_only, &proof.bytes).expect("verify"));
    let mut state = ConsumptionState::new(expected.clone());
    assert_eq!(
        state.accept(&session, &proof.bytes).unwrap_err(),
        ContractError("invalid-transition")
    );
    assert_eq!(state.receipt(), None);
    assert!(state.accept(&session, &original_proof.bytes).is_ok());

    // (c) Substituted relation or contract identifiers in a genuine envelope are
    // refused at decode, under the expected record and under their own precommit.
    let original = Envelope::decode(&original_proof.bytes).expect("decode");
    for field in ["relation", "contract"] {
        let mut changed = Envelope::decode(&original_proof.bytes).expect("decode");
        match field {
            "relation" => changed.statement.context.relation[0] ^= 1,
            _ => changed.statement.context.contract[0] ^= 1,
        }
        assert_ne!(changed.statement, original.statement);
        let bytes = changed.encode();
        assert_eq!(
            Envelope::decode(&bytes).err(),
            Some(ContractError("unsupported-configuration")),
            "{field}"
        );
        assert_eq!(
            session.verify(&expected, &bytes).err(),
            Some(ContractError("unsupported-configuration")),
            "{field}"
        );
        assert_eq!(
            session.verify(&changed.statement.precommit(), &bytes).err(),
            Some(ContractError("unsupported-configuration")),
            "{field}"
        );
    }
}
