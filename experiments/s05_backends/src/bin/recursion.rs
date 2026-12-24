//! A two-layer certificate: one proof that checks several leaf proofs (#78).
//!
//! Each leaf proves one private step of a running sum over BLS12-377. The root is a Groth16
//! proof over BW6-761, whose scalar field is the leaf curve's base field. The root circuit runs
//! the leaf verifier on every leaf and joins their states.
//!
//! Unreviewed research code with a local, single-party setup for both layers.
use ark_bls12_377::{Bls12_377, Fq, Fr, constraints::PairingVar};
use ark_bw6_761::BW6_761;
use ark_crypto_primitives::{
    snark::{BooleanInputVar, SNARKGadget},
    sponge::{
        CryptographicSponge,
        constraints::CryptographicSpongeVar,
        poseidon::{
            PoseidonConfig, PoseidonSponge, constraints::PoseidonSpongeVar,
            find_poseidon_ark_and_mds,
        },
    },
};
use ark_ec::{AffineRepr, pairing::Pairing};
use ark_ff::{BigInteger, PrimeField, UniformRand};
use ark_groth16::{
    Groth16, Proof, ProvingKey, VerifyingKey,
    constraints::{Groth16VerifierGadget, ProofVar},
    prepare_verifying_key,
};
use ark_r1cs_std::{
    alloc::AllocVar, boolean::Boolean, eq::EqGadget, fields::fp::FpVar, prelude::ToBitsGadget,
};
use ark_relations::r1cs::{
    ConstraintSynthesizer, ConstraintSystem, ConstraintSystemRef, SynthesisError,
};
use ark_serialize::CanonicalSerialize;
use rand::rngs::OsRng;
use serde_json::{Value, json};
use std::{collections::BTreeMap, error::Error, time::Instant};

type Fallible<T> = Result<T, Box<dyn Error>>;
type Verifier = Groth16VerifierGadget<Bls12_377, PairingVar>;

/// Largest leaf value: seven bits.
const VALUE_BITS: usize = 7;

/// The arkworks parameters for this field at rate 2.
fn poseidon() -> PoseidonConfig<Fr> {
    let (ark, mds) = find_poseidon_ark_and_mds::<Fr>(u64::from(Fr::MODULUS_BIT_SIZE), 2, 8, 31, 0);
    PoseidonConfig::new(8, 31, 17, mds, ark, 2, 1)
}

/// The data object a leaf stands for. A custodian must hold it for the root to be usable.
#[derive(Clone, Copy)]
struct Opening {
    value: u64,
    blind: Fr,
}

fn digest(context: Fr, slot: u64, opening: Opening) -> Fr {
    let mut sponge = PoseidonSponge::new(&poseidon());
    sponge.absorb(&vec![
        context,
        Fr::from(slot),
        Fr::from(opening.value),
        opening.blind,
    ]);
    sponge.squeeze_field_elements(1)[0]
}

/// Public: context, slot, state before, state after, digest. Private: the value and its blind.
#[derive(Clone, Copy)]
struct Leaf {
    context: Fr,
    slot: u64,
    before: Fr,
    after: Fr,
    digest: Fr,
    opening: Opening,
}

impl Leaf {
    fn new(context: Fr, slot: u64, before: Fr, opening: Opening) -> Self {
        Self {
            context,
            slot,
            before,
            after: before + Fr::from(opening.value),
            digest: digest(context, slot, opening),
            opening,
        }
    }

    fn statement(&self) -> [Fr; 5] {
        [
            self.context,
            Fr::from(self.slot),
            self.before,
            self.after,
            self.digest,
        ]
    }
}

impl ConstraintSynthesizer<Fr> for Leaf {
    fn generate_constraints(self, cs: ConstraintSystemRef<Fr>) -> Result<(), SynthesisError> {
        let public = self
            .statement()
            .iter()
            .map(|v| FpVar::new_input(cs.clone(), || Ok(*v)))
            .collect::<Result<Vec<_>, _>>()?;
        let bits = (0..VALUE_BITS)
            .map(|i| Boolean::new_witness(cs.clone(), || Ok((self.opening.value >> i) & 1 == 1)))
            .collect::<Result<Vec<_>, _>>()?;
        let value = Boolean::le_bits_to_fp(&bits)?;
        let blind = FpVar::new_witness(cs.clone(), || Ok(self.opening.blind))?;
        public[3].enforce_equal(&(&public[2] + &value))?;
        let mut sponge = PoseidonSpongeVar::new(cs, &poseidon());
        sponge.absorb(&vec![public[0].clone(), public[1].clone(), value, blind])?;
        sponge.squeeze_field_elements(1)?[0].enforce_equal(&public[4])
    }
}

#[derive(Clone)]
struct Certified {
    leaf: Leaf,
    proof: Proof<Bls12_377>,
}

/// Public: context, first state, last state, then one digest per leaf in slot order.
/// The leaf verifying key and the slot numbers are constants of the circuit.
#[derive(Clone)]
struct Root {
    key: VerifyingKey<Bls12_377>,
    leaves: Vec<Certified>,
    public: Vec<Fq>,
}

fn lift(value: Fr) -> Fq {
    Fq::from_le_bytes_mod_order(&value.into_bigint().to_bytes_le())
}

impl Root {
    fn new(key: &VerifyingKey<Bls12_377>, leaves: &[Certified]) -> Self {
        let mut public = vec![leaves[0].leaf.context, leaves[0].leaf.before];
        public.push(leaves[leaves.len() - 1].leaf.after);
        public.extend(leaves.iter().map(|l| l.leaf.digest));
        Self {
            key: key.clone(),
            leaves: leaves.to_vec(),
            public: public.into_iter().map(lift).collect(),
        }
    }
}

impl ConstraintSynthesizer<Fq> for Root {
    fn generate_constraints(self, cs: ConstraintSystemRef<Fq>) -> Result<(), SynthesisError> {
        type Bits = Vec<Boolean<Fq>>;
        let public = self
            .public
            .iter()
            .map(|v| FpVar::new_input(cs.clone(), || Ok(*v)))
            .collect::<Result<Vec<_>, _>>()?;
        // A public value is below the leaf modulus. The outside verifier builds it that way.
        let known = |value: &FpVar<Fq>| -> Result<Bits, SynthesisError> {
            let mut bits = value.to_bits_le()?;
            for bit in bits.split_off(Fr::MODULUS_BIT_SIZE as usize) {
                bit.enforce_equal(&Boolean::FALSE)?;
            }
            Ok(bits)
        };
        let context = known(&public[0])?;
        let mut state = known(&public[1])?;
        let last = known(&public[2])?;
        let key =
            <Verifier as SNARKGadget<Fr, Fq, Groth16<Bls12_377>>>::VerifyingKeyVar::new_constant(
                cs.clone(),
                &self.key,
            )?
            .prepare()?;
        for (i, certified) in self.leaves.iter().enumerate() {
            let slot = (0..64)
                .map(|b| Boolean::constant((i >> b) & 1 == 1))
                .collect();
            let after = if i + 1 == self.leaves.len() {
                last.clone()
            } else {
                certified
                    .leaf
                    .after
                    .into_bigint()
                    .to_bits_le()
                    .into_iter()
                    .take(Fr::MODULUS_BIT_SIZE as usize)
                    .map(|bit| Boolean::new_witness(cs.clone(), || Ok(bit)))
                    .collect::<Result<Bits, _>>()?
            };
            let input = BooleanInputVar::new(vec![
                context.clone(),
                slot,
                state,
                after.clone(),
                known(&public[3 + i])?,
            ]);
            // The checked allocation: each point is also shown to lie in the prime-order group.
            let proof = ProofVar::<Bls12_377, PairingVar>::new_witness(cs.clone(), || {
                Ok(certified.proof.clone())
            })?;
            Verifier::verify_with_processed_vk(&key, &input, &proof)?
                .enforce_equal(&Boolean::TRUE)?;
            state = after;
        }
        Ok(())
    }
}

/// Accept a root only with its data: every digest must match an opening somebody holds.
fn check(
    key: &VerifyingKey<BW6_761>,
    proof: &Proof<BW6_761>,
    expected: (Fr, Fr, Fr),
    digests: &[Fr],
    held: &BTreeMap<u64, Opening>,
) -> Result<(), &'static str> {
    for (slot, wanted) in (0..).zip(digests) {
        let opening = held.get(&slot).ok_or("missing-data")?;
        if digest(expected.0, slot, *opening) != *wanted {
            return Err("wrong-data");
        }
    }
    let public: Vec<Fq> = [expected.0, expected.1, expected.2]
        .iter()
        .chain(digests)
        .map(|v| lift(*v))
        .collect();
    match Groth16::<BW6_761>::verify_proof(&prepare_verifying_key(key), proof, &public) {
        Ok(true) => Ok(()),
        _ => Err("root-proof-rejected"),
    }
}

fn constraints<F: PrimeField>(circuit: impl ConstraintSynthesizer<F>) -> Fallible<(usize, bool)> {
    let cs = ConstraintSystem::new_ref();
    circuit.generate_constraints(cs.clone())?;
    cs.finalize();
    Ok((cs.num_constraints(), cs.is_satisfied()?))
}

fn timed<T, E: Into<Box<dyn Error>>>(work: impl FnOnce() -> Result<T, E>) -> Fallible<(T, f64)> {
    let start = Instant::now();
    let value = work().map_err(Into::into)?;
    Ok((value, start.elapsed().as_secs_f64()))
}

fn setup<E: Pairing>(
    circuit: impl ConstraintSynthesizer<E::ScalarField>,
) -> Result<ProvingKey<E>, SynthesisError> {
    Groth16::<E>::generate_random_parameters_with_reduction(circuit, &mut OsRng)
}

fn prove<E: Pairing>(
    circuit: impl ConstraintSynthesizer<E::ScalarField>,
    key: &ProvingKey<E>,
) -> Result<Proof<E>, SynthesisError> {
    Groth16::<E>::create_random_proof_with_reduction(circuit, key, &mut OsRng)
}

/// Leaf proofs that chain from zero, with fresh blinds.
fn chain(key: &ProvingKey<Bls12_377>, context: Fr, values: &[u64]) -> Fallible<Vec<Certified>> {
    let mut before = Fr::from(0_u64);
    let mut result = Vec::new();
    for (slot, value) in (0..).zip(values) {
        let opening = Opening {
            value: *value,
            blind: Fr::rand(&mut OsRng),
        };
        let leaf = Leaf::new(context, slot, before, opening);
        before = leaf.after;
        result.push(Certified {
            leaf,
            proof: prove(leaf, key)?,
        });
    }
    Ok(result)
}

fn example(context: Fr) -> Leaf {
    let opening = Opening {
        value: 1,
        blind: Fr::from(9_u64),
    };
    Leaf::new(context, 0, Fr::from(0_u64), opening)
}

/// Every altered tree must break the root circuit, before any root proof is made.
fn refusals(key: &ProvingKey<Bls12_377>, leaves: &[Certified]) -> Fallible<Value> {
    let context = leaves[0].leaf.context;
    let broken = |tree: Root| -> Fallible<bool> { Ok(!constraints(tree)?.1) };
    let mut disconnected = leaves.to_vec();
    let loose = Leaf::new(context, 1, Fr::from(50_u64), leaves[1].leaf.opening);
    disconnected[1] = Certified {
        leaf: loose,
        proof: prove(loose, key)?,
    };
    let mut duplicate = leaves.to_vec();
    duplicate[1] = duplicate[0].clone();
    let mut wrong_sum = Root::new(&key.vk, leaves);
    wrong_sum.public[2] += Fq::from(1_u64);
    let mut wrong_digest = Root::new(&key.vk, leaves);
    wrong_digest.public[3] += Fq::from(1_u64);
    let other_key = setup::<Bls12_377>(example(context))?;
    let mut foreign = leaves.to_vec();
    foreign[1].proof = prove(foreign[1].leaf, &other_key)?;
    let other_context = Leaf::new(
        context + context,
        1,
        leaves[1].leaf.before,
        leaves[1].leaf.opening,
    );
    let mut mixed = leaves.to_vec();
    mixed[1] = Certified {
        leaf: other_context,
        proof: prove(other_context, key)?,
    };
    let mut forged = leaves.to_vec();
    forged[1].proof.a = (forged[1].proof.a.into_group() + forged[0].proof.a).into();
    Ok(json!({
        "disconnected_state": broken(Root::new(&key.vk, &disconnected))?,
        "duplicate_leaf": broken(Root::new(&key.vk, &duplicate))?,
        "wrong_sum": broken(wrong_sum)?,
        "wrong_digest": broken(wrong_digest)?,
        "wrong_leaf_key": broken(Root::new(&key.vk, &foreign))?,
        "mixed_context": broken(Root::new(&key.vk, &mixed))?,
        "altered_leaf_proof": broken(Root::new(&key.vk, &forged))?,
    }))
}

fn peak_rss() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|line| line.starts_with("VmHWM:"))?;
    let kib: u64 = line.split_whitespace().nth(1)?.parse().ok()?;
    Some(kib * 1024)
}

fn run(values: &[u64]) -> Fallible<Value> {
    let context = Fr::from(78_u64);
    let (leaf_key, leaf_setup) = timed(|| setup::<Bls12_377>(example(context)))?;
    let (leaves, leaf_prove) = timed(|| chain(&leaf_key, context, values))?;
    let prepared = prepare_verifying_key(&leaf_key.vk);
    let (_, direct) = timed(|| {
        for certified in &leaves {
            let statement = certified.leaf.statement();
            if !Groth16::<Bls12_377>::verify_proof(&prepared, &certified.proof, &statement)? {
                return Err("leaf-rejected".into());
            }
        }
        Ok::<_, Box<dyn Error>>(())
    })?;
    let tree = Root::new(&leaf_key.vk, &leaves);
    let (root_constraints, satisfied) = constraints(tree.clone())?;
    if !satisfied {
        return Err("honest-tree-refused".into());
    }
    let after_leaves = peak_rss();
    let (root_key, root_setup) = timed(|| setup::<BW6_761>(tree.clone()))?;
    let (root, root_prove) = timed(|| prove(tree, &root_key))?;
    let digests: Vec<Fr> = leaves.iter().map(|l| l.leaf.digest).collect();
    let mut held: BTreeMap<u64, Opening> = leaves
        .iter()
        .map(|l| (l.leaf.slot, l.leaf.opening))
        .collect();
    let total: u64 = values.iter().sum();
    let expected = (context, Fr::from(0_u64), Fr::from(total));
    let (_, root_verify) = timed(|| check(&root_key.vk, &root, expected, &digests, &held))?;
    let wrong = (context, expected.1, Fr::from(total + 1));
    let sum = check(&root_key.vk, &root, wrong, &digests, &held).err();
    let mut swapped = digests.clone();
    swapped.swap(0, 1);
    let order = check(&root_key.vk, &root, expected, &swapped, &held).err();
    held.remove(&0);
    let data = check(&root_key.vk, &root, expected, &digests, &held).err();
    Ok(json!({
        "leaves": values.len(),
        "final_state": total,
        "leaf_constraints": constraints(example(context))?.0,
        "root_constraints": root_constraints,
        "leaf_setup_seconds": leaf_setup,
        "leaf_prove_seconds_total": leaf_prove,
        "direct_verify_seconds_total": direct,
        "root_setup_seconds": root_setup,
        "root_prove_seconds": root_prove,
        "root_verify_seconds": root_verify,
        "leaf_proof_bytes_total": values.len() * leaves[0].proof.compressed_size(),
        "root_proof_bytes": root.compressed_size(),
        "root_public_values": 3 + values.len(),
        "peak_rss_before_root_bytes": after_leaves,
        "peak_rss_bytes": peak_rss(),
        "verifier_refuses": {"wrong_sum": sum, "swapped_digests": order, "missing_data": data},
    }))
}

fn main() -> Fallible<()> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let words: Vec<&str> = arguments.iter().map(String::as_str).collect();
    let report = match words[..] {
        ["refuse"] => {
            let context = Fr::from(78_u64);
            let key = setup::<Bls12_377>(example(context))?;
            refusals(&key, &chain(&key, context, &[1, 2])?)?
        }
        ["measure", ref values @ ..] if (2..=8).contains(&values.len()) => {
            let values = values
                .iter()
                .map(|v| v.parse())
                .collect::<Result<Vec<u64>, _>>()?;
            if values.iter().any(|v| *v >= 1 << VALUE_BITS) {
                return Err("values must be below 128".into());
            }
            run(&values)?
        }
        _ => return Err("usage: recursion refuse | recursion measure VALUE VALUE...".into()),
    };
    println!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_leaf_relation_binds_its_statement() {
        let leaf = example(Fr::from(5_u64));
        assert!(constraints(leaf).unwrap().1);
        for change in 0..5 {
            let mut bad = leaf;
            match change {
                0 => bad.context += Fr::from(1_u64),
                1 => bad.slot += 1,
                2 => bad.before += Fr::from(1_u64),
                3 => bad.after += Fr::from(1_u64),
                _ => bad.digest += Fr::from(1_u64),
            }
            assert!(!constraints(bad).unwrap().1);
        }
        // Eight bits do not fit, even with a consistent state and digest.
        let large = Opening {
            value: 1 << VALUE_BITS,
            blind: Fr::from(9_u64),
        };
        assert!(
            !constraints(Leaf::new(leaf.context, 0, leaf.before, large))
                .unwrap()
                .1
        );
    }

    #[test]
    fn altered_trees_are_refused_by_the_root_circuit() {
        let context = Fr::from(5_u64);
        let key = setup::<Bls12_377>(example(context)).unwrap();
        let leaves = chain(&key, context, &[1, 2]).unwrap();
        assert!(constraints(Root::new(&key.vk, &leaves)).unwrap().1);
        for (name, refused) in refusals(&key, &leaves).unwrap().as_object().unwrap() {
            assert_eq!(refused, true, "{name}");
        }
    }

    #[test]
    fn the_hash_exponent_is_a_permutation_of_the_field() {
        // 17 must not divide the group order, or the sponge would not be a permutation.
        let mut order = Fr::MODULUS;
        order.sub_with_borrow(&1_u64.into());
        let remainder = order
            .0
            .iter()
            .rev()
            .fold(0_u128, |r, limb| ((r << 64) | u128::from(*limb)) % 17);
        assert_ne!(remainder, 0);
    }
}
