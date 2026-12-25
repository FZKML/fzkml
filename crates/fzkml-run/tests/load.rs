//! Load bounds of the live roles (#77): slow connections, oversized frames, invalid
//! proofs, duplicate retries and honest clients at once. Local, synthetic and bounded;
//! no test asserts a speed.
use ed25519_dalek::Signer;
use fzkml_core::aggregation::{
    Availability, Client, Contribution, Credential, LedgerRead, LedgerView, SealedPacket, Witness,
    hex,
};
use fzkml_run::api::{Hello, Manifest};
use fzkml_run::demo::Cluster;
use fzkml_run::keys::{Enrollment, now};
use fzkml_run::load::{Bounds, CONNECTION_LIMIT, PILOT_A1, QUEUE_FULL};
use fzkml_run::roles::{FIXTURE, Setup, setup};
use fzkml_run::transport::{
    Connection, MAX_FRAME, Message, bind, read_frame, serve, socket_path, write_frame,
};
use serde_json::{Value, json};
use std::io::Write;
use std::os::unix::fs::DirBuilderExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Barrier, Mutex};
use std::time::{Duration, Instant};

const LIMIT: Duration = Duration::from_secs(600);

struct Root(PathBuf);
impl Root {
    fn new(name: &str) -> Self {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .subsec_nanos();
        let path = std::env::temp_dir().join(format!("fzl-{name}-{}-{nanos}", std::process::id()));
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(&path)
            .unwrap();
        Self(path)
    }
}
impl Drop for Root {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn cluster(name: &str) -> (Root, Cluster) {
    let root = Root::new(name);
    let bin = Path::new(env!("CARGO_BIN_EXE_fzkml-run"));
    let cluster = Cluster::new(bin, &root.0).unwrap();
    (root, cluster)
}
fn hello(setup: &Setup, role: &str) -> Hello {
    let key = setup.key(role).unwrap();
    let role = role.split('-').next().unwrap();
    Hello::new(&setup.manifest().unwrap(), role, "hello", &key).unwrap()
}
/// The refusal code a role answers with, if any.
fn answer(stream: &mut UnixStream) -> Option<String> {
    stream
        .set_read_timeout(Some(Duration::from_secs(60)))
        .unwrap();
    match read_frame(stream) {
        Ok(Some(Message::Rejected { code })) => Some(code),
        _ => None,
    }
}
fn until(what: &str, ready: impl Fn() -> bool) {
    let start = Instant::now();
    while !ready() {
        assert!(start.elapsed() < Duration::from_secs(60), "{what}");
        std::thread::sleep(Duration::from_millis(5));
    }
}
/// Ascending exact samples.
fn percentile(samples: &[u64], percent: usize) -> u64 {
    samples[(samples.len() * percent).div_ceil(100).max(1) - 1]
}

// --------------------------------------------------------------- one role, in process

struct Served {
    handled: usize,
    stop: bool,
}
/// Run `peers` against a role with `bounds` that takes `work` for each `Publish`, then
/// stop it with `Freeze`. Returns how many frames it handled, the stopping one included,
/// and how long it took to stop.
fn served(bounds: &Bounds, work: Duration, peers: impl FnOnce(&Setup, &Path)) -> (usize, Duration) {
    let root = Root::new("serve");
    let sockets = &root.0;
    setup(&sockets.join("setup"), 3600, now() - 5).unwrap();
    let setup = Setup(sockets.join("setup"));
    let manifest: Manifest = setup.manifest().unwrap();
    let listener = bind(sockets, "authority").unwrap();
    // The role runs detached, so a failed assertion ends the test instead of waiting for
    // a role that nobody stops.
    let (bounds, (done, ended)) = (bounds.clone(), std::sync::mpsc::channel());
    std::thread::spawn(move || {
        let mut state = Served {
            handled: 0,
            stop: false,
        };
        let result = serve(
            &listener,
            &manifest,
            &bounds,
            &mut state,
            |_, _, _, _| Ok(()),
            |_, _| Ok(()),
            |s, _, _, message, ()| {
                if matches!(message, Message::Freeze) {
                    s.stop = true;
                } else {
                    std::thread::sleep(work);
                }
                s.handled += 1;
                Ok(Value::Null)
            },
            |s| s.stop,
        );
        let _ = done.send((result, state.handled));
    });
    peers(&setup, sockets);
    let operator = hello(&setup, "operator");
    let mut operator = Connection::open_retry(sockets, "authority", &operator, None, 50).unwrap();
    let asked = Instant::now();
    operator.call(&Message::Freeze).unwrap();
    let (result, handled) = ended.recv_timeout(Duration::from_secs(60)).unwrap();
    result.unwrap();
    (handled, asked.elapsed())
}
fn connect(sockets: &Path, role: &str) -> UnixStream {
    UnixStream::connect(socket_path(sockets, role)).unwrap()
}

/// A peer that sends nothing, or one byte at a time, holds its place only until the
/// hello deadline. While all places are taken, others are refused with a code.
#[test]
fn slow_peers_lose_their_place_and_the_next_peer_is_served() {
    let bounds = Bounds {
        connections: 4,
        hello: Duration::from_millis(600),
        ..PILOT_A1
    };
    served(&bounds, Duration::ZERO, |setup, sockets| {
        let start = Instant::now();
        let mut silent: Vec<_> = (0..3).map(|_| connect(sockets, "authority")).collect();
        let mut trickle = connect(sockets, "authority");
        trickle.write_all(&64u32.to_be_bytes()).unwrap();
        // Four are open, so the fifth is told why, though its own hello is never read.
        until("the limit is reached", || {
            let refused = Connection::open(sockets, "authority", &hello(setup, "operator"), None);
            refused.err().map(|e| e.0) == Some(CONNECTION_LIMIT.0)
        });
        assert!(
            start.elapsed() < bounds.hello,
            "too slow to observe the limit"
        );
        // Bytes that keep coming do not extend the deadline.
        while start.elapsed() < Duration::from_secs(30) && trickle.write_all(b" ").is_ok() {
            std::thread::sleep(Duration::from_millis(50));
        }
        assert!(start.elapsed() < Duration::from_secs(10));
        for stream in &mut silent {
            assert_eq!(answer(stream).as_deref(), Some("role-unavailable"));
        }
        Connection::open(sockets, "authority", &hello(setup, "operator"), None).unwrap();
    });
}

/// Clients can fill neither the places nor the bytes kept for the coordinator and the
/// operator, and an oversized frame is refused by its length alone.
#[test]
fn a_client_flood_leaves_room_for_the_operator() {
    let bounds = Bounds {
        connections: 6,
        client_connections: 3,
        bytes: MAX_FRAME,
        control_bytes: MAX_FRAME,
        ..PILOT_A1
    };
    let (handled, _) = served(&bounds, Duration::ZERO, |setup, sockets| {
        let open = |role: &str| Connection::open(sockets, "authority", &hello(setup, role), None);
        let mut clients: Vec<_> = (0..3).map(|_| open("client-1").unwrap()).collect();
        assert_eq!(
            open("client-2").err().map(|e| e.0),
            Some(CONNECTION_LIMIT.0)
        );
        let mut operator = open("operator").unwrap();

        // The first client announces a full frame and never sends it: all client bytes
        // are reserved, so the second is refused while the operator is served.
        let length = u32::try_from(MAX_FRAME).unwrap().to_be_bytes();
        clients[0].stream().write_all(&length).unwrap();
        std::thread::sleep(Duration::from_millis(300));
        assert_eq!(
            clients[1].call(&Message::Publish).err().map(|e| e.0),
            Some(QUEUE_FULL.0)
        );
        operator.call(&Message::Publish).unwrap();

        // One byte over the maximum is refused before anything is reserved.
        let length = u32::try_from(MAX_FRAME + 1).unwrap().to_be_bytes();
        clients[2].stream().write_all(&length).unwrap();
        assert_eq!(
            answer(clients[2].stream()).as_deref(),
            Some("oversized-frame")
        );
        assert_eq!(
            write_frame(
                operator.stream(),
                &Message::Rejected {
                    code: "x".repeat(MAX_FRAME)
                }
            )
            .err()
            .map(|e| e.0),
            Some("oversized-frame")
        );
        // The places come back.
        drop(clients);
        until("a client is served again", || {
            open("client-2").is_ok_and(|mut c| c.call(&Message::Publish).is_ok())
        });
    });
    assert_eq!(handled, 3, "refused frames are not handled");
}

/// Waiting frames are capped in all and per client; the refused ones are not handled.
#[test]
fn waiting_frames_are_capped_and_refused_ones_are_not_handled() {
    let bounds = Bounds {
        waiting: 3,
        waiting_per_key: 2,
        ..PILOT_A1
    };
    let (accepted, refused) = (AtomicUsize::new(0), AtomicUsize::new(0));
    let (handled, _) = served(&bounds, Duration::from_millis(500), |setup, sockets| {
        let mut peers: Vec<_> = (0..12)
            .map(|n| {
                let role = format!("client-{}", n % 3 + 1);
                Connection::open(sockets, "authority", &hello(setup, &role), None).unwrap()
            })
            .collect();
        let together = Barrier::new(peers.len());
        std::thread::scope(|scope| {
            for peer in &mut peers {
                scope.spawn(|| {
                    together.wait();
                    match peer.call(&Message::Publish) {
                        Ok(_) => accepted.fetch_add(1, Ordering::SeqCst),
                        Err(e) => {
                            assert_eq!(e.0, QUEUE_FULL.0);
                            // The connection survives, and an exact retry is served.
                            refused.fetch_add(1, Ordering::SeqCst)
                        }
                    };
                });
            }
        });
        peers[0].call(&Message::Publish).unwrap();
    });
    // One runs and three wait; a frame that arrives after the first ended may add one.
    let (accepted, refused) = (accepted.into_inner(), refused.into_inner());
    assert!((4..=5).contains(&accepted), "{accepted}");
    assert_eq!(accepted + refused, 12);
    assert_eq!(handled, accepted + 2);
}

/// A connected peer that says nothing cannot keep a role from stopping: before #77 the
/// coordinator waited up to 120 s for it before it asked for the release.
#[test]
fn an_idle_or_trickling_peer_does_not_hold_up_a_stop() {
    let bounds = Bounds {
        drain: Duration::from_millis(300),
        ..PILOT_A1
    };
    let mut held = Vec::new();
    let (_, took) = served(&bounds, Duration::ZERO, |setup, sockets| {
        let client = hello(setup, "client-1");
        held.push(Connection::open(sockets, "authority", &client, None).unwrap());
        let mut started = Connection::open(sockets, "authority", &client, None).unwrap();
        started.stream().write_all(&[0, 0]).unwrap();
        held.push(started);
    });
    assert!(took < Duration::from_secs(5), "{took:?}");
}

// ------------------------------------------------------------- the real processes

/// Client `index`'s genuine contribution, with everything needed to send it by hand.
struct Peer {
    hello: Hello,
    enrollment: Enrollment,
    credential: Credential,
    contribution: Contribution,
    frames: Vec<String>,
}
impl Peer {
    fn new(setup: &Setup, index: usize) -> Self {
        let manifest = setup.manifest().unwrap();
        let credential = setup.credential(index).unwrap();
        let key = setup.key(&format!("client-{index}")).unwrap();
        let (x, y) = FIXTURE[index - 1];
        let (contribution, packets) = Client::new(key, credential.clone())
            .unwrap()
            .contribute(
                &manifest.context,
                &setup.parameters().unwrap(),
                Witness::new(x, y),
            )
            .unwrap();
        let frames = (1..=3).zip(&packets).map(|(to, packet)| {
            let key = manifest.encryption_key(to).unwrap();
            hex(SealedPacket::seal(packet, &key).unwrap().as_bytes())
        });
        Self {
            hello: hello(setup, &format!("client-{index}")),
            enrollment: setup.enrollment(index).unwrap(),
            credential,
            contribution,
            frames: frames.collect(),
        }
    }
    fn open(&self, sockets: &Path, role: &str) -> fzkml_run::Result<Connection> {
        let (hello, credential) = (&self.hello, Some(&self.credential));
        Connection::open_with(sockets, role, hello, Some(&self.enrollment), credential)
    }
    /// Deliver the packets and return the recipients' acknowledgements.
    fn acks(&self, sockets: &Path) -> Vec<Availability> {
        (1..=3)
            .zip(&self.frames)
            .map(|(to, frame)| {
                let mut c = self.open(sockets, &format!("recipient-{to}")).unwrap();
                let packet = Message::Packet {
                    contribution: self.contribution.clone(),
                    frame: frame.clone(),
                };
                serde_json::from_value(c.call(&packet).unwrap()).unwrap()
            })
            .collect()
    }
    /// This client's body with another client's proof, signed again: it passes every
    /// check except the Groth16 verification.
    fn invalid(&self, setup: &Setup, index: usize, other: &Self) -> Contribution {
        let mut c = self.contribution.clone();
        c.proof = other.contribution.proof.clone();
        let key = setup.key(&format!("client-{index}")).unwrap();
        c.signature = key.sign(&c.body().unwrap()).to_bytes().to_vec();
        c
    }
}
fn metrics(cluster: &Cluster, role: &str) -> Value {
    let pid = cluster.pids[role].last().unwrap();
    let path = cluster.sockets.join(format!("metrics/{role}-{pid}.json"));
    serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap()
}
fn context_id(cluster: &Cluster) -> [u8; 32] {
    cluster.setup.manifest().unwrap().context.id().unwrap()
}
fn events(cluster: &Cluster, kind: &str) -> usize {
    let view = LedgerView::open(&cluster.ledger).unwrap();
    let events = view.events(Some(context_id(cluster))).unwrap();
    events.iter().filter(|e| e.kind == kind).count()
}

/// The authority under more coordinator connections than it has workers and places:
/// valid submissions, exact retries and genuine but invalid proofs from three clients.
#[test]
fn live_authority_bounds_verification_and_commits_each_client_once() {
    let (_root, mut c) = cluster("verify");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let peers: Vec<_> = (1..=3).map(|i| Peer::new(&c.setup, i)).collect();
    let coordinator = hello(&c.setup, "coordinator");
    let open = || Connection::open(&c.sockets, "authority", &coordinator, None).unwrap();
    let mut frames = Vec::new();
    for (i, peer) in peers.iter().enumerate() {
        let acks = peer.acks(&c.sockets);
        for contribution in [
            peer.contribution.clone(),
            peer.invalid(&c.setup, i + 1, &peers[(i + 1) % 3]),
        ] {
            frames.push(Message::Admit {
                contribution,
                acks: acks.clone(),
                enrollment: peer.enrollment.clone(),
            });
        }
    }
    // An enrollment for another role never reaches a worker.
    let Message::Admit {
        contribution, acks, ..
    } = &frames[0]
    else {
        unreachable!()
    };
    let foreign = Message::Admit {
        contribution: contribution.clone(),
        acks: acks.clone(),
        enrollment: peers[1].enrollment.clone(),
    };
    // Metrics follow the reply, so the second reply shows that the first ones are written.
    let mut peer = open();
    for _ in 0..2 {
        assert_eq!(
            peer.call(&foreign).err().map(|e| e.0),
            Some("enrollment-out-of-scope")
        );
    }
    drop(peer);
    assert!(metrics(&c, "authority")["load"]["queues"]["verification"].is_null());

    let (threads, rounds) = (24, 8);
    let together = Barrier::new(threads);
    let answers = Mutex::new(Vec::new());
    let start = Instant::now();
    std::thread::scope(|scope| {
        for n in 0..threads {
            let (frames, together, answers, mut peer) = (&frames, &together, &answers, open());
            scope.spawn(move || {
                for round in 0..rounds {
                    let which = (n + round) % frames.len();
                    together.wait();
                    let sent = Instant::now();
                    let answer = peer.call(&frames[which]).map_err(|e| e.0);
                    let took = u64::try_from(sent.elapsed().as_micros()).unwrap();
                    answers.lock().unwrap().push((which % 2 == 1, answer, took));
                }
            });
        }
    });
    let seconds = start.elapsed().as_secs_f64();
    let answers = answers.into_inner().unwrap();
    assert_eq!(answers.len(), threads * rounds);
    let mut codes = std::collections::BTreeMap::<&str, usize>::new();
    for (invalid, answer, _) in &answers {
        let code = answer.as_ref().err().copied().unwrap_or("accepted");
        let allowed = if *invalid {
            // Once the client is accepted, its other body is refused by proof all the same.
            "invalid-private-transition-proof"
        } else {
            "accepted"
        };
        assert!(code == allowed || code == QUEUE_FULL.0, "{code}");
        *codes.entry(code).or_default() += 1;
    }
    assert!(codes[QUEUE_FULL.0] > 0, "{codes:?}");
    // Every valid submission is accepted in the end, once.
    for frame in frames.iter().step_by(2) {
        open().call(frame).unwrap();
    }
    assert_eq!(events(&c, "submission-accepted"), 3);
    let view = LedgerView::open(&c.ledger).unwrap();
    let round = view.round(context_id(&c)).unwrap().unwrap();
    assert_eq!(round.phase, "open", "no load consumes the release slot");
    assert_eq!(
        view.accepted_contributions(context_id(&c)).unwrap().len(),
        3
    );
    assert!(view.releases().unwrap().is_empty());

    let seen = metrics(&c, "authority");
    let load = &seen["load"];
    let queue = &load["queues"]["verification"];
    let peak = |v: &Value| usize::try_from(v.as_u64().unwrap()).unwrap();
    assert!(peak(&queue["peak_running"]) <= PILOT_A1.workers);
    assert!((1..=PILOT_A1.waiting).contains(&peak(&queue["peak_waiting"])));
    assert!(peak(&load["peak"]["connections"]) <= PILOT_A1.connections);
    assert!(peak(&load["peak"]["bytes"]) <= PILOT_A1.bytes + PILOT_A1.control_bytes);
    assert_eq!(peak(&load["refused"][QUEUE_FULL.0]), codes[QUEUE_FULL.0]);
    // A refusal for load is no verdict: the ledger never names it.
    let status = c.operator("status").unwrap().to_string();
    assert!(!status.contains(QUEUE_FULL.0), "{status}");

    let mut served: Vec<_> = answers
        .iter()
        .filter(|(_, a, _)| a.as_ref().err() != Some(&QUEUE_FULL.0))
        .map(|(_, _, took)| *took)
        .collect();
    served.sort_unstable();
    println!(
        "LOAD_METRICS {}",
        json!({"case": "authority-verification", "sent": answers.len(), "answers": codes,
            "wall_seconds": seconds, "verified_per_second": served.len() as f64 / seconds,
            "answered_us": {"p50": percentile(&served, 50), "p95": percentile(&served, 95),
                "p99": percentile(&served, 99), "max": served.last()},
            "peak_rss_kb": seen["peak_rss_kb"], "load": load})
    );
}

/// Ends the background senders, also when an assertion fails.
struct EndOnDrop<'a>(&'a AtomicBool);
impl Drop for EndOnDrop<'_> {
    fn drop(&mut self) {
        self.0.store(true, Ordering::SeqCst);
    }
}

/// One whole round while hostile local peers hold connections open, send oversized and
/// unreadable frames and invalid proofs. The three real clients run at once, one of them
/// twice. The round must end with one release of the exact expected model.
#[test]
fn a_round_releases_once_under_mixed_hostile_load() {
    let (_root, mut c) = cluster("mixed");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let attacker = Peer::new(&c.setup, 3);
    let other = Peer::new(&c.setup, 1);
    let invalid = Message::Submit {
        contribution: attacker.invalid(&c.setup, 3, &other),
        acks: Vec::new(),
    };
    let sockets = c.sockets.clone();
    let done = AtomicBool::new(false);
    let sent = [const { AtomicUsize::new(0) }; 3];
    let start = Instant::now();
    let mut waits = Vec::new();
    std::thread::scope(|scope| {
        let done = &done;
        let _end = EndOnDrop(done);
        let running = move || !done.load(Ordering::SeqCst);
        // Silent connections on the coordinator and on one recipient, renewed as they end.
        for role in ["coordinator", "recipient-1"] {
            for _ in 0..PILOT_A1.connections / 2 + 4 {
                let (sockets, sent) = (&sockets, &sent);
                scope.spawn(move || {
                    while running() {
                        let Ok(mut stream) = UnixStream::connect(socket_path(sockets, role)) else {
                            // The coordinator is done and has removed its socket.
                            break;
                        };
                        sent[0].fetch_add(1, Ordering::Relaxed);
                        let _ = stream.set_read_timeout(Some(Duration::from_millis(200)));
                        let mut buffer = [0u8; 256];
                        while running() {
                            match std::io::Read::read(&mut stream, &mut buffer) {
                                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                                _ => break,
                            }
                        }
                        std::thread::sleep(Duration::from_millis(20));
                    }
                });
            }
        }
        for n in 0..4u32 {
            let (sockets, sent) = (&sockets, &sent);
            scope.spawn(move || {
                while running() {
                    let Ok(mut stream) = UnixStream::connect(socket_path(sockets, "coordinator"))
                    else {
                        break;
                    };
                    let length = if n % 2 == 0 { u32::MAX } else { 4 };
                    let _ = stream.write_all(&length.to_be_bytes());
                    let _ = stream.write_all(b"junk");
                    let code = answer(&mut stream);
                    assert!(
                        matches!(
                            code.as_deref(),
                            None | Some("oversized-frame" | "frame-encoding" | "connection-limit")
                        ),
                        "{code:?}"
                    );
                    sent[1].fetch_add(1, Ordering::Relaxed);
                    std::thread::sleep(Duration::from_millis(5));
                }
            });
        }
        for _ in 0..2 {
            let (attacker, sockets, invalid, sent) = (&attacker, &sockets, &invalid, &sent);
            scope.spawn(move || {
                while running() {
                    if let Ok(mut peer) = attacker.open(sockets, "coordinator") {
                        let answer = peer.call(invalid);
                        assert!(answer.is_err(), "an invalid proof is never accepted");
                        sent[2].fetch_add(1, Ordering::Relaxed);
                    }
                    std::thread::sleep(Duration::from_millis(5));
                }
            });
        }
        let names = ["client-1", "client-2", "client-3", "client-1#again"];
        for (name, index) in names.into_iter().zip([1, 2, 3, 1]) {
            c.client(name, index, &[]).unwrap();
        }
        let mut exits = Vec::new();
        for name in names {
            exits.push((name, c.wait(name, LIMIT).unwrap()));
            waits.push(start.elapsed().as_secs_f64());
        }
        // The operator still gets an answer.
        let status = c.operator("status");
        done.store(true, Ordering::SeqCst);
        // Either run of client 1 may win. The other then may find the coordinator gone,
        // which stops once it has its three submissions.
        let accepted = |client: &str| {
            let mut runs = exits.iter().filter(|(name, _)| name.starts_with(client));
            runs.any(|(_, (code, _))| *code == Some(0))
        };
        for (name, (code, out)) in &exits {
            let gone = *code == Some(3) && out.contains("\"role-unavailable\"");
            let twin = accepted(&name[.."client-1".len()]);
            assert!(*code == Some(0) || (gone && twin), "{name}: {out}");
        }
        status.unwrap();
    });
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("coordinator", LIMIT).unwrap().0, Some(0));
    let released = c.released().unwrap();
    assert_eq!(released.child.model, 9);
    assert_eq!(events(&c, "submission-accepted"), 3);
    assert_eq!(events(&c, "round-released"), 1);
    assert_eq!(std::fs::read_dir(&c.publish).unwrap().count(), 1);

    let mut roles = serde_json::Map::new();
    for role in ["authority", "coordinator", "recipient-1"] {
        let seen = metrics(&c, role);
        let peak = &seen["load"]["peak"];
        assert!(peak["connections"].as_u64().unwrap() <= PILOT_A1.connections as u64);
        assert!(
            peak["bytes"].as_u64().unwrap() <= (PILOT_A1.bytes + PILOT_A1.control_bytes) as u64
        );
        // A flood is counted, not logged line by line.
        let log = c.sockets.join(format!("logs/{role}.log"));
        let log = std::fs::read_to_string(log).unwrap();
        let lines = log.matches("refused").count() as f64;
        assert!(
            lines <= 5.0 * (start.elapsed().as_secs_f64() + 2.0),
            "{role}: {lines}"
        );
        roles.insert(
            role.into(),
            json!({"load": seen["load"], "peak_rss_kb": seen["peak_rss_kb"]}),
        );
    }
    println!(
        "LOAD_METRICS {}",
        json!({"case": "mixed-round", "client_done_seconds": waits,
            "silent": sent[0], "oversized_or_junk": sent[1], "invalid": sent[2], "roles": roles})
    );
}
