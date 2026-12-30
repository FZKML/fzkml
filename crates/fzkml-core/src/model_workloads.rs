//! Bounded research relations for the synthetic M5 model workloads.
use crate::{
    ContractError,
    proof::{bound, field, rounded},
    round_even,
};
use ark_bn254::{Bn254, Fr};
use ark_crypto_primitives::crh::sha256::constraints::Sha256Gadget;
use ark_groth16::{Groth16, PreparedVerifyingKey, Proof, ProvingKey, prepare_verifying_key};
use ark_r1cs_std::{
    alloc::AllocVar, boolean::Boolean, convert::ToBitsGadget, eq::EqGadget, fields::fp::FpVar,
    uint8::UInt8,
};
use ark_relations::r1cs::{
    ConstraintSynthesizer, ConstraintSystem, ConstraintSystemRef, SynthesisError,
};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use rand::{RngCore, rngs::OsRng};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::time::Instant;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Relation {
    Median,
    Inference,
    Train,
    Eligibility,
}

/// Initial state of two components, then ten values for each of three clients:
/// message kind (0 delta, 1 full state), declared initial state, weight, one
/// eligibility bit per component, local update and carried-over hidden state.
const ELIGIBILITY_INPUTS: [(i64, i64); 32] = {
    let client = [
        (0, 1),
        (-8, 8),
        (-8, 8),
        (1, 3),
        (0, 1),
        (0, 1),
        (-4, 4),
        (-4, 4),
        (-4, 4),
        (-4, 4),
    ];
    let mut all = [(-8, 8); 32];
    let mut i = 0;
    while i < 30 {
        all[i + 2] = client[i % 10];
        i += 1;
    }
    all
};

impl Relation {
    fn name(self) -> &'static str {
        match self {
            Self::Median => "median",
            Self::Inference => "inference",
            Self::Train => "train",
            Self::Eligibility => "eligibility",
        }
    }

    fn tag(self) -> &'static [u8; 8] {
        match self {
            Self::Median => b"FZKM5MD1",
            Self::Inference => b"FZKM5IF1",
            Self::Train => b"FZKM5TR1",
            Self::Eligibility => b"FZKM5EL1",
        }
    }

    fn bounds(self) -> &'static [(i64, i64)] {
        match self {
            Self::Median => &[(-4, 4); 10],
            Self::Inference => &[(-4, 4), (-4, 4), (-4, 4), (-4, 4), (-2, 2)],
            Self::Train => &[(-4, 4), (-4, 4), (-4, 4), (-4, 4), (-2, 2), (-1, 1)],
            Self::Eligibility => &ELIGIBILITY_INPUTS,
        }
    }

    fn output_bounds(self) -> &'static [(i64, i64)] {
        match self {
            Self::Median => &[(-4, 4); 2],
            Self::Inference => &[(-64, 64)],
            Self::Train => &[(-134, 134); 4],
            // Kind, initial state, then a numerator and an eligible weight per component.
            Self::Eligibility => &[
                (0, 1),
                (-8, 8),
                (-8, 8),
                (-108, 108),
                (1, 9),
                (-108, 108),
                (1, 9),
            ],
        }
    }

    /// Median expects five ordered pairs. The neural relations expect
    /// first-layer weights, second-layer weights, one feature, and (for Train) one label.
    pub fn evaluate(self, input: &[i64]) -> Result<Vec<i64>, ContractError> {
        if input.len() != self.bounds().len()
            || input
                .iter()
                .zip(self.bounds())
                .any(|(v, (a, b))| v < a || v > b)
        {
            return Err(ContractError("m5-input-range-or-shape"));
        }
        if self == Self::Median {
            for pair in input.chunks_exact(2) {
                if pair[0] * pair[0] + pair[1] * pair[1] > 16 {
                    return Err(ContractError("m5-update-norm"));
                }
            }
            return Ok((0..2)
                .map(|axis| {
                    let mut column = [0; 5];
                    for (row, value) in column.iter_mut().enumerate() {
                        *value = input[2 * row + axis];
                    }
                    column.sort_unstable();
                    column[2]
                })
                .collect());
        }
        if self == Self::Eligibility {
            return eligible_state(input);
        }
        let [a, b, c, d, x] = input[..5]
            .try_into()
            .map_err(|_| ContractError("m5-input-shape"))?;
        let z: [i64; 2] = [a * x, b * x];
        let h = z.map(|value| value.max(0));
        let score = c * h[0] + d * h[1];
        if self == Self::Inference {
            return Ok(vec![score]);
        }
        let error = score - input[5];
        let gradients = [
            error * c * x * i64::from(z[0] > 0),
            error * d * x * i64::from(z[1] > 0),
            error * h[0],
            error * h[1],
        ];
        input[..4]
            .iter()
            .zip(gradients)
            .map(|(&w, g)| {
                let step = i64::try_from(round_even(i128::from(g), 4)?)
                    .map_err(|_| ContractError("m5-training-overflow"))?;
                w.checked_sub(step)
                    .ok_or(ContractError("m5-training-overflow"))
            })
            .collect()
    }

    fn bytes(self, input: &[i64]) -> Vec<u8> {
        input
            .iter()
            .zip(self.bounds())
            .map(|(v, (low, _))| {
                u8::try_from(v - low).expect("validated input shifted into one byte")
            })
            .collect()
    }

    fn commitment(self, input: &[i64], blind: &[u8; 32]) -> [u8; 32] {
        let mut hash = Sha256::new();
        hash.update(self.tag());
        hash.update(blind);
        hash.update(self.bytes(input));
        hash.finalize().into()
    }
}

/// The next state of each component is `numerator / eligible weight`. An absent
/// component adds neither a value nor weight, so padding it with zero is a
/// different function.
fn eligible_state(input: &[i64]) -> Result<Vec<i64>, ContractError> {
    let (initial, clients) = input.split_at(2);
    let kind = clients[0];
    let (mut numerator, mut mass) = ([0; 2], [0; 2]);
    for client in clients.chunks_exact(10) {
        if client[0] != kind {
            return Err(ContractError("m5-mixed-message-kind"));
        }
        if client[1..3] != *initial {
            return Err(ContractError("m5-initial-state"));
        }
        let mut squared_norm = 0;
        for axis in 0..2 {
            let (local, hidden) = (client[6 + axis], client[8 + axis]);
            if client[4 + axis] == 0 && (local, hidden) != (0, 0) {
                return Err(ContractError("m5-value-in-absent-component"));
            }
            let delivered = local + hidden;
            squared_norm += delivered * delivered;
            numerator[axis] += client[3] * delivered;
            mass[axis] += client[3] * client[4 + axis];
        }
        if squared_norm > 16 {
            return Err(ContractError("m5-update-norm"));
        }
    }
    if mass.contains(&0) {
        return Err(ContractError("m5-empty-component-cohort"));
    }
    if kind == 0 {
        for axis in 0..2 {
            numerator[axis] += initial[axis] * mass[axis];
        }
    }
    Ok(vec![
        kind,
        initial[0],
        initial[1],
        numerator[0],
        mass[0],
        numerator[1],
        mass[1],
    ])
}

type Cs = ConstraintSystemRef<Fr>;

/// The integer component supplies witness assignments. Only the field expression
/// participates in constraints; each comparison and rounding witness is checked.
#[derive(Clone)]
struct Wire {
    integer: i64,
    var: FpVar<Fr>,
}

impl Wire {
    fn allocate(cs: Cs, integer: i64) -> Result<Self, SynthesisError> {
        let var = FpVar::new_witness(cs, || Ok(field(integer.into())))?;
        Ok(Self { integer, var })
    }

    fn add(&self, rhs: &Self) -> Self {
        Self {
            integer: self.integer + rhs.integer,
            var: &self.var + &rhs.var,
        }
    }

    fn sub(&self, rhs: &Self) -> Self {
        Self {
            integer: self.integer - rhs.integer,
            var: &self.var - &rhs.var,
        }
    }

    fn mul(&self, rhs: &Self) -> Self {
        Self {
            integer: self.integer * rhs.integer,
            var: &self.var * &rhs.var,
        }
    }

    fn range(&self, cs: Cs, low: i64, high: i64) -> Result<(), SynthesisError> {
        bound(cs, &self.var, self.integer.into(), low.into(), high.into())?;
        Ok(())
    }

    fn divide_four(&self, cs: Cs) -> Result<Self, SynthesisError> {
        let var = rounded(
            cs,
            &self.var,
            self.integer.into(),
            &FpVar::Constant(field(4)),
            4,
            4,
        )?;
        let integer = i64::try_from(
            round_even(self.integer.into(), 4).map_err(|_| SynthesisError::Unsatisfiable)?,
        )
        .map_err(|_| SynthesisError::Unsatisfiable)?;
        Ok(Self { integer, var })
    }
}

// Equivalent witnesses on a tie produce identical sorted values. No source
// identity or input permutation is published.
fn ordered(cs: Cs, a: &Wire, b: &Wire) -> Result<(Wire, Wire), SynthesisError> {
    ordered_as(cs, a, b, a.integer > b.integer)
}

/// `swaps` is the prover's free choice. The range check must refuse a wrong one.
fn ordered_as(cs: Cs, a: &Wire, b: &Wire, swaps: bool) -> Result<(Wire, Wire), SynthesisError> {
    let swap = Boolean::new_witness(cs.clone(), || Ok(swaps))?;
    let (low, high) = if swaps { (b, a) } else { (a, b) };
    let low = Wire {
        integer: low.integer,
        var: swap.select(&b.var, &a.var)?,
    };
    let high = Wire {
        integer: high.integer,
        var: swap.select(&a.var, &b.var)?,
    };
    high.sub(&low).range(cs, 0, 8)?;
    Ok((low, high))
}

fn median(cs: Cs, input: &[Wire]) -> Result<Vec<Wire>, SynthesisError> {
    for pair in input.chunks_exact(2) {
        pair[0]
            .mul(&pair[0])
            .add(&pair[1].mul(&pair[1]))
            .range(cs.clone(), 0, 16)?;
    }
    (0..2)
        .map(|axis| {
            let mut column: Vec<_> = input.iter().skip(axis).step_by(2).cloned().collect();
            for end in (1..column.len()).rev() {
                for i in 0..end {
                    let (low, high) = ordered(cs.clone(), &column[i], &column[i + 1])?;
                    column[i] = low;
                    column[i + 1] = high;
                }
            }
            Ok(column[2].clone())
        })
        .collect()
}

fn relu(cs: Cs, input: &Wire) -> Result<(Wire, Wire), SynthesisError> {
    relu_as(cs, input, input.integer > 0)
}

/// `is_active` is the prover's free choice. The two ranges must refuse a wrong one.
fn relu_as(cs: Cs, input: &Wire, is_active: bool) -> Result<(Wire, Wire), SynthesisError> {
    let active = Wire {
        integer: i64::from(is_active),
        var: FpVar::from(Boolean::new_witness(cs.clone(), || Ok(is_active))?),
    };
    let value = active.mul(input);
    // Active implies z >= 1. Inactive implies z <= 0, including the kink.
    value.sub(&active).range(cs.clone(), 0, 7)?;
    input.sub(&value).range(cs, -8, 0)?;
    Ok((value, active))
}

fn neural(cs: Cs, relation: Relation, x: &[Wire]) -> Result<Vec<Wire>, SynthesisError> {
    let (h0, active0) = relu(cs.clone(), &x[0].mul(&x[4]))?;
    let (h1, active1) = relu(cs.clone(), &x[1].mul(&x[4]))?;
    let score = h0.mul(&x[2]).add(&h1.mul(&x[3]));
    if relation == Relation::Inference {
        return Ok(vec![score]);
    }
    let error = score.sub(&x[5]);
    let gradients = [
        error.mul(&x[2]).mul(&x[4]).mul(&active0),
        error.mul(&x[3]).mul(&x[4]).mul(&active1),
        error.mul(&h0),
        error.mul(&h1),
    ];
    x.iter()
        .take(4)
        .zip(gradients)
        .map(|(w, g)| Ok(w.sub(&g.divide_four(cs.clone())?)))
        .collect()
}

/// The circuit form of `eligible_state`.
fn eligibility(cs: Cs, input: &[Wire]) -> Result<Vec<Wire>, SynthesisError> {
    let (initial, clients) = input.split_at(2);
    let kind = &clients[0];
    let zero = Wire {
        integer: 0,
        var: FpVar::Constant(field(0)),
    };
    let one = Wire {
        integer: 1,
        var: FpVar::Constant(field(1)),
    };
    let mut numerator = [zero.clone(), zero.clone()];
    let mut mass = [zero.clone(), zero.clone()];
    for client in clients.chunks_exact(10) {
        client[0].var.enforce_equal(&kind.var)?;
        let mut squared_norm = zero.clone();
        for axis in 0..2 {
            client[1 + axis].var.enforce_equal(&initial[axis].var)?;
            let (weight, eligible) = (&client[3], &client[4 + axis]);
            let absent = one.sub(eligible);
            for value in [&client[6 + axis], &client[8 + axis]] {
                absent.mul(value).var.enforce_equal(&zero.var)?;
            }
            let delivered = client[6 + axis].add(&client[8 + axis]);
            squared_norm = squared_norm.add(&delivered.mul(&delivered));
            numerator[axis] = numerator[axis].add(&weight.mul(&delivered));
            mass[axis] = mass[axis].add(&weight.mul(eligible));
        }
        squared_norm.range(cs.clone(), 0, 16)?;
    }
    let is_delta = one.sub(kind);
    // The public output range refuses an empty cohort: each weight is at least 1.
    let mut output = vec![kind.clone(), initial[0].clone(), initial[1].clone()];
    for axis in 0..2 {
        let start = is_delta.mul(&initial[axis]).mul(&mass[axis]);
        output.push(numerator[axis].add(&start));
        output.push(mass[axis].clone());
    }
    Ok(output)
}

#[derive(Clone)]
struct Workload {
    relation: Relation,
    input: Vec<i64>,
    blind: [u8; 32],
    statement: Statement,
}

#[derive(Clone, Debug)]
pub struct Statement {
    pub commitment: [u8; 32],
    pub output: Vec<i64>,
}

impl Statement {
    fn fields(&self) -> Vec<Fr> {
        self.commitment
            .iter()
            .map(|v| field(i128::from(*v)))
            .chain(self.output.iter().map(|v| field(i128::from(*v))))
            .collect()
    }
}

impl ConstraintSynthesizer<Fr> for Workload {
    fn generate_constraints(self, cs: Cs) -> Result<(), SynthesisError> {
        let bytes = self.relation.bytes(&self.input);
        self.constrain(cs, bytes)
    }
}

impl Workload {
    /// `bytes` is the committed message, a free witness. The circuit must tie
    /// each byte to the input wire that the relation computes on.
    fn constrain(self, cs: Cs, bytes: Vec<u8>) -> Result<(), SynthesisError> {
        if self.input.len() != self.relation.bounds().len()
            || self.statement.output.len() != self.relation.output_bounds().len()
        {
            return Err(SynthesisError::Unsatisfiable);
        }
        let root = self
            .statement
            .commitment
            .iter()
            .map(|&byte| {
                let byte_var = FpVar::new_input(cs.clone(), || Ok(field(byte.into())))?;
                Ok(UInt8::from_bits_le(&bound(
                    cs.clone(),
                    &byte_var,
                    byte.into(),
                    0,
                    255,
                )?))
            })
            .collect::<Result<Vec<_>, SynthesisError>>()?;
        let mut message = UInt8::constant_vec(self.relation.tag());
        message.extend(UInt8::new_witness_vec(cs.clone(), &self.blind)?);
        let mut input_vars = Vec::with_capacity(self.input.len());
        for ((integer, &(low, high)), byte) in
            self.input.iter().zip(self.relation.bounds()).zip(bytes)
        {
            let wire = Wire::allocate(cs.clone(), *integer)?;
            wire.range(cs.clone(), low, high)?;
            let byte_var = UInt8::new_witness(cs.clone(), || Ok(byte))?;
            Boolean::le_bits_to_fp(&byte_var.to_bits_le()?)?
                .enforce_equal(&(&wire.var - field(low.into())))?;
            message.push(byte_var);
            input_vars.push(wire);
        }
        Sha256Gadget::digest(&message)?.0.enforce_equal(&root)?;

        let result = match self.relation {
            Relation::Median => median(cs.clone(), &input_vars)?,
            Relation::Eligibility => eligibility(cs.clone(), &input_vars)?,
            r => neural(cs.clone(), r, &input_vars)?,
        };
        for ((wire, value), &(low, high)) in result
            .iter()
            .zip(self.statement.output)
            .zip(self.relation.output_bounds())
        {
            let public = FpVar::new_input(cs.clone(), || Ok(field(value.into())))?;
            bound(cs.clone(), &public, value.into(), low.into(), high.into())?;
            wire.var.enforce_equal(&public)?;
        }
        Ok(())
    }

    fn new(relation: Relation, input: &[i64], blind: [u8; 32]) -> Result<Self, ContractError> {
        let output = relation.evaluate(input)?;
        let statement = Statement {
            commitment: relation.commitment(input, &blind),
            output,
        };
        Ok(Self {
            relation,
            input: input.to_vec(),
            blind,
            statement,
        })
    }
}

/// A verifier holds only the pinned prepared key and relation. Callers must trust
/// the public statement (including its precommitted payload root) independently.
pub struct Verifier {
    relation: Relation,
    key: PreparedVerifyingKey<Bn254>,
}

impl Verifier {
    pub fn verify(&self, statement: &Statement, proof_bytes: &[u8]) -> Result<bool, ContractError> {
        if proof_bytes.len() != 128
            || statement.output.len() != self.relation.output_bounds().len()
            || statement
                .output
                .iter()
                .zip(self.relation.output_bounds())
                .any(|(v, (a, b))| v < a || v > b)
        {
            return Ok(false);
        }
        let proof = Proof::<Bn254>::deserialize_compressed(proof_bytes)
            .map_err(|_| ContractError("m5-proof-encoding"))?;
        let mut canonical = Vec::new();
        proof
            .serialize_compressed(&mut canonical)
            .map_err(|_| ContractError("m5-proof-encoding"))?;
        if canonical != proof_bytes {
            return Ok(false);
        }
        Groth16::<Bn254>::verify_proof(&self.key, &proof, &statement.fields())
            .map_err(|_| ContractError("m5-verification"))
    }
}

pub struct Prover {
    relation: Relation,
    key: ProvingKey<Bn254>,
    pub constraints: usize,
}

impl Prover {
    /// Generates a new circuit-specific key using OS entropy for local research.
    pub fn setup(relation: Relation) -> Result<(Self, Verifier), ContractError> {
        // Any valid input gives the same constraints; zero weights are not valid.
        let input = match relation {
            Relation::Eligibility => ELIGIBLE_DELTA.to_vec(),
            _ => vec![0; relation.bounds().len()],
        };
        let circuit = Workload::new(relation, &input, [0; 32])?;
        let cs = ConstraintSystem::new_ref();
        circuit
            .clone()
            .generate_constraints(cs.clone())
            .map_err(|_| ContractError("m5-synthesis"))?;
        let constraints = cs.num_constraints();
        drop(cs);
        let key = Groth16::<Bn254>::generate_random_parameters_with_reduction(circuit, &mut OsRng)
            .map_err(|_| ContractError("m5-setup"))?;
        let verifier = Verifier {
            relation,
            key: prepare_verifying_key(&key.vk),
        };
        Ok((
            Self {
                relation,
                key,
                constraints,
            },
            verifier,
        ))
    }

    pub fn prove(&self, input: &[i64]) -> Result<(Statement, Vec<u8>), ContractError> {
        let mut blind = [0; 32];
        OsRng
            .try_fill_bytes(&mut blind)
            .map_err(|_| ContractError("m5-entropy"))?;
        let circuit = Workload::new(self.relation, input, blind)?;
        let statement = circuit.statement.clone();
        let proof =
            Groth16::<Bn254>::create_random_proof_with_reduction(circuit, &self.key, &mut OsRng)
                .map_err(|_| ContractError("m5-proving"))?;
        let mut proof_bytes = Vec::new();
        proof
            .serialize_compressed(&mut proof_bytes)
            .map_err(|_| ContractError("m5-proof-encoding"))?;
        Ok((statement, proof_bytes))
    }
}

pub const RELATIONS: [Relation; 4] = [
    Relation::Median,
    Relation::Inference,
    Relation::Train,
    Relation::Eligibility,
];

/// One public synthetic input. The same key proves every case of a relation.
#[derive(Clone, Copy, Debug)]
pub struct Case {
    pub id: &'static str,
    pub relation: Relation,
    pub input: &'static [i64],
}

/// Client 1 lacks component 1 and client 3 lacks component 0.
#[rustfmt::skip]
const ELIGIBLE_DELTA: [i64; 32] = [
    1, -2,
    0, 1, -2, 1, 1, 0, 1, 0, 1, 0,
    0, 1, -2, 1, 1, 1, 2, 1, 0, 2,
    0, 1, -2, 2, 0, 1, 0, -2, 0, 1,
];

/// The same messages, declared as full states.
#[rustfmt::skip]
const ELIGIBLE_FULL_STATE: [i64; 32] = [
    1, -2,
    1, 1, -2, 1, 1, 0, 1, 0, 1, 0,
    1, 1, -2, 1, 1, 1, 2, 1, 0, 2,
    1, 1, -2, 2, 0, 1, 0, -2, 0, 1,
];

/// The first three inputs are retained from #129. The others add the zero-ReLU
/// branch (#90), correctly executed but harmful updates (#53) and heterogeneous
/// eligibility (#88).
pub const CASES: [Case; 10] = [
    Case {
        id: "median-retained",
        relation: Relation::Median,
        input: &[1, 0, 1, 1, 0, 1, 1, 0, -4, 0],
    },
    Case {
        id: "median-opposing-positive",
        relation: Relation::Median,
        input: &[3, 2, 3, 2, -3, -2, -3, -2, 3, 2],
    },
    Case {
        id: "median-opposing-negative",
        relation: Relation::Median,
        input: &[3, 2, 3, 2, -3, -2, -3, -2, -3, -2],
    },
    Case {
        id: "inference-retained",
        relation: Relation::Inference,
        input: &[1, 1, -2, 1, 2],
    },
    Case {
        id: "train-retained",
        relation: Relation::Train,
        input: &[1, 1, -2, 1, 2, 1],
    },
    Case {
        id: "train-zero-relu",
        relation: Relation::Train,
        input: &[0, 1, 2, 1, 2, 1],
    },
    Case {
        id: "train-clean-label",
        relation: Relation::Train,
        input: &[1, 2, -1, 2, 1, 1],
    },
    Case {
        id: "train-flipped-label",
        relation: Relation::Train,
        input: &[1, 2, -1, 2, 1, -1],
    },
    Case {
        id: "eligibility-delta",
        relation: Relation::Eligibility,
        input: &ELIGIBLE_DELTA,
    },
    Case {
        id: "eligibility-full-state",
        relation: Relation::Eligibility,
        input: &ELIGIBLE_FULL_STATE,
    },
];

#[derive(Debug, Serialize)]
pub struct Measurement {
    pub id: &'static str,
    pub output: Vec<i64>,
    pub witness_and_proving_seconds: f64,
    pub verification_seconds: f64,
    pub proof_bytes: usize,
    pub rejected: Vec<&'static str>,
}

#[derive(Debug, Serialize)]
pub struct RelationRun {
    pub relation: &'static str,
    pub constraint_count: usize,
    pub setup_seconds: f64,
    pub cases: Vec<Measurement>,
}

/// Sets up one key, proves every case of the relation and requires each
/// substitution to be rejected. An accepted substitution is an error, never a
/// recorded result.
pub fn measure(relation: Relation) -> Result<RelationRun, ContractError> {
    let start = Instant::now();
    let (prover, verifier) = Prover::setup(relation)?;
    let setup_seconds = start.elapsed().as_secs_f64();
    let (_, other_key) = Prover::setup(relation)?;
    let mut previous: Option<Vec<u8>> = None;
    let mut cases = Vec::new();
    for case in CASES.iter().filter(|case| case.relation == relation) {
        let start = Instant::now();
        let (statement, proof) = prover.prove(case.input)?;
        let witness_and_proving_seconds = start.elapsed().as_secs_f64();
        let start = Instant::now();
        if !verifier.verify(&statement, &proof)? {
            return Err(ContractError("m5-honest-proof-rejected"));
        }
        let verification_seconds = start.elapsed().as_secs_f64();
        let mut rejected = Vec::new();
        let mut reject = |name, accepted| {
            if accepted {
                return Err(ContractError("m5-mutant-accepted"));
            }
            rejected.push(name);
            Ok(())
        };
        for index in 0..statement.output.len() {
            let mut changed = statement.clone();
            changed.output[index] += if changed.output[index] > 0 { -1 } else { 1 };
            reject("output", verifier.verify(&changed, &proof)?)?;
        }
        let mut changed = statement.clone();
        changed.commitment[0] ^= 1;
        reject("commitment", verifier.verify(&changed, &proof)?)?;
        // An undecodable point is an error; neither outcome accepts the proof.
        reject(
            "malformed-proof",
            verifier.verify(&statement, &[255; 128]).unwrap_or(false),
        )?;
        reject(
            "truncated-proof",
            verifier.verify(&statement, &proof[..127])?,
        )?;
        reject("other-key", other_key.verify(&statement, &proof)?)?;
        if let Some(earlier) = previous.replace(proof.clone()) {
            reject("other-case-proof", verifier.verify(&statement, &earlier)?)?;
        }
        cases.push(Measurement {
            id: case.id,
            output: statement.output,
            witness_and_proving_seconds,
            verification_seconds,
            proof_bytes: proof.len(),
            rejected,
        });
    }
    Ok(RelationRun {
        relation: relation.name(),
        constraint_count: prover.constraints,
        setup_seconds,
        cases,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn case(id: &str) -> &'static [i64] {
        CASES.iter().find(|case| case.id == id).unwrap().input
    }

    fn satisfied(workload: Workload) -> bool {
        let cs = ConstraintSystem::new_ref();
        workload.generate_constraints(cs.clone()).unwrap();
        cs.is_satisfied().unwrap()
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn every_case_has_a_real_proof_and_rejects_substitutions() {
        let mut proved = 0;
        for relation in RELATIONS {
            for case in measure(relation).unwrap().cases {
                assert!(case.rejected.len() > 4);
                proved += 1;
            }
        }
        assert_eq!(proved, CASES.len());
    }

    #[test]
    fn independent_golden_outputs() {
        // Checked outside Rust by tests/test_s05_model_workloads.py.
        for (id, output) in [
            ("median-retained", vec![1, 0]),
            ("median-opposing-positive", vec![3, 2]),
            ("median-opposing-negative", vec![-3, -2]),
            ("inference-retained", vec![-2]),
            ("train-retained", vec![-2, 3, 0, 3]),
            ("train-zero-relu", vec![0, 1, 2, 1]),
            ("train-clean-label", vec![1, 1, -1, 1]),
            ("train-flipped-label", vec![2, 0, -2, 0]),
            ("eligibility-delta", vec![0, 1, -2, 6, 2, -5, 3]),
            ("eligibility-full-state", vec![1, 1, -2, 4, 2, 1, 3]),
        ] {
            let case = CASES.iter().find(|case| case.id == id).unwrap();
            assert_eq!(case.relation.evaluate(case.input).unwrap(), output, "{id}");
        }
    }

    #[test]
    fn invalid_norm_and_shape_are_rejected() {
        let mut updates = case("median-retained").to_vec();
        updates[..2].copy_from_slice(&[4, 4]);
        assert!(Relation::Median.evaluate(&updates).is_err());
        assert!(Relation::Train.evaluate(&[1, 1, -2, 1, 2]).is_err());
    }

    #[test]
    fn every_output_and_the_commitment_are_constrained() {
        for case in &CASES {
            let honest = Workload::new(case.relation, case.input, [27; 32]).unwrap();
            assert!(satisfied(honest.clone()), "{}", case.id);
            for index in 0..honest.statement.output.len() {
                for change in [-1, 1] {
                    let mut wrong = honest.clone();
                    wrong.statement.output[index] += change;
                    assert!(!satisfied(wrong), "{} output {index}", case.id);
                }
            }
            let mut wrong = honest;
            wrong.statement.commitment[31] ^= 1;
            assert!(!satisfied(wrong), "{} commitment", case.id);
        }
    }

    #[test]
    fn unclipped_update_is_rejected_by_the_circuit() {
        // Native evaluation refuses this input, so build the witness by hand:
        // the median and commitment are right and only the norm bound fails.
        let mut input = case("median-retained").to_vec();
        input[8..].copy_from_slice(&[-4, 4]);
        let blind = [3; 32];
        let workload = Workload {
            relation: Relation::Median,
            statement: Statement {
                commitment: Relation::Median.commitment(&input, &blind),
                output: vec![1, 1],
            },
            input,
            blind,
        };
        assert!(!satisfied(workload));
    }

    #[test]
    fn committed_bytes_must_be_the_computed_input() {
        // Every other check holds: the commitment opens to `committed` and the
        // output is right for `computed`.
        for (relation, committed, computed) in [
            (
                Relation::Median,
                case("median-opposing-positive"),
                case("median-opposing-negative"),
            ),
            (
                Relation::Train,
                case("train-clean-label"),
                case("train-flipped-label"),
            ),
            (Relation::Inference, &[1, 1, -2, 1, 2][..], &[1, 1, 2, 1, 2]),
        ] {
            let blind = [9; 32];
            let mut workload = Workload::new(relation, computed, blind).unwrap();
            workload.statement.commitment = relation.commitment(committed, &blind);
            let cs = ConstraintSystem::new_ref();
            workload
                .constrain(cs.clone(), relation.bytes(committed))
                .unwrap();
            assert!(!cs.is_satisfied().unwrap(), "{relation:?}");
        }
    }

    #[test]
    fn input_outside_its_range_is_rejected_by_the_circuit() {
        // x=3 exceeds [-2,2]. Its byte, commitment and score are consistent.
        let input = vec![1, 0, 1, 0, 3];
        let blind = [5; 32];
        let workload = Workload {
            relation: Relation::Inference,
            statement: Statement {
                commitment: Relation::Inference.commitment(&input, &blind),
                output: vec![3],
            },
            input,
            blind,
        };
        assert!(!satisfied(workload));
    }

    #[test]
    fn harmful_label_step_cannot_be_passed_off_as_the_clean_step() {
        // Both steps are correctly executed. Execution proofs separate either
        // of them from a wrong execution, not from each other's data quality.
        let clean = Workload::new(Relation::Train, case("train-clean-label"), [1; 32]).unwrap();
        let mut swapped =
            Workload::new(Relation::Train, case("train-flipped-label"), [1; 32]).unwrap();
        assert!(satisfied(clean.clone()) && satisfied(swapped.clone()));
        swapped.statement.output = clean.statement.output;
        assert!(!satisfied(swapped));
    }

    /// A witness that native evaluation refuses, with the given public output.
    fn eligibility_witness(changes: &[(usize, i64)], output: [i64; 7]) -> Workload {
        let mut input = ELIGIBLE_DELTA.to_vec();
        for &(index, value) in changes {
            input[index] = value;
        }
        let blind = [7; 32];
        Workload {
            relation: Relation::Eligibility,
            statement: Statement {
                commitment: Relation::Eligibility.commitment(&input, &blind),
                output: output.to_vec(),
            },
            input,
            blind,
        }
    }

    // Each output is the one the circuit would compute if the check named in
    // the row were absent, so no other check can refuse it.
    #[test]
    fn each_eligibility_rule_is_enforced() {
        for (rule, changes, output) in [
            (
                "m5-mixed-message-kind",
                &[(12, 1)][..],
                [0, 1, -2, 6, 2, -5, 3],
            ),
            ("m5-initial-state", &[(23, 0)], [0, 1, -2, 6, 2, -5, 3]),
            // Client 1 is not eligible for component 1.
            (
                "m5-value-in-absent-component",
                &[(9, 2)],
                [0, 1, -2, 6, 2, -3, 3],
            ),
            (
                "m5-value-in-absent-component",
                &[(11, 2)],
                [0, 1, -2, 6, 2, -3, 3],
            ),
            // The local update alone is within the bound; hidden state exceeds it.
            ("m5-update-norm", &[(10, 4)], [0, 1, -2, 9, 2, -5, 3]),
            (
                "m5-empty-component-cohort",
                &[(6, 0), (8, 0), (10, 0), (16, 0), (18, 0)],
                [0, 1, -2, 0, 0, -5, 3],
            ),
        ] {
            let workload = eligibility_witness(changes, output);
            let native = Relation::Eligibility.evaluate(&workload.input);
            assert_eq!(native.unwrap_err().0, rule);
            assert!(!satisfied(workload), "{rule}");
        }
    }

    #[test]
    fn zero_padding_has_another_denominator_and_is_refused() {
        let honest = [0, 1, -2, 6, 2, -5, 3];
        assert!(satisfied(eligibility_witness(&[], honest)));
        // Padding counts every client: the total weight is 4 in both components.
        assert!(!satisfied(eligibility_witness(
            &[],
            [0, 1, -2, 8, 4, -7, 4]
        )));
        // Relabelling a delta release as a full state is refused.
        assert!(!satisfied(eligibility_witness(
            &[],
            [1, 1, -2, 6, 2, -5, 3]
        )));
    }

    // Both tests give the prover a wrong branch and a witness that is otherwise
    // consistent with it, so only the branch's own range check can refuse it.
    #[test]
    fn wrong_relu_branch_is_unsatisfiable() {
        for z in -8_i64..=8 {
            for claimed in [false, true] {
                let cs = ConstraintSystem::new_ref();
                let wire = Wire::allocate(cs.clone(), z).unwrap();
                relu_as(cs.clone(), &wire, claimed).unwrap();
                assert_eq!(cs.is_satisfied().unwrap(), claimed == (z > 0), "{z}");
            }
        }
    }

    #[test]
    fn wrong_sort_order_is_unsatisfiable() {
        for a in -4_i64..=4 {
            for b in -4..=4 {
                for swaps in [false, true] {
                    let cs = ConstraintSystem::new_ref();
                    let left = Wire::allocate(cs.clone(), a).unwrap();
                    let right = Wire::allocate(cs.clone(), b).unwrap();
                    ordered_as(cs.clone(), &left, &right, swaps).unwrap();
                    let sorted = if swaps { b <= a } else { a <= b };
                    assert_eq!(cs.is_satisfied().unwrap(), sorted, "{a} {b} {swaps}");
                }
            }
        }
    }
}
