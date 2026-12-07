//! Role processes over authenticated local sockets (OS-11 (#199)). Every test starts
//! real `fzkml-run` processes; in-process peers speak the same framed protocol.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    AggregateShare, Client, Contribution, Credential, Ledger, LedgerRead, LedgerView, Permit,
    Recipient, Released, SealedPacket, Witness, hex,
};
use fzkml_run::api::Hello;
use fzkml_run::demo::Cluster;
use fzkml_run::keys::{Enrollment, RoleKeyFile, now};
use fzkml_run::roles::FIXTURE;
use fzkml_run::transport::{Connection, MAX_FRAME, Message, read_frame, socket_path};
use std::io::Write;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(600);

struct Root(PathBuf);
impl Root {
    fn new(name: &str) -> Self {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .subsec_nanos();
        Self(std::env::temp_dir().join(format!("fzr-{name}-{}-{nanos}", std::process::id())))
    }
}
impl Drop for Root {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn cluster(name: &str) -> (Root, Cluster) {
    let root = Root::new(name);
    let cluster = Cluster::new(Path::new(env!("CARGO_BIN_EXE_fzkml-run")), &root.0).unwrap();
    (root, cluster)
}

fn client_code(out: &str) -> Option<String> {
    let first = out.lines().next().unwrap_or("");
    serde_json::from_str::<serde_json::Value>(first).ok()?["code"]
        .as_str()
        .map(String::from)
}

fn log(cluster: &Cluster, role: &str) -> String {
    std::fs::read_to_string(cluster.sockets.join("logs").join(format!("{role}.log")))
        .unwrap_or_default()
}

/// An in-process client for client 1 that proves once and opens connections.
struct Peer {
    hello: Hello,
    enrollment: Enrollment,
    credential: Credential,
    contribution: fzkml_core::aggregation::Contribution,
    frames: Vec<SealedPacket>,
    /// Recipient 1's packet sealed to recipient 2's HPKE key (wrong key).
    misaddressed: SealedPacket,
}
impl Peer {
    fn new(cluster: &Cluster, index: usize) -> Self {
        let manifest = cluster.setup.manifest().unwrap();
        let key = cluster.setup.key(&format!("client-{index}")).unwrap();
        let credential = cluster.setup.credential(index).unwrap();
        let client = Client::new(key.clone(), credential.clone()).unwrap();
        let (x, y) = FIXTURE[index - 1];
        let (contribution, packets) = client
            .contribute(
                &manifest.context,
                &cluster.setup.parameters().unwrap(),
                Witness::new(x, y),
            )
            .unwrap();
        Self {
            misaddressed: SealedPacket::seal(&packets[0], &manifest.encryption_key(2).unwrap())
                .unwrap(),
            hello: Hello::new(&manifest, "client", "hello", &key).unwrap(),
            enrollment: cluster.setup.enrollment(index).unwrap(),
            credential,
            contribution,
            frames: packets
                .iter()
                .enumerate()
                .map(|(i, p)| {
                    SealedPacket::seal(p, &manifest.encryption_key(i as u8 + 1).unwrap()).unwrap()
                })
                .collect(),
        }
    }
    fn open(&self, cluster: &Cluster, role: &str) -> fzkml_run::Result<Connection> {
        Connection::open_with(
            &cluster.sockets,
            role,
            &self.hello,
            Some(&self.enrollment),
            Some(&self.credential),
        )
    }
    fn packet(&self, to: usize) -> Message {
        Message::Packet {
            contribution: self.contribution.clone(),
            frame: hex(self.frames[to].as_bytes()),
        }
    }
}

#[test]
fn eight_role_processes_distinct_pids_complete_handshake() {
    let (_root, mut c) = cluster("eight");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        let (code, out) = c.wait(&format!("client-{i}"), LIMIT).unwrap();
        assert_eq!(code, Some(0), "{out}");
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, _) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{}", log(&c, "coordinator"));
    let mut pids: Vec<u32> = c.pids.values().flatten().copied().collect();
    pids.push(std::process::id());
    pids.sort_unstable();
    pids.dedup();
    // authority, coordinator, three recipients, three clients, plus this test process.
    assert_eq!(pids.len(), 9, "{:?}", c.pids);
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "released");
    assert_eq!(status["release"]["model"], 9);
}

#[test]
fn client_packet_reaches_only_addressed_recipient() {
    let (_root, mut c) = cluster("routing");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let peer = Peer::new(&c, 1);
    // The frame sealed for recipient 1 is refused by recipient 2 and never stored there.
    let mut to_two = peer.open(&c, "recipient-2").unwrap();
    assert_eq!(
        to_two.call(&peer.packet(0)).unwrap_err().0,
        "private-payload-routing"
    );
    // Recipient 1's packet sealed to recipient 2's HPKE key does not open at recipient 1.
    let mut to_one = peer.open(&c, "recipient-1").unwrap();
    let misaddressed = Message::Packet {
        contribution: peer.contribution.clone(),
        frame: hex(peer.misaddressed.as_bytes()),
    };
    assert_eq!(
        to_one.call(&misaddressed).unwrap_err().0,
        "sealed-packet-authentication"
    );
    let mut to_one = peer.open(&c, "recipient-1").unwrap();
    to_one.call(&peer.packet(0)).unwrap();
    assert!(log(&c, "recipient-2").contains("private-payload-routing"));
    assert!(log(&c, "recipient-1").contains("sealed-packet-authentication"));
}

#[test]
fn revoked_credential_refused_at_admission() {
    let (_root, mut c) = cluster("revoked");
    let manifest = c.setup.manifest().unwrap();
    let mut ledger = Ledger::open_writer(
        &c.ledger,
        c.setup.key("authority").unwrap(),
        manifest.context.issuer,
        &c.setup.genesis().unwrap(),
    )
    .unwrap();
    ledger
        .revoke(c.setup.credential(1).unwrap().serial)
        .unwrap();
    drop(ledger);
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    c.client("client-1", 1, &[]).unwrap();
    let (code, out) = c.wait("client-1", LIMIT).unwrap();
    assert_eq!(code, Some(3));
    assert_eq!(client_code(&out).as_deref(), Some("revoked-credential"));
    let status = c.operator("status").unwrap();
    assert_eq!(status["submissions"][0]["state"], "rejected");
    assert_eq!(status["submissions"][0]["code"], "revoked-credential");
}

#[test]
fn credential_outside_round_validity_refused() {
    let (_root, mut c) = cluster("validity");
    let manifest = c.setup.manifest().unwrap();
    let old = c.setup.credential(1).unwrap();
    // Re-issue client 1's credential for rounds that exclude this one.
    let round = manifest.context.round;
    let expired = Credential::issue(
        &c.setup.key("issuer").unwrap(),
        old.serial,
        old.entity,
        old.public_key,
        round + 1,
        round + 2,
    )
    .unwrap();
    std::fs::write(
        c.setup.0.join("credentials/client-1.json"),
        serde_json::to_vec(&expired).unwrap(),
    )
    .unwrap();
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    c.client("client-1", 1, &[]).unwrap();
    let (code, out) = c.wait("client-1", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("credential-expired"));
}

#[test]
fn recipient_key_not_in_context_refused() {
    let (_root, mut c) = cluster("recipient-key");
    let (_, file) = fzkml_run::keys::generate("recipient-1", None, 1).unwrap();
    let path = c.setup.0.join("keys/recipient-1.key");
    std::fs::remove_file(&path).unwrap();
    file.save(&path).unwrap();
    c.spawn("recipient-1", &["--index", "1"], &[]).unwrap();
    let (code, out) = c.wait("recipient-1", LIMIT).unwrap();
    assert_eq!(code, Some(3));
    assert!(out.contains("unknown-role-key"), "{out}");
    assert!(!socket_path(&c.sockets, "recipient-1").exists());
}

#[test]
fn recipient_encryption_key_not_in_manifest_refused() {
    let (_root, mut c) = cluster("recipient-encryption-key");
    let (_, file) = fzkml_run::keys::generate_encryption("recipient-1", None, 1).unwrap();
    let path = c.setup.0.join("keys/recipient-1-encryption.key");
    std::fs::remove_file(&path).unwrap();
    file.save(&path).unwrap();
    c.spawn("recipient-1", &["--index", "1"], &[]).unwrap();
    let (code, out) = c.wait("recipient-1", LIMIT).unwrap();
    assert_eq!(code, Some(3));
    assert!(out.contains("recipient-encryption-key"), "{out}");
    assert!(!socket_path(&c.sockets, "recipient-1").exists());
}

#[test]
fn coordinator_endpoint_rejects_packet_frame() {
    let (_root, mut c) = cluster("coordinator-packet");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let peer = Peer::new(&c, 1);
    let mut coordinator = peer.open(&c, "coordinator").unwrap();
    assert_eq!(
        coordinator.call(&peer.packet(0)).unwrap_err().0,
        "packet-frame-at-coordinator"
    );
}

#[test]
fn unsigned_or_wrong_key_hello_refused() {
    let (_root, mut c) = cluster("hello");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let manifest = c.setup.manifest().unwrap();
    let enrollment = c.setup.enrollment(1).unwrap();
    // A coordinator hello signed by a key that is not the manifest's coordinator key.
    let stranger = SigningKey::generate(&mut rand::rngs::OsRng);
    let wrong = Hello::new(&manifest, "coordinator", "hello", &stranger).unwrap();
    let refused = Connection::open(&c.sockets, "authority", &wrong, None);
    assert_eq!(refused.err().unwrap().0, "unknown-role-key");
    // A client hello whose signature was replaced.
    let key = c.setup.key("client-1").unwrap();
    let mut hello = Hello::new(&manifest, "client", "hello", &key).unwrap();
    hello.signature = vec![0; 64];
    let refused = Connection::open(&c.sockets, "recipient-1", &hello, Some(&enrollment));
    assert!(refused.is_err());
    // A first frame that is not a hello.
    let mut stream = UnixStream::connect(socket_path(&c.sockets, "authority")).unwrap();
    fzkml_run::transport::write_frame(&mut stream, &Message::Freeze).unwrap();
    match read_frame(&mut stream).unwrap() {
        Some(Message::Rejected { code }) => assert_eq!(code, "hello-required"),
        _ => panic!("expected rejection"),
    }
}

#[test]
fn oversized_frame_refused() {
    let (_root, mut c) = cluster("oversized");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let mut stream = UnixStream::connect(socket_path(&c.sockets, "recipient-1")).unwrap();
    let length = u32::try_from(MAX_FRAME + 1).unwrap();
    stream.write_all(&length.to_be_bytes()).unwrap();
    match read_frame(&mut stream).unwrap() {
        Some(Message::Rejected { code }) => assert_eq!(code, "oversized-frame"),
        _ => panic!("expected rejection"),
    }
}

#[test]
fn expired_enrollment_refused_at_hello_and_admission() {
    let (_root, mut c) = cluster("expired");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let manifest = c.setup.manifest().unwrap();
    let credential = c.setup.credential(1).unwrap();
    let expired = Enrollment::issue(
        &c.setup.key("issuer").unwrap(),
        "client",
        credential.public_key,
        manifest.session,
        now() - 7200,
        60,
    )
    .unwrap();
    let mut peer = Peer::new(&c, 1);
    peer.enrollment = expired;
    for role in ["coordinator", "recipient-1"] {
        assert_eq!(peer.open(&c, role).err().unwrap().0, "enrollment-expired");
    }
    let status = c.operator("status").unwrap();
    assert_eq!(status["submissions"][0]["state"], "rejected");
    assert_eq!(status["submissions"][0]["code"], "enrollment-expired");
}

#[test]
fn enrollment_for_other_run_or_role_refused() {
    let (_root, mut c) = cluster("scope");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let manifest = c.setup.manifest().unwrap();
    let credential = c.setup.credential(1).unwrap();
    let issuer = c.setup.key("issuer").unwrap();
    let other_run = Enrollment::issue(
        &issuer,
        "client",
        credential.public_key,
        [9; 32],
        now() - 60,
        3600,
    )
    .unwrap();
    let other_role = Enrollment::issue(
        &issuer,
        "recipient",
        credential.public_key,
        manifest.session,
        now() - 60,
        3600,
    )
    .unwrap();
    let mut peer = Peer::new(&c, 1);
    for enrollment in [other_run, other_role] {
        peer.enrollment = enrollment;
        assert_eq!(
            peer.open(&c, "coordinator").err().unwrap().0,
            "enrollment-out-of-scope"
        );
    }
}

#[test]
fn client_credential_key_equal_to_role_key_refused_at_credential_time() {
    let root = Root::new("reuse");
    fzkml_run::roles::setup(&root.0, 3600, now() - 60).unwrap();
    let setup = fzkml_run::roles::Setup(root.0.clone());
    let manifest = setup.manifest().unwrap();
    let recipient_key = setup.key("recipient-1").unwrap().verifying_key().to_bytes();
    assert_eq!(
        fzkml_run::profile::check_client_key(&manifest.context, recipient_key)
            .unwrap_err()
            .0,
        "role-key-reuse"
    );
}

#[test]
fn canary_smoke_absent_from_role_logs() {
    let (_root, mut c) = cluster("canary");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("coordinator", LIMIT).unwrap().0, Some(0));
    c.kill_all();
    // Canaries: every role's secret key, recipients' HPKE keys included; and no long
    // hex run (a sealed packet frame is 230 hex digits, a share 64) appears anywhere in
    // logs or metrics.
    let mut canaries = Vec::new();
    let mut encryption = 0;
    for entry in std::fs::read_dir(c.setup.0.join("keys")).unwrap().flatten() {
        let text = std::fs::read_to_string(entry.path()).unwrap();
        let value: serde_json::Value = serde_json::from_str(&text).unwrap();
        canaries.push(value["secret_key"].as_str().unwrap().to_string());
        if value["header"]["kind"] == "recipient-encryption" {
            let _ = RoleKeyFile::load_encryption(&entry.path()).unwrap();
            encryption += 1;
        } else {
            let _ = RoleKeyFile::load(&entry.path()).unwrap();
        }
    }
    assert_eq!(encryption, 3);
    let mut checked = 0;
    for dir in ["logs", "metrics"] {
        for entry in std::fs::read_dir(c.sockets.join(dir)).unwrap().flatten() {
            let text = std::fs::read_to_string(entry.path()).unwrap();
            for canary in &canaries {
                assert!(
                    !text.contains(canary.as_str()),
                    "{}",
                    entry.path().display()
                );
            }
            let mut run = 0;
            for ch in text.chars() {
                run = if ch.is_ascii_hexdigit() { run + 1 } else { 0 };
                assert!(run <= 64, "{}", entry.path().display());
            }
            if dir == "logs" {
                checked += fzkml_run::ops::check_log_file(&entry.path()).unwrap();
            }
        }
    }
    assert!(checked > 10);
}

#[test]
fn recipient_restart_reports_committed_payload_unavailable() {
    let (_root, mut c) = cluster("restart");
    c.spawn("authority", &[], &[]).unwrap();
    c.wait_socket("authority").unwrap();
    for i in 1..=3u8 {
        // In-memory stores: a restart forgets every stored packet.
        let index = i.to_string();
        c.spawn(&format!("recipient-{i}"), &["--index", &index], &[])
            .unwrap();
        c.wait_socket(&format!("recipient-{i}")).unwrap();
    }
    c.spawn("coordinator", &["--wait-trigger"], &[]).unwrap();
    c.wait_socket("coordinator").unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    c.kill("recipient-1");
    c.kill("recipient-3");
    let _ = std::fs::remove_file(socket_path(&c.sockets, "recipient-1"));
    c.spawn("recipient-1#restarted", &["--index", "1"], &[])
        .unwrap();
    c.wait_socket("recipient-1").unwrap();
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, _) = c.wait("coordinator", LIMIT).unwrap();
    assert_ne!(code, Some(0));
    assert!(
        log(&c, "recipient-1").contains("committed-payload-unavailable"),
        "{}",
        log(&c, "recipient-1")
    );
    // Reserved, not released: the operator sees the disclosure class.
    let status = c.operator("status").unwrap();
    assert_ne!(status["phase"], "released");
}

// ------------------------------------------------- S03 recovery exercises (processes)

fn store(cluster: &Cluster, index: u8) -> PathBuf {
    cluster.sockets.join(format!("recipient-{index}.sqlite"))
}

/// Rows in a durable recipient store, read-only (the recipient may be running).
fn stored_packets(path: &Path) -> i64 {
    let db =
        rusqlite::Connection::open_with_flags(path, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
            .unwrap();
    db.query_row("SELECT count(*) FROM packets", [], |r| r.get(0))
        .unwrap()
}

/// Start a second process of `role` (the first was killed or exited) and wait for it.
fn respawn(cluster: &mut Cluster, role: &str, args: &[&str]) {
    let _ = std::fs::remove_file(socket_path(&cluster.sockets, role));
    cluster
        .spawn(&format!("{role}#restarted"), args, &[])
        .unwrap();
    cluster.wait_socket(role).unwrap();
}

/// The ack an uninterrupted in-memory recipient returns for this peer's packet.
fn expected_ack(cluster: &Cluster, peer: &Peer, index: u8) -> serde_json::Value {
    let manifest = cluster.setup.manifest().unwrap();
    let context = &manifest.context;
    let packet = peer.frames[usize::from(index) - 1]
        .open(
            &cluster.setup.encryption_key(index).unwrap(),
            context,
            &peer.contribution,
            index,
        )
        .unwrap();
    let key = cluster.setup.key(&format!("recipient-{index}")).unwrap();
    let mut recipient = Recipient::new(index, key).unwrap();
    let ack = recipient
        .receive(
            context,
            &cluster.setup.parameters().unwrap(),
            &peer.contribution,
            packet,
        )
        .unwrap();
    serde_json::to_value(ack).unwrap()
}

/// JSON log lines of `role` whose event is `event`.
fn log_events(cluster: &Cluster, role: &str, event: &str) -> Vec<serde_json::Value> {
    log(cluster, role)
        .lines()
        .filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok())
        .filter(|line| line["event"] == event)
        .collect()
}

fn context_id(cluster: &Cluster) -> [u8; 32] {
    cluster.setup.manifest().unwrap().context.id().unwrap()
}

fn event_kinds(ledger: &Path) -> Vec<String> {
    LedgerView::open(ledger)
        .unwrap()
        .events(None)
        .unwrap()
        .into_iter()
        .map(|e| e.kind)
        .collect()
}

#[test]
fn durable_recipient_restart_after_ack_resends_same_ack() {
    let (_root, mut c) = cluster("durable-ack");
    c.spawn("recipient-1", &["--index", "1", "--durable"], &[])
        .unwrap();
    c.wait_socket("recipient-1").unwrap();
    let peer = Peer::new(&c, 1);
    let first = peer
        .open(&c, "recipient-1")
        .unwrap()
        .call(&peer.packet(0))
        .unwrap();
    assert_eq!(first, expected_ack(&c, &peer, 1));
    assert_eq!(first["recipient"], 1);
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    c.kill("recipient-1");
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    // First a different body for the same serial: only a process that reloaded the
    // stored packet can refuse it (an empty store would accept and ack it).
    let other = Peer::new(&c, 1);
    assert_ne!(
        other.contribution.body().unwrap(),
        peer.contribution.body().unwrap()
    );
    assert_eq!(
        other
            .open(&c, "recipient-1")
            .unwrap()
            .call(&other.packet(0))
            .unwrap_err()
            .0,
        "recipient-equivocation"
    );
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    // Then the original packet: served from the store with the identical ack, no new row.
    let again = peer
        .open(&c, "recipient-1")
        .unwrap()
        .call(&peer.packet(0))
        .unwrap();
    assert_eq!(again, first);
    assert_eq!(stored_packets(&store(&c, 1)), 1);
}

/// Fault point S1: the recipient process exits (86) after the durable store commit and
/// before the ack is written. The restarted recipient acks the packet as an
/// uninterrupted recipient would, and the store holds it once.
#[cfg(feature = "fault-injection")]
#[test]
fn durable_recipient_crash_after_store_before_ack_s1() {
    let (_root, mut c) = cluster("durable-s1");
    c.spawn(
        "recipient-1",
        &["--index", "1", "--durable"],
        &[("FZKML_FAULT", "S1")],
    )
    .unwrap();
    c.wait_socket("recipient-1").unwrap();
    let peer = Peer::new(&c, 1);
    let mut connection = peer.open(&c, "recipient-1").unwrap();
    let lost = connection.call(&peer.packet(0));
    assert!(lost.is_err(), "{lost:?}");
    let (code, _) = c.wait("recipient-1", LIMIT).unwrap();
    assert_eq!(code, Some(86));
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    assert!(log_events(&c, "recipient-1", "packet").is_empty());
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
    let ack = peer
        .open(&c, "recipient-1")
        .unwrap()
        .call(&peer.packet(0))
        .unwrap();
    assert_eq!(ack, expected_ack(&c, &peer, 1));
    assert_eq!(stored_packets(&store(&c, 1)), 1);
}

/// Durable recipients, three accepted clients, recipients 2 and 3 killed: the
/// coordinator reserves the disclosure, collects one share and stops with
/// `threshold-unavailable`. Returns the reserved release id.
fn reserved_without_threshold(c: &mut Cluster) -> [u8; 32] {
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    c.kill("recipient-2");
    c.kill("recipient-3");
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("threshold-unavailable"));
    assert_eq!(log_events(c, "recipient-1", "aggregate").len(), 1);
    let round = LedgerView::open(&c.ledger)
        .unwrap()
        .round(context_id(c))
        .unwrap()
        .unwrap();
    assert_eq!(round.phase, "observing");
    let release_id = round.permit.unwrap().release_id;
    let reserved = log_events(c, "authority", "disclosure-reserved");
    assert_eq!(reserved.len(), 1);
    assert_eq!(reserved[0]["release_id"], hex(&release_id));
    release_id
}

/// Kill the authority (SIGKILL) and start a second authority process on its ledger.
fn restart_authority(c: &mut Cluster) {
    c.kill("authority");
    respawn(c, "authority", &[]);
}

/// S2: an authority killed after the disclosure reservation keeps the exposure class
/// across the restart, and the round later releases with the reserved release id.
#[test]
fn authority_killed_after_reservation_keeps_exposure_and_same_release_id() {
    let (_root, mut c) = cluster("reserved-restart");
    let reserved = reserved_without_threshold(&mut c);
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "observing");
    assert_eq!(status["disclosure_class"], "possibly-exposed-clean-sum");
    restart_authority(&mut c);
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "observing");
    assert_eq!(status["disclosure_class"], "possibly-exposed-clean-sum");
    assert!(status["release"].is_null(), "{status}");
    // Recipient 2 comes back on its durable store; an in-process coordinator (the
    // coordinator process exited) re-reserves and finishes against the new authority.
    respawn(&mut c, "recipient-2", &["--index", "2", "--durable"]);
    let manifest = c.setup.manifest().unwrap();
    let key = c.setup.key("coordinator").unwrap();
    let hello = Hello::new(&manifest, "coordinator", "hello", &key).unwrap();
    let mut authority = Connection::open(&c.sockets, "authority", &hello, None).unwrap();
    let (root, accepted): ([u8; 32], Vec<Contribution>) =
        serde_json::from_value(authority.call(&Message::Freeze).unwrap()).unwrap();
    assert_eq!(accepted.len(), 3);
    let attempt = [7; 32];
    let permit: Permit =
        serde_json::from_value(authority.call(&Message::Reserve { root, attempt }).unwrap())
            .unwrap();
    assert_eq!(permit.release_id, reserved);
    let mut shares: Vec<AggregateShare> = Vec::new();
    for role in ["recipient-1", "recipient-2"] {
        let mut recipient = Connection::open(&c.sockets, role, &hello, None).unwrap();
        let share = recipient
            .call(&Message::Aggregate {
                permit: permit.clone(),
                accepted: accepted.clone(),
            })
            .unwrap();
        shares.push(serde_json::from_value(share).unwrap());
    }
    let released: Released = serde_json::from_value(
        authority
            .call(&Message::Finish {
                permit,
                shares,
                attempt,
            })
            .unwrap(),
    )
    .unwrap();
    assert_eq!(released.release_id, reserved);
    assert_eq!((released.weighted_sum, released.model), (36, 9));
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "released");
    assert_eq!(status["release"]["release_id"], hex(&reserved));
    assert_eq!(status["disclosure_class"], "exposed-clean-sum");
    let kinds = event_kinds(&c.ledger);
    let count = |kind: &str| kinds.iter().filter(|k| *k == kind).count();
    assert_eq!(count("disclosure-reserved"), 1, "{kinds:?}");
    assert_eq!(count("round-released"), 1, "{kinds:?}");
}

/// S2: an operator cancel after the reservation aborts the round but keeps the
/// disclosure class, also across an authority restart.
#[test]
fn cancel_after_reservation_keeps_disclosure_class_across_authority_restart() {
    let (_root, mut c) = cluster("reserved-cancel");
    reserved_without_threshold(&mut c);
    let cancelled = c.operator("cancel").unwrap();
    assert_eq!(cancelled["phase"], "aborted");
    assert_eq!(cancelled["disclosure_class"], "possibly-exposed-clean-sum");
    assert!(cancelled["release"].is_null(), "{cancelled}");
    restart_authority(&mut c);
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "aborted");
    assert_eq!(status["disclosure_class"], "possibly-exposed-clean-sum");
    assert!(status["release"].is_null(), "{status}");
    let kinds = event_kinds(&c.ledger);
    assert_eq!(
        kinds.iter().filter(|k| *k == "round-aborted").count(),
        1,
        "{kinds:?}"
    );
    assert!(!kinds.iter().any(|k| k == "round-released"), "{kinds:?}");
}

/// S4: a second authority process opening the same ledger fences the first; every
/// write through the first is refused with `stale-writer-fenced` and changes nothing.
#[test]
fn second_authority_process_fences_first() {
    let (root, mut c) = cluster("fence");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let before_epoch = LedgerView::open(&c.ledger).unwrap().writer_epoch().unwrap();
    // The second authority serves its own sockets directory on the same ledger.
    let first = c.sockets.clone();
    let second = root.0.join("run-second");
    std::fs::create_dir_all(&second).unwrap();
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(&second, std::fs::Permissions::from_mode(0o700)).unwrap();
    c.sockets = second.clone();
    c.spawn("authority#second", &[], &[]).unwrap();
    let bound = c.wait_socket("authority");
    c.sockets = first;
    bound.unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    assert!(view.writer_epoch().unwrap() > before_epoch);
    let head = view.event_head().unwrap();
    let events = view.events(None).unwrap().len();
    drop(view);
    assert_eq!(c.operator("cancel").unwrap_err().0, "stale-writer-fenced");
    // A client admitted through the first authority is refused the same way.
    c.client("client-1", 1, &[]).unwrap();
    let (code, out) = c.wait("client-1", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("stale-writer-fenced"));
    assert!(
        log_events(&c, "authority", "operator")
            .iter()
            .any(|l| l["code"] == "stale-writer-fenced"),
        "{}",
        log(&c, "authority")
    );
    let view = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(view.event_head().unwrap(), head);
    assert_eq!(view.events(None).unwrap().len(), events);
    let round = view.round(context_id(&c)).unwrap().unwrap();
    assert_eq!(round.phase, "open");
    assert!(view.submissions(context_id(&c)).unwrap().is_empty());
    // The second authority is the live writer.
    let status = fzkml_run::roles::operator_request(&second, &c.setup, "status").unwrap();
    assert_eq!(status["phase"], "open");
    assert_eq!(status["submissions"][0]["state"], "pending");
}

/// Run the `fzkml-run` CLI; returns (exit code, stdout).
fn cli(args: &[&std::ffi::OsStr]) -> (Option<i32>, String) {
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
        .args(args)
        .env_remove("FZKML_FAULT")
        .output()
        .unwrap();
    (
        output.status.code(),
        String::from_utf8_lossy(&output.stdout).into_owned(),
    )
}

/// S5: with a signed checkpoint taken after a release, both `fzkml-run restore` of an
/// older backup and an authority started on a rolled-back ledger refuse with
/// `stale-ledger` (exit 3); the refused restore leaves the live ledger untouched.
#[test]
fn authority_with_checkpoint_refuses_rolled_back_ledger() {
    let (root, mut c) = cluster("rollback");
    let old = root.0.join("old.sqlite");
    let checkpoint = root.0.join("checkpoint.json");
    let setup = c.setup.0.clone();
    let (code, out) = cli(&[
        "backup".as_ref(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--out".as_ref(),
        old.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    let released = c.release_round(LIMIT).unwrap();
    c.kill_all();
    let (code, out) = cli(&[
        "checkpoint".as_ref(),
        "--setup".as_ref(),
        setup.as_os_str(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--out".as_ref(),
        checkpoint.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    // Restore of the older backup is refused before the ledger is moved aside.
    let snapshot = |path: &Path| {
        let mut wal = path.as_os_str().to_owned();
        wal.push("-wal");
        (
            std::fs::read(path).unwrap(),
            std::fs::read(PathBuf::from(wal)).ok(),
        )
    };
    let before = snapshot(&c.ledger);
    let (code, out) = cli(&[
        "restore".as_ref(),
        "--setup".as_ref(),
        setup.as_os_str(),
        "--backup".as_ref(),
        old.as_os_str(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--checkpoint".as_ref(),
        checkpoint.as_os_str(),
    ]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("stale-ledger"));
    assert!(
        snapshot(&c.ledger) == before,
        "ledger changed by a refused restore"
    );
    let authority_dir = c.ledger.parent().unwrap();
    for entry in std::fs::read_dir(authority_dir).unwrap().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        assert!(!name.contains("replaced"), "{name}");
    }
    // The checkpoint accepts the current ledger: the authority starts and reports it.
    let checkpoint_arg = checkpoint.to_string_lossy().into_owned();
    let _ = std::fs::remove_file(socket_path(&c.sockets, "authority"));
    c.spawn("authority#checked", &["--checkpoint", &checkpoint_arg], &[])
        .unwrap();
    c.wait_socket("authority").unwrap();
    let status = c.operator("status").unwrap();
    assert_eq!(status["release"]["release_id"], hex(&released.release_id));
    c.kill("authority#checked");
    let _ = std::fs::remove_file(socket_path(&c.sockets, "authority"));
    // Roll the ledger back to the older copy.
    for suffix in ["", "-wal", "-shm"] {
        let mut path = c.ledger.as_os_str().to_owned();
        path.push(suffix);
        let _ = std::fs::remove_file(PathBuf::from(path));
    }
    std::fs::copy(&old, &c.ledger).unwrap();
    let old_epoch = LedgerView::open(&old).unwrap().writer_epoch().unwrap();
    c.spawn(
        "authority#rolled-back",
        &["--checkpoint", &checkpoint_arg],
        &[],
    )
    .unwrap();
    let (code, out) = c.wait("authority#rolled-back", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("stale-ledger"));
    assert!(!socket_path(&c.sockets, "authority").exists());
    // Refused before the writer opened: no epoch bump, no release on the old copy.
    let view = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(view.writer_epoch().unwrap(), old_epoch);
    assert!(view.releases().unwrap().is_empty());
}

/// `fzkml-run restore` while the authority still runs: restore fences the running
/// writer before it moves the ledger aside, so the authority's next write is refused
/// with `stale-writer-fenced` and nothing is written, unseen, to the moved-aside file.
#[test]
fn restore_fences_a_running_authority() {
    let (root, mut c) = cluster("restore-fence");
    let backup = root.0.join("backup.sqlite");
    let checkpoint = root.0.join("checkpoint.json");
    let setup = c.setup.0.clone();
    // Checkpoint and backup while no authority runs (`checkpoint` opens the writer).
    let (code, out) = cli(&[
        "checkpoint".as_ref(),
        "--setup".as_ref(),
        setup.as_os_str(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--out".as_ref(),
        checkpoint.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    let (code, out) = cli(&[
        "backup".as_ref(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--out".as_ref(),
        backup.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    c.spawn("authority", &[], &[]).unwrap();
    c.wait_socket("authority").unwrap();
    assert_eq!(c.operator("status").unwrap()["phase"], "open");
    let (code, out) = cli(&[
        "restore".as_ref(),
        "--setup".as_ref(),
        setup.as_os_str(),
        "--backup".as_ref(),
        backup.as_os_str(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
        "--checkpoint".as_ref(),
        checkpoint.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    let report: serde_json::Value = serde_json::from_str(out.trim()).unwrap();
    assert_eq!(report["previous_writer_fenced"], true, "{out}");
    assert!(report["fence_refused"].is_null(), "{out}");
    // The running authority holds the moved-aside file; its next write is refused.
    assert_eq!(c.operator("cancel").unwrap_err().0, "stale-writer-fenced");
    let aside = std::fs::read_dir(c.ledger.parent().unwrap())
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .find(|p| p.to_string_lossy().contains("replaced-"))
        .expect("replaced ledger kept aside");
    for path in [&aside, &c.ledger] {
        let view = LedgerView::open(path).unwrap();
        assert_eq!(
            view.round(context_id(&c)).unwrap().unwrap().phase,
            "open",
            "{}",
            path.display()
        );
        assert!(!event_kinds(path).iter().any(|k| k == "round-aborted"));
    }
}

/// S6: a durable recipient restarted on an older copy of its store (missing packets it
/// acknowledged) refuses its aggregate share with `committed-payload-unavailable`, and
/// no release happens without that share.
#[test]
fn durable_recipient_on_older_store_refuses_share_and_nothing_releases() {
    let (root, mut c) = cluster("stale-store");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    c.client("client-1", 1, &[]).unwrap();
    assert_eq!(c.wait("client-1", LIMIT).unwrap().0, Some(0));
    // A consistent copy of recipient 1's store holding client 1's packet only.
    let old = root.0.join("recipient-1.old.sqlite");
    {
        let db = rusqlite::Connection::open_with_flags(
            store(&c, 1),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        db.execute("VACUUM INTO ?1", [old.to_string_lossy()])
            .unwrap();
    }
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(&old, std::fs::Permissions::from_mode(0o600)).unwrap();
    assert_eq!(stored_packets(&old), 1);
    for i in 2..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 2..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    assert_eq!(stored_packets(&store(&c, 1)), 3);
    c.kill("recipient-1");
    c.kill("recipient-3");
    for suffix in ["", "-wal", "-shm"] {
        let mut path = store(&c, 1).into_os_string();
        path.push(suffix);
        let _ = std::fs::remove_file(PathBuf::from(path));
    }
    std::fs::copy(&old, store(&c, 1)).unwrap();
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("threshold-unavailable"));
    let aggregate = log_events(&c, "recipient-1", "aggregate");
    assert_eq!(aggregate.len(), 1, "{}", log(&c, "recipient-1"));
    assert_eq!(aggregate[0]["code"], "committed-payload-unavailable");
    let unavailable = log_events(&c, "coordinator", "share-unavailable-recipient-1");
    assert_eq!(unavailable.len(), 1, "{}", log(&c, "coordinator"));
    assert_eq!(unavailable[0]["code"], "committed-payload-unavailable");
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "observing");
    assert!(status["release"].is_null(), "{status}");
    let view = LedgerView::open(&c.ledger).unwrap();
    assert!(view.releases().unwrap().is_empty());
    assert!(
        !view
            .events(None)
            .unwrap()
            .iter()
            .any(|e| e.kind == "round-released")
    );
}

/// OS-03 (#192): setup writes Groth16 key files, a key registry and a setup record, and
/// every role resolves its key by the manifest's (proof_key, relation_id, key_epoch).
/// Registry edits that unbind the key are refused at role start with the registry codes.
#[test]
fn proof_key_resolved_through_key_registry() {
    use fzkml_core::aggregation::KeyRegistry;
    let root = Root::new("keyreg");
    fzkml_run::roles::setup(&root.0, 3600, now() - 60).unwrap();
    let setup = fzkml_run::roles::Setup(root.0.clone());
    let manifest = setup.manifest().unwrap();
    assert_eq!(setup.parameters().unwrap().key_id, manifest.proof_key);
    let verifier = setup.verifier().unwrap();
    assert_eq!(verifier.key_id(), manifest.proof_key);
    assert_eq!(verifier.header.relation_id, manifest.relation_id.to_vec());
    assert_eq!(verifier.header.key_epoch, manifest.key_epoch);
    for former in ["parameters.bin", "verifying-key.bin"] {
        assert!(!root.0.join(former).exists(), "{former}");
    }
    let dir = setup.proof_keys();
    let original = KeyRegistry::load(&dir).unwrap();
    let codes = |setup: &fzkml_run::roles::Setup| {
        (
            setup.parameters().err().map(|e| e.0),
            setup.verifier().err().map(|e| e.0),
        )
    };
    let mut other_epoch = original.clone();
    other_epoch.keys[0].key_epoch += 1;
    let mut revoked = original.clone();
    revoked.revoke(manifest.proof_key).unwrap();
    for (registry, code) in [
        (other_epoch, "key-epoch-mismatch"),
        (revoked, "revoked-proof-key"),
        (KeyRegistry::empty(), "unknown-proof-key"),
    ] {
        registry.save(&dir).unwrap();
        assert_eq!(codes(&setup), (Some(code), Some(code)));
        // The role process refuses to start with the same code.
        let out = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
            .args(["client", "--index", "1", "--sockets"])
            .arg(root.0.join("no-sockets"))
            .arg("--setup")
            .arg(&root.0)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(3));
        assert_eq!(
            client_code(&String::from_utf8_lossy(&out.stdout)).as_deref(),
            Some(code)
        );
    }
    original.save(&dir).unwrap();
    assert_eq!(codes(&setup), (None, None));
    // The proving key stays private: a group-readable copy is refused.
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let record = &original.keys[0];
        let proving = dir.join(record.proving_key.as_ref().unwrap());
        std::fs::set_permissions(&proving, std::fs::Permissions::from_mode(0o640)).unwrap();
        assert_eq!(
            setup.parameters().err().map(|e| e.0),
            Some("key-file-permissions")
        );
    }
}
