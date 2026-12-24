//! Resource experiments over `fzkml_core::scaling`. One process per measured case.
use fzkml_core::scaling::{Strategy, chain, precision_costs};
use std::path::Path;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let words: Vec<&str> = arguments.iter().map(String::as_str).collect();
    let (strategy, n, session, directory, stop) = match words[..] {
        ["precision"] => {
            println!("{}", serde_json::to_string(&precision_costs()?)?);
            return Ok(());
        }
        ["chain", strategy, n, session, directory] => (strategy, n, session, directory, None),
        ["chain", strategy, n, session, directory, stop] => {
            (strategy, n, session, directory, Some(stop.parse()?))
        }
        _ => {
            return Err(
                "usage: fzkml-scaling precision | chain STRATEGY N SESSION DIR [STOP_AFTER]".into(),
            );
        }
    };
    let strategy = match strategy {
        "ram" => Strategy::Ram,
        "recompute" => Strategy::Recompute,
        "external-file" => Strategy::ExternalFile,
        _ => return Err("unknown strategy".into()),
    };
    match chain(strategy, n.parse()?, session, Path::new(directory), stop) {
        Ok(report) => println!("{}", serde_json::to_string(&report)?),
        Err(error) => {
            println!("{}", serde_json::json!({"refused": error.0}));
            std::process::exit(3);
        }
    }
    Ok(())
}
