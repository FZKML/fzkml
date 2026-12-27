//! One relation, several proof systems, one process per measured case (#64, #65).
//!
//! `rows` lists the R1CS of `x[1] = w[0]`, `x[i+1] = x[i]^2 + w[i]`, `x[n] = y` over BN254 Fr.
//! Every backend loads those same rows and the same assignment, so no backend proves a
//! narrower statement. Inputs are public and synthetic.
use rand::{SeedableRng, rngs::StdRng};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{error::Error, time::Instant};

type Fault = Box<dyn Error>;

const ONE: usize = 0;
const Y: usize = 1;
/// A sparse row: (coefficient, variable index). Indexes 0 and 1 are the instance.
type Row = Vec<(i64, usize)>;

fn rows(n: usize) -> Vec<[Row; 3]> {
    let word = |i: usize| 2 + i;
    let state = |i: usize| if i == n { Y } else { 1 + n + i };
    let mut rows = vec![[vec![(1, state(1)), (-1, word(0))], vec![(1, ONE)], vec![]]];
    for i in 1..n {
        rows.push([
            vec![(1, state(i))],
            vec![(1, state(i))],
            vec![(1, state(i + 1)), (-1, word(i))],
        ]);
    }
    rows
}

fn word(index: usize) -> u64 {
    (index as u64)
        .wrapping_mul(6_364_136_223_846_793_005)
        .wrapping_add(17)
}

/// The same loader for both arkworks generations; only the crate paths differ.
macro_rules! adapter {
    ($name:ident, $ff:ident, $curve:ident, $relations:ident) => {
        mod $name {
            use super::{Row, rows, word};
            use $curve::Fr;
            use $ff::{BigInteger, Field, PrimeField};
            use $relations::r1cs::{
                ConstraintSynthesizer, ConstraintSystemRef, LinearCombination, SynthesisError,
                Variable,
            };

            #[derive(Clone)]
            pub struct Chain {
                n: usize,
                values: Vec<Fr>,
            }

            impl Chain {
                /// `changed` flips one bit of that word after the statement is fixed.
                pub fn new(n: usize, changed: Option<usize>) -> Self {
                    let words: Vec<Fr> = (0..n).map(|i| Fr::from(word(i))).collect();
                    let mut states = vec![words[0]];
                    for value in &words[1..] {
                        let last = states[states.len() - 1];
                        states.push(last * last + value);
                    }
                    let y = states[n - 1];
                    let mut values = vec![Fr::from(1_u64), y];
                    values.extend(&words);
                    values.extend(&states[..n - 1]);
                    if let Some(i) = changed {
                        values[2 + i] = Fr::from(word(i) ^ 1);
                    }
                    Self { n, values }
                }

                pub fn y(&self) -> Fr {
                    self.values[1]
                }

                pub fn y_bytes(&self) -> Vec<u8> {
                    self.y().into_bigint_bytes()
                }
            }

            trait Bytes {
                fn into_bigint_bytes(self) -> Vec<u8>;
            }

            impl Bytes for Fr {
                fn into_bigint_bytes(self) -> Vec<u8> {
                    adapter!(@bytes $name, self)
                }
            }

            impl ConstraintSynthesizer<Fr> for Chain {
                fn generate_constraints(
                    self,
                    cs: ConstraintSystemRef<Fr>,
                ) -> Result<(), SynthesisError> {
                    let mut variables = vec![Variable::One];
                    variables.push(cs.new_input_variable(|| Ok(self.y()))?);
                    for value in &self.values[2..] {
                        variables.push(cs.new_witness_variable(|| Ok(*value))?);
                    }
                    let load = |row: &Row| {
                        let mut sum = LinearCombination::zero();
                        for (coefficient, index) in row {
                            let magnitude = Fr::from(coefficient.unsigned_abs());
                            let signed = if *coefficient < 0 { -magnitude } else { magnitude };
                            sum += (signed, variables[*index]);
                        }
                        sum
                    };
                    for [a, b, c] in &rows(self.n) {
                        cs.enforce_constraint(load(a), load(b), load(c))?;
                    }
                    Ok(())
                }
            }

            #[allow(unused_imports)]
            use {BigInteger as _, Field as _, PrimeField as _};
        }
    };
    (@bytes v05, $value:expr) => { $value.into_bigint().to_bytes_le() };
    (@bytes v03, $value:expr) => { $value.into_repr().to_bytes_le() };
}

adapter!(v05, ark_ff, ark_bn254, ark_relations);
adapter!(v03, ark_ff_03, ark_bn254_03, ark_relations_03);

#[derive(Serialize)]
struct Report {
    backend: String,
    parallel_feature: bool,
    n: usize,
    constraints: usize,
    statement_sha256: String,
    universal_setup_seconds: Option<f64>,
    circuit_setup_seconds: f64,
    prove_seconds: f64,
    verify_seconds: f64,
    proof_bytes: usize,
    verifying_key_bytes: usize,
    wrong_statement: &'static str,
    wrong_witness: &'static str,
    /// Only for the seeded kernel check: digests of the proving key and proof bytes.
    transcript_sha256: Option<[String; 2]>,
}

fn hex(bytes: impl AsRef<[u8]>) -> String {
    let mut text = String::new();
    for byte in bytes.as_ref() {
        text.push_str(&format!("{byte:02x}"));
    }
    text
}

fn statement(n: usize, y: &[u8]) -> String {
    let mut hash = Sha256::new();
    hash.update(serde_json::to_vec(&rows(n)).expect("rows encode"));
    hash.update(y);
    hex(hash.finalize())
}

fn timed<T>(work: impl FnOnce() -> T) -> (T, f64) {
    let start = Instant::now();
    let value = work();
    (value, start.elapsed().as_secs_f64())
}

fn refusal(prover: Option<bool>) -> Result<&'static str, Fault> {
    match prover {
        None => Ok("refused-by-prover"),
        Some(false) => Ok("rejected-by-verifier"),
        Some(true) => Err("a wrong statement or witness was accepted".into()),
    }
}

/// The project's backend. A fixed seed makes the run comparable; it is unsafe for real use.
fn groth16_v05(n: usize) -> Result<Report, Fault> {
    use ark_bn254::{Bn254, Fr};
    use ark_groth16::{Groth16, prepare_verifying_key};
    use ark_serialize::CanonicalSerialize;
    let rng = &mut StdRng::seed_from_u64(1);
    let chain = v05::Chain::new(n, None);
    let (key, setup) =
        timed(|| Groth16::<Bn254>::generate_random_parameters_with_reduction(chain.clone(), rng));
    let key = key?;
    let (proof, prove) =
        timed(|| Groth16::<Bn254>::create_random_proof_with_reduction(chain.clone(), &key, rng));
    let proof = proof?;
    let prepared = prepare_verifying_key(&key.vk);
    let (accepted, verify) =
        timed(|| Groth16::<Bn254>::verify_proof(&prepared, &proof, &[chain.y()]));
    if !accepted? {
        return Err("valid proof rejected".into());
    }
    let shifted = chain.y() + Fr::from(1_u64);
    let wrong = Groth16::<Bn254>::verify_proof(&prepared, &proof, &[shifted])?;
    let changed = v05::Chain::new(n, Some(n / 2));
    let changed = Groth16::<Bn254>::create_random_proof_with_reduction(changed, &key, rng)
        .ok()
        .map(|p| Groth16::<Bn254>::verify_proof(&prepared, &p, &[chain.y()]))
        .transpose()?;
    let (mut key_bytes, mut proof_bytes) = (Vec::new(), Vec::new());
    key.serialize_compressed(&mut key_bytes)?;
    proof.serialize_compressed(&mut proof_bytes)?;
    Ok(Report {
        backend: "groth16-ark-0.5".into(),
        parallel_feature: cfg!(feature = "parallel"),
        n,
        constraints: rows(n).len(),
        statement_sha256: statement(n, &chain.y_bytes()),
        universal_setup_seconds: None,
        circuit_setup_seconds: setup,
        prove_seconds: prove,
        verify_seconds: verify,
        proof_bytes: proof_bytes.len(),
        verifying_key_bytes: key.vk.compressed_size(),
        wrong_statement: refusal(Some(wrong))?,
        wrong_witness: refusal(changed)?,
        transcript_sha256: Some([
            hex(Sha256::digest(&key_bytes)),
            hex(Sha256::digest(&proof_bytes)),
        ]),
    })
}

fn snark_v03<S>(backend: &str, n: usize) -> Result<Report, Fault>
where
    S: ark_snark_03::SNARK<ark_bn254_03::Fr>,
    S::Error: 'static,
    S::Proof: ark_serialize_03::CanonicalSerialize,
    S::VerifyingKey: ark_serialize_03::CanonicalSerialize,
{
    use ark_serialize_03::CanonicalSerialize;
    let rng = &mut StdRng::seed_from_u64(1);
    let chain = v03::Chain::new(n, None);
    let (keys, setup) = timed(|| S::circuit_specific_setup(chain.clone(), rng));
    let (key, public) = keys?;
    let (proof, prove) = timed(|| S::prove(&key, chain.clone(), rng));
    let proof = proof?;
    let prepared = S::process_vk(&public)?;
    let (accepted, verify) = timed(|| S::verify_with_processed_vk(&prepared, &[chain.y()], &proof));
    if !accepted? {
        return Err("valid proof rejected".into());
    }
    let shifted = chain.y() + ark_bn254_03::Fr::from(1_u64);
    let wrong = S::verify_with_processed_vk(&prepared, &[shifted], &proof)?;
    let changed = S::prove(&key, v03::Chain::new(n, Some(n / 2)), rng)
        .ok()
        .map(|p| S::verify_with_processed_vk(&prepared, &[chain.y()], &p))
        .transpose()?;
    Ok(Report {
        backend: backend.into(),
        parallel_feature: false,
        n,
        constraints: rows(n).len(),
        statement_sha256: statement(n, &chain.y_bytes()),
        universal_setup_seconds: None,
        circuit_setup_seconds: setup,
        prove_seconds: prove,
        verify_seconds: verify,
        proof_bytes: proof.serialized_size(),
        verifying_key_bytes: public.serialized_size(),
        wrong_statement: refusal(Some(wrong))?,
        wrong_witness: refusal(changed)?,
        transcript_sha256: None,
    })
}

fn marlin(n: usize) -> Result<Report, Fault> {
    use ark_bn254_03::{Bn254, Fr};
    use ark_marlin_03::Marlin;
    use ark_poly_03::univariate::DensePolynomial;
    use ark_poly_commit_03::marlin_pc::MarlinKZG10;
    use ark_serialize_03::CanonicalSerialize;
    type System = Marlin<Fr, MarlinKZG10<Bn254, DensePolynomial<Fr>>, blake2::Blake2s>;
    let rng = &mut StdRng::seed_from_u64(1);
    let chain = v03::Chain::new(n, None);
    let entries = rows(n)
        .iter()
        .map(|[a, b, c]| [a.len(), b.len(), c.len()])
        .fold([0; 3], |sum, row| [0, 1, 2].map(|i| sum[i] + row[i]));
    let largest = entries.into_iter().max().unwrap_or(0);
    let fault = |error| -> Fault { format!("marlin: {error:?}").into() };
    let (srs, universal) = timed(|| System::universal_setup(2 * n + 1, 2 * n + 1, largest, rng));
    let srs = srs.map_err(fault)?;
    let (keys, index) = timed(|| System::index(&srs, chain.clone()));
    let (key, public) = keys.map_err(fault)?;
    let (proof, prove) = timed(|| System::prove(&key, chain.clone(), rng));
    let proof = proof.map_err(fault)?;
    let (accepted, verify) = timed(|| System::verify(&public, &[chain.y()], &proof, rng));
    if !accepted.map_err(fault)? {
        return Err("valid proof rejected".into());
    }
    let shifted = chain.y() + Fr::from(1_u64);
    let wrong = System::verify(&public, &[shifted], &proof, rng).map_err(fault)?;
    let changed = System::prove(&key, v03::Chain::new(n, Some(n / 2)), rng)
        .ok()
        .map(|p| System::verify(&public, &[chain.y()], &p, rng))
        .transpose()
        .map_err(fault)?;
    Ok(Report {
        backend: "marlin-ark-0.3".into(),
        parallel_feature: false,
        n,
        constraints: rows(n).len(),
        statement_sha256: statement(n, &chain.y_bytes()),
        universal_setup_seconds: Some(universal),
        circuit_setup_seconds: index,
        prove_seconds: prove,
        verify_seconds: verify,
        proof_bytes: proof.serialized_size(),
        verifying_key_bytes: public.serialized_size(),
        wrong_statement: refusal(Some(wrong))?,
        wrong_witness: refusal(changed)?,
        transcript_sha256: None,
    })
}

fn main() -> Result<(), Fault> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let words: Vec<&str> = arguments.iter().map(String::as_str).collect();
    let report = match words[..] {
        // The project's own unmodified three-client protected round.
        ["round", database] => {
            let (report, seconds) =
                timed(|| fzkml_core::aggregation::demo(std::path::Path::new(database)));
            println!(
                "{}",
                serde_json::json!({
                    "parallel_feature": cfg!(feature = "parallel"),
                    "seconds": seconds,
                    "report": report?,
                })
            );
            return Ok(());
        }
        [backend, n] => {
            let n: usize = n.parse()?;
            // Two below a power of two: no backend is rounded up to a larger domain.
            if !(n + 2).is_power_of_two() || !(62..=16_382).contains(&n) {
                return Err("N must be 2^k - 2 from 62 to 16382".into());
            }
            match backend {
                "groth16-ark-0.5" => groth16_v05(n)?,
                "groth16-ark-0.3" => {
                    snark_v03::<ark_groth16_03::Groth16<ark_bn254_03::Bn254>>(backend, n)?
                }
                "gm17-ark-0.3" => snark_v03::<ark_gm17_03::GM17<ark_bn254_03::Bn254>>(backend, n)?,
                "marlin-ark-0.3" => marlin(n)?,
                _ => return Err("unknown backend".into()),
            }
        }
        _ => return Err("usage: fzkml-backend-bakeoff round DATABASE | BACKEND N".into()),
    };
    println!("{}", serde_json::to_string(&report)?);
    Ok(())
}
