//! Isolated cost of HPKE packet sealing and opening (OS-30, #236).
//!
//! Ignored by default so ordinary test runs stay fast. `scripts/measure_round_cost.py` runs
//! it in release mode:
//!
//! ```text
//! cargo test --release --locked -p fzkml-run --lib seal_cost::seal_cost -- --ignored --exact --nocapture
//! ```
//!
//! It proves the three fixture contributions once, then seals and opens their real packets
//! `REPEATS` times each and prints one JSON line prefixed `seal-open-cost `. Times are per
//! single seal or open, in seconds.

use crate::testkit::{INPUTS, Kit, encryption_key};
use fzkml_core::aggregation::{PACKET_PLAINTEXT_BYTES, SealedPacket, Witness};
use std::time::Instant;

const REPEATS: usize = 200;

fn spread(mut values: Vec<f64>) -> serde_json::Value {
    values.sort_by(f64::total_cmp);
    let n = values.len();
    let median = if n % 2 == 1 {
        values[n / 2]
    } else {
        (values[n / 2 - 1] + values[n / 2]) / 2.0
    };
    serde_json::json!({"min": values[0], "median": median, "max": values[n - 1], "samples": n})
}

#[test]
#[ignore = "measurement; run by scripts/measure_round_cost.py"]
fn seal_cost() {
    let kit = Kit::new();
    let (mut seal, mut open) = (Vec::new(), Vec::new());
    let mut frame_bytes = 0;
    for (i, (x, y)) in INPUTS.iter().enumerate() {
        let (contribution, packets) = kit.clients[i]
            .contribute(&kit.context, &kit.parameters, Witness::new(*x, *y))
            .unwrap();
        for (j, packet) in packets.iter().enumerate() {
            let index = j as u8 + 1;
            let public = kit.manifest.encryption_key(index).unwrap();
            let secret = encryption_key(index);
            for _ in 0..REPEATS {
                let start = Instant::now();
                let frame = SealedPacket::seal(packet, &public).unwrap();
                seal.push(start.elapsed().as_secs_f64());
                let start = Instant::now();
                // open authenticates the frame and its binding to this contribution.
                let _packet = frame
                    .open(&secret, &kit.context, &contribution, index)
                    .unwrap();
                open.push(start.elapsed().as_secs_f64());
                frame_bytes = frame.as_bytes().len();
            }
        }
    }
    println!(
        "seal-open-cost {}",
        serde_json::json!({
            "packets": seal.len() / REPEATS,
            "repeats_per_packet": REPEATS,
            "plaintext_bytes": PACKET_PLAINTEXT_BYTES,
            "frame_bytes": frame_bytes,
            "seal_seconds": spread(seal),
            "open_seconds": spread(open),
        })
    );
}
