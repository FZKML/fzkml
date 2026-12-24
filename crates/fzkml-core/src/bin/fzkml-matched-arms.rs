//! Run the protected aggregation with required proofs on supplied public synthetic
//! records, so an outcome experiment can compare it with plain federation.
//!
//! Reads one JSON plan on stdin and writes one JSON report. Every contribution carries a
//! genuine Groth16 proof and every round uses the unchanged ledger and recipients. All
//! roles share this process: it checks semantics, not isolation or a network.
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    CONTEXT_VERSION, Client, Context, Credential, FIRST_V2_KEY_EPOCH, Ledger, Parameters, Profile,
    Recipient, RecipientEncryptionKey, State, Witness, hash, hex, local_update,
};
use rand::rngs::OsRng;
use serde::{Deserialize, Serialize};
use std::{path::Path, time::Instant};

const MAX_ROUNDS: usize = 64;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    counts: [u32; 3],
    attempts: Vec<Attempt>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Attempt {
    seed: u64,
    initial_w: i64,
    /// Per round, one public synthetic (x, y) record per client.
    rounds: Vec<[(i64, i64); 3]>,
    /// Round (from 0) in which client 3 never contributes.
    client_missing_in_round: Option<usize>,
}

#[derive(Serialize)]
struct Round {
    model: i64,
    weighted_sum: i64,
    denominator: u32,
    release_id: String,
    prove_seconds: [f64; 3],
    receive_seconds: f64,
    release_seconds: f64,
    /// Elapsed since the attempt started; key setup is reported apart.
    released_at_seconds: f64,
    application_bytes: usize,
}

#[derive(Serialize)]
struct Outcome {
    seed: u64,
    status: &'static str,
    reason: Option<&'static str>,
    rounds: Vec<Round>,
    /// Time used by the round that produced no release.
    unreleased_seconds: Option<f64>,
}

#[derive(Serialize)]
struct Report {
    version: &'static str,
    relation_id: String,
    proof_mode: &'static str,
    setup_seconds: f64,
    attempts: Vec<Outcome>,
}

type Result<T> = std::result::Result<T, ContractError>;

/// Canonical JSON length, as in `aggregation::demo`.
fn size<T: Serialize>(value: &T) -> Result<usize> {
    serde_json::to_vec(value)
        .map(|bytes| bytes.len())
        .map_err(|_| ContractError("report-encoding"))
}

fn attempt(
    plan: &Attempt,
    counts: [u32; 3],
    parameters: &Parameters,
    db: &Path,
) -> Result<Outcome> {
    let authority = SigningKey::generate(&mut OsRng);
    let authority_key = authority.verifying_key().to_bytes();
    let issuer = SigningKey::generate(&mut OsRng);
    let recipient_keys: [SigningKey; 3] = std::array::from_fn(|_| SigningKey::generate(&mut OsRng));
    let mut parent = State::new(plan.initial_w);
    let mut parent_release = None;
    let mut ledger = Ledger::open(db, authority, issuer.verifying_key().to_bytes(), &parent)?;
    let started = Instant::now();
    let mut rounds = Vec::new();
    for (number, records) in plan.rounds.iter().enumerate() {
        let round_started = Instant::now();
        let mut recipients = Vec::new();
        for (i, key) in (1..).zip(&recipient_keys) {
            recipients.push(Recipient::new(i, key.clone())?);
        }
        let context = Context {
            version: CONTEXT_VERSION,
            profile_digest: Profile::pinned_digest(),
            relation_id: Parameters::relation_id()?,
            key_epoch: FIRST_V2_KEY_EPOCH,
            session: hash("matched-arms-session-v1", &(plan.seed, number))?,
            round: parent.sequence,
            parent: parent.clone(),
            clients: [[1; 32], [2; 32], [3; 32]],
            weights: counts,
            recipients: std::array::from_fn(|i| recipients[i].public_key()),
            recipient_encryption_keys: std::array::from_fn(|_| {
                RecipientEncryptionKey::generate().public_key()
            }),
            issuer: issuer.verifying_key().to_bytes(),
            authority: authority_key,
            proof_key: parameters.key_id,
            dimensions: 1,
            encoding: "dense-rne-offset80-v1".into(),
            max_corrupt_recipients: 1,
            max_unavailable_recipients: 1,
            max_contributions_per_entity: 1,
            supersedes: None,
            expires_at: u64::from(u32::MAX),
            parent_release,
        };
        ledger.begin(&context)?;
        let mut prove_seconds = [0.0; 3];
        let mut receive_seconds = 0.0;
        let mut application_bytes = 0;
        for (i, &(x, y)) in records.iter().enumerate() {
            if i == 2 && plan.client_missing_in_round == Some(number) {
                continue;
            }
            let serial = u8::try_from(i + 1).map_err(|_| ContractError("client-index"))?;
            let key = SigningKey::generate(&mut OsRng);
            let credential = Credential::issue(
                &issuer,
                [serial; 32],
                [serial + 10; 32],
                key.verifying_key().to_bytes(),
                0,
                1000,
            )?;
            let client = Client::new(key, credential)?;
            let start = Instant::now();
            let (contribution, packets) =
                client.contribute(&context, parameters, Witness::new(x, y))?;
            prove_seconds[i] = start.elapsed().as_secs_f64();
            // Same accounting as aggregation::demo: four public deliveries, three packets.
            application_bytes += 4 * size(&contribution)? + 3 * (3 * 32 + 1 + 2 * 32);
            let start = Instant::now();
            let acks = recipients
                .iter_mut()
                .zip(packets)
                .map(|(r, packet)| r.receive(&context, parameters, &contribution, packet))
                .collect::<Result<Vec<_>>>()?;
            ledger.admit(&context, parameters, &contribution, &acks)?;
            receive_seconds += start.elapsed().as_secs_f64();
            application_bytes += size(&acks)?;
        }
        let start = Instant::now();
        let (root, accepted) = match ledger.freeze(&context) {
            Ok(frozen) => frozen,
            Err(error) => {
                return Ok(Outcome {
                    seed: plan.seed,
                    status: "incomplete",
                    reason: Some(error.0),
                    rounds,
                    unreleased_seconds: Some(round_started.elapsed().as_secs_f64()),
                });
            }
        };
        let attempt_id = hash("matched-arms-attempt-v1", &(plan.seed, number))?;
        let permit = ledger.reserve(&context, root, attempt_id)?;
        // Recipient 3 stays silent: every release uses the two-of-three threshold.
        let shares = recipients[..2]
            .iter()
            .map(|r| r.aggregate(&context, &permit, &accepted))
            .collect::<Result<Vec<_>>>()?;
        let released = ledger.finish(&context, &permit, &shares, attempt_id)?;
        let mut expected = 0;
        for (&(x, y), n) in records.iter().zip(counts) {
            expected += i64::from(n) * local_update(parent.model, x, y)?;
        }
        if released.weighted_sum != expected {
            return Err(ContractError("matched-arms-reference-mismatch"));
        }
        application_bytes += 3 * size(&permit)? + size(&shares)? + size(&released)?;
        rounds.push(Round {
            model: released.model,
            weighted_sum: released.weighted_sum,
            denominator: released.denominator,
            release_id: hex(&released.release_id),
            prove_seconds,
            receive_seconds,
            release_seconds: start.elapsed().as_secs_f64(),
            released_at_seconds: started.elapsed().as_secs_f64(),
            application_bytes,
        });
        parent_release = Some(released.release_id);
        parent = released.child;
    }
    Ok(Outcome {
        seed: plan.seed,
        status: "completed",
        reason: None,
        rounds,
        unreleased_seconds: None,
    })
}

fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let mut arguments = std::env::args().skip(1);
    let (Some(directory), None) = (arguments.next(), arguments.next()) else {
        return Err("usage: fzkml-matched-arms EMPTY_DIRECTORY < plan.json".into());
    };
    let plan: Plan = serde_json::from_reader(std::io::stdin())?;
    if plan.attempts.is_empty()
        || plan.attempts.iter().any(|a| a.rounds.is_empty())
        || plan.attempts.iter().map(|a| a.rounds.len()).sum::<usize>() > MAX_ROUNDS
    {
        return Err("plan-size".into());
    }
    let start = Instant::now();
    let parameters = Parameters::setup()?;
    let setup_seconds = start.elapsed().as_secs_f64();
    let mut attempts = Vec::new();
    for (i, item) in plan.attempts.iter().enumerate() {
        let db = Path::new(&directory).join(format!("ledger-{i}.sqlite"));
        attempts.push(attempt(item, plan.counts, &parameters, &db)?);
    }
    let report = Report {
        version: "fzkml-matched-arms-1",
        relation_id: hex(&Parameters::relation_id()?),
        proof_mode: "genuine-groth16-local-setup",
        setup_seconds,
        attempts,
    };
    println!("{}", serde_json::to_string(&report)?);
    Ok(())
}
