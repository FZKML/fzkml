//! Three parties jointly produce one Groth16 proof from a shared witness (#81).
//!
//! Replicated secret sharing, semi-honest security, at most one corrupt party. Party `i`
//! holds components `i` and `i + 1` of every private value. Groth16 is linear in the witness
//! apart from products of two shared values, so each party works alone and the parties then
//! open masked proof shares once. The ordinary verifier decides whether the result is valid.
//!
//! Unreviewed research code: plain TCP on one host, a local setup and a trusted dealer.
#[path = "../relation.rs"]
#[allow(dead_code, unused_macros)]
mod relation;

use ark_bn254::{Bn254, Fr, G1Affine, G1Projective, G2Affine, G2Projective};
use ark_ec::{AffineRepr, CurveGroup, VariableBaseMSM};
use ark_ff::{AdditiveGroup, FftField, Field, UniformRand};
use ark_groth16::{Groth16, Proof, ProvingKey, prepare_verifying_key};
use ark_poly::{EvaluationDomain, GeneralEvaluationDomain};
use ark_relations::r1cs::{
    ConstraintMatrices, ConstraintSynthesizer, ConstraintSystem, ConstraintSystemRef, Matrix,
    OptimizationGoal,
};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use rand::{RngCore, SeedableRng, rngs::OsRng, rngs::StdRng};
use relation::v05::Chain;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    error::Error,
    fs,
    io::{Read, Write},
    net::{SocketAddr, TcpListener, TcpStream},
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

type Fault = Box<dyn Error + Send + Sync>;
type Outcome<T> = Result<T, Fault>;

const PARTIES: usize = 3;
const TIMEOUT: Duration = Duration::from_secs(5);

/// Two of the three additive components of a shared value.
#[derive(Clone, Copy)]
struct Shared<T> {
    own: T,
    next: T,
}

impl Shared<Fr> {
    /// This party's additive part of a product of two shared values.
    fn times(self, other: Self) -> Fr {
        self.own * other.own + self.own * other.next + self.next * other.own
    }

    fn times_point(self, point: Shared<G1Projective>) -> G1Projective {
        (point.own + point.next) * self.own + point.own * self.next
    }
}

/// The party's private input: its two components of the whole assignment.
#[derive(CanonicalSerialize, CanonicalDeserialize)]
struct View {
    own: Vec<Fr>,
    next: Vec<Fr>,
}

/// Split the assignment. Public entries sit in component 0, so all parties can check them.
fn deal(assignment: &[Fr], public: usize, rng: &mut impl RngCore) -> [View; PARTIES] {
    let mut parts: [Vec<Fr>; PARTIES] = Default::default();
    for (i, value) in assignment.iter().enumerate() {
        let (one, two) = if i < public {
            (Fr::ZERO, Fr::ZERO)
        } else {
            (Fr::rand(rng), Fr::rand(rng))
        };
        parts[0].push(*value - one - two);
        parts[1].push(one);
        parts[2].push(two);
    }
    std::array::from_fn(|i| View {
        own: parts[i].clone(),
        next: parts[(i + 1) % PARTIES].clone(),
    })
}

struct Network {
    id: usize,
    peers: [Option<TcpStream>; PARTIES],
    /// Added before every receive, to model one-way latency.
    delay: Duration,
    sent: usize,
    rounds: usize,
}

impl Network {
    fn connect(
        id: usize,
        listener: &TcpListener,
        peers: &[SocketAddr],
        delay: Duration,
    ) -> Outcome<Self> {
        let deadline = Instant::now() + TIMEOUT;
        let mut streams = [const { None }; PARTIES];
        for (peer, address) in peers.iter().enumerate().take(id) {
            let mut stream = TcpStream::connect_timeout(address, TIMEOUT)?;
            stream.write_all(&[id as u8])?;
            streams[peer] = Some(stream);
        }
        listener.set_nonblocking(true)?;
        while streams.iter().flatten().count() < PARTIES - 1 {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    stream.set_nonblocking(false)?;
                    stream.set_read_timeout(Some(TIMEOUT))?;
                    let mut peer = [0];
                    stream.read_exact(&mut peer)?;
                    let peer = usize::from(peer[0]);
                    if peer <= id || peer >= PARTIES || streams[peer].is_some() {
                        return Err("unexpected-peer".into());
                    }
                    streams[peer] = Some(stream);
                }
                Err(_) if Instant::now() < deadline => {
                    std::thread::sleep(Duration::from_millis(1));
                }
                Err(_) => return Err("missing-peer".into()),
            }
        }
        for stream in streams.iter().flatten() {
            stream.set_nodelay(true)?;
            stream.set_read_timeout(Some(TIMEOUT))?;
        }
        Ok(Self {
            id,
            peers: streams,
            delay,
            sent: 0,
            rounds: 0,
        })
    }

    /// One communication round: send to the listed peers, then receive equal-sized messages.
    fn round(&mut self, to: &[usize], from: &[usize], message: &[u8]) -> Outcome<Vec<Vec<u8>>> {
        for &peer in to {
            let stream = self.peers[peer].as_mut().ok_or("missing-peer")?;
            stream.write_all(message)?;
            self.sent += message.len();
        }
        self.rounds += 1;
        std::thread::sleep(self.delay);
        let mut received = Vec::new();
        for &peer in from {
            let mut buffer = vec![0; message.len()];
            let stream = self.peers[peer].as_mut().ok_or("missing-peer")?;
            stream.read_exact(&mut buffer)?;
            received.push(buffer);
        }
        Ok(received)
    }
}

/// Correlated randomness from two seeds. Seed `j` is known to parties `j` and `j - 1` only.
struct Correlated {
    own: StdRng,
    next: StdRng,
}

impl Correlated {
    fn agree(network: &mut Network) -> Outcome<Self> {
        let mut seed = [0; 32];
        OsRng.fill_bytes(&mut seed);
        let (previous, next) = ((network.id + 2) % PARTIES, (network.id + 1) % PARTIES);
        let received = network.round(&[previous], &[next], &seed)?;
        let expand = |seed: &[u8]| {
            let mut hash = Sha256::new();
            hash.update(b"fzkml-collaborative-v1");
            hash.update(seed);
            StdRng::from_seed(hash.finalize().into())
        };
        Ok(Self {
            own: expand(&seed),
            next: expand(&received[0]),
        })
    }

    fn shared(&mut self) -> Shared<Fr> {
        Shared {
            own: Fr::rand(&mut self.own),
            next: Fr::rand(&mut self.next),
        }
    }

    /// Three such points, one per party, add up to zero.
    fn zero(&mut self) -> G1Projective {
        G1Projective::rand(&mut self.own) - G1Projective::rand(&mut self.next)
    }
}

fn synthesize(chain: Chain) -> Outcome<ConstraintSystemRef<Fr>> {
    let cs = ConstraintSystem::new_ref();
    cs.set_optimization_goal(OptimizationGoal::Constraints);
    chain.generate_constraints(cs.clone())?;
    cs.finalize();
    Ok(cs)
}

fn matrices(n: usize) -> Outcome<ConstraintMatrices<Fr>> {
    let cs = synthesize(Chain::new(n, None))?;
    cs.to_matrices().ok_or_else(|| "matrices".into())
}

/// Evaluate one linear map of the assignment on the coset. It acts on each component alone.
fn on_coset(
    matrix: &Matrix<Fr>,
    component: &[Fr],
    inputs: Option<usize>,
    size: usize,
) -> Outcome<Vec<Fr>> {
    let domain = GeneralEvaluationDomain::<Fr>::new(size).ok_or("domain")?;
    let coset = domain.get_coset(Fr::GENERATOR).ok_or("coset")?;
    let mut values: Vec<Fr> = matrix
        .iter()
        .map(|row| row.iter().map(|(c, i)| *c * component[*i]).sum())
        .collect();
    values.extend(&component[..inputs.unwrap_or(0)]);
    values.resize(domain.size(), Fr::ZERO);
    domain.ifft_in_place(&mut values);
    coset.fft_in_place(&mut values);
    Ok(values)
}

/// This party's additive share of the quotient polynomial `h`.
fn quotient(shape: &ConstraintMatrices<Fr>, view: &View) -> Outcome<Vec<Fr>> {
    let inputs = shape.num_instance_variables;
    let size = shape.num_constraints + inputs;
    let evaluate = |matrix, component: &[Fr], inputs| on_coset(matrix, component, inputs, size);
    let a = [
        evaluate(&shape.a, &view.own, Some(inputs))?,
        evaluate(&shape.a, &view.next, Some(inputs))?,
    ];
    let b = [
        evaluate(&shape.b, &view.own, None)?,
        evaluate(&shape.b, &view.next, None)?,
    ];
    let c = evaluate(&shape.c, &view.own, None)?;
    let domain = GeneralEvaluationDomain::<Fr>::new(size).ok_or("domain")?;
    let coset = domain.get_coset(Fr::GENERATOR).ok_or("coset")?;
    let vanishing = domain
        .evaluate_vanishing_polynomial(Fr::GENERATOR)
        .inverse()
        .ok_or("vanishing")?;
    let mut h: Vec<Fr> = (0..c.len())
        .map(|i| {
            let left = Shared {
                own: a[0][i],
                next: a[1][i],
            };
            let right = Shared {
                own: b[0][i],
                next: b[1][i],
            };
            (left.times(right) - c[i]) * vanishing
        })
        .collect();
    coset.ifft_in_place(&mut h);
    Ok(h)
}

fn msm<G: VariableBaseMSM>(bases: &[G::MulBase], scalars: &[G::ScalarField]) -> G {
    let length = bases.len().min(scalars.len());
    G::msm_unchecked(&bases[..length], &scalars[..length])
}

#[derive(CanonicalSerialize, CanonicalDeserialize)]
struct Opening {
    a: G1Affine,
    b: G2Affine,
    c: G1Affine,
}

/// One party's whole online computation: local work, then a single opening round.
fn prove(
    key: &ProvingKey<Bn254>,
    shape: &ConstraintMatrices<Fr>,
    view: &View,
    network: &mut Network,
    random: &mut Correlated,
) -> Outcome<Proof<Bn254>> {
    let id = network.id;
    let (r, s) = (random.shared(), random.shared());
    let delta = key.delta_g1.into_group();
    // Component 0 carries the public constants.
    let constant = |component: usize, point: G1Affine| {
        if component == 0 {
            point.into_group()
        } else {
            G1Projective::ZERO
        }
    };
    let second = (id + 1) % PARTIES;
    let a = Shared {
        own: msm::<G1Projective>(&key.a_query, &view.own)
            + delta * r.own
            + constant(id, key.vk.alpha_g1),
        next: msm::<G1Projective>(&key.a_query, &view.next)
            + delta * r.next
            + constant(second, key.vk.alpha_g1),
    };
    let b1 = Shared {
        own: msm::<G1Projective>(&key.b_g1_query, &view.own)
            + delta * s.own
            + constant(id, key.beta_g1),
        next: msm::<G1Projective>(&key.b_g1_query, &view.next)
            + delta * s.next
            + constant(second, key.beta_g1),
    };
    let mut b2 = msm::<G2Projective>(&key.b_g2_query, &view.own) + key.vk.delta_g2 * s.own;
    if id == 0 {
        b2 += key.vk.beta_g2;
    }
    let inputs = shape.num_instance_variables;
    let c = msm::<G1Projective>(&key.l_query, &view.own[inputs..])
        + msm::<G1Projective>(&key.h_query, &quotient(shape, view)?)
        + s.times_point(a)
        + r.times_point(b1)
        - delta * r.times(s)
        // Without this mask an opened share would depend on products of witness shares.
        + random.zero();
    let mine = Opening {
        a: a.own.into_affine(),
        b: b2.into_affine(),
        c: c.into_affine(),
    };
    let mut message = Vec::new();
    mine.serialize_compressed(&mut message)?;
    let others = [second, (id + 2) % PARTIES];
    let mut sum = (
        mine.a.into_group(),
        mine.b.into_group(),
        mine.c.into_group(),
    );
    for bytes in network.round(&others, &others, &message)? {
        let share = Opening::deserialize_compressed(&bytes[..])?;
        sum = (sum.0 + share.a, sum.1 + share.b, sum.2 + share.c);
    }
    Ok(Proof {
        a: sum.0.into_affine(),
        b: sum.1.into_affine(),
        c: sum.2.into_affine(),
    })
}

fn accepts(key: &ProvingKey<Bn254>, y: Fr, proof: &Proof<Bn254>) -> Outcome<bool> {
    Ok(Groth16::<Bn254>::verify_proof(
        &prepare_verifying_key(&key.vk),
        proof,
        &[y],
    )?)
}

fn hex(value: &impl CanonicalSerialize) -> Outcome<String> {
    let mut bytes = Vec::new();
    value.serialize_compressed(&mut bytes)?;
    let mut text = String::new();
    for byte in bytes {
        text.push_str(&format!("{byte:02x}"));
    }
    Ok(text)
}

fn peak_rss() -> Option<u64> {
    let status = fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|line| line.starts_with("VmHWM:"))?;
    let kib: u64 = line.split_whitespace().nth(1)?.parse().ok()?;
    Some(kib * 1024)
}

/// Party process: reads its own view, never another party's.
fn party(id: usize, n: usize, delay_ms: u64, directory: &Path) -> Outcome<Value> {
    let key =
        ProvingKey::deserialize_uncompressed_unchecked(&fs::read(directory.join("key"))?[..])?;
    let y = Fr::deserialize_compressed(&fs::read(directory.join("statement"))?[..])?;
    let view = View::deserialize_compressed(&fs::read(directory.join(format!("view-{id}")))?[..])?;
    let shape = matrices(n)?;
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let own = directory.join(format!("port-{id}"));
    fs::write(
        own.with_extension("tmp"),
        listener.local_addr()?.to_string(),
    )?;
    fs::rename(own.with_extension("tmp"), &own)?;
    let deadline = Instant::now() + TIMEOUT;
    let mut peers = Vec::new();
    while peers.len() < PARTIES {
        match fs::read_to_string(directory.join(format!("port-{}", peers.len()))) {
            Ok(text) => peers.push(text.parse()?),
            Err(_) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(1)),
            Err(_) => return Err("missing-peer".into()),
        }
    }
    let mut network = Network::connect(id, &listener, &peers, Duration::from_millis(delay_ms))?;
    let start = Instant::now();
    let mut random = Correlated::agree(&mut network)?;
    let preprocessing = start.elapsed().as_secs_f64();
    let start = Instant::now();
    let proof = prove(&key, &shape, &view, &mut network, &mut random)?;
    let online = start.elapsed().as_secs_f64();
    let accepted = accepts(&key, y, &proof)?;
    Ok(json!({
        "party": id,
        "preprocessing_seconds": preprocessing,
        "online_seconds": online,
        "payload_bytes_sent": network.sent,
        "rounds": network.rounds,
        "peak_rss_bytes": peak_rss(),
        "accepted": accepted,
        "proof": hex(&proof)?,
    }))
}

fn write(path: &Path, value: &impl CanonicalSerialize, compressed: bool) -> Outcome<()> {
    let mut bytes = Vec::new();
    if compressed {
        value.serialize_compressed(&mut bytes)?;
    } else {
        value.serialize_uncompressed(&mut bytes)?;
    }
    Ok(fs::write(path, bytes)?)
}

/// Dealer, launcher and final verifier. It sees the whole public synthetic witness.
fn run(n: usize, delay_ms: u64, fault: &str, directory: &Path) -> Outcome<Value> {
    let chain = Chain::new(n, None);
    let y = chain.y();
    let start = Instant::now();
    let key =
        Groth16::<Bn254>::generate_random_parameters_with_reduction(chain.clone(), &mut OsRng)?;
    let setup = start.elapsed().as_secs_f64();
    let start = Instant::now();
    let single =
        Groth16::<Bn254>::create_random_proof_with_reduction(chain.clone(), &key, &mut OsRng)?;
    let single_seconds = start.elapsed().as_secs_f64();
    if !accepts(&key, y, &single)? {
        return Err("single-prover-proof-rejected".into());
    }
    let cs = synthesize(chain)?;
    let assignment = {
        let system = cs.borrow().ok_or("constraint-system")?;
        [
            &system.instance_assignment[..],
            &system.witness_assignment[..],
        ]
        .concat()
    };
    let start = Instant::now();
    let mut views = deal(&assignment, 2, &mut OsRng);
    let split = start.elapsed().as_secs_f64();
    if fault == "corrupt" {
        views[1].own[2] += Fr::from(1_u64);
    }
    write(&directory.join("key"), &key, false)?;
    write(&directory.join("statement"), &y, true)?;
    let mut dealt = 0;
    for (i, view) in views.iter().enumerate() {
        write(&directory.join(format!("view-{i}")), view, true)?;
        dealt += view.compressed_size();
    }
    let started = if fault == "missing" {
        PARTIES - 1
    } else {
        PARTIES
    };
    let mut children = Vec::new();
    for i in 0..started {
        children.push(
            Command::new(std::env::current_exe()?)
                .arg("party")
                .args([i.to_string(), n.to_string(), delay_ms.to_string()])
                .arg(directory)
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn()?,
        );
    }
    let mut parties = Vec::new();
    for child in children {
        let output = child.wait_with_output()?;
        if output.status.success() {
            parties.push(serde_json::from_slice::<Value>(&output.stdout)?);
        }
    }
    let agreed =
        parties.len() == PARTIES && parties.iter().all(|p| p["proof"] == parties[0]["proof"]);
    let status = if !agreed {
        "incomplete"
    } else if parties.iter().all(|p| p["accepted"] == true) {
        "verified"
    } else {
        "rejected"
    };
    Ok(json!({
        "status": status,
        "n": n,
        "constraints": relation::rows(n).len(),
        "injected_delay_ms_per_round": delay_ms,
        "fault": fault,
        "setup_seconds": setup,
        "single_prover_seconds": single_seconds,
        "dealer_split_seconds": split,
        "dealer_bytes": dealt,
        "parties": parties,
    }))
}

fn main() -> Outcome<()> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let words: Vec<&str> = arguments.iter().map(String::as_str).collect();
    let report = match words[..] {
        ["party", id, n, delay, directory] => party(
            id.parse()?,
            n.parse()?,
            delay.parse()?,
            Path::new(directory),
        )?,
        ["run", n, delay, fault, directory] => {
            let n: usize = n.parse()?;
            if !(n + 2).is_power_of_two() || !(62..=16_382).contains(&n) {
                return Err("N must be 2^k - 2 from 62 to 16382".into());
            }
            if !["none", "corrupt", "missing"].contains(&fault) {
                return Err("unknown fault".into());
            }
            run(n, delay.parse()?, fault, Path::new(directory))?
        }
        _ => {
            return Err(
                "usage: collaborative run N DELAY_MS none|corrupt|missing EMPTY_DIR".into(),
            );
        }
    };
    println!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Run all three parties in threads and return each party's proof.
    fn jointly(key: &ProvingKey<Bn254>, n: usize, views: [View; PARTIES]) -> Vec<Proof<Bn254>> {
        let shape = matrices(n).unwrap();
        let listeners: Vec<_> = (0..PARTIES)
            .map(|_| TcpListener::bind("127.0.0.1:0").unwrap())
            .collect();
        let peers: Vec<_> = listeners.iter().map(|l| l.local_addr().unwrap()).collect();
        std::thread::scope(|scope| {
            let mut running = Vec::new();
            for (id, (view, listener)) in views.iter().zip(&listeners).enumerate() {
                let (shape, peers) = (&shape, &peers);
                running.push(scope.spawn(move || {
                    let mut net = Network::connect(id, listener, peers, Duration::ZERO).unwrap();
                    let mut random = Correlated::agree(&mut net).unwrap();
                    let proof = prove(key, shape, view, &mut net, &mut random).unwrap();
                    assert_eq!((net.rounds, net.sent), (2, 32 + 2 * 128));
                    proof
                }));
            }
            running.into_iter().map(|h| h.join().unwrap()).collect()
        })
    }

    fn assignment(n: usize) -> Vec<Fr> {
        let cs = synthesize(Chain::new(n, None)).unwrap();
        let system = cs.borrow().unwrap();
        [
            &system.instance_assignment[..],
            &system.witness_assignment[..],
        ]
        .concat()
    }

    #[test]
    fn joint_proof_verifies_and_any_changed_share_is_rejected() {
        let n = 62;
        let chain = Chain::new(n, None);
        let y = chain.y();
        let key =
            Groth16::<Bn254>::generate_random_parameters_with_reduction(chain, &mut OsRng).unwrap();
        let proofs = jointly(&key, n, deal(&assignment(n), 2, &mut OsRng));
        assert!(proofs.iter().all(|p| p == &proofs[0]));
        assert!(accepts(&key, y, &proofs[0]).unwrap());
        assert!(!accepts(&key, y + Fr::from(1_u64), &proofs[0]).unwrap());
        // Fresh blinders: the same witness gives a different proof.
        let again = jointly(&key, n, deal(&assignment(n), 2, &mut OsRng));
        assert!(again[0].a != proofs[0].a && again[0].c != proofs[0].c);
        // Entry 5 is a word, used only linearly. Entry `n + 5` is a state, used in products.
        for party in 0..PARTIES {
            for (entry, own) in [(5, true), (n + 5, true), (n + 5, false)] {
                let mut views = deal(&assignment(n), 2, &mut OsRng);
                let view = &mut views[party];
                let part = if own { &mut view.own } else { &mut view.next };
                part[entry] += Fr::from(1_u64);
                assert!(!accepts(&key, y, &jointly(&key, n, views)[0]).unwrap());
            }
        }
    }

    #[test]
    fn one_view_fits_every_witness_and_two_views_reveal_it() {
        let secret = assignment(62);
        let views = deal(&secret, 2, &mut OsRng);
        for i in 0..PARTIES {
            let (view, peer) = (&views[i], &views[(i + 1) % PARTIES]);
            assert_eq!(view.next, peer.own);
            for (j, value) in secret.iter().enumerate() {
                // Two views together hold all three components.
                assert_eq!(view.own[j] + view.next[j] + peer.next[j], *value);
                // One view misses a component that could complete it to any other value.
                if j >= 2 {
                    assert_ne!(view.own[j] + view.next[j], *value);
                }
            }
        }
    }

    #[test]
    fn masks_cancel_and_hide_single_shares() {
        let seeds: [[u8; 32]; PARTIES] = [[1; 32], [2; 32], [3; 32]];
        let masks: Vec<_> = (0..PARTIES)
            .map(|i| {
                Correlated {
                    own: StdRng::from_seed(seeds[i]),
                    next: StdRng::from_seed(seeds[(i + 1) % PARTIES]),
                }
                .zero()
            })
            .collect();
        assert!(masks.iter().all(|m| *m != G1Projective::ZERO));
        assert_eq!(masks.iter().sum::<G1Projective>(), G1Projective::ZERO);
    }
}
