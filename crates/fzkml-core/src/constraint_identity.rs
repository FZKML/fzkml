//! Identity of a compiled constraint system, for the dependency acceptance suite
//! (`docs/DEPENDENCY-ACCEPTANCE.md`). A dependency change that alters a circuit changes a
//! digest pinned in `specs/dependency-acceptance-v1.json`; equal digests mean the same
//! R1CS and the same assignment for the fixed witness, so old keys and proofs still name
//! the same statement. It says nothing about whether the relation is the right one.
use ark_bn254::Fr;
use ark_ff::{BigInteger, PrimeField};
use ark_relations::r1cs::{
    ConstraintMatrices, ConstraintSynthesizer, ConstraintSystem, OptimizationGoal,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

fn number(hash: &mut Sha256, value: usize) {
    hash.update((value as u64).to_le_bytes());
}
fn hexed(hash: Sha256) -> String {
    crate::aggregation::hex(&hash.finalize())
}
/// SHA-256 over the variable and constraint counts and the sparse rows of A, B and C.
/// Every integer is a little-endian u64, every coefficient 32 little-endian bytes.
fn matrices_digest(m: &ConstraintMatrices<Fr>) -> String {
    let mut hash = Sha256::new();
    hash.update(b"FZKML/r1cs-identity/v1\0");
    for count in [
        m.num_instance_variables,
        m.num_witness_variables,
        m.num_constraints,
    ] {
        number(&mut hash, count);
    }
    for matrix in [&m.a, &m.b, &m.c] {
        number(&mut hash, matrix.len());
        for row in matrix {
            number(&mut hash, row.len());
            for (coefficient, column) in row {
                hash.update(coefficient.into_bigint().to_bytes_le());
                number(&mut hash, *column);
            }
        }
    }
    hexed(hash)
}
fn assignment_digest(values: &[Fr]) -> String {
    let mut hash = Sha256::new();
    hash.update(b"FZKML/r1cs-assignment/v1\0");
    number(&mut hash, values.len());
    for value in values {
        hash.update(value.into_bigint().to_bytes_le());
    }
    hexed(hash)
}

/// Compiles `circuit` as the Groth16 setup and prover do; returns its record and inputs.
pub(crate) fn compile(circuit: impl ConstraintSynthesizer<Fr>) -> (Value, Vec<Fr>) {
    let cs = ConstraintSystem::new_ref();
    cs.set_optimization_goal(OptimizationGoal::Constraints);
    circuit.generate_constraints(cs.clone()).unwrap();
    cs.finalize();
    assert!(cs.is_satisfied().unwrap());
    let matrices = cs.to_matrices().unwrap();
    let system = cs.borrow().unwrap();
    let record = json!({
        "constraints": matrices.num_constraints,
        "instance_variables": matrices.num_instance_variables,
        "witness_variables": matrices.num_witness_variables,
        "matrices": matrices_digest(&matrices),
        "fixed_public_inputs": assignment_digest(&system.instance_assignment),
        "fixed_witness": assignment_digest(&system.witness_assignment),
    });
    (record, system.instance_assignment[1..].to_vec())
}

/// `fixed` must give the pinned record. `other`, another valid witness, must give the same
/// matrices: setup and proving compile different witnesses and have to agree.
pub(crate) fn check<C: ConstraintSynthesizer<Fr>>(name: &str, fixed: C, other: C) -> Vec<Fr> {
    let pins: Value =
        serde_json::from_str(include_str!("../../../specs/dependency-acceptance-v1.json")).unwrap();
    let (record, inputs) = compile(fixed);
    let (second, _) = compile(other);
    assert_eq!(record["matrices"], second["matrices"], "{name}");
    assert_ne!(record["fixed_witness"], second["fixed_witness"], "{name}");
    assert_eq!(record, pins["constraint_systems"][name], "{name}");
    inputs
}
