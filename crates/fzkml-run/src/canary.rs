//! Per-run client input canaries (test only; S02 request F6).
//!
//! A client started with `--canary-input` from a binary built with the `fault-injection`
//! feature proves an input derived from its run id (and the round's parent model) instead
//! of `roles::FIXTURE`. The input is then a leak canary: a scanner looks for its encodings
//! in role logs, published files and status views, where none may appear. Default builds
//! refuse the flag, and the default demo keeps `FIXTURE` and `demo::REFERENCE`.
//!
//! Inputs are bounded to [-32, 32] by the circuit, so their decimal forms carry little
//! entropy; the derivation makes them as distinctive as that range allows (two digits,
//! six distinct values, a negative value in every pair) and the binary forms (i64 LE)
//! carry the rest. A canary not found is evidence about these encodings and these files
//! only.
use crate::Result;
use crate::api::Manifest;
use crate::roles::{FIXTURE, Setup};
#[cfg(feature = "fault-injection")]
use fzkml_core::aggregation::DurableRecipient;
use fzkml_core::aggregation::{AggregateShare, PARENT_RANGE, Packet, hex, local_update};
use fzkml_core::{Batch, ContractError, evaluate};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::path::Path;

/// Side file under a demo output directory; it holds the canaries, so scanners skip it.
pub const FILE: &str = "client-input-canaries.json";
pub const VERSION: &str = "fzkml-client-input-canaries-v2";
const DOMAIN: &[u8] = b"fzkml-client-input-canary-v1\0";

/// (weighted sum, denominator, model) of the plain computation over `inputs`.
pub fn expected(
    parent: i64,
    weights: [u32; 3],
    inputs: &[(i64, i64); 3],
) -> Result<(i64, u32, i64)> {
    let batch = Batch {
        w: parent,
        x: inputs.map(|(x, _)| x),
        y: inputs.map(|(_, y)| y),
        counts: weights,
    };
    let result = evaluate(&batch)?;
    let mut sum = 0;
    for (update, weight) in result.updates.iter().zip(weights) {
        sum += update * i64::from(weight);
    }
    Ok((sum, weights.iter().sum(), result.output))
}

/// The three clients' inputs for a run: a deterministic function of the run id and the
/// parent model, so every client process and the test harness derive the same values.
pub fn inputs(run_id: &[u8; 32], parent: i64, weights: [u32; 3]) -> Result<[(i64, i64); 3]> {
    let fixture = expected(parent, weights, &FIXTURE).ok();
    for counter in 0u32..4096 {
        let digest = Sha256::new()
            .chain_update(DOMAIN)
            .chain_update(run_id)
            .chain_update(parent.to_le_bytes())
            .chain_update(counter.to_le_bytes())
            .finalize();
        let value = |k: usize| {
            let magnitude = 10 + i64::from(digest[2 * k] % 23);
            if digest[2 * k + 1] & 1 == 1 {
                -magnitude
            } else {
                magnitude
            }
        };
        let candidate = [
            (value(0), value(1)),
            (value(2), value(3)),
            (value(4), value(5)),
        ];
        if acceptable(&candidate, parent, weights, fixture) {
            return Ok(candidate);
        }
    }
    Err(ContractError("synthetic-reference-mismatch"))
}

fn acceptable(
    candidate: &[(i64, i64); 3],
    parent: i64,
    weights: [u32; 3],
    fixture: Option<(i64, u32, i64)>,
) -> bool {
    let values: Vec<i64> = candidate.iter().flat_map(|&(x, y)| [x, y]).collect();
    let distinct = values
        .iter()
        .enumerate()
        .all(|(i, v)| !values[i + 1..].contains(v));
    let negative = candidate.iter().all(|&(x, y)| x < 0 || y < 0);
    let local = candidate
        .iter()
        .all(|&(x, y)| local_update(parent, x, y).is_ok());
    // The released model must be a valid next parent, and the weighted sum must differ
    // from the fixture's, so a client that ignored the switch is caught by the oracle.
    let released = expected(parent, weights, candidate)
        .ok()
        .filter(|&(sum, _, model)| {
            (PARENT_RANGE.0..=PARENT_RANGE.1).contains(&model) && fixture.is_none_or(|f| f.0 != sum)
        });
    distinct && negative && local && released.is_some()
}

/// The inputs for `manifest`'s run (round context, parent model and weights).
pub fn for_manifest(manifest: &Manifest) -> Result<[(i64, i64); 3]> {
    let context = &manifest.context;
    inputs(&manifest.run_id()?, context.parent.model, context.weights)
}

/// Canonical binary form of one client input: x then y, each i64 little-endian (the
/// layout `fzkml_core::Batch::encode` uses).
pub fn binary(x: i64, y: i64) -> [u8; 16] {
    let mut out = [0; 16];
    out[..8].copy_from_slice(&x.to_le_bytes());
    out[8..].copy_from_slice(&y.to_le_bytes());
    out
}

/// The data message a client commits to, (x + 32) + 65 (y + 32), as a 32-byte LE scalar.
pub fn packed(x: i64, y: i64) -> [u8; 32] {
    let value = (x + 32) + 65 * (y + 32);
    let mut out = [0; 32];
    out[..8].copy_from_slice(&value.to_le_bytes());
    out
}

fn base64(bytes: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, b)| n | (u32::from(*b) << (16 - 8 * i)));
        for i in 0..=chunk.len() {
            out.push(TABLE[((n >> (18 - 6 * i)) & 63) as usize] as char);
        }
    }
    out
}

fn decimal(bytes: &[u8]) -> String {
    bytes
        .iter()
        .map(|b| b.to_string())
        .collect::<Vec<_>>()
        .join(",")
}

/// Text forms of one client input. A scanner compares them with each file both as is
/// and with ASCII whitespace removed, so pretty-printed forms match the compact ones.
pub fn text_forms(x: i64, y: i64) -> Vec<String> {
    let raw = binary(x, y);
    let packed = packed(x, y);
    vec![
        format!("\"x\":{x},\"y\":{y}"),
        format!("x:{x},y:{y}"),
        format!("x={x},y={y}"),
        format!("[{x},{y}]"),
        format!("({x},{y})"),
        hex(&raw),
        hex(&raw).to_uppercase(),
        base64(&raw),
        decimal(&raw),
        hex(&packed),
        decimal(&packed),
    ]
}

#[derive(Serialize)]
pub struct ClientCanary {
    pub index: usize,
    pub x: i64,
    pub y: i64,
    /// Searched as is and with ASCII whitespace removed.
    pub text: Vec<String>,
    /// `binary(x, y)` in hex; searched as raw bytes.
    pub binary_hex: String,
}
#[derive(Serialize)]
pub struct RoundCanary {
    pub round: u32,
    pub run_id: String,
    pub parent_model: i64,
    pub weights: [u32; 3],
    /// The plain computation over the canary inputs; the release must equal it.
    pub weighted_sum: i64,
    pub denominator: u32,
    pub model: i64,
    pub clients: Vec<ClientCanary>,
    /// Filled once the round is over (`packets`); empty before that.
    pub packets: Vec<PacketCanary>,
}
/// Plaintext Shamir share and blind of one stored packet. Runtime files hold it only
/// sealed, so its bytes belong in no file but `FILE`.
#[derive(Serialize)]
pub struct PacketCanary {
    pub recipient: u8,
    pub serial: String,
    pub share_hex: String,
    pub blind_hex: String,
}
/// Open every packet in the three recipient stores of a finished round with the setup's
/// recipient keys. Builds without `fault-injection` refuse.
#[cfg(feature = "fault-injection")]
pub fn packets(setup: &Setup, sockets: &Path) -> Result<Vec<PacketCanary>> {
    let context = setup.manifest()?.context;
    let mut found = Vec::new();
    for recipient in 1..=3u8 {
        let store = sockets.join(format!("recipient-{recipient}.sqlite"));
        if !store.exists() {
            continue; // variant B starts only two recipients
        }
        let secret = setup.encryption_key(recipient)?;
        for (serial, share, blind) in
            DurableRecipient::plaintext_packets(&store, &context, &secret, recipient)?
        {
            found.push(PacketCanary {
                recipient,
                serial: hex(&serial),
                share_hex: hex(&share),
                blind_hex: hex(&blind),
            });
        }
    }
    Ok(found)
}
#[cfg(not(feature = "fault-injection"))]
pub fn packets(_: &Setup, _: &Path) -> Result<Vec<PacketCanary>> {
    Err(ContractError("unexpected-argument"))
}

/// Test only: `FZKML_CANARY_LEAK=stderr` makes two roles print private values to stderr.
/// The disclosure harness runs once like this to prove that such leaks are caught (#52).
#[cfg(feature = "fault-injection")]
fn leaking() -> bool {
    std::env::var("FZKML_CANARY_LEAK").as_deref() == Ok("stderr")
}
/// The coordinator's leak: an aggregate share it received.
pub fn leak(share: &AggregateShare) {
    #[cfg(feature = "fault-injection")]
    if leaking() {
        eprintln!("debug: aggregate share {}", hex(&share.share));
    }
    #[cfg(not(feature = "fault-injection"))]
    let _ = share;
}
/// Client 1's leak: its input and the plaintext share and blind of each packet it dealt.
pub fn leak_client(index: usize, (x, y): (i64, i64), packets: &[Packet]) -> Result<()> {
    #[cfg(feature = "fault-injection")]
    if index == 1 && leaking() {
        eprintln!("debug: input x={x},y={y}");
        for packet in packets {
            let (share, blind) = packet.plaintext()?;
            eprintln!("debug: packet {} {}", hex(&share), hex(&blind));
        }
    }
    #[cfg(not(feature = "fault-injection"))]
    let _ = (index, x, y, packets);
    Ok(())
}
impl RoundCanary {
    pub fn new(manifest: &Manifest) -> Result<Self> {
        let context = &manifest.context;
        let inputs = for_manifest(manifest)?;
        let (weighted_sum, denominator, model) =
            expected(context.parent.model, context.weights, &inputs)?;
        Ok(Self {
            round: context.round,
            run_id: hex(&manifest.run_id()?),
            parent_model: context.parent.model,
            weights: context.weights,
            weighted_sum,
            denominator,
            model,
            clients: inputs
                .iter()
                .enumerate()
                .map(|(i, &(x, y))| ClientCanary {
                    index: i + 1,
                    x,
                    y,
                    text: text_forms(x, y),
                    binary_hex: hex(&binary(x, y)),
                })
                .collect(),
            packets: vec![],
        })
    }
    /// Every canary form found in `data`, as "client-N:form".
    pub fn find(&self, data: &[u8]) -> Vec<String> {
        let flat: Vec<u8> = data
            .iter()
            .copied()
            .filter(|b| !b" \t\r\n".contains(b))
            .collect();
        let mut hits = Vec::new();
        for client in &self.clients {
            for form in &client.text {
                if contains(data, form.as_bytes()) || contains(&flat, form.as_bytes()) {
                    hits.push(format!("client-{}:{form}", client.index));
                }
            }
            if contains(data, &binary(client.x, client.y)) {
                hits.push(format!("client-{}:binary", client.index));
            }
        }
        hits
    }
}
fn contains(haystack: &[u8], needle: &[u8]) -> bool {
    !needle.is_empty() && haystack.windows(needle.len()).any(|w| w == needle)
}

/// Contents of `FILE`: the canaries of every round a demo ran with `--canary-inputs`.
#[derive(Serialize)]
pub struct CanaryFile<'a> {
    pub version: &'static str,
    pub scope: &'static str,
    pub rounds: &'a [RoundCanary],
}
pub const SCOPE: &str = "Test only (fault-injection build): per-run synthetic client inputs and packet shares used as leak canaries. This file is their only legitimate copy; scanners skip it. No privacy guarantee follows from a canary not being found.";

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inputs_are_deterministic_distinct_and_in_range() {
        for seed in 0u8..64 {
            let run = [seed; 32];
            for parent in [8, 9, -20, 32] {
                let a = inputs(&run, parent, [1, 2, 1]).unwrap();
                assert_eq!(a, inputs(&run, parent, [1, 2, 1]).unwrap());
                assert_ne!(a, FIXTURE);
                assert!(acceptable(
                    &a,
                    parent,
                    [1, 2, 1],
                    expected(parent, [1, 2, 1], &FIXTURE).ok()
                ));
                for (x, y) in a {
                    assert!((10..=32).contains(&x.abs()) && (10..=32).contains(&y.abs()));
                }
            }
        }
        assert_ne!(
            inputs(&[1; 32], 8, [1, 2, 1]).unwrap(),
            inputs(&[2; 32], 8, [1, 2, 1]).unwrap()
        );
    }

    #[test]
    fn expected_matches_fixture_reference() {
        // demo::REFERENCE round 1: (8, 36, 4, 9).
        assert_eq!(expected(8, [1, 2, 1], &FIXTURE).unwrap(), (36, 4, 9));
        assert_eq!(expected(9, [1, 2, 1], &FIXTURE).unwrap(), (40, 4, 10));
    }

    #[test]
    fn forms_found_pretty_or_binary_and_not_in_unrelated_bytes() {
        let round = RoundCanary {
            round: 1,
            run_id: String::new(),
            parent_model: 8,
            weights: [1, 2, 1],
            weighted_sum: 0,
            denominator: 4,
            model: 0,
            clients: vec![ClientCanary {
                index: 1,
                x: -23,
                y: 17,
                text: text_forms(-23, 17),
                binary_hex: hex(&binary(-23, 17)),
            }],
            packets: vec![],
        };
        let pretty = serde_json::to_vec_pretty(&serde_json::json!({"x": -23, "y": 17})).unwrap();
        assert!(!round.find(&pretty).is_empty());
        let mut raw = b"prefix".to_vec();
        raw.extend_from_slice(&binary(-23, 17));
        assert!(round.find(&raw).contains(&"client-1:binary".to_string()));
        assert_eq!(base64(&[0xff, 0xee, 0xdd, 0x01]), "/+7dAQ");
        assert!(round.find(b"{\"x\":-23,\"y\":18} [23,17] 0,0,0").is_empty());
    }
}
