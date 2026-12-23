//! Bounded scaling relations for resource experiments (#76, #85). Research code: public
//! synthetic inputs, a local setup, and no link to any registered relation.
//!
//! `ChainCircuit` proves `x[0] = 0`, `x[i+1] = x[i]^2 + w[i]`, `x[n] = y` over BN254 Fr for
//! public `y` and private 64-bit words. Its size is linear in `n`, so it exposes how the
//! witness is supplied. The words are not range-checked, and `n` is fixed by the key.
//!
//! `StepCircuit` proves one step of the two-parameter refinement in
//! `python/fzkml_math/multivariate_refinement.py` at a chosen scale.
use crate::{
    ContractError,
    proof::{bound, field, rounded},
};
use ark_bn254::{Bn254, Fr};
use ark_ff::{AdditiveGroup, BigInteger, PrimeField};
use ark_groth16::{Groth16, ProvingKey, prepare_verifying_key};
use ark_r1cs_std::{alloc::AllocVar, eq::EqGadget, fields::fp::FpVar};
use ark_relations::r1cs::{
    ConstraintSynthesizer, ConstraintSystem, ConstraintSystemRef, SynthesisError,
};
use ark_serialize::CanonicalSerialize;
use rand::rngs::OsRng;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{BufReader, BufWriter, Read, Write},
    path::{Path, PathBuf},
    time::Instant,
};

type Result<T> = std::result::Result<T, ContractError>;
type Cs = ConstraintSystemRef<Fr>;

const MAX_WORDS: usize = 1 << 17;
const PROGRAM: &str = "fzkml-witness-chain-v1";

/// Same public word generator as `python/fzkml_math/witness_checkpoint.py`.
fn word(index: usize) -> u64 {
    (index as u64)
        .wrapping_mul(6_364_136_223_846_793_005)
        .wrapping_add(17)
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::new(), |mut text, byte| {
        text.push_str(&format!("{byte:02x}"));
        text
    })
}

fn state_bytes(state: Fr) -> Vec<u8> {
    state.into_bigint().to_bytes_le()
}

/// Digest of the public statement. Every strategy must report the same one.
fn statement(n: usize, y: Fr) -> String {
    let mut hash = Sha256::new();
    hash.update(PROGRAM);
    hash.update((n as u64).to_le_bytes());
    hash.update(state_bytes(y));
    hex(&hash.finalize())
}

type Source<'a> = Box<dyn FnMut(usize) -> std::result::Result<u64, SynthesisError> + 'a>;

struct ChainCircuit<'a> {
    n: usize,
    y: Fr,
    words: Source<'a>,
}

impl ConstraintSynthesizer<Fr> for ChainCircuit<'_> {
    fn generate_constraints(mut self, cs: Cs) -> std::result::Result<(), SynthesisError> {
        let y = FpVar::new_input(cs.clone(), || Ok(self.y))?;
        let mut state = Fr::ZERO;
        let mut wire = FpVar::Constant(state);
        for i in 0..self.n {
            let value = Fr::from((self.words)(i)?);
            let private = FpVar::new_witness(cs.clone(), || Ok(value))?;
            state = state * state + value;
            let next = FpVar::new_witness(cs.clone(), || Ok(state))?;
            (&wire * &wire + private).enforce_equal(&next)?;
            wire = next;
        }
        wire.enforce_equal(&y)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Strategy {
    Ram,
    Recompute,
    ExternalFile,
}

/// Saved progress of the native evaluation. It holds a secret intermediate state in the
/// clear, as the witness file does, and is integrity-checked but not authenticated.
#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Checkpoint {
    program: String,
    session: String,
    n: usize,
    offset: usize,
    state: String,
    prefix_sha256: String,
}

#[derive(Debug, Serialize)]
pub struct ChainReport {
    pub n: usize,
    pub strategy: Strategy,
    pub statement_sha256: String,
    pub constraints: usize,
    pub resumed_from: usize,
    /// Words produced by the generator, counting every repetition.
    pub generated_words: usize,
    pub file_bytes_written: usize,
    pub file_bytes_read: usize,
    pub disk_bytes_peak: u64,
    pub setup_seconds: f64,
    pub evaluate_seconds: f64,
    pub prove_seconds: f64,
    pub verify_seconds: f64,
    pub proof_bytes: usize,
    pub wrong_statement_rejected: bool,
    /// Peak resident memory of this process so far, after each phase.
    pub peak_rss_bytes: Peaks,
}

#[derive(Debug, Serialize)]
pub struct Peaks {
    pub evaluated: Option<u64>,
    pub setup: Option<u64>,
    pub proved: Option<u64>,
}

fn setup<C: ConstraintSynthesizer<Fr>>(circuit: C) -> Result<ProvingKey<Bn254>> {
    Groth16::<Bn254>::generate_random_parameters_with_reduction(circuit, &mut OsRng)
        .map_err(|_| ContractError("scaling-setup"))
}

fn peak_rss() -> Option<u64> {
    let status = fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|line| line.starts_with("VmHWM:"))?;
    let kib: u64 = line.split_whitespace().nth(1)?.parse().ok()?;
    Some(kib * 1024)
}

fn io<T>(result: std::io::Result<T>) -> Result<T> {
    result.map_err(|_| ContractError("scaling-file"))
}

struct Files {
    witness: PathBuf,
    checkpoint: PathBuf,
}

impl Files {
    fn new(directory: &Path) -> Self {
        Self {
            witness: directory.join("witness.bin"),
            checkpoint: directory.join("checkpoint.json"),
        }
    }

    fn save(&self, checkpoint: &Checkpoint) -> Result<usize> {
        let bytes = serde_json::to_vec(checkpoint).map_err(|_| ContractError("scaling-file"))?;
        let temporary = self.checkpoint.with_extension("tmp");
        io(fs::write(&temporary, &bytes))?;
        io(fs::rename(&temporary, &self.checkpoint))?;
        Ok(bytes.len())
    }

    /// The saved position, after checking it against this run and the file prefix.
    fn load(&self, session: &str, n: usize) -> Result<Option<(Checkpoint, Sha256)>> {
        if !self.checkpoint.exists() {
            return Ok(None);
        }
        let saved: Checkpoint = serde_json::from_slice(&io(fs::read(&self.checkpoint))?)
            .map_err(|_| ContractError("checkpoint-encoding"))?;
        if saved.program != PROGRAM || saved.session != session || saved.n != n || saved.offset > n
        {
            return Err(ContractError("checkpoint-replay"));
        }
        let mut hash = Sha256::new();
        let mut reader = BufReader::new(io(File::open(&self.witness))?);
        let mut bytes = [0; 8];
        for _ in 0..saved.offset {
            reader
                .read_exact(&mut bytes)
                .map_err(|_| ContractError("external-witness-truncated"))?;
            hash.update(bytes);
        }
        if hex(&hash.clone().finalize()) != saved.prefix_sha256 {
            return Err(ContractError("external-witness-changed"));
        }
        Ok(Some((saved, hash)))
    }
}

/// Prove one chain. `stop_after` aborts the process there to model a killed prover.
pub fn chain(
    strategy: Strategy,
    n: usize,
    session: &str,
    directory: &Path,
    stop_after: Option<usize>,
) -> Result<ChainReport> {
    if !(4..=MAX_WORDS).contains(&n) || n % 4 != 0 {
        return Err(ContractError("scaling-size"));
    }
    let files = Files::new(directory);
    let mut generated = 0;
    let mut written = 0;
    let mut read = 0;
    let mut resumed_from = 0;
    let mut kept = Vec::new();
    let mut state = Fr::ZERO;
    let start = Instant::now();
    let mut file_digest = None;
    if strategy == Strategy::ExternalFile {
        let mut hash = Sha256::new();
        if let Some((saved, prefix)) = files.load(session, n)? {
            resumed_from = saved.offset;
            read += saved.offset * 8;
            state = saved
                .state
                .parse()
                .map_err(|_| ContractError("checkpoint-encoding"))?;
            hash = prefix;
        }
        // Drop anything after the last checkpoint; it was never acknowledged.
        let file = io(File::options()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&files.witness))?;
        io(file.set_len(resumed_from as u64 * 8))?;
        let file = io(File::options().append(true).open(&files.witness))?;
        let mut writer = BufWriter::new(file);
        for i in resumed_from..n {
            if stop_after == Some(i) {
                io(writer.flush())?;
                std::process::abort();
            }
            let value = word(i);
            generated += 1;
            io(writer.write_all(&value.to_le_bytes()))?;
            hash.update(value.to_le_bytes());
            written += 8;
            state = state * state + Fr::from(value);
            if (i + 1) % (n / 4) == 0 {
                io(writer.flush())?;
                io(writer.get_ref().sync_data())?;
                written += files.save(&Checkpoint {
                    program: PROGRAM.into(),
                    session: session.into(),
                    n,
                    offset: i + 1,
                    state: state.to_string(),
                    prefix_sha256: hex(&hash.clone().finalize()),
                })?;
            }
        }
        file_digest = Some(hex(&hash.finalize()));
    } else {
        for i in 0..n {
            if stop_after == Some(i) {
                std::process::abort();
            }
            let value = word(i);
            generated += 1;
            if strategy == Strategy::Ram {
                kept.push(value);
            }
            state = state * state + Fr::from(value);
        }
    }
    let evaluate_seconds = start.elapsed().as_secs_f64();
    let evaluated = peak_rss();
    let y = state;

    let start = Instant::now();
    let shape = ChainCircuit {
        n,
        y: Fr::ZERO,
        words: Box::new(|_| Ok(0)),
    };
    let proving_key = setup(shape)?;
    let setup_seconds = start.elapsed().as_secs_f64();
    let after_setup = peak_rss();

    let start = Instant::now();
    let words: Source = match strategy {
        Strategy::Ram => Box::new(|i| Ok(kept[i])),
        Strategy::Recompute => Box::new(|i| {
            generated += 1;
            Ok(word(i))
        }),
        Strategy::ExternalFile => {
            // Check the whole file in one bounded-memory pass before using it.
            let mut hash = Sha256::new();
            let mut reader = io(File::open(&files.witness))?;
            read += usize::try_from(io(std::io::copy(&mut reader, &mut hash))?)
                .map_err(|_| ContractError("scaling-size"))?;
            if Some(hex(&hash.finalize())) != file_digest {
                return Err(ContractError("external-witness-changed"));
            }
            let mut reader = BufReader::new(io(File::open(&files.witness))?);
            read += n * 8;
            Box::new(move |_| {
                let mut bytes = [0; 8];
                reader
                    .read_exact(&mut bytes)
                    .map_err(|_| SynthesisError::AssignmentMissing)?;
                Ok(u64::from_le_bytes(bytes))
            })
        }
    };
    let proof = Groth16::<Bn254>::create_random_proof_with_reduction(
        ChainCircuit { n, y, words },
        &proving_key,
        &mut OsRng,
    )
    .map_err(|_| ContractError("scaling-prove"))?;
    let prove_seconds = start.elapsed().as_secs_f64();
    let proved = peak_rss();
    let mut proof_bytes = Vec::new();
    proof
        .serialize_compressed(&mut proof_bytes)
        .map_err(|_| ContractError("scaling-proof"))?;

    let key = prepare_verifying_key(&proving_key.vk);
    let verify = |claim: Fr| {
        Groth16::<Bn254>::verify_proof(&key, &proof, &[claim])
            .map_err(|_| ContractError("scaling-verify"))
    };
    let start = Instant::now();
    if !verify(y)? {
        return Err(ContractError("scaling-verify"));
    }
    let verify_seconds = start.elapsed().as_secs_f64();
    let wrong_statement_rejected = !verify(y + Fr::from(1_u64))?;
    if !wrong_statement_rejected {
        return Err(ContractError("scaling-wrong-statement-accepted"));
    }
    let size = |path: &Path| fs::metadata(path).map_or(0, |m| m.len());
    Ok(ChainReport {
        n,
        strategy,
        statement_sha256: statement(n, y),
        constraints: chain_constraints(n)?,
        resumed_from,
        generated_words: generated,
        file_bytes_written: written,
        file_bytes_read: read,
        disk_bytes_peak: size(&files.witness) + size(&files.checkpoint),
        setup_seconds,
        evaluate_seconds,
        prove_seconds,
        verify_seconds,
        proof_bytes: proof_bytes.len(),
        wrong_statement_rejected,
        peak_rss_bytes: Peaks {
            evaluated,
            setup: after_setup,
            proved,
        },
    })
}

fn chain_constraints(n: usize) -> Result<usize> {
    let cs = ConstraintSystem::new_ref();
    ChainCircuit {
        n,
        y: Fr::ZERO,
        words: Box::new(|_| Ok(0)),
    }
    .generate_constraints(cs.clone())
    .map_err(|_| ContractError("scaling-shape"))?;
    Ok(cs.num_constraints())
}

pub const SCALES: [i64; 6] = [1, 2, 4, 8, 16, 32];
const FEATURES: [[i64; 2]; 3] = [[1, 1], [1, 0], [0, 1]];
/// Labels 2/15, 1/3 and -1/5.
const LABELS: [(i128, i128); 3] = [(2, 15), (1, 3), (-1, 5)];

/// Nearest-even division. The contract's `round_even` stops at divisor 16; this step needs 96.
fn nearest(n: i128, d: i128) -> i128 {
    let (q, r) = (n.div_euclid(d), n.rem_euclid(d));
    q + i128::from(2 * r > d || (2 * r == d && q.rem_euclid(2) == 1))
}

fn even(numerator: i128, denominator: i128) -> Result<i64> {
    i64::try_from(nearest(numerator, denominator)).map_err(|_| ContractError("scaling-step"))
}

fn encoded_labels(scale: i64) -> Result<[i64; 3]> {
    let mut output = [0; 3];
    for (slot, (n, d)) in output.iter_mut().zip(LABELS) {
        *slot = even(n * i128::from(scale), d)?;
    }
    Ok(output)
}

/// One full-batch step of rate 1/4 at `scale`, every division nearest-even.
pub fn refinement_step(scale: i64, w: [i64; 2]) -> Result<[i64; 2]> {
    if !SCALES.contains(&scale) || w.iter().any(|v| v.abs() > 2 * scale) {
        return Err(ContractError("scaling-step-domain"));
    }
    let labels = encoded_labels(scale)?;
    let mut numerators = [0_i128; 2];
    for (x, y) in FEATURES.iter().zip(labels) {
        let dot = i128::from(scale * (w[0] * x[0] + w[1] * x[1]));
        let residual = even(dot, scale.into())? - y;
        for (numerator, feature) in numerators.iter_mut().zip(x) {
            *numerator += i128::from(scale * feature * residual);
        }
    }
    let mut next = w;
    for (value, numerator) in next.iter_mut().zip(numerators) {
        *value -= even(even(numerator, (3 * scale).into())?.into(), 4)?;
    }
    Ok(next)
}

#[derive(Clone)]
struct StepCircuit {
    scale: i64,
    w: [i64; 2],
    next: [i64; 2],
}

impl ConstraintSynthesizer<Fr> for StepCircuit {
    fn generate_constraints(self, cs: Cs) -> std::result::Result<(), SynthesisError> {
        let scale = i128::from(self.scale);
        let unsatisfiable = |_| SynthesisError::Unsatisfiable;
        let labels = encoded_labels(self.scale).map_err(unsatisfiable)?;
        let mut wires = Vec::new();
        for value in self.w {
            let wire = FpVar::new_witness(cs.clone(), || Ok(field(value.into())))?;
            bound(cs.clone(), &wire, value.into(), -2 * scale, 2 * scale)?;
            wires.push(wire);
        }
        let divide = |value: i128, wire: &FpVar<Fr>, by: i128| {
            let quotient = nearest(value, by);
            let divisor = FpVar::Constant(field(by));
            let wire = rounded(cs.clone(), wire, value, &divisor, by, by)?;
            Ok::<_, SynthesisError>((quotient, wire))
        };
        let mut numerators = vec![(0_i128, FpVar::Constant(Fr::ZERO)); 2];
        for (x, y) in FEATURES.iter().zip(labels) {
            let mut dot = (0_i128, FpVar::Constant(Fr::ZERO));
            for ((wire, value), feature) in wires.iter().zip(self.w).zip(x) {
                let feature = scale * i128::from(*feature);
                dot.0 += feature * i128::from(value);
                dot.1 += wire * field(feature);
            }
            let (prediction, prediction_wire) = divide(dot.0, &dot.1, scale)?;
            let residual = prediction - i128::from(y);
            let residual_wire = prediction_wire - field(y.into());
            for (sum, feature) in numerators.iter_mut().zip(x) {
                let feature = scale * i128::from(*feature);
                sum.0 += feature * residual;
                sum.1 += &residual_wire * field(feature);
            }
        }
        for (((value, wire), old), claim) in numerators.iter().zip(&wires).zip(self.next) {
            let (gradient, gradient_wire) = divide(*value, wire, 3 * scale)?;
            let (_, update) = divide(gradient, &gradient_wire, 4)?;
            let public = FpVar::new_input(cs.clone(), || Ok(field(claim.into())))?;
            (old - update).enforce_equal(&public)?;
        }
        Ok(())
    }
}

#[derive(Debug, Serialize)]
pub struct StepReport {
    pub scale: i64,
    pub input: [i64; 2],
    pub output: [i64; 2],
    pub constraints: usize,
    pub setup_seconds: f64,
    pub prove_seconds: f64,
    pub verify_seconds: f64,
    pub wrong_output_rejected: bool,
}

/// Prove the first step from (1, -1) at each supported scale.
pub fn precision_costs() -> Result<Vec<StepReport>> {
    let mut reports = Vec::new();
    for scale in SCALES {
        let input = [scale, -scale];
        let output = refinement_step(scale, input)?;
        let circuit = StepCircuit {
            scale,
            w: input,
            next: output,
        };
        let cs = ConstraintSystem::new_ref();
        circuit
            .clone()
            .generate_constraints(cs.clone())
            .map_err(|_| ContractError("scaling-shape"))?;
        let start = Instant::now();
        let proving_key = setup(circuit.clone())?;
        let setup_seconds = start.elapsed().as_secs_f64();
        let start = Instant::now();
        let proof =
            Groth16::<Bn254>::create_random_proof_with_reduction(circuit, &proving_key, &mut OsRng)
                .map_err(|_| ContractError("scaling-prove"))?;
        let prove_seconds = start.elapsed().as_secs_f64();
        let key = prepare_verifying_key(&proving_key.vk);
        let verify = |claim: [i64; 2]| {
            let public = claim.map(|v| field(v.into()));
            Groth16::<Bn254>::verify_proof(&key, &proof, &public)
                .map_err(|_| ContractError("scaling-verify"))
        };
        let start = Instant::now();
        let accepted = verify(output)?;
        let verify_seconds = start.elapsed().as_secs_f64();
        let wrong_output_rejected =
            !verify([output[0] + 1, output[1]])? && !verify([output[0], output[1] - 1])?;
        if !accepted || !wrong_output_rejected {
            return Err(ContractError("scaling-step-proof"));
        }
        reports.push(StepReport {
            scale,
            input,
            output,
            constraints: cs.num_constraints(),
            setup_seconds,
            prove_seconds,
            verify_seconds,
            wrong_output_rejected,
        });
    }
    Ok(reports)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn step_circuit_accepts_only_the_native_step() {
        for scale in SCALES {
            for a in [-2 * scale, -scale, 0, scale, 2 * scale] {
                for b in [-2 * scale, 1 - scale, scale] {
                    let next = refinement_step(scale, [a, b]).unwrap();
                    for (change, valid) in [([0, 0], true), ([1, 0], false), ([0, -1], false)] {
                        let cs = ConstraintSystem::new_ref();
                        StepCircuit {
                            scale,
                            w: [a, b],
                            next: [next[0] + change[0], next[1] + change[1]],
                        }
                        .generate_constraints(cs.clone())
                        .unwrap();
                        assert_eq!(cs.is_satisfied().unwrap(), valid, "{scale} {a} {b}");
                    }
                }
            }
        }
        assert!(refinement_step(3, [0, 0]).is_err());
        assert!(refinement_step(4, [9, 0]).is_err());
    }

    #[test]
    fn chain_circuit_binds_every_word_and_the_result() {
        let n = 8;
        let y = (0..n).fold(Fr::ZERO, |x, i| x * x + Fr::from(word(i)));
        for (changed, delta, valid) in [(n, 0, true), (n, 1, false), (0, 0, false), (7, 0, false)] {
            let cs = ConstraintSystem::new_ref();
            ChainCircuit {
                n,
                y: y + Fr::from(delta as u64),
                words: Box::new(move |i| Ok(word(i) ^ u64::from(i == changed))),
            }
            .generate_constraints(cs.clone())
            .unwrap();
            assert_eq!(cs.is_satisfied().unwrap(), valid);
        }
    }
}
