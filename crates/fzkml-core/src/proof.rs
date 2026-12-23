//! Local randomized Groth16 setup; all tiny-scenario inputs are PUBLIC.
use crate::{Batch, ContractError, Witness, evaluate};
use ark_bn254::{Bn254, Fr};
use ark_ff::{AdditiveGroup, Field, PrimeField};
use ark_groth16::{Groth16, PreparedVerifyingKey, Proof, ProvingKey, prepare_verifying_key};
use ark_r1cs_std::{
    alloc::{AllocVar, AllocationMode},
    boolean::Boolean,
    eq::EqGadget,
    fields::fp::FpVar,
};
use ark_relations::r1cs::{ConstraintSynthesizer, ConstraintSystemRef, SynthesisError};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use rand::rngs::OsRng;
use sha2::{Digest, Sha256};
use std::time::Instant;

fn domain() -> Fr {
    let digest = Sha256::digest(include_bytes!("../../../specs/numeric-contract-v1.json"));
    Fr::from_le_bytes_mod_order(&digest[..31])
}
pub(crate) fn field(v: i128) -> Fr {
    if v >= 0 {
        Fr::from(v as u128)
    } else {
        -Fr::from(v.unsigned_abs())
    }
}

/// Bound both v-low and high-v by nonnegative bit sums; no field ordering.
pub(crate) fn bound(
    cs: ConstraintSystemRef<Fr>,
    v: &FpVar<Fr>,
    value: i128,
    low: i128,
    high: i128,
) -> Result<Vec<Boolean<Fr>>, SynthesisError> {
    let width = 128 - (high - low).leading_zeros();
    let mut first = Vec::new();
    for (difference, expression) in [
        (value - low, v - field(low)),
        (high - value, FpVar::Constant(field(high)) - v),
    ] {
        let mut sum = FpVar::Constant(Fr::ZERO);
        let mut bits = Vec::new();
        for i in 0..width {
            let bit = Boolean::new_witness(cs.clone(), || Ok(((difference >> i) & 1) != 0))?;
            sum += FpVar::from(bit.clone()) * field(1_i128 << i);
            bits.push(bit);
        }
        sum.enforce_equal(&expression)?;
        if first.is_empty() {
            first = bits;
        }
    }
    Ok(first)
}

pub(crate) fn rounded(
    cs: ConstraintSystemRef<Fr>,
    n: &FpVar<Fr>,
    n_value: i128,
    d: &FpVar<Fr>,
    d_value: i128,
    max_d: i128,
) -> Result<FpVar<Fr>, SynthesisError> {
    let q_value = n_value.div_euclid(d_value);
    let r_value = n_value.rem_euclid(d_value);
    let q = FpVar::new_witness(cs.clone(), || Ok(field(q_value)))?;
    let parity = bound(cs.clone(), &q, q_value, -1024, 1024)?[0].clone();
    let r = FpVar::new_witness(cs.clone(), || Ok(field(r_value)))?;
    bound(cs.clone(), &r, r_value, 0, max_d - 1)?;
    bound(
        cs.clone(),
        &(d - field(1) - &r),
        d_value - 1 - r_value,
        0,
        max_d - 1,
    )?;
    n.enforce_equal(&(d * &q + &r))?;
    let delta_value = 2 * r_value - d_value;
    let delta = &r * field(2) - d;
    let less = Boolean::new_witness(cs.clone(), || Ok(delta_value < 0))?;
    let equal = Boolean::new_witness(cs.clone(), || Ok(delta_value == 0))?;
    let greater = Boolean::new_witness(cs.clone(), || Ok(delta_value > 0))?;
    let l = FpVar::from(less);
    let e = FpVar::from(equal.clone());
    let g = FpVar::from(greater.clone());
    (&l + &e + &g).enforce_equal(&FpVar::Constant(Fr::ONE))?;
    let gap_value = (delta_value.abs() - 1).max(0);
    let gap = FpVar::new_witness(cs.clone(), || Ok(field(gap_value)))?;
    bound(cs, &gap, gap_value, 0, max_d - 1)?;
    ((&delta + field(1) + &gap) * l).enforce_equal(&FpVar::Constant(Fr::ZERO))?;
    (&delta * e).enforce_equal(&FpVar::Constant(Fr::ZERO))?;
    ((delta - field(1) - gap) * g).enforce_equal(&FpVar::Constant(Fr::ZERO))?;
    let increment = greater | (equal & parity);
    Ok(q + FpVar::from(increment))
}

#[derive(Clone)]
struct Circuit {
    batch: Batch,
    witness: Witness,
    claimed: i64,
}
impl ConstraintSynthesizer<Fr> for Circuit {
    fn generate_constraints(self, cs: ConstraintSystemRef<Fr>) -> Result<(), SynthesisError> {
        let domain_input = FpVar::new_input(cs.clone(), || Ok(domain()))?;
        domain_input.enforce_equal(&FpVar::Constant(domain()))?;
        let arithmetic = arithmetic(
            cs.clone(),
            &self.batch,
            &self.witness,
            AllocationMode::Input,
        )?;
        let claimed = FpVar::new_input(cs.clone(), || Ok(field(self.claimed.into())))?;
        bound(cs, &claimed, self.claimed.into(), -80, 80)?;
        arithmetic.output.enforce_equal(&claimed)
    }
}

/// One maintained constraint implementation; visibility is chosen by the proof wrapper.
pub(crate) struct ArithmeticVars {
    pub w: FpVar<Fr>,
    pub x: Vec<FpVar<Fr>>,
    pub y: Vec<FpVar<Fr>>,
    pub output: FpVar<Fr>,
}
pub(crate) fn arithmetic(
    cs: ConstraintSystemRef<Fr>,
    batch: &Batch,
    witness: &Witness,
    visibility: AllocationMode,
) -> Result<ArithmeticVars, SynthesisError> {
    let w = FpVar::new_variable(cs.clone(), || Ok(field(batch.w.into())), visibility)?;
    bound(cs.clone(), &w, batch.w.into(), -32, 32)?;
    let mut numerator = FpVar::Constant(Fr::ZERO);
    let mut denominator = FpVar::Constant(Fr::ZERO);
    let mut num_value = 0_i128;
    let mut den_value = 0_i128;
    let mut xs = Vec::with_capacity(3);
    let mut ys = Vec::with_capacity(3);
    for i in 0..3 {
        let xv = i128::from(batch.x[i]);
        let yv = i128::from(batch.y[i]);
        let cv = i128::from(batch.counts[i]);
        let x = FpVar::new_variable(cs.clone(), || Ok(field(xv)), visibility)?;
        let y = FpVar::new_variable(cs.clone(), || Ok(field(yv)), visibility)?;
        let count = FpVar::new_input(cs.clone(), || Ok(field(cv)))?;
        xs.push(x.clone());
        ys.push(y.clone());
        bound(cs.clone(), &x, xv, -32, 32)?;
        bound(cs.clone(), &y, yv, -32, 32)?;
        bound(cs.clone(), &count, cv, 1, 4)?;
        let prediction = rounded(
            cs.clone(),
            &(&w * &x),
            i128::from(batch.w) * xv,
            &FpVar::Constant(field(16)),
            16,
            16,
        )?;
        bound(
            cs.clone(),
            &prediction,
            witness.predictions[i].into(),
            -64,
            64,
        )?;
        let residual = prediction - y;
        let residual_value = i128::from(witness.predictions[i]) - yv;
        bound(cs.clone(), &residual, residual_value, -96, 96)?;
        let gradient = rounded(
            cs.clone(),
            &(residual * x),
            residual_value * xv,
            &FpVar::Constant(field(16)),
            16,
            16,
        )?;
        bound(
            cs.clone(),
            &gradient,
            witness.gradients[i].into(),
            -192,
            192,
        )?;
        let update = &w
            - rounded(
                cs.clone(),
                &gradient,
                witness.gradients[i].into(),
                &FpVar::Constant(field(4)),
                4,
                4,
            )?;
        bound(cs.clone(), &update, witness.updates[i].into(), -80, 80)?;
        numerator += update * &count;
        denominator += count;
        num_value += i128::from(witness.updates[i]) * cv;
        den_value += cv;
    }
    let output = rounded(
        cs.clone(),
        &numerator,
        num_value,
        &denominator,
        den_value,
        12,
    )?;
    Ok(ArithmeticVars {
        w,
        x: xs,
        y: ys,
        output,
    })
}

fn public_inputs(batch: &Batch, output: i64) -> Vec<Fr> {
    let mut inputs = vec![domain(), field(batch.w.into())];
    for i in 0..3 {
        inputs.extend([
            field(batch.x[i].into()),
            field(batch.y[i].into()),
            field(batch.counts[i].into()),
        ]);
    }
    inputs.push(field(output.into()));
    inputs
}

/// Check the constrained witness against an independently supplied expected result.
pub fn check_constraints(input: &[u8], expected: i64) -> Result<bool, ContractError> {
    let batch = Batch::decode(input)?;
    let witness = evaluate(&batch)?;
    let cs = ark_relations::r1cs::ConstraintSystem::new_ref();
    Circuit {
        batch,
        witness,
        claimed: expected,
    }
    .generate_constraints(cs.clone())
    .map_err(|_| ContractError("constraint-synthesis"))?;
    cs.is_satisfied()
        .map_err(|_| ContractError("constraint-check"))
}

pub struct ResearchSession {
    pk: ProvingKey<Bn254>,
    vk: PreparedVerifyingKey<Bn254>,
    pub key_id: String,
    pub parameters_id: String,
}
pub struct Proved {
    pub output: i64,
    pub proof: Vec<u8>,
    pub witness_seconds: f64,
    pub proving_seconds: f64,
}
impl ResearchSession {
    pub fn setup() -> Result<Self, ContractError> {
        let batch = Batch::default();
        let circuit = Circuit {
            witness: evaluate(&batch)?,
            batch,
            claimed: 0,
        };
        let pk = Groth16::<Bn254>::generate_random_parameters_with_reduction(circuit, &mut OsRng)
            .map_err(|_| ContractError("research-setup-failed"))?;
        let vk = prepare_verifying_key(&pk.vk);
        let mut encoded = Vec::new();
        pk.vk
            .serialize_compressed(&mut encoded)
            .map_err(|_| ContractError("key-encoding"))?;
        let key_id = format!("{:x}", Sha256::digest(encoded));
        let mut parameters = Vec::new();
        pk.serialize_compressed(&mut parameters)
            .map_err(|_| ContractError("parameter-encoding"))?;
        let parameters_id = format!("{:x}", Sha256::digest(parameters));
        Ok(Self {
            pk,
            vk,
            key_id,
            parameters_id,
        })
    }
    pub fn prove(&self, input: &[u8]) -> Result<Proved, ContractError> {
        let start = Instant::now();
        let batch = Batch::decode(input)?;
        let witness = evaluate(&batch)?;
        let output = witness.output;
        let circuit = Circuit {
            batch,
            witness,
            claimed: output,
        };
        let witness_seconds = start.elapsed().as_secs_f64();
        let start = Instant::now();
        let proof =
            Groth16::<Bn254>::create_random_proof_with_reduction(circuit, &self.pk, &mut OsRng)
                .map_err(|_| ContractError("research-proving-failed"))?;
        let proving_seconds = start.elapsed().as_secs_f64();
        let mut bytes = Vec::new();
        proof
            .serialize_compressed(&mut bytes)
            .map_err(|_| ContractError("proof-encoding"))?;
        Ok(Proved {
            output,
            proof: bytes,
            witness_seconds,
            proving_seconds,
        })
    }
    pub fn verify(&self, input: &[u8], output: i64, proof: &[u8]) -> Result<bool, ContractError> {
        let batch = Batch::decode(input)?;
        if !(-80..=80).contains(&output) || proof.len() != 128 {
            return Err(ContractError("proof-or-output-range"));
        }
        // The decoder alone accepts some noncanonical encodings (an infinity flag on a
        // point); re-encode and compare, as the private-transition envelope decoder does.
        let parsed = Proof::<Bn254>::deserialize_compressed(proof)
            .map_err(|_| ContractError("proof-canonical-encoding"))?;
        let mut canonical = Vec::with_capacity(128);
        parsed
            .serialize_compressed(&mut canonical)
            .map_err(|_| ContractError("proof-canonical-encoding"))?;
        if canonical != proof {
            return Err(ContractError("proof-canonical-encoding"));
        }
        Groth16::<Bn254>::verify_proof(&self.vk, &parsed, &public_inputs(&batch, output))
            .map_err(|_| ContractError("verification-failed"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ark_ff::BigInteger;
    use ark_relations::r1cs::ConstraintSystem;
    /// Dependency acceptance (`docs/DEPENDENCY-ACCEPTANCE.md`).
    #[test]
    fn compiled_relation_matches_the_pinned_constraint_system() {
        let circuit = |batch: Batch| {
            let witness = evaluate(&batch).unwrap();
            let claimed = witness.output;
            Circuit {
                batch,
                witness,
                claimed,
            }
        };
        let batch = Batch {
            w: 1,
            x: [2, -3, 4],
            y: [-5, 6, -7],
            counts: [1, 2, 3],
        };
        let fixed = circuit(batch);
        let expected = public_inputs(&batch, fixed.claimed);
        let inputs = crate::private::constraint_identity::check(
            "m0-public-transition-v1",
            fixed,
            circuit(Batch {
                w: -32,
                x: [32, -32, 7],
                y: [-32, 31, 0],
                counts: [4, 1, 2],
            }),
        );
        assert_eq!(inputs, expected);
    }
    #[test]
    fn constraints_reject_changed_output_and_witness() {
        let batch = Batch {
            w: 8,
            x: [16, -8, 24],
            y: [16, -16, 8],
            counts: [1, 2, 1],
        };
        for altered in 0..3 {
            let mut witness = evaluate(&batch).expect("fixture");
            let claimed = if altered == 1 {
                witness.output + 1
            } else {
                witness.output
            };
            if altered == 2 {
                witness.gradients[1] += 1;
            }
            let cs = ConstraintSystem::new_ref();
            Circuit {
                batch,
                witness,
                claimed,
            }
            .generate_constraints(cs.clone())
            .expect("synthesize");
            assert_eq!(cs.is_satisfied().expect("check"), altered == 0);
        }
    }
    #[test]
    fn proof_roundtrip_rejects_other_public_statement_and_key() {
        let session = ResearchSession::setup().expect("research setup");
        let input = Batch::default().encode().expect("encode");
        let proved = session.prove(&input).expect("prove");
        assert!(
            session
                .verify(&input, proved.output, &proved.proof)
                .expect("verify")
        );
        assert!(
            !session
                .verify(&input, proved.output + 1, &proved.proof)
                .expect("verify")
        );
        let changed = Batch {
            counts: [2, 1, 1],
            ..Batch::default()
        }
        .encode()
        .expect("encode");
        assert!(
            !session
                .verify(&changed, proved.output, &proved.proof)
                .expect("verify")
        );
        let other = ResearchSession::setup().expect("other setup");
        assert!(
            !other
                .verify(&input, proved.output, &proved.proof)
                .expect("verify")
        );
        assert!(session.verify(&input, 0, &[0; 129]).is_err());
    }

    fn le_hex(value: Fr) -> String {
        let mut bytes = Vec::new();
        value.serialize_compressed(&mut bytes).expect("field bytes");
        bytes.iter().fold(String::new(), |mut hex, b| {
            hex.push_str(&format!("{b:02x}"));
            hex
        })
    }

    /// S01-034: a 128-byte proof whose point flags are not the canonical encoding is
    /// refused before pairing (`NUMERIC-CONTRACT.md`, wire format), not reported as a
    /// failed verification.
    #[test]
    fn noncanonical_proof_flags_are_refused() {
        let session = ResearchSession::setup().expect("research setup");
        let input = Batch::default().encode().expect("encode");
        let proved = session.prove(&input).expect("prove");
        assert!(
            session
                .verify(&input, proved.output, &proved.proof)
                .expect("verify")
        );
        // The last byte of A (G1), B (G2) and C (G1) carries the point flags.
        for flag_byte in [31, 95, 127] {
            // Infinity flag alone: the decoder accepts it, so only re-encoding catches it.
            let mut infinity = proved.proof.clone();
            infinity[flag_byte] = (infinity[flag_byte] & 0x7f) | 0x40;
            assert_ne!(infinity, proved.proof);
            assert!(Proof::<Bn254>::deserialize_compressed(&infinity[..]).is_ok());
            assert_eq!(
                session.verify(&input, proved.output, &infinity),
                Err(ContractError("proof-canonical-encoding")),
                "infinity flag on byte {flag_byte}"
            );
            // Both flags: not decodable at all; the same refusal code.
            let mut both = proved.proof.clone();
            both[flag_byte] |= 0xc0;
            assert_eq!(
                session.verify(&input, proved.output, &both),
                Err(ContractError("proof-canonical-encoding")),
                "both flags on byte {flag_byte}"
            );
        }
    }

    /// S01-043: the first public input is the contract field domain, distinct from the
    /// private-transition domain, and a proof does not verify under another domain.
    #[test]
    fn domain_public_input_is_the_contract_tag() {
        // Computed in Python, independently of Rust:
        // int.from_bytes(hashlib.sha256(open(path, "rb").read()).digest()[:31], "little")
        // for specs/numeric-contract-v1.json and specs/private-transition-v1.json.
        let numeric = "142308242127857160228290559467682918073712679589230179095705081789044740231";
        let private = "63265888849916506977543139742498723656656257715695327593066962626619568606";
        assert_eq!(domain().into_bigint().to_string(), numeric);
        let private_domain = Fr::from_le_bytes_mod_order(&crate::private::contract_id()[..31]);
        assert_eq!(private_domain.into_bigint().to_string(), private);
        assert_ne!(domain(), private_domain);

        let session = ResearchSession::setup().expect("research setup");
        let input = Batch::default().encode().expect("encode");
        let proved = session.prove(&input).expect("prove");
        let mut inputs = public_inputs(&Batch::decode(&input).expect("decode"), proved.output);
        assert_eq!(inputs[0], domain());
        let proof = Proof::<Bn254>::deserialize_compressed(&proved.proof[..]).expect("proof");
        assert!(Groth16::<Bn254>::verify_proof(&session.vk, &proof, &inputs).expect("verify"));
        for other in [domain() + Fr::ONE, private_domain] {
            inputs[0] = other;
            assert!(!Groth16::<Bn254>::verify_proof(&session.vk, &proof, &inputs).expect("verify"));
        }
    }

    /// S01-053: public inputs embed signed integers as z or p-|z| (residues computed in
    /// Python as `v % p`), in the documented order.
    #[test]
    fn public_inputs_use_signed_residue_embedding() {
        let batch = Batch {
            w: 8,
            x: [16, -8, 24],
            y: [16, -16, 8],
            counts: [1, 2, 1],
        };
        let inputs = public_inputs(&batch, 9);
        assert_eq!(inputs.len(), 12);
        assert_eq!(inputs[0], domain());
        let got: Vec<String> = inputs[1..]
            .iter()
            .map(|f| f.into_bigint().to_string())
            .collect();
        // [v % p for v in (8, 16, 16, 1, -8, -16, 2, 24, 8, 1, 9)]
        let p_minus_8 =
            "21888242871839275222246405745257275088548364400416034343698204186575808495609";
        let p_minus_16 =
            "21888242871839275222246405745257275088548364400416034343698204186575808495601";
        assert_eq!(
            got,
            [
                "8", "16", "16", "1", p_minus_8, p_minus_16, "2", "24", "8", "1", "9"
            ]
        );
        assert_eq!(
            field(-1).into_bigint().to_string(),
            "21888242871839275222246405745257275088548364400416034343698204186575808495616"
        );
    }

    /// S01-032: the core embedding used by the circuit and public inputs gives the bytes
    /// of the CI-14 golden `signed_vectors` (generated in Python), not only the copy in
    /// `fzkml-assurance`.
    #[test]
    fn field_embedding_matches_ci14_signed_vectors() {
        let golden: serde_json::Value =
            serde_json::from_str(include_str!("../../../assets/public/ci14-golden-v1.json"))
                .expect("ci14 golden json");
        assert_eq!(golden["field_encoding"], "canonical-32-byte-little-endian");
        let vectors = golden["signed_vectors"].as_array().expect("signed_vectors");
        assert!(vectors.len() >= 7);
        for vector in vectors {
            let integer = vector["integer"].as_i64().expect("i64 integer");
            let value = field(integer.into());
            assert_eq!(
                le_hex(value),
                vector["field_le_hex"].as_str().expect("hex"),
                "{integer}"
            );
            assert_eq!(
                value.into_bigint().to_string(),
                vector["field_decimal"].as_str().expect("decimal"),
                "{integer}"
            );
        }
    }

    /// S01-039: the contract modulus is the compiled field's, and the documented no-wrap
    /// margins hold: domain below 2^248, equality-side magnitudes below 2^17 < p.
    #[test]
    fn contract_field_modulus_and_no_wrap_margin() {
        let contract: serde_json::Value =
            serde_json::from_str(include_str!("../../../specs/numeric-contract-v1.json"))
                .expect("contract json");
        assert_eq!(contract["field"], "BN254 scalar Fr");
        assert_eq!(
            contract["field_modulus"].as_str().expect("modulus"),
            Fr::MODULUS.to_string()
        );
        assert_eq!(Fr::MODULUS_BIT_SIZE, 254);
        assert!(domain().into_bigint().num_bits() <= 248);
        // Ledger: every bound decomposition is at most 12 bits, and the largest equality
        // side is the quotient product d*q + r with d <= 16, |q| <= 1024, r < d.
        for (low, high) in [
            (-32_i128, 32),
            (1, 4),
            (-64, 64),
            (-96, 96),
            (-192, 192),
            (-80, 80),
            (-1024, 1024),
            (0, 15),
            (0, 11),
        ] {
            assert!(128 - (high - low).leading_zeros() <= 12, "[{low},{high}]");
        }
        let margin = 1_i128 << 17;
        assert!(16 * 1024 + 15 < margin);
        // No nonzero integer of magnitude below 2^17 embeds to zero, and negation commutes
        // with the embedding, so a field equality of such values is an integer equality.
        for v in 1..margin {
            assert!(field(v) != Fr::ZERO && field(-v) != Fr::ZERO, "{v}");
            assert_eq!(field(-v), -field(v), "{v}");
        }
    }

    /// S01-038: the range-ledger extremes (gradients +-192, counts 4) satisfy the circuit
    /// with the oracle outputs, and the bound gadget refuses one past the update and
    /// gradient bounds. An over-bound update or gradient cannot arise from in-range
    /// inputs: those values are fixed by the earlier constrained steps.
    #[test]
    fn range_ledger_extremes_and_one_past_bounds() {
        // (w, x, y, counts, output); outputs from reference/numeric.py.
        for (w, x, y, counts, output) in [
            (-32, [-32, 32, -32], [32, -32, -32], [4, 4, 4], -5),
            (32, [32, -32, 32], [-32, 32, 32], [1, 4, 1], -11),
            (32, [32; 3], [-32; 3], [4; 3], -16),
            (-32, [32; 3], [32; 3], [4; 3], 16),
        ] {
            let batch = Batch { w, x, y, counts };
            let witness = evaluate(&batch).expect("valid extreme batch");
            assert_eq!(witness.gradients.iter().map(|g| g.abs()).max(), Some(192));
            let input = batch.encode().expect("encode");
            assert_eq!(check_constraints(&input, output), Ok(true), "{batch:?}");
            assert_eq!(check_constraints(&input, output + 1), Ok(false));
        }
        for (low, high) in [(-80, 80), (-192, 192)] {
            for (value, inside) in [
                (low - 1, false),
                (low, true),
                (high, true),
                (high + 1, false),
            ] {
                let cs = ConstraintSystem::<Fr>::new_ref();
                let v = FpVar::new_witness(cs.clone(), || Ok(field(value))).expect("witness");
                bound(cs.clone(), &v, value, low, high).expect("bound");
                assert_eq!(
                    cs.is_satisfied().expect("check"),
                    inside,
                    "{value} in [{low},{high}]"
                );
            }
        }
    }
}
