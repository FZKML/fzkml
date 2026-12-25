//! Prove supplied inputs of the `train` and `inference` relations and time each one (#90).
//!
//! Reads `{"train": [[..6]], "inference": [[..5]]}` on stdin. One key per relation. Each proof
//! must verify, and must be refused for a changed output. Steps are proved one by one: nothing
//! proves that one step starts from the weights the previous step released.
use fzkml_core::ContractError;
use fzkml_core::model_workloads::{Prover, Relation};
use serde::Deserialize;
use std::{hint::black_box, io::Read, time::Instant};

const MAX_ROWS: usize = 256;
const NATIVE_LOOPS: u32 = 10_000;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    train: Vec<Vec<i64>>,
    inference: Vec<Vec<i64>>,
}

fn run(relation: Relation, rows: &[Vec<i64>]) -> Result<serde_json::Value, ContractError> {
    if rows.is_empty() || rows.len() > MAX_ROWS {
        return Err(ContractError("m5-trace-size"));
    }
    let start = Instant::now();
    let (prover, verifier) = Prover::setup(relation)?;
    let setup_seconds = start.elapsed().as_secs_f64();
    let mut proofs = Vec::new();
    for row in rows {
        let start = Instant::now();
        for _ in 0..NATIVE_LOOPS {
            black_box(relation.evaluate(black_box(row))?);
        }
        let native_seconds = start.elapsed().as_secs_f64() / f64::from(NATIVE_LOOPS);
        let start = Instant::now();
        let (statement, proof) = prover.prove(row)?;
        let prove_seconds = start.elapsed().as_secs_f64();
        let start = Instant::now();
        if !verifier.verify(&statement, &proof)? {
            return Err(ContractError("m5-honest-proof-rejected"));
        }
        let verify_seconds = start.elapsed().as_secs_f64();
        let mut changed = statement.clone();
        changed.output[0] += if changed.output[0] > 0 { -1 } else { 1 };
        if verifier.verify(&changed, &proof)? {
            return Err(ContractError("m5-mutant-accepted"));
        }
        proofs.push(serde_json::json!({
            "input": row, "output": statement.output, "native_seconds": native_seconds,
            "prove_seconds": prove_seconds, "verify_seconds": verify_seconds,
            "proof_bytes": proof.len(), "changed_output_refused": true,
        }));
    }
    Ok(serde_json::json!({
        "constraints": prover.constraints, "setup_seconds": setup_seconds, "proofs": proofs,
    }))
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut text = String::new();
    std::io::stdin().take(1 << 20).read_to_string(&mut text)?;
    let plan: Plan = serde_json::from_str(&text)?;
    println!(
        "{}",
        serde_json::json!({
            "proof_mode": "genuine-groth16-local-setup",
            "train": run(Relation::Train, &plan.train)?,
            "inference": run(Relation::Inference, &plan.inference)?,
        })
    );
    Ok(())
}
