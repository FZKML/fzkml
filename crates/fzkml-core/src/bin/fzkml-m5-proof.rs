//! Prove every bounded M5 model workload case on public synthetic inputs.
use fzkml_core::model_workloads::{Relation, measure};
use sha2::{Digest, Sha256};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    if std::env::args().len() != 1 {
        return Err("fzkml-m5-proof takes no arguments".into());
    }
    let relations = [Relation::Median, Relation::Inference, Relation::Train]
        .into_iter()
        .map(measure)
        .collect::<Result<Vec<_>, _>>()?;
    let source = Sha256::digest(include_bytes!("../model_workloads.rs"));
    println!(
        "{}",
        serde_json::json!({"relation_source_sha256": format!("{source:x}"), "relations": relations})
    );
    Ok(())
}
