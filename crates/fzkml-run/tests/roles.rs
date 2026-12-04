//! Role processes over authenticated local sockets (OS-11 (#199)). Every test starts
//! real `fzkml-run` processes; in-process peers speak the same framed protocol.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    Client, Credential, Ledger, LedgerRead, LedgerView, SealedPacket, Witness, hex,
};
use fzkml_run::api::Hello;
use fzkml_run::canary::{self, RoundCanary};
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
    // DEC-9 (#234): neither the operator status over the socket nor the published file
    // carries the weighted sum (36) or the denominator.
    let mut surfaces = vec![serde_json::to_string(&status).unwrap()];
    for entry in std::fs::read_dir(&c.publish).unwrap() {
        surfaces.push(std::fs::read_to_string(entry.unwrap().path()).unwrap());
    }
    assert_eq!(surfaces.len(), 2);
    for text in surfaces {
        assert!(
            !text.contains("weighted_sum") && !text.contains("denominator"),
            "{text}"
        );
        assert!(!text.contains(":36,") && !text.contains(":36}"), "{text}");
    }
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
    let mut context = manifest.context.clone();
    let recipient_key = setup.key("recipient-1").unwrap().verifying_key().to_bytes();
    context.clients[0] = recipient_key;
    assert_eq!(
        fzkml_run::profile::check_client_key(&context, recipient_key)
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

/// `fzkml-run recipient-forget` for this cluster's run on one recipient store.
fn forget(c: &Cluster, store: &Path, env: &[(&str, &str)]) -> (Option<i32>, serde_json::Value) {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
        .arg("recipient-forget")
        .arg("--setup")
        .arg(&c.setup.0)
        .arg("--ledger")
        .arg(&c.ledger)
        .arg("--store")
        .arg(store)
        .env_remove("FZKML_FAULT")
        .envs(env.iter().copied())
        .output()
        .unwrap();
    let value = serde_json::from_slice(&out.stdout).unwrap_or(serde_json::Value::Null);
    (out.status.code(), value)
}

/// Raw bytes of a store and its `-wal` and `-shm` files, when present.
fn store_bytes(store: &Path) -> Vec<Vec<u8>> {
    ["", "-wal", "-shm"]
        .iter()
        .filter_map(|suffix| {
            let mut path = store.as_os_str().to_owned();
            path.push(suffix);
            std::fs::read(PathBuf::from(path)).ok()
        })
        .collect()
}
fn on_disk(files: &[Vec<u8>], needle: &[u8]) -> bool {
    files
        .iter()
        .any(|f| f.windows(needle.len()).any(|w| w == needle))
}

#[test]
fn recipient_forget_after_release_purges_store_and_refuses_later_requests() {
    let (root, mut c) = cluster("forget");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    let store = c.sockets.join("recipient-1.sqlite");
    // Not terminal yet: refused, nothing deleted.
    let (code, out) = forget(&c, &store, &[]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(out["code"], "recipient-forget-not-terminal");
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, _) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{}", log(&c, "coordinator"));
    assert_eq!(c.operator("status").unwrap()["phase"], "released");
    // A live recipient holds its store: refused.
    let (code, out) = forget(&c, &store, &[]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(out["code"], "recipient-store-in-use");
    c.kill("recipient-1");
    // The sealed share and blind of each stored frame (wire.rs offsets), read from a copy
    // so the store files themselves are left as the killed recipient left them.
    let copy = root.0.join("store-copy.sqlite");
    for suffix in ["", "-wal"] {
        let mut from = store.as_os_str().to_owned();
        from.push(suffix);
        let mut to = copy.as_os_str().to_owned();
        to.push(suffix);
        let _ = std::fs::copy(PathBuf::from(from), PathBuf::from(to));
    }
    let frames: Vec<Vec<u8>> = {
        let db = rusqlite::Connection::open(&copy).unwrap();
        let mut query = db.prepare("SELECT frame FROM packets").unwrap();
        query
            .query_map([], |r| r.get(0))
            .unwrap()
            .collect::<Result<_, _>>()
            .unwrap()
    };
    assert_eq!(frames.len(), 3);
    let secrets: Vec<&[u8]> = frames
        .iter()
        .flat_map(|f| [&f[35..67], &f[67..99]])
        .collect();
    let before = store_bytes(&store);
    assert!(secrets.iter().all(|s| on_disk(&before, s)));
    let removed = if cfg!(feature = "fault-injection") {
        // Killed after the delete commits, before the purge: a rerun purges.
        assert_eq!(forget(&c, &store, &[("FZKML_FAULT", "F1")]).0, Some(86));
        0
    } else {
        3
    };
    let (code, out) = forget(&c, &store, &[]);
    assert_eq!(code, Some(0), "{out}");
    assert_eq!(
        (out["removed"].as_u64(), &out["phase"]),
        (Some(removed), &serde_json::json!("released"))
    );
    let after = store_bytes(&store);
    let left = secrets.iter().filter(|s| on_disk(&after, s)).count();
    assert_eq!(
        left,
        0,
        "{left} of {} deleted scalars on disk",
        secrets.len()
    );
    // The restarted recipient refuses a share request and a packet for the round.
    let _ = std::fs::remove_file(socket_path(&c.sockets, "recipient-1"));
    c.spawn("recipient-1#restarted", &["--index", "1", "--durable"], &[])
        .unwrap();
    c.wait_socket("recipient-1").unwrap();
    let manifest = c.setup.manifest().unwrap();
    let id = manifest.context.id().unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    let aggregate = Message::Aggregate {
        permit: view.round(id).unwrap().unwrap().permit.unwrap(),
        accepted: view.accepted_contributions(id).unwrap(),
    };
    let key = c.setup.key("coordinator").unwrap();
    let hello = Hello::new(&manifest, "coordinator", "hello", &key).unwrap();
    let mut coordinator = Connection::open(&c.sockets, "recipient-1", &hello, None).unwrap();
    assert_eq!(
        coordinator.call(&aggregate).unwrap_err().0,
        "recipient-context-forgotten"
    );
    let peer = Peer::new(&c, 1);
    let mut to_one = peer.open(&c, "recipient-1").unwrap();
    assert_eq!(
        to_one.call(&peer.packet(0)).unwrap_err().0,
        "recipient-context-forgotten"
    );
    c.kill("recipient-1#restarted");
    let after = store_bytes(&store);
    assert!(
        !peer
            .frames
            .iter()
            .any(|f| on_disk(&after, &f.as_bytes()[35..67]))
    );
}

/// Every regular file under `dir`, recursively (sockets and other special files skipped).
fn files_under(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(next) = stack.pop() {
        for entry in std::fs::read_dir(&next).unwrap().flatten() {
            let kind = entry.file_type().unwrap();
            if kind.is_dir() {
                stack.push(entry.path());
            } else if kind.is_file() {
                out.push(entry.path());
            }
        }
    }
    out.sort();
    out
}

/// `fzkml-run <args>` with a cleared fault variable; returns (exit code, stdout).
fn run_cli(args: &[&std::ffi::OsStr]) -> (Option<i32>, String) {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
        .args(args)
        .env_remove("FZKML_FAULT")
        .output()
        .unwrap();
    (
        out.status.code(),
        String::from_utf8_lossy(&out.stdout).into_owned(),
    )
}

/// S02 F6: each client proves a per-run input derived from the run id. The release equals
/// the plain computation over those inputs, and no encoding of any input appears in a
/// role log or metrics file, a published file, the ledger or recipient stores, a role's
/// stdout, the coordinator result, the exported receipt (coordinator view) or any
/// operator or client status view.
#[test]
#[cfg_attr(
    not(feature = "fault-injection"),
    ignore = "per-run canary inputs need a fault-injection build"
)]
fn canary_client_inputs_release_computed_model_and_never_leak() {
    let (root, mut c) = cluster("input-canary");
    c.canary_inputs = true;
    let manifest = c.setup.manifest().unwrap();
    let context = &manifest.context;
    let inputs = canary::for_manifest(&manifest).unwrap();
    let canary = RoundCanary::new(&manifest).unwrap();
    assert!(inputs.iter().zip(FIXTURE).all(|(a, b)| *a != b));
    // Positive controls: the scanner finds every client's input in its own record and in
    // a plain or pretty JSON witness-like rendering.
    let record = serde_json::to_vec_pretty(&canary).unwrap();
    let hits = canary.find(&record);
    for (i, &(x, y)) in inputs.iter().enumerate() {
        let tag = format!("client-{}:", i + 1);
        assert!(hits.iter().any(|h| h.starts_with(&tag)), "{hits:?}");
        let pretty = serde_json::to_vec_pretty(&serde_json::json!({"x": x, "y": y})).unwrap();
        assert!(canary.find(&pretty).iter().any(|h| h.starts_with(&tag)));
        assert!(!canary.find(&canary::binary(x, y)).is_empty());
    }

    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let mut views: Vec<(String, String)> = Vec::new();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        let (code, out) = c.wait(&format!("client-{i}"), LIMIT).unwrap();
        assert_eq!(code, Some(0), "{out}");
        views.push((format!("client-{i} stdout"), out));
    }
    views.push((
        "operator status (accepting)".into(),
        c.operator("status").unwrap().to_string(),
    ));
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{}", log(&c, "coordinator"));
    views.push(("coordinator stdout".into(), out));

    // The release equals the plain computation over the per-run inputs, which differs
    // from the fixture's weighted sum by construction.
    let released = c.released().unwrap();
    let expected = canary::expected(context.parent.model, context.weights, &inputs).unwrap();
    assert_eq!(
        (released.weighted_sum, released.denominator, released.model),
        expected
    );
    assert_eq!(
        (canary.weighted_sum, canary.denominator, canary.model),
        expected
    );
    let fixture = canary::expected(context.parent.model, context.weights, &FIXTURE).unwrap();
    assert_ne!(released.weighted_sum, fixture.0);
    assert_eq!(released.child.model, released.model);

    // Live status views: the operator's and each client's own view over the socket.
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "released");
    assert_eq!(status["release"]["model"], released.model);
    views.push(("operator status (released)".into(), status.to_string()));
    for i in 1..=3 {
        let key = c.setup.key(&format!("client-{i}")).unwrap();
        let hello = Hello::new(&manifest, "client", "hello", &key).unwrap();
        let request = Hello::new(&manifest, "client", "status", &key).unwrap();
        let mut connection = Connection::open(
            &c.sockets,
            "authority",
            &hello,
            Some(&c.setup.enrollment(i).unwrap()),
        )
        .unwrap();
        let own = connection
            .call(&Message::Operator {
                hello: request,
                credential: Some(c.setup.credential(i).unwrap()),
            })
            .unwrap();
        assert_eq!(own["submissions"].as_array().map(Vec::len), Some(1));
        views.push((format!("client-{i} status"), own.to_string()));
    }
    c.kill_all();

    // Operator CLI views over the ledger and the exported receipt (coordinator view).
    let (setup, ledger) = (c.setup.0.as_os_str(), c.ledger.as_os_str());
    let receipt = root.0.join("receipt.json");
    let flag = |f: &'static str| std::ffi::OsStr::new(f);
    for args in [
        vec![
            flag("status"),
            flag("--setup"),
            setup,
            flag("--ledger"),
            ledger,
        ],
        vec![
            flag("status"),
            flag("--setup"),
            setup,
            flag("--ledger"),
            ledger,
            flag("--human"),
        ],
        vec![
            flag("status"),
            flag("--setup"),
            setup,
            flag("--ledger"),
            ledger,
            flag("--all"),
        ],
        vec![
            flag("events"),
            flag("--setup"),
            setup,
            flag("--ledger"),
            ledger,
        ],
        vec![
            flag("export-receipt"),
            flag("--setup"),
            setup,
            flag("--ledger"),
            ledger,
            flag("--out"),
            receipt.as_os_str(),
        ],
    ] {
        let (code, out) = run_cli(&args);
        assert_eq!(code, Some(0), "{args:?}: {out}");
        views.push((format!("{args:?}"), out));
    }
    assert!(receipt.exists());

    // Sweep: every file under the cluster root (setup, ledger, recipient stores, logs,
    // metrics, coordinator result, published files, receipt) and every captured view.
    let files = files_under(&root.0);
    let rel: Vec<String> = files
        .iter()
        .map(|p| {
            p.strip_prefix(&root.0)
                .unwrap()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    for role in [
        "authority",
        "coordinator",
        "recipient-1",
        "recipient-2",
        "recipient-3",
        "client-1",
        "client-2",
        "client-3",
    ] {
        assert!(rel.contains(&format!("run/logs/{role}.log")), "{rel:?}");
    }
    assert!(rel.iter().any(|r| r.starts_with("published/")), "{rel:?}");
    assert!(rel.contains(&"run/coordinator-result.json".to_string()));
    assert!(rel.iter().any(|r| r.starts_with("run/recipient-1.sqlite")));
    let mut leaks = Vec::new();
    for (path, name) in files.iter().zip(&rel) {
        for hit in canary.find(&std::fs::read(path).unwrap()) {
            leaks.push(format!("{name}: {hit}"));
        }
    }
    for (name, text) in &views {
        for hit in canary.find(text.as_bytes()) {
            leaks.push(format!("{name}: {hit}"));
        }
    }
    assert!(leaks.is_empty(), "client input canaries found: {leaks:?}");
}

/// Without the fault-injection feature the canary switches are usage errors (exit 2)
/// before any key, ledger or socket is touched.
#[test]
#[cfg_attr(
    feature = "fault-injection",
    ignore = "checks the refusal of a build without fault-injection"
)]
fn canary_input_flags_refused_without_fault_injection_build() {
    let root = Root::new("canary-flag");
    let dir = root.0.as_os_str();
    let flag = |f: &'static str| std::ffi::OsStr::new(f);
    for args in [
        vec![
            flag("client"),
            flag("--sockets"),
            dir,
            flag("--setup"),
            dir,
            flag("--index"),
            flag("1"),
            flag("--canary-input"),
        ],
        vec![flag("demo"), flag("--out"), dir, flag("--canary-inputs")],
    ] {
        let (code, out) = run_cli(&args);
        assert_eq!(code, Some(2), "{args:?}: {out}");
    }
    assert!(!root.0.exists());
}
