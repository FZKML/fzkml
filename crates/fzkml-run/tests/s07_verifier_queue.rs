//! Integration-only harness. S03 wires the isolated component into the authority.
#[path = "../../../experiments/s07/verifier-queue/queue.rs"]
mod queue;

use ed25519_dalek::Signer;
use fzkml_core::aggregation::{
    Availability, Client, Context, Contribution, Ledger, LedgerRead, Recipient, SealedPacket,
    VerifiedAdmission, Verifier, Witness, hash,
};
use fzkml_run::roles::{FIXTURE, Setup, setup};
use queue::{Cancel, Completion, End, Limits, Queue, Request, Submit, Ticket, Usage};
use serde_json::{Value, json};
use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

fn limits() -> Limits {
    Limits {
        workers: 2,
        waiting: 3,
        items: 3,
        bytes: 36_864,
        item_bytes: 12_288,
        terminal: 8,
    }
}

fn request(client: u8) -> Request {
    Request {
        context: [11; 32],
        client: [client; 32],
        payload: [client; 32],
    }
}

fn queued(value: Submit) -> Ticket {
    match value {
        Submit::Queued(ticket) => ticket,
        other => panic!("expected queued, got {other:?}"),
    }
}

#[test]
fn bounds_cancellation_coalescing_and_generation_fence() {
    let mut q = Queue::new(
        1,
        Limits {
            workers: 1,
            waiting: 2,
            items: 3,
            bytes: 8,
            item_bytes: 5,
            terminal: 2,
        },
    )
    .unwrap();
    let a = queued(q.submit(request(1), 3, || 'a'));
    let b = queued(q.submit(request(2), 2, || 'b'));
    assert_eq!(
        q.submit(request(3), 1, || panic!("waiting cap")),
        Submit::Backpressure
    );
    assert_eq!(
        q.submit(request(1), 3, || panic!("exact retry")),
        Submit::Coalesced(a)
    );
    let conflict = Request {
        payload: [99; 32],
        ..request(1)
    };
    assert_eq!(
        q.submit(conflict, 3, || panic!("conflict")),
        Submit::Conflict
    );
    assert_eq!(q.start(), Some((a, 'a')));
    assert_eq!(q.start(), None);
    assert_eq!(q.cancel(b), Cancel::WaitingCancelled);
    assert_eq!(q.cancel(b), Cancel::Terminal(End::Cancelled));
    assert_eq!(
        q.usage(),
        Usage {
            waiting: 0,
            running: 1,
            bytes: 3
        }
    );
    let c = queued(q.submit(request(3), 5, || 'c'));
    assert_eq!(q.cancel(a), Cancel::RunningCancellationPending);
    assert_eq!(
        q.submit(request(4), 1, || panic!("byte cap")),
        Submit::Backpressure
    );
    assert_eq!(q.complete(c, 99), Completion::Stale);
    assert_eq!(
        q.usage(),
        Usage {
            waiting: 1,
            running: 1,
            bytes: 8
        }
    );
    assert_eq!(q.complete(a, 12), Completion::Cancelled);
    assert_eq!(q.complete(a, 12), Completion::Stale);
    assert_eq!(
        q.submit(request(1), 3, || panic!("terminal retry")),
        Submit::Terminal(End::Cancelled)
    );
    assert_eq!(q.start(), Some((c, 'c')));
    assert_eq!(q.complete(c, 14), Completion::Verdict(14));
    assert_eq!(q.cancel(c), Cancel::Terminal(End::VerdictDelivered));
    assert_eq!(q.usage(), Usage::default());
    let generation_reused_sequence = queued(q.submit(request(2), 2, || 'd'));
    assert_eq!(q.complete(b, 0), Completion::Stale);
    assert_ne!(generation_reused_sequence, b);

    let mut restarted = Queue::new(2, limits()).unwrap();
    let fresh = queued(restarted.submit(request(1), 3, || 'f'));
    assert_eq!(restarted.start(), Some((fresh, 'f')));
    assert_eq!(restarted.complete(a, false), Completion::Stale);
    assert_eq!(restarted.complete(fresh, true), Completion::Verdict(true));
}

#[test]
fn item_and_oversize_flood_do_not_allocate_jobs() {
    let mut q = Queue::new(
        1,
        Limits {
            items: 1,
            ..limits()
        },
    )
    .unwrap();
    let a = queued(q.submit(request(1), 4000, || 7));
    assert_eq!(q.start(), Some((a, 7)));
    for client in 2..130 {
        assert_eq!(
            q.submit(request(client), limits().item_bytes + 1, || panic!(
                "oversized job"
            )),
            Submit::Oversized
        );
        assert_eq!(
            q.submit(request(client), 4, || panic!("item cap")),
            Submit::Backpressure
        );
    }
    assert_eq!(
        q.usage(),
        Usage {
            waiting: 0,
            running: 1,
            bytes: 4000
        }
    );
    assert_eq!(q.complete(a, true), Completion::Verdict(true));
    assert_eq!(q.usage(), Usage::default());
}

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[derive(Clone)]
struct Input {
    context: Context,
    contribution: Contribution,
    acks: Vec<Availability>,
}

impl Input {
    fn binding(&self) -> (Request, usize) {
        let body = (&self.context, &self.contribution, &self.acks);
        let size = serde_json::to_vec(&body).unwrap().len();
        let request = Request {
            context: self.context.id().unwrap(),
            client: self.contribution.nullifier(&self.context).unwrap(),
            payload: hash("s07-verifier-input-v1", &body).unwrap(),
        };
        (request, size)
    }

    fn verify(self, verifier: &Verifier) -> fzkml_run::Result<VerifiedAdmission> {
        VerifiedAdmission::verify(verifier, self.context, self.contribution, self.acks)
    }
}

struct Fixture {
    _scratch: Scratch,
    setup: Setup,
    verifier: Verifier,
    inputs: Vec<Input>,
    phases: Value,
}

fn micros(t: Instant) -> u64 {
    u64::try_from(t.elapsed().as_micros()).unwrap()
}

impl Fixture {
    fn new() -> Self {
        let suffix = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!("s07-queue-{}-{suffix}", std::process::id()));
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(&path)
            .unwrap();
        let scratch = Scratch(path.clone());
        let setup_dir = path.join("setup");
        let t = Instant::now();
        setup(&setup_dir, 3600, fzkml_run::keys::now() - 5).unwrap();
        let setup_us = micros(t);
        let setup = Setup(setup_dir);
        let t = Instant::now();
        let verifier = setup.verifier().unwrap();
        let load_verifier_us = micros(t);
        let t = Instant::now();
        let parameters = setup.parameters().unwrap();
        let load_prover_us = micros(t);
        let context = setup.manifest().unwrap().context;
        let mut inputs = Vec::new();
        let mut contribute = Vec::new();
        let mut seal = Vec::new();
        let mut open = Vec::new();
        let mut acknowledge = Vec::new();
        let mut packet_sizes = Vec::new();
        for (i, (x, y)) in FIXTURE.into_iter().enumerate() {
            let client = Client::new(
                setup.key(&format!("client-{}", i + 1)).unwrap(),
                setup.credential(i + 1).unwrap(),
            )
            .unwrap();
            let t = Instant::now();
            let (contribution, packets) = client
                .contribute(&context, &parameters, Witness::new(x, y))
                .unwrap();
            contribute.push(micros(t));
            let mut acks = Vec::new();
            for (r, packet) in (1..=3).zip(packets) {
                let secret = setup.encryption_key(r).unwrap();
                let mut recipient =
                    Recipient::new(r, setup.key(&format!("recipient-{r}")).unwrap()).unwrap();
                let t = Instant::now();
                let frame = SealedPacket::seal(&packet, &secret.public_key()).unwrap();
                seal.push(micros(t));
                packet_sizes.push(frame.as_bytes().len());
                let t = Instant::now();
                let packet = frame.open(&secret, &context, &contribution, r).unwrap();
                open.push(micros(t));
                let t = Instant::now();
                acks.push(
                    recipient
                        .receive(&context, &parameters, &contribution, packet)
                        .unwrap(),
                );
                acknowledge.push(micros(t));
            }
            inputs.push(Input {
                context: context.clone(),
                contribution,
                acks,
            });
        }
        let phases = json!({
            "fresh_setup_us": setup_us, "load_verifier_us": load_verifier_us,
            "load_prover_us": load_prover_us, "client_contribute_us": contribute,
            "packet_seal_us": seal, "packet_open_us": open,
            "recipient_verify_and_ack_us": acknowledge, "physical_frame_bytes": packet_sizes,
            "contribution_proof_bytes": inputs.iter().map(|input| input.contribution.proof.len()).collect::<Vec<_>>()
        });
        Self {
            _scratch: scratch,
            setup,
            verifier,
            inputs,
            phases,
        }
    }

    fn writer(&self) -> Ledger {
        let manifest = self.setup.manifest().unwrap();
        Ledger::open_writer(
            &self._scratch.0.join("authority.sqlite"),
            self.setup.key("authority").unwrap(),
            manifest.context.issuer,
            &self.setup.genesis().unwrap(),
        )
        .unwrap()
    }
}

#[test]
fn real_verdict_commits_once_and_cancelled_or_old_worker_has_no_effect() {
    use std::sync::{Arc, Barrier, Mutex};

    let fixture = Fixture::new();
    let mut ledger = fixture.writer();
    let good = fixture.inputs[0].clone();
    let cancelled = fixture.inputs[1].clone();
    ledger.begin(&good.context).unwrap();
    let mut q = Queue::new(ledger.epoch(), limits()).unwrap();
    let (key, size) = good.binding();
    let old = queued(q.submit(key, size, || good.clone()));
    let (cancel_key, cancel_size) = cancelled.binding();
    let cancel_ticket = queued(q.submit(cancel_key, cancel_size, || cancelled));
    let (_, verification) = q.start().unwrap();
    let (_, cancelled_work) = q.start().unwrap();
    assert_eq!(q.cancel(cancel_ticket), Cancel::RunningCancellationPending);

    let (verified, cancelled_result) = std::thread::scope(|scope| {
        let verifier = &fixture.verifier;
        let worker = scope.spawn(move || verification.verify(verifier).unwrap());
        let cancelled_result = cancelled_work.verify(verifier).unwrap();
        (Arc::new(worker.join().unwrap()), cancelled_result)
    });
    assert!(matches!(
        q.complete(cancel_ticket, cancelled_result),
        Completion::Cancelled
    ));

    let q = Arc::new(Mutex::new(q));
    let gate = Arc::new(Barrier::new(2));
    let accepted = std::thread::scope(|scope| {
        let callbacks = (0..2)
            .map(|_| {
                let q = Arc::clone(&q);
                let gate = Arc::clone(&gate);
                let decision = Arc::clone(&verified);
                scope.spawn(move || {
                    gate.wait();
                    q.lock().unwrap().complete(old, decision)
                })
            })
            .collect::<Vec<_>>();
        callbacks
            .into_iter()
            .filter_map(|callback| match callback.join().unwrap() {
                Completion::Verdict(value) => Some(value),
                Completion::Stale => None,
                Completion::Cancelled => panic!("uncancelled job"),
            })
            .collect::<Vec<_>>()
    });
    assert_eq!(accepted.len(), 1);
    ledger.commit_verified_admission(&accepted[0]).unwrap();
    assert_eq!(ledger.accepted_count(&good.context).unwrap(), 1);
    drop(ledger);

    let mut restarted = fixture.writer();
    let mut q = Queue::new(restarted.epoch(), limits()).unwrap();
    let fresh = queued(q.submit(key, size, || good.clone()));
    let (_, job) = q.start().unwrap();
    assert!(matches!(q.complete(old, ()), Completion::Stale));
    let Completion::Verdict(verified) = q.complete(fresh, job.verify(&fixture.verifier).unwrap())
    else {
        panic!("fresh worker did not deliver a result");
    };
    restarted.commit_verified_admission(&verified).unwrap();
    assert_eq!(restarted.accepted_count(&good.context).unwrap(), 1);
    let events = restarted.events(Some(good.context.id().unwrap())).unwrap();
    assert_eq!(
        events
            .iter()
            .filter(|row| row.kind == "submission-accepted")
            .count(),
        1
    );
}

/// Bounded diagnostic telemetry. No timing assertion is used as a test gate.
#[test]
#[ignore = "local diagnostic benchmark; use --ignored --nocapture"]
fn composed_verifier_queue_probe() {
    let mut trials = Vec::new();
    for epoch in 1..=3 {
        let fixture = Fixture::new();
        let mut mixed = fixture.inputs.clone();
        // Synthetic client 3 can sign its own mismatched proof. This clears
        // authentication and reaches the genuine Groth16 verification path.
        mixed[2].contribution.proof = mixed[0].contribution.proof.clone();
        let body = mixed[2].contribution.body().unwrap();
        mixed[2].contribution.signature = fixture
            .setup
            .key("client-3")
            .unwrap()
            .sign(&body)
            .to_bytes()
            .to_vec();
        let bindings: Vec<_> = mixed.iter().map(Input::binding).collect();
        let caps = limits();
        let mut q = Queue::new(epoch, caps).unwrap();
        let started = Instant::now();
        for (item, (id, size)) in mixed.into_iter().zip(&bindings) {
            queued(q.submit(*id, *size, || item));
        }
        let peak = q.usage();
        for key in 1..=128 {
            let alias = Request {
                client: [key; 32],
                ..request(0)
            };
            assert_eq!(
                q.submit(alias, caps.item_bytes + 1, || panic!("oversize")),
                Submit::Oversized
            );
            assert_eq!(
                q.submit(alias, 1, || panic!("waiting cap")),
                Submit::Backpressure
            );
        }
        for _ in 0..32 {
            let (id, size) = bindings[2];
            assert!(matches!(
                q.submit(id, size, || panic!("invalid exact retry")),
                Submit::Coalesced(_)
            ));
        }

        let mut delays = Vec::new();
        let mut verification = Vec::new();
        let mut completion = Vec::new();
        let mut valid = 0;
        let mut invalid = 0;
        let mut peak_workers = 0;
        while q.usage().waiting > 0 {
            std::thread::scope(|scope| {
                let mut workers = Vec::new();
                while let Some((ticket, job)) = q.start() {
                    let verifier = &fixture.verifier;
                    workers.push((
                        ticket,
                        scope.spawn(move || {
                            let delay = micros(started);
                            let run = Instant::now();
                            let result = job.verify(verifier);
                            (delay, micros(run), micros(started), result)
                        }),
                    ));
                }
                peak_workers = peak_workers.max(workers.len());
                for (ticket, worker) in workers {
                    let (delay, wall, finish, verdict) = worker.join().unwrap();
                    let status = match q.complete(ticket, verdict) {
                        Completion::Verdict(Ok(_)) => {
                            valid += 1;
                            "valid"
                        }
                        Completion::Verdict(Err(error)) => {
                            assert_eq!(error.0, "invalid-private-transition-proof");
                            invalid += 1;
                            "invalid-proof"
                        }
                        _ => panic!("unexpected completion"),
                    };
                    delays.push(json!([status, delay]));
                    verification.push(json!([status, wall]));
                    completion.push(json!([status, finish]));
                }
            });
        }
        assert_eq!((valid, invalid), (2, 1));
        assert_eq!(q.usage(), Usage::default());
        trials.push(json!({
            "repetition": epoch, "phases": fixture.phases, "valid": valid, "invalid": invalid,
            "oversized": 128, "backpressure": 128, "coalesced_invalid_retries": 32,
            "payload_bytes": bindings.iter().map(|(_, size)| *size).collect::<Vec<_>>(),
            "peak_items": peak.waiting, "peak_reserved_bytes": peak.bytes, "peak_workers": peak_workers,
            "queue_delay_us": delays, "worker_wall_us": verification, "completion_us": completion,
            "burst_wall_us": micros(started)
        }));
    }
    println!("S07_METRICS {}", json!({"trials": trials}));
}
