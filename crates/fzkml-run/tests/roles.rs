//! Role processes over authenticated local sockets (OS-11 (#199)). Every test starts
//! real `fzkml-run` processes; in-process peers speak the same framed protocol.
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    AggregateShare, Client, Contribution, Credential, Ledger, LedgerRead, LedgerView, Permit,
    Recipient, Released, SealedPacket, Witness, hex,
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

#[cfg(feature = "fault-injection")]
#[test]
fn client_retry_survives_both_delivery_boundaries_and_rejects_bad_cache() {
    use std::fs;
    use std::os::unix::fs::PermissionsExt;

    let (_root, mut c) = cluster("client-retry");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let cache = c.sockets.join("client-retry");
    let client = cache.join("client-1");
    let material = client.join("material.json");
    let first_ack = client.join("ack-1.json");

    c.spawn("client-1#c0", &["--index", "1"], &[("FZKML_FAULT", "C0")])
        .unwrap();
    assert_eq!(c.wait("client-1#c0", LIMIT).unwrap().0, Some(86));
    let prepared = fs::read(&material).unwrap();
    assert_eq!(
        fs::metadata(&cache).unwrap().permissions().mode() & 0o777,
        0o700
    );
    assert_eq!(
        fs::metadata(&client).unwrap().permissions().mode() & 0o777,
        0o700
    );
    assert_eq!(
        fs::metadata(&material).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(!first_ack.exists());
    for recipient in 1..=3 {
        assert!(!log(&c, &format!("recipient-{recipient}")).contains(r#""event":"packet""#));
    }

    c.spawn("client-1#c1", &["--index", "1"], &[("FZKML_FAULT", "C1")])
        .unwrap();
    assert_eq!(c.wait("client-1#c1", LIMIT).unwrap().0, Some(86));
    let acknowledged = fs::read(&first_ack).unwrap();
    assert_eq!(
        fs::metadata(&first_ack).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(
        fs::read(&material).unwrap() == prepared,
        "prepared material changed"
    );
    assert!(!client.join("ack-2.json").exists());
    assert!(!client.join("ack-3.json").exists());
    let round = c.setup.manifest().unwrap().context.id().unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    assert!(view.accepted_contributions(round).unwrap().is_empty());
    drop(view);

    // The first acknowledgment alone is sufficient: retry never contacts recipient 1.
    c.kill("recipient-1");
    c.client("client-1#resume", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#resume", LIMIT).unwrap();
    assert_eq!(exit, Some(0), "{output}");
    assert!(!output.contains("material") && !output.contains("frames"));
    assert!(
        fs::read(&material).unwrap() == prepared,
        "recovery regenerated material"
    );
    assert!(
        fs::read(&first_ack).unwrap() == acknowledged,
        "recovery replaced the acknowledgment"
    );
    assert!(client.join("ack-2.json").exists() && client.join("ack-3.json").exists());
    let view = LedgerView::open(&c.ledger).unwrap();
    let accepted = view.accepted_contributions(round).unwrap();
    assert_eq!(accepted.len(), 1);
    let stored: serde_json::Value = serde_json::from_slice(&prepared).unwrap();
    assert!(serde_json::to_value(&accepted[0]).unwrap() == stored["value"]["contribution"]);
    drop(view);
    for index in 1..=3 {
        let role = format!("recipient-{index}");
        if index > 1 {
            c.kill(&role);
        }
        let store = rusqlite::Connection::open_with_flags(
            c.sockets.join(format!("{role}.sqlite")),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let delivered: Vec<u8> = store
            .query_row("SELECT frame FROM packets", [], |row| row.get(0))
            .unwrap();
        assert!(
            serde_json::to_value(delivered).unwrap() == stored["value"]["frames"][index - 1],
            "recipient persisted different bytes"
        );
    }

    // A different client cannot use the cached valid bytes. Both tampering and a
    // world-readable cache fail closed before the client can open a socket.
    let foreign = cache.join("client-2");
    fs::create_dir(&foreign).unwrap();
    fs::set_permissions(&foreign, fs::Permissions::from_mode(0o700)).unwrap();
    let foreign_material = foreign.join("material.json");
    fs::copy(&material, &foreign_material).unwrap();
    let mut altered = stored;
    altered["value"]["frames"][0][2] =
        serde_json::json!(altered["value"]["frames"][0][2].as_u64().unwrap() ^ 1);
    fs::write(&material, serde_json::to_vec(&altered).unwrap()).unwrap();
    for (name, index, expected) in [
        ("client-1#corrupt", 1, "private-file-read"),
        ("client-2#foreign", 2, "private-file-read"),
    ] {
        c.client(name, index, &[]).unwrap();
        let (exit, output) = c.wait(name, LIMIT).unwrap();
        assert_eq!(exit, Some(3), "{output}");
        assert_eq!(client_code(&output).as_deref(), Some(expected));
    }
    fs::write(&material, prepared).unwrap();
    fs::set_permissions(&material, fs::Permissions::from_mode(0o644)).unwrap();
    c.client("client-1#mode", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#mode", LIMIT).unwrap();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(
        client_code(&output).as_deref(),
        Some("private-file-permissions")
    );
    assert_eq!(
        LedgerView::open(&c.ledger)
            .unwrap()
            .accepted_contributions(round)
            .unwrap()
            .len(),
        1
    );
}

/// A client resuming from cached material still resolves its proof key through the
/// registry: a key revoked after preparation stops the retry before any frame is sent.
#[cfg(feature = "fault-injection")]
#[test]
fn client_retry_rechecks_proof_key_registry() {
    use fzkml_core::aggregation::KeyRegistry;

    let (_root, mut c) = cluster("client-retry-revoked");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let material = c.sockets.join("client-retry/client-1/material.json");
    c.spawn("client-1#c0", &["--index", "1"], &[("FZKML_FAULT", "C0")])
        .unwrap();
    assert_eq!(c.wait("client-1#c0", LIMIT).unwrap().0, Some(86));
    let prepared = std::fs::read(&material).unwrap();

    let manifest = c.setup.manifest().unwrap();
    let dir = c.setup.proof_keys();
    let original = KeyRegistry::load(&dir).unwrap();
    let mut revoked = original.clone();
    revoked.revoke(manifest.proof_key).unwrap();
    revoked.save(&dir).unwrap();
    c.client("client-1#revoked", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#revoked", LIMIT).unwrap();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(client_code(&output).as_deref(), Some("revoked-proof-key"));
    assert!(std::fs::read(&material).unwrap() == prepared);
    for recipient in 1..=3 {
        assert!(!log(&c, &format!("recipient-{recipient}")).contains(r#""event":"packet""#));
    }
    let round = manifest.context.id().unwrap();
    assert!(
        LedgerView::open(&c.ledger)
            .unwrap()
            .accepted_contributions(round)
            .unwrap()
            .is_empty()
    );

    // Restoring the registry lets the same cached material complete.
    original.save(&dir).unwrap();
    c.client("client-1#restored", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#restored", LIMIT).unwrap();
    assert_eq!(exit, Some(0), "{output}");
    assert!(std::fs::read(&material).unwrap() == prepared);
}

#[test]
fn concurrent_retry_commits_one_exact_body_and_truncation_fails_closed() {
    use std::fs;

    let (_root, mut c) = cluster("retry-race");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    c.client("client-1#first", 1, &[]).unwrap();
    c.client("client-1#second", 1, &[]).unwrap();
    for name in ["client-1#first", "client-1#second"] {
        let (code, output) = c.wait(name, LIMIT).unwrap();
        assert_eq!(code, Some(0), "{output}");
    }
    let path = c.sockets.join("client-retry/client-1/material.json");
    let original = fs::read(&path).unwrap();
    let cached: serde_json::Value = serde_json::from_slice(&original).unwrap();
    let round = c.setup.manifest().unwrap().context.id().unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    let accepted = view.accepted_contributions(round).unwrap();
    assert_eq!(accepted.len(), 1);
    assert!(serde_json::to_value(&accepted[0]).unwrap() == cached["value"]["contribution"]);
    assert_eq!(
        view.events(Some(round))
            .unwrap()
            .iter()
            .filter(|event| event.kind == "submission-accepted")
            .count(),
        1,
    );
    for index in 1..=3 {
        c.kill(&format!("recipient-{index}"));
        let store = rusqlite::Connection::open_with_flags(
            c.sockets.join(format!("recipient-{index}.sqlite")),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let (count, frame): (usize, Vec<u8>) = store
            .query_row("SELECT count(*), frame FROM packets", [], |row| {
                Ok((row.get(0)?, row.get(1)?))
            })
            .unwrap();
        assert_eq!(count, 1);
        assert!(serde_json::to_value(frame).unwrap() == cached["value"]["frames"][index - 1]);
    }
    fs::write(&path, &original[..original.len() / 2]).unwrap();
    c.client("client-1#truncated", 1, &[]).unwrap();
    let (code, output) = c.wait("client-1#truncated", LIMIT).unwrap();
    assert_eq!(code, Some(3), "{output}");
    assert_eq!(client_code(&output).as_deref(), Some("private-file-read"));
    assert!(fs::read(&path).unwrap() == original[..original.len() / 2]);
    assert_eq!(view.accepted_contributions(round).unwrap().len(), 1);
}

/// Runbook section 2 (#204): a client started before the coordinator listens exits 3
/// with `role-unavailable`, leaves nothing in status, events or any recipient store, and
/// keeps its cached proof; rerunning the same command once the coordinator is up
/// submits without proving again, and the round releases with clients 2 and 3.
#[test]
fn client_before_coordinator_refused_without_trace_and_rerun_reuses_proof() {
    use std::fs;

    let (_root, mut c) = cluster("client-early");
    c.spawn("authority", &[], &[]).unwrap();
    c.wait_socket("authority").unwrap();
    for index in 1..=3u8 {
        let role = format!("recipient-{index}");
        let index = index.to_string();
        c.spawn(&role, &["--index", &index, "--durable"], &[])
            .unwrap();
        c.wait_socket(&role).unwrap();
    }
    assert!(!socket_path(&c.sockets, "coordinator").exists());
    // Every recipient store file (database and WAL), by path and content. The `-shm`
    // index is left out: SQLite may rewrite it without any logical change.
    let stores = |c: &Cluster| -> Vec<(PathBuf, Vec<u8>)> {
        let mut files: Vec<_> = fs::read_dir(&c.sockets)
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .filter(|path| {
                let name = path.file_name().unwrap().to_string_lossy();
                name.starts_with("recipient-")
                    && name.contains(".sqlite")
                    && !name.ends_with("-shm")
            })
            .map(|path| {
                let bytes = fs::read(&path).unwrap();
                (path, bytes)
            })
            .collect();
        files.sort();
        files
    };
    let round = context_id(&c);
    let status = c.operator("status").unwrap();
    let events = LedgerView::open(&c.ledger).unwrap().events(None).unwrap();
    let before = stores(&c);
    for index in 1..=3 {
        assert!(before.iter().any(|(path, _)| *path == store(&c, index)));
    }

    c.client("client-1#early", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#early", LIMIT).unwrap();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(client_code(&output).as_deref(), Some("role-unavailable"));
    assert_eq!(c.operator("status").unwrap(), status);
    assert_eq!(
        LedgerView::open(&c.ledger).unwrap().events(None).unwrap(),
        events
    );
    assert!(stores(&c) == before, "a recipient store changed");
    for recipient in 1..=3 {
        assert!(!log(&c, &format!("recipient-{recipient}")).contains(r#""event":"packet""#));
    }
    // The proof was made and cached before the coordinator hello; nothing was acknowledged.
    assert_eq!(log_events(&c, "client-1", "phase-prove").len(), 1);
    let cache = c.sockets.join("client-retry/client-1");
    let material = fs::read(cache.join("material.json")).unwrap();
    for ack in 1..=3 {
        assert!(!cache.join(format!("ack-{ack}.json")).exists());
    }

    c.spawn("coordinator", &["--wait-trigger"], &[]).unwrap();
    c.wait_socket("coordinator").unwrap();
    c.client("client-1", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1", LIMIT).unwrap();
    assert_eq!(exit, Some(0), "{output}");
    assert_eq!(
        log_events(&c, "client-1", "phase-prove").len(),
        1,
        "the rerun proved again"
    );
    assert!(fs::read(cache.join("material.json")).unwrap() == material);
    let accepted = LedgerView::open(&c.ledger)
        .unwrap()
        .accepted_contributions(round)
        .unwrap();
    assert_eq!(accepted.len(), 1);
    let cached: serde_json::Value = serde_json::from_slice(&material).unwrap();
    assert!(serde_json::to_value(&accepted[0]).unwrap() == cached["value"]["contribution"]);

    for index in 2..=3 {
        c.client(&format!("client-{index}"), index, &[]).unwrap();
    }
    for index in 2..=3 {
        let (exit, output) = c.wait(&format!("client-{index}"), LIMIT).unwrap();
        assert_eq!(exit, Some(0), "{output}");
    }
    fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (exit, output) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(exit, Some(0), "{output}");
    c.released().unwrap();
    assert_eq!(c.operator("status").unwrap()["phase"], "released");
    assert_eq!(
        LedgerView::open(&c.ledger)
            .unwrap()
            .accepted_contributions(round)
            .unwrap()
            .len(),
        3
    );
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
        let path = entry.path();
        if entry
            .file_name()
            .to_string_lossy()
            .ends_with("-encryption.key")
        {
            let (key, _) = RoleKeyFile::load_encryption(&path).unwrap();
            canaries.push(hex(&key.to_bytes()));
            encryption += 1;
        } else {
            let (key, _) = RoleKeyFile::load(&path).unwrap();
            canaries.push(hex(&key.to_bytes()));
        }
    }
    assert_eq!(canaries.len(), 13);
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

/// Rows in a stopped durable recipient store, opened read-only.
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
    c.kill("recipient-1");
    assert_eq!(stored_packets(&store(&c, 1)), 1);
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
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
    // Then the original packet: served from the store with the identical ack, no new row.
    let again = peer
        .open(&c, "recipient-1")
        .unwrap()
        .call(&peer.packet(0))
        .unwrap();
    assert_eq!(again, first);
    c.kill("recipient-1#restarted");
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
    c.kill("recipient-1#restarted");
    assert_eq!(stored_packets(&store(&c, 1)), 1);
}

/// Issue #259 criterion 1: a client the authority fully accepted (all three acks
/// cached) runs again, sequentially and with the same runtime directory, after every
/// durable recipient was killed and restarted. The retry cache is reused: the rerun
/// proves nothing, resubmits the identical contribution and is accepted without a
/// second `submission-accepted` event. With the acks of recipients 2 and 3 removed, the
/// cached frames go to the restarted recipients, which answer from their stores with
/// byte-identical acks. Negative control: without the cache the client proves a fresh
/// randomized contribution, and recipient 1 (only because it reloaded its stored packet)
/// refuses it with `recipient-equivocation`; no store row or ledger event changes.
///
/// Validity boundary: every run here stays inside the round's admission window
/// (`expires_at`, one day after setup). An exact rerun after that deadline is refused
/// by the authority with `round-expired`, not accepted; this test does not cover it.
#[test]
fn accepted_client_rerun_after_durable_recipient_restart_reuses_cache() {
    use std::fs;

    let (_root, mut c) = cluster("accepted-rerun");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let client = c.sockets.join("client-retry/client-1");
    let material = client.join("material.json");
    let ack = |n: u8| client.join(format!("ack-{n}.json"));
    let round = context_id(&c);
    let serial = c.setup.credential(1).unwrap().serial;
    let accepted_events = |c: &Cluster| {
        LedgerView::open(&c.ledger)
            .unwrap()
            .events(Some(round))
            .unwrap()
            .iter()
            .filter(|e| e.kind == "submission-accepted" && e.subject == serial)
            .count()
    };
    let accepted = |c: &mut Cluster, name: &str| {
        c.client(name, 1, &[]).unwrap();
        let (exit, output) = c.wait(name, LIMIT).unwrap();
        assert_eq!(exit, Some(0), "{output}");
        let outcome: serde_json::Value =
            serde_json::from_str(output.lines().next().unwrap()).unwrap();
        assert_eq!(outcome["accepted"], true, "{output}");
        assert_eq!(outcome["serial"], hex(&serial));
    };

    accepted(&mut c, "client-1");
    let prepared = fs::read(&material).unwrap();
    let cached: serde_json::Value = serde_json::from_slice(&prepared).unwrap();
    let frames: Vec<Vec<u8>> = serde_json::from_value(cached["value"]["frames"].clone()).unwrap();
    let acknowledged: Vec<Vec<u8>> = (1..=3).map(|n| fs::read(ack(n)).unwrap()).collect();
    assert_eq!(accepted_events(&c), 1);
    // Exactly one row per stopped recipient store, holding the cached sealed frame.
    let stores_hold_cached_frames = |c: &Cluster| {
        for index in 1..=3u8 {
            let db = rusqlite::Connection::open_with_flags(
                store(c, index),
                rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
            )
            .unwrap();
            let (rows, frame): (i64, Vec<u8>) = db
                .query_row("SELECT count(*), frame FROM packets", [], |r| {
                    Ok((r.get(0)?, r.get(1)?))
                })
                .unwrap();
            assert_eq!(rows, 1, "recipient-{index}");
            assert!(
                frame == frames[usize::from(index) - 1],
                "recipient-{index} stored other bytes"
            );
        }
    };
    for index in 1..=3u8 {
        c.kill(&format!("recipient-{index}"));
    }
    stores_hold_cached_frames(&c);
    for index in 1..=3u8 {
        let i = index.to_string();
        respawn(
            &mut c,
            &format!("recipient-{index}"),
            &["--index", &i, "--durable"],
        );
    }

    // Exact rerun: every ack is cached, so only the coordinator is contacted.
    accepted(&mut c, "client-1#rerun");
    assert!(
        fs::read(&material).unwrap() == prepared,
        "rerun regenerated material"
    );
    for n in 1..=3u8 {
        assert!(fs::read(ack(n)).unwrap() == acknowledged[usize::from(n) - 1]);
    }
    assert_eq!(accepted_events(&c), 1);

    // Rerun with two acks forgotten: the cached frames reach the restarted recipients.
    fs::remove_file(ack(2)).unwrap();
    fs::remove_file(ack(3)).unwrap();
    accepted(&mut c, "client-1#redeliver");
    assert!(
        fs::read(&material).unwrap() == prepared,
        "redelivery regenerated material"
    );
    for n in 1..=3u8 {
        assert!(
            fs::read(ack(n)).unwrap() == acknowledged[usize::from(n) - 1],
            "restarted recipient-{n} returned a different ack"
        );
    }
    assert_eq!(accepted_events(&c), 1);

    // Negative control: without its cache the client re-proves with fresh randomness,
    // and the restarted recipient 1 refuses the different body for the same serial.
    fs::remove_dir_all(&client).unwrap();
    c.client("client-1#fresh", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#fresh", LIMIT).unwrap();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(
        client_code(&output).as_deref(),
        Some("recipient-equivocation")
    );
    let fresh: serde_json::Value = serde_json::from_slice(&fs::read(&material).unwrap()).unwrap();
    assert!(fresh["value"]["contribution"] != cached["value"]["contribution"]);
    // Refused by recipient 1 itself: an in-memory restart would have acked here and
    // the refusal would come from recipient 2, which got the original frame above.
    assert!(!ack(1).exists());
    assert_eq!(accepted_events(&c), 1);
    let view = LedgerView::open(&c.ledger).unwrap();
    let contributions = view.accepted_contributions(round).unwrap();
    assert_eq!(contributions.len(), 1);
    assert!(serde_json::to_value(&contributions[0]).unwrap() == cached["value"]["contribution"]);
    drop(view);
    for index in 1..=3u8 {
        c.kill(&format!("recipient-{index}#restarted"));
    }
    stores_hold_cached_frames(&c);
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

#[test]
fn consumed_parent_refuses_start_and_unregistered_authority_never_listens() {
    let (root, mut c) = cluster("unregistered-authority");
    let reserved = reserved_without_threshold(&mut c);
    let result = c.operator("cancel").unwrap();
    assert_eq!(result["phase"], "aborted");
    c.kill_all();

    let context = c.setup.manifest().unwrap().context;
    let replacement = fzkml_run::roles::next_round_setup(
        &c.setup,
        &root.0.join("second"),
        &context.parent,
        context.parent_release,
    )
    .unwrap();
    let ledger = c.ledger.as_os_str();
    let setup = replacement.0.as_os_str();
    let (code, out) = cli(&[
        "start".as_ref(),
        "--setup".as_ref(),
        setup,
        "--ledger".as_ref(),
        ledger,
    ]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(
        client_code(&out).as_deref(),
        Some("parent-already-authorized-other-disclosure")
    );

    let before = LedgerView::open(&c.ledger).unwrap();
    let epoch = before.writer_epoch().unwrap();
    let rows = before.observations(context.id().unwrap()).unwrap();
    assert!(rows.iter().all(|row| row.release_id == reserved));
    drop(before);
    let sockets = root.0.join("other-sockets");
    std::fs::create_dir(&sockets).unwrap();
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&sockets, std::fs::Permissions::from_mode(0o700)).unwrap();
    }
    let (code, out) = cli(&[
        "authority".as_ref(),
        "--setup".as_ref(),
        setup,
        "--ledger".as_ref(),
        ledger,
        "--sockets".as_ref(),
        sockets.as_os_str(),
        "--publish".as_ref(),
        c.publish.as_os_str(),
    ]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("unknown-run"));
    assert!(!socket_path(&sockets, "authority").exists());
    let after = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(after.writer_epoch().unwrap(), epoch);
    assert_eq!(after.observations(context.id().unwrap()).unwrap(), rows);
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

/// Ledger state of one aborted round, read around an authority crash and cancel.
#[cfg(feature = "fault-injection")]
struct CrashedAbort {
    /// Round phase and observation `(observer, kind)` rows right after the crash.
    crash_phase: String,
    crash_rows: Vec<(String, String)>,
    /// Operator status after the authority restart (equal to the cancel output).
    status: serde_json::Value,
    rows: Vec<(String, String)>,
    events: Vec<String>,
    /// `aggregate` log lines of the three recipients: shares handed out before the crash.
    shares: usize,
}

/// #49 C2 (processes): the authority process exits at fault point `fault` (exit 86)
/// while the coordinator drives the release. The authority is down, so the operator
/// cancels on the ledger (`fzkml-run cancel --setup --ledger`, runbook sections 1 and
/// 7); then the authority restarts. Asserts that nothing released or published, and
/// that a second authority restart changes neither the status nor the ledger.
#[cfg(feature = "fault-injection")]
fn crash_then_cancel(c: &mut Cluster, fault: &str) -> CrashedAbort {
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", fault)])
        .unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, out) = c.wait("authority", LIMIT).unwrap();
    assert_eq!(code, Some(86), "{fault} did not fire: {out}");
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_ne!(code, Some(0), "{out}");
    let id = context_id(c);
    let rows_of = |view: &LedgerView| -> Vec<(String, String)> {
        let rows = view.observations(id).unwrap();
        assert!(
            rows.windows(2).all(|w| w[0].release_id == w[1].release_id),
            "one release id per round"
        );
        rows.into_iter().map(|o| (o.observer, o.kind)).collect()
    };
    let view = LedgerView::open(&c.ledger).unwrap();
    let crash_phase = view.round(id).unwrap().unwrap().phase;
    let crash_rows = rows_of(&view);
    drop(view);

    let (code, out) = cli(&[
        "cancel".as_ref(),
        "--setup".as_ref(),
        c.setup.0.as_os_str(),
        "--ledger".as_ref(),
        c.ledger.as_os_str(),
    ]);
    assert_eq!(code, Some(0), "{out}");
    let cancelled: serde_json::Value = serde_json::from_str(&out).unwrap();
    respawn(c, "authority", &[]);
    let status = c.operator("status").unwrap();
    assert_eq!(status, cancelled);
    assert_eq!(status["phase"], "aborted");
    assert_eq!(
        (&status["terminal"], &status["retry_safe"]),
        (&true.into(), &false.into())
    );
    assert!(status["release"].is_null(), "{status}");
    assert_eq!(status["outbox"], "none");

    let (ledger, publish) = (c.ledger.clone(), c.publish.clone());
    let ledger_state = || {
        let view = LedgerView::open(&ledger).unwrap();
        view.verify_events().unwrap();
        assert!(view.releases().unwrap().is_empty(), "release row");
        assert!(view.outbox().unwrap().is_empty(), "outbox row");
        let events: Vec<String> = view
            .events(Some(id))
            .unwrap()
            .into_iter()
            .map(|e| e.kind)
            .collect();
        (rows_of(&view), events, view.event_head().unwrap())
    };
    let (rows, events, head) = ledger_state();
    let published = || {
        if publish.exists() {
            files_under(&publish)
        } else {
            Vec::new()
        }
    };
    assert!(published().is_empty(), "{:?}", published());

    // Restarting the authority again changes nothing.
    c.kill("authority#restarted");
    respawn(c, "authority", &[]);
    assert_eq!(c.operator("status").unwrap(), status);
    assert_eq!(ledger_state(), (rows.clone(), events.clone(), head));
    assert!(published().is_empty(), "{:?}", published());

    let shares = (1..=3)
        .map(|i| log_events(c, &format!("recipient-{i}"), "aggregate").len())
        .sum();
    CrashedAbort {
        crash_phase,
        crash_rows,
        status,
        rows,
        events,
        shares,
    }
}

#[cfg(feature = "fault-injection")]
fn kind_count(rows: &[(String, String)], kind: &str) -> usize {
    rows.iter().filter(|(_, k)| k == kind).count()
}

/// #49 C2: an abort after the clean sum was observed keeps `exposed-clean-sum`. The
/// authority process runs `finish` as one call: its `observe_sum` transaction commits
/// the two clean-sum rows, then K3 exits inside the release transaction before commit.
/// The durable state at that exit is the K2 state of `commit.rs` (phase `observing`,
/// 11 rows, no release, outbox or file); K2 itself is a point of the in-process
/// `drive_release` worker and is not reached by the authority process.
#[cfg(feature = "fault-injection")]
#[test]
fn abort_after_observed_clean_sum_keeps_exposed_class_across_authority_restarts() {
    let (_root, mut c) = cluster("k3-exposed-cancel");
    let aborted = crash_then_cancel(&mut c, "K3");
    assert_eq!(aborted.crash_phase, "observing");
    assert_eq!(aborted.crash_rows.len(), 11, "{:?}", aborted.crash_rows);
    let exposed: Vec<_> = aborted
        .crash_rows
        .iter()
        .filter(|(_, kind)| kind == "exposed-clean-sum")
        .map(|(observer, _)| observer.as_str())
        .collect();
    assert_eq!(exposed, ["authority", "coordinator"]);
    assert_eq!(aborted.shares, 3);
    assert_eq!(aborted.status["disclosure_class"], "exposed-clean-sum");
    // The cancel kept every row and added the public abort reason.
    assert_eq!(aborted.rows[..11], aborted.crash_rows[..]);
    assert_eq!(aborted.rows.len(), 12);
    assert_eq!(kind_count(&aborted.rows, "abort-public-reason"), 1);
    let count = |kind: &str| aborted.events.iter().filter(|k| *k == kind).count();
    assert_eq!(count("disclosure-reserved"), 1, "{:?}", aborted.events);
    assert_eq!(count("clean-sum-observed"), 1, "{:?}", aborted.events);
    assert_eq!(count("round-aborted"), 1, "{:?}", aborted.events);
    assert_eq!(count("round-released"), 0, "{:?}", aborted.events);
}

/// #49 C3: the accounting evidence of a failed round survives and can be completed. After
/// K3 and a cancel the operator reads all 12 rows, acknowledges them with a replay that is
/// not marked final, and a restarted authority and a fresh process still report the same
/// root over every row. A replay that claims a final release, more rows than exist or
/// another root is refused with the ledger unchanged. No signed statement exists for it.
#[cfg(feature = "fault-injection")]
#[test]
fn failed_round_accounting_is_acknowledged_in_full_and_survives_restart() {
    use sha2::{Digest, Sha256};
    let (root, mut c) = cluster("k3-accounting");
    crash_then_cancel(&mut c, "K3");
    c.kill_all();
    let setup = c.setup.0.clone();
    let ledger = c.ledger.clone();
    let run = |command: &str, extra: &[String]| {
        let out = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
            .arg(command)
            .arg("--setup")
            .arg(&setup)
            .arg("--ledger")
            .arg(&ledger)
            .args(extra)
            .env_remove("FZKML_FAULT")
            .output()
            .unwrap();
        let value: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out.status.code(), value)
    };
    let digest = |bytes: &[u8]| hex(&<[u8; 32]>::from(Sha256::digest(bytes)));
    let policy = root.0.join("policy.json");
    std::fs::write(&policy, b"{}").unwrap();
    let pin = digest(b"{}");
    let ack = |rows: usize, accountant_root: &str, last: bool, release: &str, context: &str| {
        use std::os::unix::fs::PermissionsExt;
        let replay = root.0.join("replay.json");
        let bytes = serde_json::to_vec(&serde_json::json!({
            "context_id": context, "release_id": release, "observer_policy_sha256": pin,
            "row_count": rows, "accountant_root": accountant_root, "final_release": last,
        }))
        .unwrap();
        std::fs::write(&replay, &bytes).unwrap();
        std::fs::set_permissions(&replay, std::fs::Permissions::from_mode(0o600)).unwrap();
        let args = [
            ("--policy", policy.display().to_string()),
            ("--policy-sha256", pin.clone()),
            ("--replay", replay.display().to_string()),
            ("--replay-sha256", digest(&bytes)),
        ];
        let args: Vec<String> = args.into_iter().flat_map(|(k, v)| [k.into(), v]).collect();
        run("accounting-ack", &args)
    };

    let (exit, before) = run("accounting-rows", &[]);
    assert_eq!(exit, Some(0), "{before}");
    assert_eq!(before["phase"], "aborted");
    assert_eq!(
        (&before["row_count"], &before["accounted_count"]),
        (&12.into(), &0.into())
    );
    let rows = before["rows"].as_array().unwrap();
    let release = rows[0]["release_id"].as_str().unwrap();
    assert!(rows.iter().all(|row| row["release_id"] == release));
    let context = before["context_id"].as_str().unwrap();
    let (good, other) = (hex(&[7; 32]), hex(&[8; 32]));
    let refused = |result: (Option<i32>, serde_json::Value), code: &str| {
        assert_eq!(result.0, Some(3), "{code}: {}", result.1);
        assert_eq!(result.1["code"], code);
    };
    refused(
        ack(12, &good, true, release, context),
        "accounting-attestation-final-replay",
    );
    refused(
        ack(13, &good, false, release, context),
        "accountant-replay-rows",
    );
    assert_eq!(run("accounting-rows", &[]).1, before);

    let (exit, done) = ack(12, &good, false, release, context);
    assert_eq!(exit, Some(0), "{done}");
    assert_eq!(done["accounted_count"], 12);
    assert_eq!(done["accountant_root"], good);
    refused(
        ack(12, &other, false, release, context),
        "accountant-root-conflict",
    );
    // The same acknowledgment again, after a lost reply.
    assert_eq!(
        ack(12, &good, false, release, context),
        (Some(0), done.clone())
    );

    respawn(&mut c, "authority", &[]);
    assert_eq!(c.operator("status").unwrap()["phase"], "aborted");
    c.kill_all();
    assert_eq!(run("accounting-rows", &[]), (Some(0), done));
}

/// #49 C2 contrast: an abort before any disclosure reports `none`. K0 exits inside
/// the reservation transaction before commit, so the round stays `frozen` with no
/// observation row and no share requested; the cancel adds no row.
#[cfg(feature = "fault-injection")]
#[test]
fn abort_before_reservation_reports_no_disclosure_across_authority_restarts() {
    let (_root, mut c) = cluster("k0-unexposed-cancel");
    let aborted = crash_then_cancel(&mut c, "K0");
    assert_eq!(aborted.crash_phase, "frozen");
    assert!(aborted.crash_rows.is_empty(), "{:?}", aborted.crash_rows);
    assert_eq!(aborted.shares, 0);
    assert_eq!(aborted.status["disclosure_class"], "none");
    assert!(aborted.rows.is_empty(), "{:?}", aborted.rows);
    let count = |kind: &str| aborted.events.iter().filter(|k| *k == kind).count();
    assert_eq!(count("disclosure-reserved"), 0, "{:?}", aborted.events);
    assert_eq!(count("clean-sum-observed"), 0, "{:?}", aborted.events);
    assert_eq!(count("round-aborted"), 1, "{:?}", aborted.events);
    assert_eq!(count("round-released"), 0, "{:?}", aborted.events);
}

/// #195 (`specs/privacy/aborted-reservation-v1.md`, abort before reservation): an
/// operator cancel before any disclosure reservation leaves the parent unconsumed. A
/// new context with a new session on the same parent starts on the same ledger and
/// releases; the head moves from the parent to the new child. Contrast
/// `consumed_parent_refuses_start_and_unregistered_authority_never_listens`, where
/// the reservation consumed the parent.
#[test]
fn unexposed_abort_leaves_parent_free_for_new_session_release() {
    let (root, mut c) = cluster("unexposed-abort-continue");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    // No release trigger: the coordinator never asked for a reservation.
    let before = c.operator("status").unwrap();
    assert_eq!(before["phase"], "open", "{before}");
    assert_eq!(before["disclosure_class"], "none", "{before}");
    let cancelled = c.operator("cancel").unwrap();
    assert_eq!(cancelled["phase"], "aborted");
    assert_eq!(cancelled["disclosure_class"], "none");
    assert!(cancelled["release"].is_null(), "{cancelled}");
    c.kill_all();

    let old = c.setup.manifest().unwrap().context;
    let old_id = old.id().unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(view.current_head().unwrap(), old.parent);
    assert!(view.observations(old_id).unwrap().is_empty());
    drop(view);
    let kinds = event_kinds(&c.ledger);
    assert!(
        !kinds.iter().any(|k| k == "disclosure-reserved"),
        "{kinds:?}"
    );

    let next = fzkml_run::roles::next_round_setup(
        &c.setup,
        &root.0.join("second"),
        &old.parent,
        old.parent_release,
    )
    .unwrap();
    let new = next.manifest().unwrap().context;
    assert_ne!(new.session, old.session);
    let started = c.next_round(next, root.0.join("second-run")).unwrap();
    assert_eq!(started.phase, "open");
    assert_eq!(started.disclosure_class, "none");
    let released = c.release_round(LIMIT).unwrap();
    assert_eq!(released.context, new.id().unwrap());
    assert_eq!(released.parent, old.parent.id().unwrap());
    assert_eq!((released.weighted_sum, released.model), (36, 9));
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "released");
    assert_eq!(status["release"]["release_id"], hex(&released.release_id));

    let view = LedgerView::open(&c.ledger).unwrap();
    view.verify_events().unwrap();
    assert_ne!(released.child, old.parent);
    assert_eq!(view.current_head().unwrap(), released.child);
    assert_eq!(view.releases().unwrap().len(), 1);
    // The cancelled round stays aborted with no disclosure.
    let round = view.round(old_id).unwrap().unwrap();
    assert_eq!(round.phase, "aborted");
    assert!(round.permit.is_none());
    assert_eq!(view.disclosure_class(old_id).unwrap(), "none");
    assert!(view.observations(old_id).unwrap().is_empty());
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

/// Ledger rows a duplicate Finish must leave unchanged.
#[cfg(feature = "fault-injection")]
#[derive(Debug, PartialEq)]
struct ReleaseSnapshot {
    head: [u8; 32],
    events: Vec<fzkml_core::aggregation::Event>,
    round: fzkml_core::aggregation::RoundRecord,
    releases: Vec<fzkml_core::aggregation::ReleaseRecord>,
    outbox: Vec<(String, Vec<u8>)>,
    observations: usize,
    published: Vec<(PathBuf, Vec<u8>)>,
}
#[cfg(feature = "fault-injection")]
impl ReleaseSnapshot {
    fn take(c: &Cluster) -> Self {
        let view = LedgerView::open(&c.ledger).unwrap();
        view.verify_events().unwrap();
        let context = context_id(c);
        let published = match std::fs::read_dir(&c.publish) {
            Ok(dir) => {
                let mut files: Vec<_> = dir
                    .map(|e| {
                        let path = e.unwrap().path();
                        let bytes = std::fs::read(&path).unwrap();
                        (path, bytes)
                    })
                    .collect();
                files.sort();
                files
            }
            Err(_) => Vec::new(),
        };
        Self {
            head: view.event_head().unwrap(),
            events: view.events(None).unwrap(),
            round: view.round(context).unwrap().unwrap(),
            releases: view.releases().unwrap(),
            outbox: view
                .outbox()
                .unwrap()
                .into_iter()
                .map(|o| (o.state, o.release_id.to_vec()))
                .collect(),
            observations: view.observations(context).unwrap().len(),
            published,
        }
    }
    fn count(&self, kind: &str) -> usize {
        self.events.iter().filter(|e| e.kind == kind).count()
    }
}

/// `(attempt, outcome)` rows of the ledger's attempts table, sorted.
#[cfg(feature = "fault-injection")]
fn attempt_rows(ledger: &Path) -> Vec<(Vec<u8>, String)> {
    let db =
        rusqlite::Connection::open_with_flags(ledger, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
            .unwrap();
    let mut query = db
        .prepare("SELECT attempt,outcome FROM attempts ORDER BY outcome,attempt")
        .unwrap();
    query
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap()
}

/// #49 criterion 1, coordinator -> authority Finish path. The authority exits at
/// `fault` (K4: release committed, nothing published; K5: publication file written,
/// outbox row still pending) while serving the coordinator's Finish. A restarted
/// authority republishes once; the coordinator process reconnects and redelivers the
/// same Finish, which is served from the committed release. Three further Finish frames
/// (same attempt, a fresh attempt as from a re-run coordinator, and a two-share subset)
/// return the same release and change no event, release, outbox or publication row.
#[cfg(feature = "fault-injection")]
fn duplicate_finish_releases_once(fault: &str) {
    let (_root, mut c) = cluster(&format!("dup-finish-{fault}"));
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", fault)])
        .unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        let (code, out) = c.wait(&format!("client-{i}"), LIMIT).unwrap();
        assert_eq!(code, Some(0), "{out}");
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86));

    // The crash left one committed release and one pending outbox row.
    let crashed = ReleaseSnapshot::take(&c);
    assert_eq!(crashed.round.phase, "released");
    let released = crashed.round.result.clone().unwrap();
    assert_eq!(crashed.releases.len(), 1);
    assert_eq!(crashed.releases[0].release_id, released.release_id);
    assert_eq!(
        crashed.outbox,
        [("pending".to_string(), released.release_id.to_vec())]
    );
    assert_eq!(crashed.count("round-released"), 1);
    assert_eq!(crashed.count("release-published"), 0);
    let path = fzkml_run::commit::publication_path(&c.publish, released.release_id);
    assert_eq!(path.exists(), fault == "K5", "{:?}", crashed.published);
    assert_eq!(crashed.published.len(), usize::from(fault == "K5"));

    // Restart: republish once, then the coordinator process redelivers its Finish.
    c.spawn("authority#restarted", &[], &[]).unwrap();
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{out}\n{}", log(&c, "coordinator"));
    assert!(
        c.released().unwrap() == released,
        "coordinator result differs"
    );
    assert!(
        !log_events(&c, "coordinator", "authority-reconnect").is_empty(),
        "{}",
        log(&c, "coordinator")
    );
    assert_eq!(
        log_events(&c, "authority", "release-republished").len(),
        1,
        "{}",
        log(&c, "authority")
    );
    let attempts = attempt_rows(&c.ledger);
    let outcomes: Vec<&str> = attempts.iter().map(|(_, o)| o.as_str()).collect();
    assert_eq!(outcomes, ["redelivered", "released", "reserved"]);
    assert_eq!(
        attempts[0].0, attempts[1].0,
        "redelivery used another attempt"
    );
    let attempt: [u8; 32] = attempts[1].0.clone().try_into().unwrap();

    let settled = ReleaseSnapshot::take(&c);
    assert_eq!(settled.releases, crashed.releases, "release row changed");
    assert_eq!(settled.round, crashed.round);
    assert_eq!(settled.count("round-released"), 1);
    assert_eq!(settled.count("release-published"), 1);
    assert_eq!(
        settled.outbox,
        [("published".to_string(), released.release_id.to_vec())]
    );
    assert_eq!(settled.published.len(), 1, "{:?}", settled.published);
    assert_eq!(settled.published[0].0, path);
    if fault == "K5" {
        assert_eq!(settled.published, crashed.published, "K5 file rewritten");
    }
    // Only the publication event was added after the crash.
    assert_eq!(settled.events.len(), crashed.events.len() + 1);
    assert_eq!(settled.events.last().unwrap().kind, "release-published");

    // Duplicate Finish frames over the authority socket, as the coordinator role.
    let manifest = c.setup.manifest().unwrap();
    let key = c.setup.key("coordinator").unwrap();
    let hello = Hello::new(&manifest, "coordinator", "hello", &key).unwrap();
    let permit = settled.round.permit.clone().unwrap();
    let shares = settled.releases[0].shares.clone();
    assert_eq!(shares.len(), 3);
    let mut authority = Connection::open(&c.sockets, "authority", &hello, None).unwrap();
    for (attempt, shares) in [
        (attempt, shares.clone()),
        ([9; 32], shares.clone()),
        ([10; 32], shares[1..].to_vec()),
    ] {
        let again: Released = serde_json::from_value(
            authority
                .call(&Message::Finish {
                    permit: permit.clone(),
                    shares,
                    attempt,
                })
                .unwrap(),
        )
        .unwrap();
        assert!(
            again == released,
            "duplicate Finish returned another release"
        );
        let ids: Vec<serde_json::Value> =
            serde_json::from_value(authority.call(&Message::Publish).unwrap()).unwrap();
        assert!(ids.is_empty(), "duplicate published again: {ids:?}");
        assert_eq!(
            ReleaseSnapshot::take(&c),
            settled,
            "duplicate changed the ledger"
        );
    }
    drop(authority);
    let mut attempts = attempt_rows(&c.ledger);
    attempts.retain(|(a, _)| a[..] == [9; 32] || a[..] == [10; 32]);
    assert_eq!(
        attempts,
        [
            (vec![9; 32], "redelivered".to_string()),
            (vec![10; 32], "redelivered".to_string())
        ]
    );
    let status = c.operator("status").unwrap();
    assert_eq!(status["phase"], "released");
    assert_eq!(status["release"]["release_id"], hex(&released.release_id));
    assert_eq!(status["outbox"], "published");

    // Operator log, across the crashed and the restarted authority process: one
    // `round-released` line for the one release; every redelivered or duplicate
    // Finish logs `finish-redelivered` with the same release id.
    let released_lines = log_events(&c, "authority", "round-released");
    assert_eq!(released_lines.len(), 1, "{}", log(&c, "authority"));
    // At least the coordinator's redelivery and the three duplicate frames above.
    let redelivered_lines = log_events(&c, "authority", "finish-redelivered");
    assert!(redelivered_lines.len() >= 4, "{}", log(&c, "authority"));
    for line in released_lines.iter().chain(&redelivered_lines) {
        assert_eq!(line["release_id"], hex(&released.release_id));
    }
    let pids: std::collections::BTreeSet<u64> = released_lines
        .iter()
        .chain(&redelivered_lines)
        .map(|line| line["pid"].as_u64().unwrap())
        .collect();
    assert_eq!(pids.len(), 2, "{}", log(&c, "authority"));
    // The release line comes from the crashed process; the restarted one only
    // re-delivers.
    let released_pid = released_lines[0]["pid"].as_u64().unwrap();
    assert!(
        redelivered_lines
            .iter()
            .all(|line| line["pid"].as_u64() != Some(released_pid)),
        "{}",
        log(&c, "authority")
    );
}

#[cfg(feature = "fault-injection")]
#[test]
fn duplicate_finish_after_k4_restart_releases_once() {
    duplicate_finish_releases_once("K4");
}

#[cfg(feature = "fault-injection")]
#[test]
fn duplicate_finish_after_k5_restart_releases_once() {
    duplicate_finish_releases_once("K5");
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
        .find(|p| {
            let name = p.to_string_lossy();
            name.contains(".replaced-") && !name.ends_with("-wal") && !name.ends_with("-shm")
        })
        .expect("replaced ledger kept aside");
    // Its WAL moved with it: the authority still has the ledger open.
    let mut wal = aside.clone().into_os_string();
    wal.push("-wal");
    assert!(Path::new(&wal).exists());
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

// ------------------------- S03 read-only status while the authority is down (#204, #259)

/// The ledger file and its WAL, byte for byte (an absent WAL reads as empty). The `-shm`
/// index is left out: a read-only SQLite reader may rebuild it (runbook section 3).
#[cfg(feature = "fault-injection")]
fn ledger_bytes(ledger: &Path) -> (Vec<u8>, Vec<u8>) {
    let mut wal = ledger.as_os_str().to_owned();
    wal.push("-wal");
    (
        std::fs::read(ledger).unwrap(),
        std::fs::read(PathBuf::from(wal)).unwrap_or_default(),
    )
}

/// Every regular file under the publish directory (none while it does not exist).
#[cfg(feature = "fault-injection")]
fn published_files(c: &Cluster) -> Vec<PathBuf> {
    if c.publish.exists() {
        files_under(&c.publish)
    } else {
        Vec::new()
    }
}

/// With the authority process stopped, run every read-only operator command on its
/// ledger: `status` (JSON, `--human`, `--all`, `--all --human`), `events` (JSON,
/// `--human`) and `status --sockets` (refused: no authority listens). Each answers, and
/// none changes the ledger, its WAL, the event head, the authority directory or the
/// publish directory. Returns the JSON status.
#[cfg(feature = "fault-injection")]
fn read_only_inspection(c: &Cluster) -> serde_json::Value {
    use std::ffi::OsStr;
    let authority_dir = c.ledger.parent().unwrap();
    let names = || -> std::collections::BTreeSet<String> {
        std::fs::read_dir(authority_dir)
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .collect()
    };
    let bytes = ledger_bytes(&c.ledger);
    let head = hex(&LedgerView::open(&c.ledger).unwrap().event_head().unwrap());
    let before_names = names();
    let published = published_files(c);
    let ledger = c.ledger.as_os_str();
    let setup = c.setup.0.as_os_str();
    let read = |extra: &[&str]| {
        let mut args: Vec<&OsStr> = extra.iter().map(OsStr::new).collect();
        args.splice(
            1..1,
            [OsStr::new("--setup"), setup, OsStr::new("--ledger"), ledger],
        );
        let (code, out) = run_cli(&args);
        assert_eq!(code, Some(0), "{extra:?}: {out}");
        out
    };
    let status: serde_json::Value = serde_json::from_str(&read(&["status"])).unwrap();
    assert_eq!(status["event_head"], head.as_str(), "{status}");
    let human = read(&["status", "--human"]);
    assert!(
        human.contains(&format!(
            "phase       {}\n",
            status["phase"].as_str().unwrap()
        )),
        "{human}"
    );
    assert!(human.contains(&format!("event head  {head}")), "{human}");
    let all: Vec<serde_json::Value> = serde_json::from_str(&read(&["status", "--all"])).unwrap();
    assert_eq!(all, [status.clone()]);
    let all_human = read(&["status", "--all", "--human"]);
    assert_eq!(all_human.trim_end(), human.trim_end());
    let events: Vec<serde_json::Value> = serde_json::from_str(&read(&["events"])).unwrap();
    let kinds: Vec<&str> = events.iter().map(|e| e["kind"].as_str().unwrap()).collect();
    let stored: Vec<String> = LedgerView::open(&c.ledger)
        .unwrap()
        .events(Some(context_id(c)))
        .unwrap()
        .into_iter()
        .map(|e| e.kind)
        .collect();
    assert_eq!(kinds, stored);
    let listed = read(&["events", "--human"]);
    assert_eq!(listed.lines().count(), events.len() + 1, "{listed}");
    let (code, out) = run_cli(&[
        OsStr::new("status"),
        OsStr::new("--setup"),
        setup,
        OsStr::new("--sockets"),
        c.sockets.as_os_str(),
    ]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("role-unavailable"));
    // Nothing changed: identical ledger bytes, head, files and publications.
    assert!(
        ledger_bytes(&c.ledger) == bytes,
        "read-only inspection changed the ledger or its WAL"
    );
    assert_eq!(
        hex(&LedgerView::open(&c.ledger).unwrap().event_head().unwrap()),
        head
    );
    let after_names = names();
    let side = ["ledger.sqlite-wal", "ledger.sqlite-shm"];
    assert!(
        after_names
            .iter()
            .all(|n| before_names.contains(n) || side.contains(&n.as_str())),
        "{before_names:?} -> {after_names:?}"
    );
    assert_eq!(published_files(c), published);
    status
}

/// An in-process coordinator against the (restarted) authority: freeze, reserve,
/// collect shares from recipients 1 and 2, finish and publish.
#[cfg(feature = "fault-injection")]
fn finish_in_process(c: &Cluster, attempt: [u8; 32]) -> Released {
    let manifest = c.setup.manifest().unwrap();
    let key = c.setup.key("coordinator").unwrap();
    let hello = Hello::new(&manifest, "coordinator", "hello", &key).unwrap();
    let mut authority = Connection::open(&c.sockets, "authority", &hello, None).unwrap();
    let (root, accepted): ([u8; 32], Vec<Contribution>) =
        serde_json::from_value(authority.call(&Message::Freeze).unwrap()).unwrap();
    let permit: Permit =
        serde_json::from_value(authority.call(&Message::Reserve { root, attempt }).unwrap())
            .unwrap();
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
    authority.call(&Message::Publish).unwrap();
    released
}

/// Run the authority with `FZKML_FAULT=<point>`, admit the three fixture clients and
/// trigger the release; the authority exits 86 at the fault point and the coordinator
/// (which lost its call) is stopped, so no process writes the ledger.
#[cfg(feature = "fault-injection")]
fn crash_authority_at(c: &mut Cluster, point: &str) {
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", point)])
        .unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86), "{point}");
    c.kill("coordinator");
}

/// `count(*)` of `table` rows for this cluster's round (column `round`), read-only.
#[cfg(feature = "fault-injection")]
fn round_rows(c: &Cluster, table: &str) -> i64 {
    let db = rusqlite::Connection::open_with_flags(
        &c.ledger,
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .unwrap();
    db.query_row(
        &format!("SELECT count(*) FROM {table} WHERE round=?1"),
        [context_id(c).as_slice()],
        |r| r.get(0),
    )
    .unwrap()
}

/// #259 / #204: the authority exits at K0, inside the disclosure reservation before its
/// commit. With the authority down, `status` and `events` read the ledger and change
/// nothing: the round is still `frozen` with no permit, slot, attempt, observation,
/// release, outbox row or publication. The restarted authority then releases exactly
/// once.
#[cfg(feature = "fault-injection")]
#[test]
fn read_only_status_after_k0_crash_changes_nothing_and_restart_releases_once() {
    let (_root, mut c) = cluster("k0-read-only");
    crash_authority_at(&mut c, "K0");
    let context = context_id(&c);
    let check_unreserved = |c: &Cluster| {
        let view = LedgerView::open(&c.ledger).unwrap();
        let round = view.round(context).unwrap().unwrap();
        assert_eq!(round.phase, "frozen");
        assert!(round.permit.is_none());
        assert!(round.result.is_none());
        assert!(view.observations(context).unwrap().is_empty());
        assert!(view.releases().unwrap().is_empty());
        assert!(view.outbox().unwrap().is_empty());
        assert_eq!(view.disclosure_class(context).unwrap(), "none");
        drop(view);
        assert_eq!(round_rows(c, "disclosure_slots"), 0);
        assert_eq!(round_rows(c, "attempts"), 0);
        let kinds = event_kinds(&c.ledger);
        assert!(
            !kinds.iter().any(|k| k == "disclosure-reserved"),
            "{kinds:?}"
        );
        assert!(published_files(c).is_empty());
    };
    check_unreserved(&c);
    let status = read_only_inspection(&c);
    assert_eq!(status["phase"], "frozen", "{status}");
    assert_eq!(status["disclosure_class"], "none", "{status}");
    assert_eq!(status["outbox"], "none", "{status}");
    assert!(status["release"].is_null(), "{status}");
    check_unreserved(&c);

    restart_authority(&mut c);
    let released = finish_in_process(&c, [9; 32]);
    assert_eq!((released.weighted_sum, released.model), (36, 9));
    let kinds = event_kinds(&c.ledger);
    let count = |kind: &str| kinds.iter().filter(|k| *k == kind).count();
    assert_eq!(count("disclosure-reserved"), 1, "{kinds:?}");
    assert_eq!(count("round-released"), 1, "{kinds:?}");
    assert_eq!(count("release-published"), 1, "{kinds:?}");
    assert_eq!(round_rows(&c, "disclosure_slots"), 1);
    let path = fzkml_run::commit::publication_path(&c.publish, released.release_id);
    assert_eq!(published_files(&c), [path]);
    c.kill_all();
    let status = read_only_inspection(&c);
    assert_eq!(status["phase"], "released", "{status}");
    assert_eq!(status["outbox"], "published", "{status}");
    assert_eq!(status["disclosure_class"], "exposed-clean-sum", "{status}");
    assert_eq!(
        status["release"]["release_id"],
        hex(&released.release_id),
        "{status}"
    );
}

/// #204: the authority exits at K4, after the release commits and before the
/// publication file is written. With the authority down, `status` and `events` report
/// the pending outbox and publish nothing; the restarted authority publishes the same
/// release once.
#[cfg(feature = "fault-injection")]
#[test]
fn read_only_status_after_k4_crash_does_not_publish_and_restart_publishes_once() {
    let (_root, mut c) = cluster("k4-read-only");
    crash_authority_at(&mut c, "K4");
    let context = context_id(&c);
    let view = LedgerView::open(&c.ledger).unwrap();
    let round = view.round(context).unwrap().unwrap();
    assert_eq!(round.phase, "released");
    let released = round.result.unwrap();
    assert_eq!(view.outbox().unwrap()[0].state, "pending");
    drop(view);
    assert!(published_files(&c).is_empty());
    let status = read_only_inspection(&c);
    assert_eq!(status["phase"], "released", "{status}");
    assert_eq!(status["outbox"], "pending", "{status}");
    assert_eq!(
        status["release"]["release_id"],
        hex(&released.release_id),
        "{status}"
    );
    assert!(published_files(&c).is_empty());
    assert!(
        !event_kinds(&c.ledger)
            .iter()
            .any(|k| k == "release-published")
    );
    assert_eq!(
        LedgerView::open(&c.ledger).unwrap().outbox().unwrap()[0].state,
        "pending"
    );

    restart_authority(&mut c);
    // The restarted authority republishes before it listens.
    let path = fzkml_run::commit::publication_path(&c.publish, released.release_id);
    assert_eq!(published_files(&c), [path]);
    c.kill_all();
    let kinds = event_kinds(&c.ledger);
    let count = |kind: &str| kinds.iter().filter(|k| *k == kind).count();
    assert_eq!(count("disclosure-reserved"), 1, "{kinds:?}");
    assert_eq!(count("round-released"), 1, "{kinds:?}");
    assert_eq!(count("release-published"), 1, "{kinds:?}");
    let status = read_only_inspection(&c);
    assert_eq!(status["outbox"], "published", "{status}");
    assert_eq!(
        status["release"]["release_id"],
        hex(&released.release_id),
        "{status}"
    );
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
    c.kill("recipient-1");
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
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
    for i in 2..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 2..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    c.kill("recipient-1#restarted");
    assert_eq!(stored_packets(&store(&c, 1)), 3);
    c.kill("recipient-3");
    for suffix in ["", "-wal", "-shm"] {
        let mut path = store(&c, 1).into_os_string();
        path.push(suffix);
        let _ = std::fs::remove_file(PathBuf::from(path));
    }
    std::fs::copy(&old, store(&c, 1)).unwrap();
    respawn(&mut c, "recipient-1", &["--index", "1", "--durable"]);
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

/// `fzkml-run client-forget` for `index` on this cluster's run, on `sockets`.
fn forget_client(
    c: &Cluster,
    sockets: &Path,
    index: usize,
    env: &[(&str, &str)],
) -> (Option<i32>, serde_json::Value) {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_fzkml-run"))
        .arg("client-forget")
        .arg("--setup")
        .arg(&c.setup.0)
        .arg("--ledger")
        .arg(&c.ledger)
        .arg("--sockets")
        .arg(sockets)
        .args(["--index", &index.to_string()])
        .env_remove("FZKML_FAULT")
        .envs(env.iter().copied())
        .output()
        .unwrap();
    let value = serde_json::from_slice(&out.stdout).unwrap_or(serde_json::Value::Null);
    (out.status.code(), value)
}

/// Every file below `dir`, by relative path.
fn tree(dir: &Path) -> std::collections::BTreeMap<PathBuf, Vec<u8>> {
    let mut files = std::collections::BTreeMap::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(next) = pending.pop() {
        for entry in std::fs::read_dir(next).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                pending.push(path);
            } else {
                files.insert(
                    path.strip_prefix(dir).unwrap().into(),
                    std::fs::read(&path).unwrap(),
                );
            }
        }
    }
    files
}

/// #196, #259, DEC-9: after a release, `client-forget` deletes a client's sealed packets and
/// nothing else. An open round, a foreign or damaged cache and an unknown round are refused
/// with every file unchanged, and a client restarted on the forgotten round sends nothing.
#[test]
fn client_forget_after_release_deletes_only_that_cache_and_blocks_a_second_contribution() {
    let (root, mut c) = cluster("client-forget");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    let caches = c.sockets.join("client-retry");
    let full = tree(&caches);
    assert_eq!(full.len(), 12, "{:?}", full.keys());
    let sockets = c.sockets.clone();
    let refused = |c: &Cluster, sockets: &Path, index, code: &str| {
        let before = tree(&sockets.join("client-retry"));
        let (exit, out) = forget_client(c, sockets, index, &[]);
        assert_eq!((exit, out["code"].as_str()), (Some(3), Some(code)), "{out}");
        assert!(before == tree(&sockets.join("client-retry")), "{code}");
    };
    // The round is still open.
    refused(&c, &sockets, 1, "recipient-forget-not-terminal");
    refused(&c, &sockets, 4, "client-index");

    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (code, _) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{}", log(&c, "coordinator"));
    let round = c.setup.manifest().unwrap().context.id().unwrap();
    let ledger = |c: &Cluster| {
        let view = LedgerView::open(&c.ledger).unwrap();
        let events = view.events(Some(round)).unwrap().len();
        (events, view.observations(round).unwrap().len())
    };
    let recorded = ledger(&c);

    // Client 2's valid files under client 1's name, and a cut-off file, are not client 1's.
    let other = root.0.join("other-run");
    let foreign = other.join("client-retry/client-1");
    std::fs::create_dir_all(&foreign).unwrap();
    use std::os::unix::fs::PermissionsExt;
    for dir in [&other.join("client-retry"), &foreign] {
        std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    }
    let material = foreign.join("material.json");
    std::fs::copy(caches.join("client-2/material.json"), &material).unwrap();
    refused(&c, &other, 1, "private-file-read");
    let cut = &full[Path::new("client-1/material.json")];
    std::fs::write(&material, &cut[..cut.len() / 2]).unwrap();
    refused(&c, &other, 1, "private-file-read");

    // A stage of a client killed before the rename holds the packets too.
    let stage = caches.join(".retry-interrupted");
    std::fs::create_dir(&stage).unwrap();
    std::fs::copy(
        caches.join("client-1/material.json"),
        stage.join("material.json"),
    )
    .unwrap();
    let (exit, out) = forget_client(&c, &sockets, 1, &[]);
    assert_eq!(exit, Some(0), "{out}");
    assert_eq!(out["round"], hex(&round));
    assert_eq!(out["phase"], "released");
    assert_eq!(out["client"], 1);
    assert_eq!((&out["removed"], &out["left"]), (&5.into(), &0.into()));
    let mut expected = full.clone();
    expected.retain(|path, _| !path.starts_with("client-1"));
    assert!(tree(&caches) == expected, "another client's files changed");
    assert!(caches.join("client-1").is_dir());
    assert!(!stage.exists());

    // Again: nothing left to delete. A restarted client is refused before it proves.
    let (exit, out) = forget_client(&c, &sockets, 1, &[]);
    assert_eq!((exit, &out["removed"]), (Some(0), &0.into()), "{out}");
    c.client("client-1#again", 1, &[]).unwrap();
    let (exit, output) = c.wait("client-1#again", LIMIT).unwrap();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(
        client_code(&output).as_deref(),
        Some("private-file-metadata")
    );
    assert!(tree(&caches) == expected);
    assert_eq!(ledger(&c), recorded);

    // A setup whose round this ledger never held.
    let foreign_root = Root::new("client-forget-foreign");
    let stranger = Cluster::new(Path::new(env!("CARGO_BIN_EXE_fzkml-run")), &foreign_root.0);
    let mut stranger = stranger.unwrap();
    stranger.ledger = c.ledger.clone();
    refused(&stranger, &sockets, 2, "recipient-forget-unknown-round");
}

/// `client-forget` killed after the acknowledgments and before the material (`F2`): the
/// rerun can still prove the cache and finishes, here on a round that was cancelled.
#[cfg(feature = "fault-injection")]
#[test]
fn client_forget_resumes_after_a_crash_on_an_aborted_round() {
    let (_root, mut c) = cluster("client-forget-crash");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    c.client("client-1", 1, &[]).unwrap();
    assert_eq!(c.wait("client-1", LIMIT).unwrap().0, Some(0));
    c.operator("cancel").unwrap();
    let cache = c.sockets.join("client-retry/client-1");
    assert_eq!(tree(&cache).len(), 4);
    let sockets = c.sockets.clone();
    let (exit, _) = forget_client(&c, &sockets, 1, &[("FZKML_FAULT", "F2")]);
    assert_eq!(exit, Some(86));
    assert_eq!(
        tree(&cache).into_keys().collect::<Vec<_>>(),
        [PathBuf::from("material.json")]
    );
    let (exit, out) = forget_client(&c, &sockets, 1, &[]);
    assert_eq!(exit, Some(0), "{out}");
    assert_eq!(out["phase"], "aborted");
    assert_eq!((&out["removed"], &out["left"]), (&1.into(), &0.into()));
    assert!(tree(&cache).is_empty() && cache.is_dir());
}

/// `client-forget` on two rounds of the same client: each round's setup refuses the other
/// round's validly signed cache. Files it does not know stay. Of several calls at once
/// every file is counted once, and another client's cache is not touched.
#[test]
fn client_forget_refuses_another_round_keeps_unknown_files_and_runs_at_once() {
    use fzkml_run::roles::Setup;
    let (root, mut c) = cluster("client-forget-rounds");
    c.release_round(LIMIT).unwrap();
    c.kill_all();
    let (first, first_sockets) = (Setup(c.setup.0.clone()), c.sockets.clone());
    let second = root.0.join("setup-2");
    fzkml_run::roles::next_round(&first, &c.ledger, &second).unwrap();
    c.next_round(Setup(second.clone()), root.0.join("run-2"))
        .unwrap();
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    for i in 1..=2 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    c.operator("cancel").unwrap();
    c.kill_all();
    let sockets = c.sockets.clone();

    // Same client, same key, both rounds over: the signature names the other round.
    for (setup, wrong) in [(second, &first_sockets), (first.0, &sockets)] {
        c.setup = Setup(setup);
        let before = tree(&wrong.join("client-retry"));
        let (exit, out) = forget_client(&c, wrong, 1, &[]);
        assert_eq!(
            (exit, out["code"].as_str()),
            (Some(3), Some("private-file-read")),
            "{out}"
        );
        assert!(before == tree(&wrong.join("client-retry")));
    }
    c.setup = Setup(root.0.join("setup-2"));

    let caches = sockets.join("client-retry");
    let unknown = caches.join("client-1/notes.txt");
    std::fs::write(&unknown, b"operator's own").unwrap();
    let mut expected = tree(&caches);
    let known = expected.len();
    expected.retain(|path, _| !path.starts_with("client-1") || path.ends_with("notes.txt"));
    let answers: Vec<_> = std::thread::scope(|scope| {
        let calls: Vec<_> = (0..4)
            .map(|_| scope.spawn(|| forget_client(&c, &sockets, 1, &[])))
            .collect();
        calls.into_iter().map(|call| call.join().unwrap()).collect()
    });
    let mut removed = 0;
    for (exit, out) in &answers {
        // A call that saw the material just before another deleted it cannot prove it.
        if *exit != Some(0) {
            assert_eq!(out["code"], "private-file-read", "{out}");
            continue;
        }
        removed += usize::try_from(out["removed"].as_u64().unwrap()).unwrap();
        assert!(out["left"].as_u64().unwrap() >= 1, "{out}");
    }
    assert_eq!(removed, known - expected.len(), "{answers:?}");
    assert!(tree(&caches) == expected);
    let (exit, out) = forget_client(&c, &sockets, 1, &[]);
    assert_eq!(
        (exit, &out["removed"], &out["left"]),
        (Some(0), &0.into(), &1.into()),
        "{out}"
    );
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
    let status = c.operator("status").unwrap();
    assert_eq!(status["version"], "fzkml-run-status-v2");
    assert_eq!(status["phase"], "released");
    let result = status["release"].as_object().unwrap();
    assert_eq!(
        result.keys().map(String::as_str).collect::<Vec<_>>(),
        ["model", "release_id"]
    );
    let manifest = c.setup.manifest().unwrap();
    let round = manifest.context.id().unwrap();
    let ledger = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(ledger.schema().unwrap(), "fzkml-ledger-v4");
    let original = ledger.observations(round).unwrap();
    let release = ledger.release_for(round).unwrap().unwrap();
    assert_eq!(original.len(), 14);
    assert!(
        original
            .iter()
            .all(|row| row.release_id == release.release_id && row.status == "recorded")
    );
    assert_eq!(
        original
            .iter()
            .filter(|row| row.kind == "exposed-clean-sum")
            .count(),
        2
    );
    assert_eq!(result["release_id"], hex(&release.release_id));
    let path = fzkml_run::commit::publication_path(&c.publish, release.release_id);
    let publication: fzkml_core::aggregation::Publication =
        serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    assert_eq!(publication.version, "fzkml-release-publication-v2");
    assert_eq!(publication.release_id, hex(&release.release_id));
    let wrong = root.0.join("foreign.sqlite");
    drop(
        fzkml_core::aggregation::DurableRecipient::open(
            &wrong,
            1,
            SigningKey::generate(&mut rand::rngs::OsRng),
            fzkml_core::aggregation::RecipientEncryptionKey::generate(),
            &c.setup.parameters().unwrap(),
        )
        .unwrap(),
    );
    let before = store_bytes(&wrong);
    let (code, out) = forget(&c, &wrong, &[]);
    assert_eq!(code, Some(3), "{out}");
    assert_eq!(out["code"], "recipient-store-key");
    assert!(before == store_bytes(&wrong), "foreign store was changed");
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
    let (code, output) = forget(&c, &store, &[]);
    assert_eq!(code, Some(0));
    assert_eq!(output["removed"], 0);
    assert!(
        ledger.observations(round).unwrap() == original,
        "forget changed observer history"
    );
    assert_eq!(
        ledger.release_for(round).unwrap().unwrap().release_id,
        release.release_id
    );
    let after = store_bytes(&store);
    assert!(
        !secrets.iter().any(|s| on_disk(&after, s)),
        "forgotten sealed material remains on disk"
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

#[cfg(feature = "fault-injection")]
#[test]
fn legacy_k5_publication_writer() {
    let Ok(root) = std::env::var("FZKML_K5_FIXTURE") else {
        return;
    };
    let root = PathBuf::from(root);
    let ledger = LedgerView::open(Path::new(&std::env::var("FZKML_K5_LEDGER").unwrap())).unwrap();
    let row = ledger.outbox().unwrap().pop().unwrap();
    assert_eq!(row.state, "pending");
    std::fs::create_dir_all(&root).unwrap();
    fzkml_run::commit::write_atomic(
        &fzkml_run::commit::publication_path(&root, row.release_id),
        &row.payload,
    )
    .unwrap();
    fzkml_core::aggregation::fault_point("K5");
    panic!("legacy publication writer did not stop before marking the outbox");
}

#[cfg(feature = "fault-injection")]
#[test]
fn resumes_pending_legacy_k5_publication_without_recomputing() {
    use std::ffi::OsStr;
    use std::fs;

    let (_root, mut c) = cluster("legacy-k5");
    c.start_roles(&[1, 2, 3], &[("FZKML_FAULT", "K4")]).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        assert_eq!(c.wait(&format!("client-{i}"), LIMIT).unwrap().0, Some(0));
    }
    fs::write(c.sockets.join("release.go"), b"go").unwrap();
    assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86));
    c.kill("coordinator");

    let context = c.setup.manifest().unwrap().context.id().unwrap();
    let view = LedgerView::open(&c.ledger).unwrap();
    let round = view.round(context).unwrap().unwrap();
    assert_eq!(round.phase, "released");
    let released = round.result.unwrap();
    let original_records = view.releases().unwrap();
    let original_observations = view.observations(context).unwrap();
    let event_count = view.events(Some(context)).unwrap().len();
    assert_eq!(original_observations.len(), 14);
    assert_eq!(view.outbox().unwrap()[0].state, "pending");
    drop(view);

    // Reproduce the exact pre-DEC-9 format on the compatible ledger. The v2
    // single-observation database itself remains unsupported by the new writer.
    #[derive(serde::Serialize)]
    struct Legacy<'a> {
        certificate: &'a fzkml_core::aggregation::ReleaseCertificate,
        released: &'a fzkml_core::aggregation::Released,
    }
    let old_payload = serde_json::to_vec(&Legacy {
        certificate: &original_records[0].certificate,
        released: &released,
    })
    .unwrap();
    let db = rusqlite::Connection::open(&c.ledger).unwrap();
    db.execute(
        "UPDATE outbox SET payload=?1 WHERE release_id=?2 AND state='pending'",
        rusqlite::params![old_payload, released.release_id.as_slice()],
    )
    .unwrap();
    let attempt_count = || {
        db.query_row("SELECT count(*) FROM attempts", [], |row| {
            row.get::<_, u64>(0)
        })
        .unwrap()
    };
    let original_attempts = attempt_count();
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "legacy_k5_publication_writer"])
        .env("FZKML_K5_FIXTURE", &c.publish)
        .env("FZKML_K5_LEDGER", &c.ledger)
        .env("FZKML_FAULT", "K5")
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(86));
    let path = fzkml_run::commit::publication_path(&c.publish, released.release_id);
    assert!(
        fs::read(&path).unwrap() == old_payload,
        "legacy K5 file differs"
    );
    let resume = || {
        run_cli(&[
            OsStr::new("resume"),
            OsStr::new("--setup"),
            c.setup.0.as_os_str(),
            OsStr::new("--ledger"),
            c.ledger.as_os_str(),
            OsStr::new("--publish"),
            c.publish.as_os_str(),
        ])
    };
    fs::write(&path, b"unexpected").unwrap();
    let (exit, output) = resume();
    assert_eq!(exit, Some(3), "{output}");
    assert_eq!(
        client_code(&output).as_deref(),
        Some("publication-conflict")
    );
    assert!(fs::read(&path).unwrap() == b"unexpected");
    fs::write(&path, &old_payload).unwrap();

    for _ in 0..2 {
        let (exit, output) = resume();
        assert_eq!(exit, Some(0), "{output}");
        let status: serde_json::Value = serde_json::from_str(&output).unwrap();
        assert_eq!(status["release"]["release_id"], hex(&released.release_id));
        assert_eq!(status["outbox"], "published");
    }
    let public: fzkml_core::aggregation::Publication =
        serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    assert_eq!(
        public,
        fzkml_core::aggregation::Publication::of(&released).unwrap()
    );
    assert_eq!(fs::read_dir(&c.publish).unwrap().count(), 1);
    assert_eq!(attempt_count(), original_attempts);
    let reopened = LedgerView::open(&c.ledger).unwrap();
    assert!(
        reopened.releases().unwrap() == original_records,
        "recovery changed release"
    );
    assert!(
        reopened.observations(context).unwrap() == original_observations,
        "recovery changed observations"
    );
    let events = reopened.events(Some(context)).unwrap();
    assert_eq!(events.len(), event_count + 1);
    assert_eq!(events.last().unwrap().kind, "release-published");
    reopened.verify_events().unwrap();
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

/// The `code` strings of specs/rejection-codes-v1.json (OS-03 (#243)).
fn registry_codes() -> std::collections::BTreeSet<String> {
    let registry: serde_json::Value =
        serde_json::from_str(include_str!("../../../specs/rejection-codes-v1.json")).unwrap();
    registry["codes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|entry| entry["code"].as_str().unwrap().to_string())
        .collect()
}

/// Observed codes that are `unknown-code` or absent from `registry`.
fn unregistered<'a>(
    registry: &std::collections::BTreeSet<String>,
    observed: &'a std::collections::BTreeSet<String>,
) -> Vec<&'a str> {
    observed
        .iter()
        .filter(|code| *code == "unknown-code" || !registry.contains(*code))
        .map(String::as_str)
        .collect()
}

/// Every `code` field of every role log in this cluster.
fn logged_codes(cluster: &Cluster) -> Vec<String> {
    let mut codes = Vec::new();
    for entry in std::fs::read_dir(cluster.sockets.join("logs")).unwrap() {
        let text = std::fs::read_to_string(entry.unwrap().path()).unwrap_or_default();
        let lines = text
            .lines()
            .filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok());
        for line in lines {
            if let Some(code) = line["code"].as_str() {
                codes.push(code.to_string());
            }
        }
    }
    codes
}

#[test]
fn registry_membership_flags_unregistered_and_unknown_codes() {
    let registry = registry_codes();
    assert!(registry.len() > 100, "{}", registry.len());
    let observed = ["revoked-credential", "oversized-frame"]
        .map(String::from)
        .into();
    assert!(unregistered(&registry, &observed).is_empty());
    // Negative control: a fake code and `unknown-code` (which the registry lists, as the
    // receive-side fallback) are both reported.
    let observed = [
        "revoked-credential",
        "not-a-registered-code",
        "unknown-code",
    ]
    .map(String::from)
    .into();
    assert_eq!(
        unregistered(&registry, &observed),
        ["not-a-registered-code", "unknown-code"]
    );
}

/// Refusals from real role processes (exit-3 JSON, wire rejections, log `code` fields and
/// operator status) only carry codes listed in the rejection registry.
#[test]
fn refusal_codes_emitted_by_role_processes_are_registered() {
    let (_root, mut c) = cluster("codes");
    let mut observed = std::collections::BTreeSet::new();
    let manifest = c.setup.manifest().unwrap();
    // Before start: revoke client 1's credential and re-issue client 2's for later rounds.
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
    let old = c.setup.credential(2).unwrap();
    let round = manifest.context.round;
    let later = Credential::issue(
        &c.setup.key("issuer").unwrap(),
        old.serial,
        old.entity,
        old.public_key,
        round + 1,
        round + 2,
    )
    .unwrap();
    std::fs::write(
        c.setup.0.join("credentials/client-2.json"),
        serde_json::to_vec(&later).unwrap(),
    )
    .unwrap();
    c.start_roles(&[1, 2, 3], &[]).unwrap();

    // Wire refusals to an in-process peer (client 3, whose credential is untouched).
    let mut wire = |code: &str| observed.insert(code.to_string());
    let stranger = SigningKey::generate(&mut rand::rngs::OsRng);
    let wrong = Hello::new(&manifest, "coordinator", "hello", &stranger).unwrap();
    wire(
        Connection::open(&c.sockets, "authority", &wrong, None)
            .err()
            .unwrap()
            .0,
    );
    let mut stream = UnixStream::connect(socket_path(&c.sockets, "authority")).unwrap();
    fzkml_run::transport::write_frame(&mut stream, &Message::Freeze).unwrap();
    let Some(Message::Rejected { code }) = read_frame(&mut stream).unwrap() else {
        panic!("expected rejection");
    };
    wire(&code);
    let mut stream = UnixStream::connect(socket_path(&c.sockets, "recipient-1")).unwrap();
    let length = u32::try_from(MAX_FRAME + 1).unwrap();
    stream.write_all(&length.to_be_bytes()).unwrap();
    let Some(Message::Rejected { code }) = read_frame(&mut stream).unwrap() else {
        panic!("expected rejection");
    };
    wire(&code);
    let mut peer = Peer::new(&c, 3);
    let mut to_coordinator = peer.open(&c, "coordinator").unwrap();
    wire(to_coordinator.call(&peer.packet(0)).unwrap_err().0);
    let mut to_two = peer.open(&c, "recipient-2").unwrap();
    wire(to_two.call(&peer.packet(0)).unwrap_err().0);
    let misaddressed = Message::Packet {
        contribution: peer.contribution.clone(),
        frame: hex(peer.misaddressed.as_bytes()),
    };
    let mut to_one = peer.open(&c, "recipient-1").unwrap();
    wire(to_one.call(&misaddressed).unwrap_err().0);
    let credential = c.setup.credential(3).unwrap();
    let issuer = c.setup.key("issuer").unwrap();
    let issue = |role: &str, run: [u8; 32], from: u64, seconds: u64| {
        Enrollment::issue(&issuer, role, credential.public_key, run, from, seconds).unwrap()
    };
    for enrollment in [
        issue("client", manifest.session, now() - 7200, 60),
        issue("client", [9; 32], now() - 60, 3600),
        issue("recipient", manifest.session, now() - 60, 3600),
    ] {
        peer.enrollment = enrollment;
        wire(peer.open(&c, "coordinator").err().unwrap().0);
    }

    // Exit-3 refusals of client processes.
    for (name, index) in [("client-1", 1), ("client-2", 2)] {
        c.client(name, index, &[]).unwrap();
        let (code, out) = c.wait(name, LIMIT).unwrap();
        assert_eq!(code, Some(3), "{name}: {out}");
        observed.insert(client_code(&out).unwrap_or_else(|| panic!("{name}: {out}")));
    }
    let status = c.operator("status").unwrap();
    for submission in status["submissions"].as_array().unwrap() {
        if let Some(code) = submission["code"].as_str() {
            observed.insert(code.to_string());
        }
    }

    // Exit-3 refusals of recipient processes started with keys the context does not bind.
    let replace = |path: PathBuf, save: &dyn Fn(&Path)| {
        std::fs::remove_file(&path).unwrap();
        save(&path);
    };
    replace(c.setup.0.join("keys/recipient-1.key"), &|path| {
        let (_, file) = fzkml_run::keys::generate("recipient-1", None, 1).unwrap();
        file.save(path).unwrap();
    });
    replace(c.setup.0.join("keys/recipient-2-encryption.key"), &|path| {
        let (_, file) = fzkml_run::keys::generate_encryption("recipient-2", None, 1).unwrap();
        file.save(path).unwrap();
    });
    for (role, index) in [("recipient-1", "1"), ("recipient-2", "2")] {
        c.kill(role);
        let _ = std::fs::remove_file(socket_path(&c.sockets, role));
        let name = format!("{role}#rekeyed");
        c.spawn(&name, &["--index", index], &[]).unwrap();
        let (code, out) = c.wait(&name, LIMIT).unwrap();
        assert_eq!(code, Some(3), "{name}: {out}");
        observed.insert(client_code(&out).unwrap_or_else(|| panic!("{name}: {out}")));
    }
    observed.extend(logged_codes(&c));

    let registry = registry_codes();
    assert_eq!(
        unregistered(&registry, &observed),
        Vec::<&str>::new(),
        "{observed:?}"
    );
    for expected in [
        "unknown-role-key",
        "hello-required",
        "oversized-frame",
        "packet-frame-at-coordinator",
        "private-payload-routing",
        "sealed-packet-authentication",
        "enrollment-expired",
        "enrollment-out-of-scope",
        "revoked-credential",
        "credential-expired",
        "recipient-encryption-key",
    ] {
        assert!(observed.contains(expected), "{expected}: {observed:?}");
    }
}

/// `transport::intern` keeps every registered code, as static text.
#[test]
fn intern_maps_registered_codes_to_a_static_copy_of_themselves() {
    let registry = registry_codes();
    assert!(registry.contains("revoked-credential"));
    for code in registry.iter().map(String::as_str) {
        // A heap copy, so a returned pointer equal to the input's would be a borrow, not
        // the static text.
        let received = String::from(code);
        let interned = fzkml_run::transport::intern(&received);
        assert_eq!(interned, code);
        assert_ne!(interned.as_ptr(), received.as_ptr(), "{code}");
        assert_eq!(
            interned.as_ptr(),
            fzkml_run::transport::intern(&String::from(code)).as_ptr(),
            "{code}: not the same static on a second call"
        );
    }
}

#[test]
fn intern_maps_unregistered_text_to_unknown_code() {
    let code = "revoked-credential";
    let probes = [
        "not-a-registered-code".to_string(),
        String::new(),
        "a".repeat(64),
        format!("{code}-{}", "x".repeat(100)),
        code.to_uppercase(),
        ["R", &code[1..]].concat(),
        // A strict prefix and a strict extension of a registered code.
        code[..code.len() - 4].to_string(),
        format!("{code}-x"),
        // Quotes, whitespace and JSON syntax around a registered code.
        format!("{code}\""),
        format!("\"{code}\""),
        format!(" {code}"),
        format!("{code}\n"),
        format!("code\": \"{code}"),
        // Quoted strings of the Rust sources and of the registry file that are not codes:
        // a key kind, a role, an operation, an abort reason and a registry scope (#243).
        "role-signing".to_string(),
        "authority".to_string(),
        "resume".to_string(),
        "operator-cancel".to_string(),
        "run-storage".to_string(),
    ];
    for probe in &probes {
        assert_eq!(
            fzkml_run::transport::intern(probe),
            "unknown-code",
            "{probe:?}"
        );
    }
}

// ---- #49 and #259: one logical release under redelivery, races and substitution ----

/// Clients accepted and the coordinator process waiting for its trigger.
#[cfg(feature = "fault-injection")]
fn admitted(c: &mut Cluster, authority_env: &[(&str, &str)]) {
    c.start_roles(&[1, 2, 3], authority_env).unwrap();
    for i in 1..=3 {
        c.client(&format!("client-{i}"), i, &[]).unwrap();
    }
    for i in 1..=3 {
        let (code, out) = c.wait(&format!("client-{i}"), LIMIT).unwrap();
        assert_eq!(code, Some(0), "{out}");
    }
}

/// One ledger release, one release event, one publication event and one published file.
#[cfg(feature = "fault-injection")]
fn one_release(c: &Cluster, released: &Released) -> ReleaseSnapshot {
    let s = ReleaseSnapshot::take(c);
    assert_eq!(s.round.phase, "released");
    assert_eq!(s.round.result.as_ref(), Some(released));
    let view = LedgerView::open(&c.ledger).unwrap();
    assert_eq!(view.current_head().unwrap(), released.child);
    assert_eq!(s.releases.len(), 1);
    assert_eq!(s.releases[0].release_id, released.release_id);
    assert_eq!(s.count("disclosure-reserved"), 1);
    assert_eq!(s.count("round-released"), 1);
    assert_eq!(s.count("release-published"), 1);
    assert_eq!(
        s.outbox,
        [("published".to_string(), released.release_id.to_vec())]
    );
    assert_eq!(s.published.len(), 1, "{:?}", s.published);
    s
}

/// #49 criterion 1 at the two crash points around the release that
/// `duplicate_finish_releases_once` leaves out. `K3`: the clean sum was observed, the
/// release transaction did not commit. `K6`: the release is committed and published, and
/// the coordinator never got its answer. The coordinator process redelivers its Finish to
/// the restarted authority; both cases end in one release under the reserved release id.
#[cfg(feature = "fault-injection")]
#[test]
fn finish_redelivered_after_k3_and_k6_crash_releases_once() {
    for fault in ["K3", "K6"] {
        let (_root, mut c) = cluster(&format!("redeliver-{fault}"));
        admitted(&mut c, &[("FZKML_FAULT", fault)]);
        std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
        assert_eq!(c.wait("authority", LIMIT).unwrap().0, Some(86), "{fault}");
        let crashed = ReleaseSnapshot::take(&c);
        let reserved = crashed.round.permit.clone().unwrap().release_id;
        let committed = usize::from(fault == "K6");
        assert_eq!(
            crashed.round.phase,
            ["observing", "released"][committed],
            "{fault}"
        );
        assert_eq!(crashed.releases.len(), committed, "{fault}");
        assert_eq!(crashed.count("round-released"), committed, "{fault}");
        assert_eq!(crashed.count("release-published"), committed, "{fault}");
        assert_eq!(crashed.published.len(), committed, "{fault}");

        c.spawn("authority#restarted", &[], &[]).unwrap();
        let (code, out) = c.wait("coordinator", LIMIT).unwrap();
        assert_eq!(code, Some(0), "{fault}: {out}\n{}", log(&c, "coordinator"));
        assert!(!log_events(&c, "coordinator", "authority-reconnect").is_empty());
        let released = c.released().unwrap();
        assert_eq!(released.release_id, reserved, "{fault}");
        let settled = one_release(&c, &released);
        if fault == "K6" {
            assert_eq!(settled.published, crashed.published, "file rewritten");
            assert_eq!(settled.events, crashed.events);
            assert_eq!(settled.releases, crashed.releases);
        }
        let outcomes: Vec<String> = attempt_rows(&c.ledger).into_iter().map(|r| r.1).collect();
        let expected: &[&str] = if fault == "K6" {
            &["redelivered", "released", "reserved"]
        } else {
            &["released", "reserved"]
        };
        assert_eq!(outcomes, expected, "{fault}");
    }
}

/// #49: five coordinators race one round. Four hold their own connections and attempt ids
/// and collect their own shares; the fifth is the coordinator process. All get the same
/// release, and the ledger, the events and the publication directory hold it once.
#[cfg(feature = "fault-injection")]
#[test]
fn concurrent_coordinators_get_one_release() {
    let (_root, mut c) = cluster("coordinator-race");
    admitted(&mut c, &[]);
    let gate = std::sync::Barrier::new(5);
    let shared = &c;
    let results: Vec<Released> = std::thread::scope(|scope| {
        let racers: Vec<_> = (0..4u8)
            .map(|i| {
                let gate = &gate;
                scope.spawn(move || {
                    gate.wait();
                    finish_in_process(shared, [0xa0 + i; 32])
                })
            })
            .collect();
        gate.wait();
        std::fs::write(shared.sockets.join("release.go"), b"go").unwrap();
        racers.into_iter().map(|r| r.join().unwrap()).collect()
    });
    let (code, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(code, Some(0), "{out}\n{}", log(&c, "coordinator"));
    let released = c.released().unwrap();
    assert!(results.iter().all(|r| *r == released));
    one_release(&c, &released);
    let attempts = attempt_rows(&c.ledger);
    let count = |outcome: &str| attempts.iter().filter(|(_, o)| o == outcome).count();
    assert_eq!(
        (count("reserved"), count("released"), count("redelivered")),
        (5, 1, 4)
    );
}

/// #49: a Finish and an operator cancel race for one reserved round. Exactly one terminal
/// decision holds, the loser is refused, and an authority restart does not change it.
#[cfg(feature = "fault-injection")]
#[test]
fn finish_and_cancel_race_leaves_one_decision() {
    let (_root, mut c) = cluster("finish-cancel");
    admitted(&mut c, &[]);
    let (mut authority, permit, shares) = reserved_with_shares(&c);
    let finish = Message::Finish {
        permit: permit.clone(),
        shares,
        attempt: [7; 32],
    };
    let gate = std::sync::Barrier::new(2);
    let (finished, cancelled) = std::thread::scope(|scope| {
        let finisher = scope.spawn(|| {
            gate.wait();
            authority.call(&finish)
        });
        gate.wait();
        let cancelled = c.operator("cancel");
        (finisher.join().unwrap(), cancelled)
    });
    let code = |r: &fzkml_run::Result<serde_json::Value>| r.as_ref().err().map(|e| e.0);
    let released = finished.is_ok();
    if released {
        assert_eq!(code(&cancelled), Some("immutable-release-decision"));
    } else {
        assert_eq!(cancelled.as_ref().unwrap()["phase"], "aborted");
        assert!(
            matches!(
                code(&finished),
                Some("immutable-abort-decision" | "unreserved-or-aborted-observation")
            ),
            "{finished:?}"
        );
    }
    restart_authority(&mut c);
    let s = ReleaseSnapshot::take(&c);
    assert_eq!(
        s.round.phase,
        ["aborted", "released"][usize::from(released)]
    );
    assert_eq!(s.releases.len(), usize::from(released));
    assert_eq!(s.count("round-released"), usize::from(released));
    assert_eq!(s.published.len(), usize::from(released));
    // The losing request stays refused after the restart.
    let hello = coordinator_hello(&c);
    let mut again = Connection::open(&c.sockets, "authority", &hello, None).unwrap();
    assert_eq!(again.call(&finish).is_ok(), released);
    assert_eq!(c.operator("cancel").is_ok(), !released);
    assert_eq!(ReleaseSnapshot::take(&c).releases.len(), s.releases.len());
}

#[cfg(feature = "fault-injection")]
fn coordinator_hello(c: &Cluster) -> Hello {
    let key = c.setup.key("coordinator").unwrap();
    Hello::new(&c.setup.manifest().unwrap(), "coordinator", "hello", &key).unwrap()
}
/// Freeze and reserve as the coordinator, then collect all three recipients' shares.
#[cfg(feature = "fault-injection")]
fn reserved_with_shares(c: &Cluster) -> (Connection, Permit, Vec<AggregateShare>) {
    let hello = coordinator_hello(c);
    let mut authority = Connection::open(&c.sockets, "authority", &hello, None).unwrap();
    let (root, accepted): ([u8; 32], Vec<Contribution>) =
        serde_json::from_value(authority.call(&Message::Freeze).unwrap()).unwrap();
    let attempt = [6; 32];
    let permit: Permit =
        serde_json::from_value(authority.call(&Message::Reserve { root, attempt }).unwrap())
            .unwrap();
    let shares = (1..=3)
        .map(|i| {
            let role = format!("recipient-{i}");
            let mut recipient = Connection::open(&c.sockets, &role, &hello, None).unwrap();
            let request = Message::Aggregate {
                permit: permit.clone(),
                accepted: accepted.clone(),
            };
            serde_json::from_value(recipient.call(&request).unwrap()).unwrap()
        })
        .collect();
    (authority, permit, shares)
}

/// #49: a coordinator that sends too few, repeated, altered or re-signed shares, or
/// another permit, is refused with a registered code. The reservation stands, nothing is
/// released, and the honest shares still release once under the same id.
#[cfg(feature = "fault-injection")]
#[test]
fn substituted_shares_release_nothing_and_honest_shares_still_do() {
    use ed25519_dalek::Signer;
    let (_root, mut c) = cluster("substituted-shares");
    admitted(&mut c, &[]);
    let (mut authority, permit, shares) = reserved_with_shares(&c);
    let altered = |edit: &dyn Fn(&mut AggregateShare)| {
        let mut bad = shares.clone();
        edit(&mut bad[0]);
        bad
    };
    // Recipient 1 itself signs a wrong share: only the commitment check can refuse it.
    let resigned = altered(&|s| {
        s.share[0] ^= 1;
        let body = (
            s.context,
            s.accepted_root,
            s.release_id,
            s.recipient,
            &s.share,
            &s.blind,
        );
        let body = fzkml_core::aggregation::hash("aggregate-share-v1", &body).unwrap();
        let key = c.setup.key("recipient-1").unwrap();
        s.signature = key.sign(&body).to_bytes().to_vec();
    });
    let mut other_permit = permit.clone();
    other_permit.release_id[0] ^= 1;
    let cases: Vec<(&str, Permit, Vec<AggregateShare>)> = vec![
        ("one share", permit.clone(), shares[..1].to_vec()),
        ("no share", permit.clone(), vec![]),
        (
            "same share twice",
            permit.clone(),
            vec![shares[0].clone(), shares[0].clone()],
        ),
        (
            "altered share",
            permit.clone(),
            altered(&|s| s.share[0] ^= 1),
        ),
        (
            "altered blind",
            permit.clone(),
            altered(&|s| s.blind[0] ^= 1),
        ),
        (
            "other recipient",
            permit.clone(),
            altered(&|s| s.recipient = 2),
        ),
        (
            "other release",
            permit.clone(),
            altered(&|s| s.release_id[0] ^= 1),
        ),
        ("re-signed wrong share", permit.clone(), resigned),
        ("other permit", other_permit, shares.clone()),
    ];
    let registered = registry_codes();
    let mut seen = Vec::new();
    for (name, permit, shares) in cases {
        let refused = authority
            .call(&Message::Finish {
                permit,
                shares,
                attempt: [8; 32],
            })
            .unwrap_err();
        assert!(registered.contains(refused.0), "{name}: {}", refused.0);
        seen.push((name, refused.0));
        let s = ReleaseSnapshot::take(&c);
        assert_eq!(s.round.phase, "observing", "{name}");
        assert_eq!((s.releases.len(), s.published.len()), (0, 0), "{name}");
        assert_eq!(s.count("round-released"), 0, "{name}");
    }
    let expected = [
        ("one share", "unsupported-dropout-threshold"),
        ("no share", "unsupported-dropout-threshold"),
        ("same share twice", "duplicate-recipient"),
        ("altered share", "aggregate-conservation"),
        ("altered blind", "aggregate-conservation"),
        ("other recipient", "aggregate-conservation"),
        ("other release", "aggregate-share-scope"),
        ("re-signed wrong share", "aggregate-conservation"),
        ("other permit", "release-permit-scope"),
    ];
    assert_eq!(seen, expected);
    let released: Released = serde_json::from_value(
        authority
            .call(&Message::Finish {
                permit: permit.clone(),
                shares,
                attempt: [8; 32],
            })
            .unwrap(),
    )
    .unwrap();
    assert_eq!(released.release_id, permit.release_id);
    one_release(&c, &released);
}

/// Stop recipient `index` and answer in its place, as that recipient would with its own
/// key: every hello is accepted and every aggregate request gets `share`. Dropping the
/// result stops it.
#[cfg(feature = "fault-injection")]
struct BadRecipient {
    stop: std::sync::Arc<std::sync::atomic::AtomicBool>,
    thread: Option<std::thread::JoinHandle<usize>>,
}
#[cfg(feature = "fault-injection")]
impl BadRecipient {
    fn replace(c: &mut Cluster, index: usize, share: AggregateShare) -> Self {
        use std::sync::atomic::{AtomicBool, Ordering};
        let role = format!("recipient-{index}");
        c.kill(&role);
        let listener = fzkml_run::transport::bind(&c.sockets, &role).unwrap();
        listener.set_nonblocking(true).unwrap();
        let stop = std::sync::Arc::new(AtomicBool::new(false));
        let stopped = stop.clone();
        let thread = std::thread::spawn(move || {
            let mut served = 0;
            while !stopped.load(Ordering::SeqCst) {
                let Ok((mut stream, _)) = listener.accept() else {
                    std::thread::sleep(Duration::from_millis(10));
                    continue;
                };
                stream.set_nonblocking(false).unwrap();
                stream
                    .set_read_timeout(Some(Duration::from_secs(60)))
                    .unwrap();
                while let Ok(Some(message)) = read_frame(&mut stream) {
                    let value = match message {
                        Message::Aggregate { .. } => {
                            served += 1;
                            serde_json::to_value(&share).unwrap()
                        }
                        _ => serde_json::Value::Null,
                    };
                    if fzkml_run::transport::write_frame(&mut stream, &Message::Ok { value })
                        .is_err()
                    {
                        break;
                    }
                }
            }
            served
        });
        Self {
            stop,
            thread: Some(thread),
        }
    }
    /// Stop serving; returns how many shares were handed out.
    fn finish(mut self) -> usize {
        self.stop.store(true, std::sync::atomic::Ordering::SeqCst);
        self.thread.take().unwrap().join().unwrap()
    }
}
#[cfg(feature = "fault-injection")]
impl Drop for BadRecipient {
    fn drop(&mut self) {
        self.stop.store(true, std::sync::atomic::Ordering::SeqCst);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

/// `share` with one bit of the value changed, signed again by recipient 1's own key.
#[cfg(feature = "fault-injection")]
fn resigned_wrong_share(c: &Cluster, share: &AggregateShare) -> AggregateShare {
    use ed25519_dalek::Signer;
    let mut s = share.clone();
    s.share[0] ^= 1;
    let body = (
        s.context,
        s.accepted_root,
        s.release_id,
        s.recipient,
        &s.share,
        &s.blind,
    );
    let body = fzkml_core::aggregation::hash("aggregate-share-v1", &body).unwrap();
    let key = c.setup.key("recipient-1").unwrap();
    s.signature = key.sign(&body).to_bytes().to_vec();
    s
}

/// #455: the unmodified coordinator command drops a bad share from recipient 1, whatever
/// is wrong with it, logs the recipient and the registered code, and releases once from
/// recipients 2 and 3 with the expected aggregate.
#[cfg(feature = "fault-injection")]
fn coordinator_drops(
    name: &str,
    bad: impl Fn(&Cluster, &[AggregateShare]) -> AggregateShare,
    code: &str,
) {
    let (_root, mut c) = cluster(name);
    admitted(&mut c, &[]);
    // Reserving here is idempotent: the coordinator process gets the same permit.
    let (authority, permit, shares) = reserved_with_shares(&c);
    drop(authority);
    let bad = bad(&c, &shares);
    let hidden = [serde_json::to_string(&bad.share).unwrap(), hex(&bad.share)];
    let recipient = BadRecipient::replace(&mut c, 1, bad);
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (exit, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(
        recipient.finish(),
        1,
        "{name}: the bad share was never sent"
    );
    let text = log(&c, "coordinator");
    assert_eq!(exit, Some(0), "{name}: {out}\n{text}");
    let released = c.released().unwrap();
    assert_eq!(released.release_id, permit.release_id);
    assert_eq!(
        (released.weighted_sum, released.denominator, released.model),
        (36, 4, 9)
    );
    one_release(&c, &released);
    assert!(registry_codes().contains(code));
    let dropped = log_events(&c, "coordinator", "share-rejected-recipient-1");
    assert_eq!(dropped.len(), 1, "{text}");
    assert_eq!(dropped[0]["code"], code);
    for other in ["share-rejected-recipient-2", "share-rejected-recipient-3"] {
        assert!(log_events(&c, "coordinator", other).is_empty());
    }
    assert!(hidden.iter().all(|h| !text.contains(h)), "share in the log");
}

#[cfg(feature = "fault-injection")]
#[test]
fn coordinator_drops_signed_wrong_share_and_releases_once() {
    coordinator_drops(
        "bad-share-value",
        |c, shares| resigned_wrong_share(c, &shares[0]),
        "aggregate-conservation",
    );
}
#[cfg(feature = "fault-injection")]
#[test]
fn coordinator_drops_share_with_bad_signature() {
    coordinator_drops(
        "bad-share-signature",
        |_, shares| {
            let mut s = shares[0].clone();
            s.signature[0] ^= 1;
            s
        },
        "authentication-failed",
    );
}
/// Recipient 2's genuine share, sent by recipient 1, must not displace recipient 2's.
#[cfg(feature = "fault-injection")]
#[test]
fn coordinator_drops_another_recipients_share() {
    coordinator_drops(
        "bad-share-recipient",
        |_, shares| shares[1].clone(),
        "aggregate-share-scope",
    );
}
#[cfg(feature = "fault-injection")]
#[test]
fn coordinator_drops_share_for_another_release() {
    coordinator_drops(
        "bad-share-release",
        |_, shares| {
            let mut s = shares[0].clone();
            s.release_id[0] ^= 1;
            s
        },
        "aggregate-share-scope",
    );
}
#[cfg(feature = "fault-injection")]
#[test]
fn coordinator_drops_share_for_another_context() {
    coordinator_drops(
        "bad-share-context",
        |_, shares| {
            let mut s = shares[0].clone();
            s.context[0] ^= 1;
            s
        },
        "aggregate-share-scope",
    );
}

/// #455: a bad share uses up the unavailability budget of one. With another recipient
/// gone too, one valid share is left and nothing is released.
#[cfg(feature = "fault-injection")]
#[test]
fn bad_share_and_lost_recipient_release_nothing() {
    let (_root, mut c) = cluster("bad-share-and-loss");
    admitted(&mut c, &[]);
    let (authority, _, shares) = reserved_with_shares(&c);
    drop(authority);
    let bad = resigned_wrong_share(&c, &shares[0]);
    let recipient = BadRecipient::replace(&mut c, 1, bad);
    c.kill("recipient-3");
    std::fs::write(c.sockets.join("release.go"), b"go").unwrap();
    let (exit, out) = c.wait("coordinator", LIMIT).unwrap();
    assert_eq!(recipient.finish(), 1);
    assert_eq!(exit, Some(3), "{out}");
    assert_eq!(client_code(&out).as_deref(), Some("threshold-unavailable"));
    let s = ReleaseSnapshot::take(&c);
    assert_eq!(s.round.phase, "observing");
    assert_eq!((s.releases.len(), s.published.len()), (0, 0));
    assert_eq!(s.count("round-released"), 0);
}

/// #259 part 1: a client whose retry cache is gone proves a new, different contribution.
/// Once a recipient holds the first one, that new body is refused
/// (`recipient-equivocation`): it never becomes an accepted contribution, and an accepted
/// one is not replaced. Losing the cache costs the round's liveness, not its integrity.
#[cfg(feature = "fault-injection")]
#[test]
fn lost_retry_cache_never_yields_a_second_contribution() {
    let (_root, mut c) = cluster("retry-lost");
    c.start_roles(&[1, 2, 3], &[]).unwrap();
    let id = context_id(&c);
    let accepted = |c: &Cluster| {
        let view = LedgerView::open(&c.ledger).unwrap();
        view.accepted_contributions(id).unwrap()
    };
    // Client 1 stops after recipient 1 acknowledged; client 2 is accepted.
    c.spawn("client-1#c1", &["--index", "1"], &[("FZKML_FAULT", "C1")])
        .unwrap();
    assert_eq!(c.wait("client-1#c1", LIMIT).unwrap().0, Some(86));
    c.client("client-2", 2, &[]).unwrap();
    assert_eq!(c.wait("client-2", LIMIT).unwrap().0, Some(0));
    let before = accepted(&c);
    assert_eq!(before.len(), 1);
    let frames = |c: &Cluster| -> Vec<Vec<u8>> {
        (1..=3)
            .flat_map(|i| {
                rusqlite::Connection::open_with_flags(
                    store(c, i),
                    rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
                )
                .unwrap()
                .prepare("SELECT frame FROM packets ORDER BY serial")
                .unwrap()
                .query_map([], |r| r.get(0))
                .unwrap()
                .collect::<Result<Vec<_>, _>>()
                .unwrap()
            })
            .collect()
    };
    // A running recipient keeps its store locked: read it between two processes.
    for i in 1..=3 {
        c.kill(&format!("recipient-{i}"));
    }
    let held = frames(&c);
    for i in 1..=3 {
        let index = i.to_string();
        let args = ["--index", index.as_str(), "--durable"];
        respawn(&mut c, &format!("recipient-{i}"), &args);
    }
    assert_eq!(
        held.len(),
        4,
        "client 1 at recipient 1, client 2 at all three"
    );
    for index in [1, 2] {
        let cache = c.sockets.join(format!("client-retry/client-{index}"));
        let old = std::fs::read(cache.join("material.json")).unwrap();
        std::fs::remove_dir_all(&cache).unwrap();
        for run in ["lost", "again"] {
            let name = format!("client-{index}#{run}");
            c.client(&name, index, &[]).unwrap();
            let (code, out) = c.wait(&name, LIMIT).unwrap();
            assert_eq!(code, Some(3), "{name}: {out}");
            assert_eq!(client_code(&out).as_deref(), Some("recipient-equivocation"));
        }
        assert!(std::fs::read(cache.join("material.json")).unwrap() != old);
        assert!(accepted(&c) == before, "client {index} changed the ledger");
    }
    for i in 1..=3 {
        c.kill(&format!("recipient-{i}#restarted"));
    }
    assert!(frames(&c) == held, "a lost cache changed a recipient store");
}
