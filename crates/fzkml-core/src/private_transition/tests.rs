use super::*;
use crate::proof::rounded;
use ark_bn254::{Fq2, G1Affine, G2Affine};
use ark_ff::{Field, UniformRand};
use ark_r1cs_std::R1CSVar;
use ark_relations::r1cs::ConstraintSystem;
use rand::{SeedableRng, rngs::StdRng};

pub(super) fn fixture() -> Batch {
    Batch {
        w: 8,
        x: [16, -8, 24],
        y: [16, -16, 8],
        counts: [1, 2, 1],
    }
}
pub(super) fn opening(batch: Batch) -> Opening {
    Opening {
        batch,
        model_blinding: [11; 32],
        data_blinding: [19; 32],
    }
}
fn satisfied(circuit: PrivateCircuit) -> bool {
    let cs = ConstraintSystem::new_ref();
    circuit
        .generate_constraints(cs.clone())
        .expect("synthesize public test fixture");
    cs.is_satisfied().expect("check")
}

#[test]
fn canonical_context_and_statement_are_unambiguous() {
    let b = fixture();
    let s = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
    assert_eq!(
        Context::decode(&s.context.encode()).expect("decode"),
        s.context
    );
    assert_eq!(Statement::decode(&s.encode()).expect("decode"), s);
    for length in [0, 1, STATEMENT_BYTES - 1, STATEMENT_BYTES + 1] {
        assert!(Statement::decode(&vec![0; length]).is_err());
    }
    let mut duplicate = s.context.clone();
    duplicate.roster[1] = duplicate.roster[0];
    assert!(Context::decode(&duplicate.encode()).is_err());
    for offset in [124, 156, 188, 220, 252] {
        let mut bytes = s.context.encode();
        bytes[offset] ^= 1;
        assert!(Context::decode(&bytes).is_err());
    }
    let mut swapped = s.context.clone();
    swapped.roster.swap(0, 1);
    assert_ne!(hash(&swapped.encode()), hash(&s.context.encode()));
}

#[test]
fn actual_private_circuit_binds_model_data_initialization_and_output() {
    let b = fixture();
    let original = opening(b);
    let statement = original.statement(Context::synthetic([5; 32], b.counts), 9);
    assert!(satisfied(PrivateCircuit::new(
        original.clone(),
        evaluate(&b).expect("eval"),
        statement.clone()
    )));
    // The output is unique in the intended relation. Removing its equality admits 10.
    let mut wrong = statement.clone();
    wrong.output = 10;
    let mut output_mutant =
        PrivateCircuit::new(original.clone(), evaluate(&b).expect("eval"), wrong);
    assert!(!satisfied(output_mutant.clone()));
    output_mutant.fault = Some(TestFault::OmitOutputEquality);
    assert!(satisfied(output_mutant));
    // Same committed initialization (8), actual arithmetic initialization (9).
    let mut bad_model = original.clone();
    bad_model.batch.w = 9;
    let bad_witness = evaluate(&bad_model.batch).expect("eval");
    assert_eq!(bad_witness.output, 10);
    let mut wrong = statement.clone();
    wrong.output = bad_witness.output;
    let mut mutant = PrivateCircuit::new(bad_model, bad_witness, wrong);
    assert!(!satisfied(mutant.clone()));
    mutant.fault = Some(TestFault::DetachedModel(b.w.to_le_bytes()));
    assert!(satisfied(mutant));
    // Same data commitment, changed training data. Only the detached-byte mutant passes.
    let mut bad_data = original;
    bad_data.batch.x[0] = 0;
    let bad_witness = evaluate(&bad_data.batch).expect("eval");
    assert_eq!(bad_witness.output, 8);
    let mut wrong = statement;
    wrong.output = bad_witness.output;
    let mut mutant = PrivateCircuit::new(bad_data, bad_witness, wrong);
    assert!(!satisfied(mutant.clone()));
    mutant.fault = Some(TestFault::DetachedData(data_bytes(&b)));
    assert!(satisfied(mutant));
}

#[test]
fn omitted_remainder_range_and_exception_mutants_have_counterexamples() {
    // Unique-but-wrong: y=x+1 has one y for x=1, yet the intended function is y=x.
    let cs = ConstraintSystem::new_ref();
    let x = FpVar::new_input(cs.clone(), || Ok(field(1))).expect("allocate");
    let y = FpVar::new_witness(cs.clone(), || Ok(field(2))).expect("allocate");
    y.enforce_equal(&(x + field(1))).expect("constraint");
    assert!(cs.is_satisfied().expect("check"));
    assert_ne!(y.value().expect("assigned output"), field(1));
    // Dropping 0<=r<d admits 1=2*1+(-1), with q=1 rather than RNE(1/2)=0.
    let cs = ConstraintSystem::new_ref();
    let q = FpVar::new_witness(cs.clone(), || Ok(field(1))).expect("allocate");
    let r = FpVar::new_witness(cs.clone(), || Ok(field(-1))).expect("allocate");
    (&q * field(2) + &r)
        .enforce_equal(&FpVar::Constant(field(1)))
        .expect("constraint");
    assert!(cs.is_satisfied().expect("check"));
    bound(cs.clone(), &r, -1, 0, 1).expect("bound");
    assert!(!cs.is_satisfied().expect("range must reject"));
    assert_eq!(crate::round_even(1, 2).expect("oracle case"), 0);
    // A missing divisor check turns 0=0*q into an apparent division result.
    let cs = ConstraintSystem::new_ref();
    let q = FpVar::new_witness(cs.clone(), || Ok(field(7))).expect("allocate");
    (&q * field(0))
        .enforce_equal(&FpVar::Constant(field(0)))
        .expect("constraint");
    assert!(cs.is_satisfied().expect("mutant passes"));
    assert!(crate::round_even(0, 0).is_err());
    let cs = ConstraintSystem::new_ref();
    let bad = FpVar::new_witness(cs.clone(), || Ok(field(33))).expect("allocate");
    assert!(cs.is_satisfied().expect("no bound"));
    bound(cs.clone(), &bad, 33, -32, 32).expect("bound");
    assert!(!cs.is_satisfied().expect("strict bound"));
    // The actual shared rounding gadget still gives the intended signed tie result.
    let cs = ConstraintSystem::new_ref();
    let result = rounded(
        cs.clone(),
        &FpVar::Constant(field(-2)),
        -2,
        &FpVar::Constant(field(4)),
        4,
        4,
    )
    .expect("round");
    result
        .enforce_equal(&FpVar::Constant(field(0)))
        .expect("result");
    assert!(cs.is_satisfied().expect("strict relation"));
}

#[test]
fn bounded_seeded_parser_fuzz_and_noncanonical_points_fail_closed() {
    let mut rng = StdRng::seed_from_u64(20261124);
    for _ in 0..256 {
        let length = (rng.next_u32() as usize) % (ENVELOPE_BYTES + 32);
        let mut data = vec![0; length];
        rng.fill_bytes(&mut data);
        assert!(Envelope::decode(&data).is_err());
    }
    let b = fixture();
    let statement = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
    let bytes = Envelope {
        statement,
        proof: [255; 128],
    }
    .encode();
    assert!(Envelope::decode(&bytes).is_err());
    for length in 0..ENVELOPE_BYTES {
        assert!(Envelope::decode(&bytes[..length]).is_err());
    }
    let mut oversized = bytes.to_vec();
    oversized.extend_from_slice(&[0; 32]);
    assert!(Envelope::decode(&oversized).is_err());
}

#[test]
fn on_curve_but_wrong_subgroup_point_is_rejected() {
    let mut rng = StdRng::seed_from_u64(20261125);
    let point = (0..128)
        .find_map(|_| {
            G2Affine::get_point_from_x_unchecked(Fq2::rand(&mut rng), false)
                .filter(|p| !p.is_in_correct_subgroup_assuming_on_curve())
        })
        .expect("seeded on-curve non-subgroup example");
    assert!(point.is_on_curve());
    let invalid = Proof::<Bn254> {
        a: G1Affine::default(),
        b: point,
        c: G1Affine::default(),
    };
    let mut encoded = Vec::new();
    invalid
        .serialize_compressed(&mut encoded)
        .expect("serialize");
    let b = fixture();
    let statement = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
    let bytes = Envelope {
        statement,
        proof: encoded.try_into().expect("fixed proof size"),
    }
    .encode();
    assert!(Envelope::decode(&bytes).is_err());
}

/// RNE arithmetic without the host input/count checks, for adversarial out-of-range
/// witnesses only. `crate::round_even` still bounds the division operands.
pub(super) fn unchecked_witness(b: &Batch) -> Witness {
    let round = |n: i128, d: i128| crate::round_even(n, d).expect("bounded division operands");
    let mut witness = Witness {
        predictions: [0; 3],
        gradients: [0; 3],
        updates: [0; 3],
        output: 0,
    };
    let (mut numerator, mut denominator) = (0_i128, 0_i128);
    for i in 0..3 {
        let prediction = round(i128::from(b.w) * i128::from(b.x[i]), 16);
        let gradient = round((prediction - i128::from(b.y[i])) * i128::from(b.x[i]), 16);
        let update = i128::from(b.w) - round(gradient, 4);
        witness.predictions[i] = prediction as i64;
        witness.gradients[i] = gradient as i64;
        witness.updates[i] = update as i64;
        numerator += update * i128::from(b.counts[i]);
        denominator += i128::from(b.counts[i]);
    }
    witness.output = round(numerator, denominator) as i64;
    witness
}

/// The circuit assigns, under matching commitments, the RNE result of `batch`
/// computed without the host range checks.
pub(super) fn unchecked_circuit(batch: Batch) -> PrivateCircuit {
    let witness = unchecked_witness(&batch);
    let statement =
        opening(batch).statement(Context::synthetic([5; 32], batch.counts), witness.output);
    PrivateCircuit::new(opening(batch), witness, statement)
}

#[test]
fn private_witness_values_are_not_public_inputs() {
    // S01-068: the instance vector is exactly [1] ++ public_inputs(statement), which is
    // derived from the Statement alone; w, x, y and the blindings stay witnesses.
    let b = fixture();
    let statement = opening(b).statement(Context::synthetic([5; 32], b.counts), 9);
    let cs = ConstraintSystem::new_ref();
    PrivateCircuit::new(opening(b), evaluate(&b).expect("eval"), statement.clone())
        .generate_constraints(cs.clone())
        .expect("synthesize");
    assert!(cs.is_satisfied().expect("check"));
    let mut expected = vec![Fr::ONE];
    expected.extend(public_inputs(&statement));
    assert_eq!(
        expected.len(),
        102,
        "one constant plus 101 public field elements"
    );
    let inner = cs.borrow().expect("constraint system");
    assert_eq!(inner.num_instance_variables, 102);
    assert_eq!(inner.instance_assignment, expected);
    // Tail order: counts then output, as in specs/private-transition-v1.json.
    assert_eq!(
        inner.instance_assignment[98..],
        [field(1), field(2), field(1), field(9)]
    );
}

#[test]
fn private_circuit_rejects_out_of_range_private_witness() {
    // S01-074: the in-circuit bounds on the private w, x and y reject +/-33 even when the
    // commitments and every intermediate relation are consistent with that value.
    let ok = fixture();
    assert!(satisfied(unchecked_circuit(ok)));
    let probes = [
        Batch { w: 33, ..ok },
        Batch { w: -33, ..ok },
        Batch {
            x: [16, -33, 24],
            ..ok
        },
        Batch {
            x: [16, 33, 24],
            ..ok
        },
        Batch {
            y: [16, -16, 33],
            ..ok
        },
        Batch {
            y: [-33, -16, 8],
            ..ok
        },
    ];
    for bad in probes {
        assert_eq!(evaluate(&bad).unwrap_err(), ContractError("input-range"));
        assert!(
            !satisfied(unchecked_circuit(bad)),
            "out-of-range witness accepted"
        );
    }
    // The boundary itself stays admissible: the bound is inclusive.
    for edge in [Batch { w: 32, ..ok }, Batch { w: -32, ..ok }] {
        assert!(evaluate(&edge).is_ok());
        assert!(satisfied(unchecked_circuit(edge)));
    }
    let mut statement = opening(ok).statement(Context::synthetic([5; 32], ok.counts), 9);
    for output in [81_i64, -81] {
        statement.output = output;
        assert_eq!(
            Statement::decode(&statement.encode()).unwrap_err(),
            ContractError("output-range")
        );
    }
    for output in [80_i64, -80] {
        statement.output = output;
        assert!(Statement::decode(&statement.encode()).is_ok());
    }
}

/// Dependency acceptance (`docs/DEPENDENCY-ACCEPTANCE.md`).
#[test]
fn compiled_relation_matches_the_pinned_constraint_system() {
    let circuit = |batch: Batch, key: u8| {
        let witness = evaluate(&batch).expect("evaluate");
        let context = Context::synthetic([key; 32], batch.counts);
        let statement = opening(batch).statement(context, witness.output);
        PrivateCircuit::new(opening(batch), witness, statement)
    };
    let fixed = circuit(fixture(), 5);
    let expected = public_inputs(&fixed.statement);
    let other = circuit(
        Batch {
            w: -32,
            x: [32, -32, 7],
            y: [-32, 31, 0],
            counts: [4, 1, 2],
        },
        9,
    );
    let inputs = crate::private::constraint_identity::check("private-transition-v1", fixed, other);
    assert_eq!(inputs, expected);
}
