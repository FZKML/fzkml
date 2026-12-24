//! Local transport (OS-11 (#199)): length-prefixed canonical JSON frames over Unix
//! sockets in a 0700 directory. Every connection starts with a signed `hello`.
//! Same-host sockets give no network confidentiality; no TLS, no multi-host.
use crate::api::{Hello, Manifest};
use crate::keys::Enrollment;
use crate::load::{Bounds, Budget, CONNECTION_LIMIT, Gate, QUEUE_FULL, Reserved, overloaded};
use crate::{Result, ensure};
use fzkml_core::ContractError;
use fzkml_core::aggregation::{AggregateShare, Availability, Contribution, Credential, Id, Permit};
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

/// Matches the ledger record limit (`durable.rs`).
pub const MAX_FRAME: usize = 65_536;
pub static BYTES_SENT: AtomicU64 = AtomicU64::new(0);
pub static BYTES_RECEIVED: AtomicU64 = AtomicU64::new(0);

#[derive(Clone, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "kebab-case", deny_unknown_fields)]
pub enum Message {
    Hello {
        hello: Hello,
        enrollment: Option<Enrollment>,
        /// A client's credential, so a refused hello is recorded against its serial.
        credential: Option<Credential>,
    },
    /// Client -> coordinator.
    Submit {
        contribution: Contribution,
        acks: Vec<Availability>,
    },
    /// Client -> addressed recipient only. Never logged; refused by the coordinator.
    Packet {
        contribution: Contribution,
        frame: String,
    },
    /// Coordinator -> recipient, after the authority reserved the disclosure.
    Aggregate {
        permit: Permit,
        accepted: Vec<Contribution>,
    },
    /// Coordinator -> authority: the authority decides on a client's hello.
    CheckHello {
        hello: Hello,
        enrollment: Option<Enrollment>,
        credential: Option<Credential>,
    },
    Admit {
        contribution: Contribution,
        acks: Vec<Availability>,
        enrollment: Enrollment,
    },
    Freeze,
    Reserve {
        root: Id,
        attempt: Id,
    },
    Finish {
        permit: Permit,
        shares: Vec<AggregateShare>,
        attempt: Id,
    },
    Publish,
    Operator {
        hello: Hello,
        credential: Option<Credential>,
    },
    Ok {
        value: serde_json::Value,
    },
    Rejected {
        code: String,
    },
}
impl Message {
    pub fn kind(&self) -> &'static str {
        match self {
            Self::Hello { .. } => "hello",
            Self::Submit { .. } => "submit",
            Self::Packet { .. } => "packet",
            Self::Aggregate { .. } => "aggregate",
            Self::CheckHello { .. } => "check-hello",
            Self::Admit { .. } => "admit",
            Self::Freeze => "freeze",
            Self::Reserve { .. } => "reserve",
            Self::Finish { .. } => "finish",
            Self::Publish => "publish",
            Self::Operator { .. } => "operator",
            Self::Ok { .. } => "ok",
            Self::Rejected { .. } => "rejected",
        }
    }
}

pub fn write_frame(stream: &mut UnixStream, message: &Message) -> Result<()> {
    let bytes = serde_json::to_vec(message).map_err(|_| ContractError("frame-encoding"))?;
    ensure(bytes.len() <= MAX_FRAME, "oversized-frame")?;
    write_raw(stream, &bytes)
}
pub fn write_raw(stream: &mut UnixStream, bytes: &[u8]) -> Result<()> {
    let length = u32::try_from(bytes.len()).map_err(|_| ContractError("oversized-frame"))?;
    stream
        .write_all(&length.to_be_bytes())
        .and_then(|_| stream.write_all(bytes))
        .and_then(|_| stream.flush())
        .map_err(|_| ContractError("role-unavailable"))?;
    BYTES_SENT.fetch_add(4 + bytes.len() as u64, Ordering::Relaxed);
    Ok(())
}
/// `Ok(None)` on a clean end of stream.
pub fn read_frame(stream: &mut UnixStream) -> Result<Option<Message>> {
    let mut length = [0u8; 4];
    match stream.read_exact(&mut length) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(_) => return Err(ContractError("role-unavailable")),
    }
    let length = u32::from_be_bytes(length) as usize;
    ensure(length <= MAX_FRAME, "oversized-frame")?;
    let mut bytes = vec![0u8; length];
    stream
        .read_exact(&mut bytes)
        .map_err(|_| ContractError("role-unavailable"))?;
    BYTES_RECEIVED.fetch_add(4 + length as u64, Ordering::Relaxed);
    serde_json::from_slice(&bytes)
        .map(Some)
        .map_err(|_| ContractError("frame-encoding"))
}

/// The socket directory must be a real directory with mode 0700.
pub fn check_socket_dir(dir: &Path) -> Result<()> {
    let info = std::fs::symlink_metadata(dir).map_err(|_| ContractError("socket-directory"))?;
    ensure(
        info.is_dir() && !info.file_type().is_symlink(),
        "socket-directory",
    )?;
    use std::os::unix::fs::MetadataExt;
    ensure(info.mode() & 0o077 == 0, "socket-directory")
}
pub fn socket_path(dir: &Path, role: &str) -> PathBuf {
    dir.join(format!("{role}.sock"))
}

pub fn bind(dir: &Path, role: &str) -> Result<UnixListener> {
    check_socket_dir(dir)?;
    let path = socket_path(dir, role);
    let _ = std::fs::remove_file(&path);
    UnixListener::bind(&path).map_err(|_| ContractError("socket-bind"))
}

/// A client connection that has completed the hello exchange.
pub struct Connection {
    stream: UnixStream,
}
impl Connection {
    pub fn open(
        dir: &Path,
        role: &str,
        hello: &Hello,
        enrollment: Option<&Enrollment>,
    ) -> Result<Self> {
        Self::open_with(dir, role, hello, enrollment, None)
    }
    pub fn open_with(
        dir: &Path,
        role: &str,
        hello: &Hello,
        enrollment: Option<&Enrollment>,
        credential: Option<&Credential>,
    ) -> Result<Self> {
        check_socket_dir(dir)?;
        let stream = UnixStream::connect(socket_path(dir, role))
            .map_err(|_| ContractError("role-unavailable"))?;
        let timeout = Some(Duration::from_secs(120));
        stream
            .set_read_timeout(timeout)
            .and_then(|_| stream.set_write_timeout(timeout))
            .map_err(|_| ContractError("role-unavailable"))?;
        let mut connection = Self { stream };
        connection.call(&Message::Hello {
            hello: hello.clone(),
            enrollment: enrollment.cloned(),
            credential: credential.cloned(),
        })?;
        Ok(connection)
    }
    /// Open with retries (for a role that is restarting).
    pub fn open_retry(
        dir: &Path,
        role: &str,
        hello: &Hello,
        enrollment: Option<&Enrollment>,
        attempts: u32,
    ) -> Result<Self> {
        let mut last = ContractError("role-unavailable");
        for _ in 0..attempts {
            match Self::open(dir, role, hello, enrollment) {
                Ok(c) => return Ok(c),
                Err(e)
                    if e.0 == "role-unavailable"
                        || e.0 == "socket-directory"
                        || overloaded(e.0) =>
                {
                    last = e;
                }
                Err(e) => return Err(e),
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        Err(last)
    }
    pub fn call(&mut self, message: &Message) -> Result<serde_json::Value> {
        let written = write_frame(&mut self.stream, message);
        // A role that refuses a connection closes it without reading, so the write can
        // fail although the reason is there to be read.
        match (read_frame(&mut self.stream), written) {
            (Ok(Some(Message::Rejected { code })), _) => Err(ContractError(intern(&code))),
            (_, Err(e)) | (Err(e), _) => Err(e),
            (Ok(Some(Message::Ok { value })), Ok(())) => Ok(value),
            _ => Err(ContractError("role-unavailable")),
        }
    }
    pub fn stream(&mut self) -> &mut UnixStream {
        &mut self.stream
    }
}

/// Map a received code to the static code it names. Codes are a closed set: those in
/// the rejection registry and those emitted by the Rust sources; anything else is reported as
/// `unknown-code` (no allocation is leaked for peer-supplied text).
pub fn intern(code: &str) -> &'static str {
    const SOURCES: [&str; 12] = [
        include_str!("../../../specs/rejection-codes-v1.json"),
        include_str!("api.rs"),
        include_str!("keys.rs"),
        include_str!("ops.rs"),
        include_str!("roles.rs"),
        include_str!("transport.rs"),
        include_str!("../../fzkml-core/src/aggregation/mod.rs"),
        include_str!("../../fzkml-core/src/aggregation/crypto.rs"),
        include_str!("../../fzkml-core/src/aggregation/roles.rs"),
        include_str!("../../fzkml-core/src/aggregation/durable.rs"),
        include_str!("../../fzkml-core/src/aggregation/wire.rs"),
        include_str!("../../fzkml-core/src/aggregation/recipient_store.rs"),
    ];
    let valid = !code.is_empty()
        && code.len() <= 64
        && code
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
    if valid {
        let quoted = format!("\"{code}\"");
        for source in SOURCES {
            if let Some(i) = source.find(&quoted) {
                return &source[i + 1..i + 1 + code.len()];
            }
        }
    }
    "unknown-code"
}

/// How often a blocked read looks at its deadline and at whether the role stops.
const POLL: Duration = Duration::from_millis(100);

/// Why a role stopped reading a connection.
enum Closed {
    /// The peer closed it, or the role stops: nothing to answer.
    Quiet,
    Refused(ContractError),
}

/// What every connection of one role shares.
struct Shared<'a> {
    bounds: &'a Bounds,
    connections: Budget,
    clients: Budget,
    bytes: Budget,
    /// Set once the role stops; readers finish within `Bounds::drain` of it.
    stopped: std::sync::OnceLock<Instant>,
}
impl Shared<'_> {
    /// Read exactly `buffer`. Before its first byte (`waiting`), the end of the stream is
    /// quiet. The deadline is for the whole buffer: a peer that sends one byte at a time
    /// does not extend it.
    fn fill(
        &self,
        stream: &mut UnixStream,
        buffer: &mut [u8],
        mut waiting: bool,
        mut deadline: Instant,
    ) -> std::result::Result<Instant, Closed> {
        let unavailable = Closed::Refused(ContractError("role-unavailable"));
        let mut filled = 0;
        while filled < buffer.len() {
            let stop = self.stopped.get().map(|at| *at + self.bounds.drain);
            if stop.is_some_and(|stop| Instant::now() >= stop) {
                return Err(Closed::Quiet);
            }
            if Instant::now() >= deadline {
                return Err(unavailable);
            }
            match stream.read(&mut buffer[filled..]) {
                Ok(0) if waiting => return Err(Closed::Quiet),
                Ok(0) => return Err(unavailable),
                Ok(n) => {
                    if waiting {
                        waiting = false;
                        deadline = deadline.min(Instant::now() + self.bounds.frame);
                    }
                    filled += n;
                }
                Err(e)
                    if matches!(
                        e.kind(),
                        std::io::ErrorKind::WouldBlock
                            | std::io::ErrorKind::TimedOut
                            | std::io::ErrorKind::Interrupted
                    ) => {}
                Err(_) => return Err(unavailable),
            }
        }
        Ok(deadline)
    }
    /// Read one frame by `deadline`, and within `Bounds::frame` of its first byte. Its
    /// length is checked against `MAX_FRAME` and reserved within `limit` before anything
    /// is allocated or read; the reservation is held until the message was handled.
    fn read(
        &self,
        stream: &mut UnixStream,
        deadline: Instant,
        limit: usize,
    ) -> std::result::Result<(Message, Reserved<'_>), Closed> {
        let mut length = [0u8; 4];
        let deadline = self.fill(stream, &mut length, true, deadline)?;
        let length = u32::from_be_bytes(length) as usize;
        if length > MAX_FRAME {
            return Err(Closed::Refused(ContractError("oversized-frame")));
        }
        let reserved = self
            .bytes
            .reserve(length, limit)
            .ok_or(Closed::Refused(QUEUE_FULL))?;
        let mut bytes = vec![0u8; length];
        self.fill(stream, &mut bytes, false, deadline)?;
        BYTES_RECEIVED.fetch_add(4 + length as u64, Ordering::Relaxed);
        serde_json::from_slice(&bytes)
            .map(|message| (message, reserved))
            .map_err(|_| Closed::Refused(ContractError("frame-encoding")))
    }
}

/// Log a refused connection, hello or unread frame. All are counted in the metrics but
/// each code is logged at most once a second (`load::refused`).
fn log_refusal(event: &str, code: ContractError) {
    if crate::load::refused(code.0) {
        crate::ops::log(state_role(), event, Some(code.0), None);
        crate::ops::record_metrics();
    }
}
fn refuse(stream: &mut UnixStream, code: ContractError) {
    let _ = write_frame(
        stream,
        &Message::Rejected {
            code: code.0.into(),
        },
    );
}

/// Serve connections concurrently within `bounds` (one thread per connection; the state
/// is locked per frame, never across a socket read).
///
/// `on_hello` decides whether a peer may talk. `prepare` does the part of a frame that
/// needs no state, such as checking a proof, before the state is locked; `handle`
/// answers the frame with its result. Client frames wait for the state in one bounded
/// line (`load::Gate`); the coordinator and the operator are not refused for its length.
/// Returns once `stop` holds after a handled frame: no new connection is accepted, and
/// connected peers have `Bounds::drain` to finish.
#[allow(clippy::too_many_arguments)]
pub fn serve<S: Send, P>(
    listener: &UnixListener,
    manifest: &Manifest,
    bounds: &Bounds,
    state: &mut S,
    on_hello: impl Fn(&mut S, &Hello, Option<&Enrollment>, Option<&Credential>) -> Result<()> + Sync,
    prepare: impl Fn(&Hello, &Message) -> Result<P> + Sync,
    handle: impl Fn(&mut S, &Hello, Option<&Enrollment>, Message, P) -> Result<serde_json::Value> + Sync,
    stop: impl Fn(&S) -> bool + Sync,
) -> Result<()> {
    listener
        .set_nonblocking(true)
        .map_err(|_| ContractError("socket-bind"))?;
    let state = std::sync::Mutex::new(state);
    let line = Gate::new("state", 1);
    let shared = Shared {
        bounds,
        connections: Budget::new("connections"),
        clients: Budget::new("client_connections"),
        bytes: Budget::new("bytes"),
        stopped: std::sync::OnceLock::new(),
    };
    let turn = |peer: &Hello| {
        if peer.role == "client" {
            line.submission(peer.key, bounds)
        } else {
            line.control()
        }
    };
    let connection = |mut stream: UnixStream| {
        let opened = Instant::now();
        let _ = stream.set_read_timeout(Some(POLL));
        let _ = stream.set_write_timeout(Some(bounds.frame));
        let (hello, enrollment, _client) =
            match shared.read(&mut stream, opened + bounds.hello, bounds.bytes) {
                Ok((
                    Message::Hello {
                        hello,
                        enrollment,
                        credential,
                    },
                    _reserved,
                )) => {
                    let checked = hello.check(manifest).and_then(|_| {
                        let client = if hello.role == "client" {
                            let limit = bounds.client_connections;
                            let client = shared.clients.reserve(1, limit);
                            Some(client.ok_or(CONNECTION_LIMIT)?)
                        } else {
                            None
                        };
                        let _turn = turn(&hello)?;
                        on_hello(
                            &mut crate::load::locked(&state),
                            &hello,
                            enrollment.as_ref(),
                            credential.as_ref(),
                        )?;
                        Ok(client)
                    });
                    match checked {
                        Ok(client) => (hello, enrollment, client),
                        Err(e) => {
                            log_refusal("hello-refused", e);
                            return refuse(&mut stream, e);
                        }
                    }
                }
                Ok(_) | Err(Closed::Quiet) => {
                    return refuse(&mut stream, ContractError("hello-required"));
                }
                Err(Closed::Refused(code)) => {
                    log_refusal("frame-refused", code);
                    return refuse(&mut stream, code);
                }
            };
        let accepted = Message::Ok {
            value: serde_json::Value::Null,
        };
        if write_frame(&mut stream, &accepted).is_err() {
            return;
        }
        let limit = match hello.role.as_str() {
            "client" => bounds.bytes,
            _ => bounds.bytes + bounds.control_bytes,
        };
        loop {
            let deadline = (Instant::now() + bounds.idle).min(opened + bounds.lifetime);
            let (message, reserved) = match shared.read(&mut stream, deadline, limit) {
                Ok(read) => read,
                Err(Closed::Quiet) => break,
                Err(Closed::Refused(code)) => {
                    log_refusal("frame-refused", code);
                    refuse(&mut stream, code);
                    break;
                }
            };
            let kind = message.kind();
            // Refused before the state is locked: nothing of the frame is recorded.
            let ready = prepare(&hello, &message).and_then(|p| Ok((p, turn(&hello)?)));
            let (reply, done) = match ready {
                Err(e) => {
                    log_refusal(kind, e);
                    (Message::Rejected { code: e.0.into() }, false)
                }
                Ok((prepared, _turn)) => {
                    let mut guard = crate::load::locked(&state);
                    // Every handled frame is logged with its refusal code, if any.
                    let result = handle(&mut guard, &hello, enrollment.as_ref(), message, prepared);
                    crate::ops::log(state_role(), kind, result.as_ref().err().map(|e| e.0), None);
                    let reply = match result {
                        Ok(value) => Message::Ok { value },
                        Err(e) => Message::Rejected { code: e.0.into() },
                    };
                    (reply, stop(&guard))
                }
            };
            drop(reserved);
            let written = write_frame(&mut stream, &reply);
            crate::ops::record_metrics();
            if done {
                let _ = shared.stopped.set(Instant::now());
            }
            if written.is_err() || done {
                break;
            }
        }
    };
    std::thread::scope(|scope| {
        while shared.stopped.get().is_none() {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    let _ = stream.set_nonblocking(false);
                    match shared.connections.reserve(1, bounds.connections) {
                        Some(open) => {
                            let connection = &connection;
                            scope.spawn(move || {
                                let _open = open;
                                connection(stream);
                            });
                        }
                        None => {
                            // The reply fits an empty socket buffer, so a peer that does
                            // not read cannot hold up the next connection.
                            let _ = stream.set_write_timeout(Some(POLL));
                            log_refusal("connection-refused", CONNECTION_LIMIT);
                            refuse(&mut stream, CONNECTION_LIMIT);
                        }
                    }
                }
                Err(_) => std::thread::sleep(Duration::from_millis(10)),
            }
        }
    });
    Ok(())
}

fn state_role() -> &'static str {
    crate::ops::current_role()
}
