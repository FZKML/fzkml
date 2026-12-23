//! Local transport (OS-11 (#199)): length-prefixed canonical JSON frames over Unix
//! sockets in a 0700 directory. Every connection starts with a signed `hello`.
//! Same-host sockets give no network confidentiality; no TLS, no multi-host.
use crate::api::{Hello, Manifest};
use crate::keys::Enrollment;
use crate::{Result, ensure};
use fzkml_core::ContractError;
use fzkml_core::aggregation::{AggregateShare, Availability, Contribution, Credential, Id, Permit};
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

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
                Err(e) if e.0 == "role-unavailable" || e.0 == "socket-directory" => last = e,
                Err(e) => return Err(e),
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        Err(last)
    }
    pub fn call(&mut self, message: &Message) -> Result<serde_json::Value> {
        write_frame(&mut self.stream, message)?;
        match read_frame(&mut self.stream)? {
            Some(Message::Ok { value }) => Ok(value),
            Some(Message::Rejected { code }) => Err(ContractError(intern(&code))),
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
    const SOURCES: [&str; 20] = [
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
        include_str!("../../fzkml-verifier/src/contribution.rs"),
        include_str!("../../fzkml-verifier/src/credential.rs"),
        include_str!("../../fzkml-verifier/src/envelope.rs"),
        include_str!("../../fzkml-verifier/src/keys.rs"),
        include_str!("../../fzkml-verifier/src/primitives.rs"),
        include_str!("../../fzkml-verifier/src/profile.rs"),
        include_str!("../../fzkml-verifier/src/proof.rs"),
        include_str!("../../fzkml-verifier/src/state.rs"),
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

/// Serve connections concurrently (one thread per connection; the state is locked per
/// frame, never across a socket read). `on_hello` decides whether a peer may talk;
/// `handle` answers each later frame. Returns once `stop` holds after a handled frame.
pub fn serve<S: Send>(
    listener: &UnixListener,
    manifest: &Manifest,
    state: &mut S,
    on_hello: impl Fn(&mut S, &Hello, Option<&Enrollment>, Option<&Credential>) -> Result<()> + Sync,
    handle: impl Fn(&mut S, &Hello, Option<&Enrollment>, Message) -> Result<serde_json::Value> + Sync,
    stop: impl Fn(&S) -> bool + Sync,
) -> Result<()> {
    use std::sync::Mutex;
    use std::sync::atomic::{AtomicBool, Ordering};
    listener
        .set_nonblocking(true)
        .map_err(|_| ContractError("socket-bind"))?;
    let state = Mutex::new(state);
    let stopped = AtomicBool::new(false);
    let lock = || {
        state
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    };
    let connection = |mut stream: UnixStream| {
        let timeout = Some(Duration::from_secs(120));
        let _ = stream.set_nonblocking(false);
        let _ = stream.set_read_timeout(timeout);
        let _ = stream.set_write_timeout(timeout);
        let first = match read_frame(&mut stream) {
            Ok(Some(Message::Hello {
                hello,
                enrollment,
                credential,
            })) => {
                let checked = hello.check(manifest).and_then(|_| {
                    on_hello(
                        &mut lock(),
                        &hello,
                        enrollment.as_ref(),
                        credential.as_ref(),
                    )
                });
                match checked {
                    Ok(()) => Some((hello, enrollment)),
                    Err(e) => {
                        crate::ops::log(state_role(), "hello-refused", Some(e.0), None);
                        let _ = write_frame(&mut stream, &Message::Rejected { code: e.0.into() });
                        None
                    }
                }
            }
            Ok(_) => {
                let _ = write_frame(
                    &mut stream,
                    &Message::Rejected {
                        code: "hello-required".into(),
                    },
                );
                None
            }
            Err(e) => {
                crate::ops::log(state_role(), "frame-refused", Some(e.0), None);
                let _ = write_frame(&mut stream, &Message::Rejected { code: e.0.into() });
                None
            }
        };
        let Some((hello, enrollment)) = first else {
            return;
        };
        if write_frame(
            &mut stream,
            &Message::Ok {
                value: serde_json::Value::Null,
            },
        )
        .is_err()
        {
            return;
        }
        loop {
            let message = match read_frame(&mut stream) {
                Ok(Some(m)) => m,
                Ok(None) => break,
                Err(e) => {
                    crate::ops::log(state_role(), "frame-refused", Some(e.0), None);
                    let _ = write_frame(&mut stream, &Message::Rejected { code: e.0.into() });
                    break;
                }
            };
            let (reply, done) = {
                let mut guard = lock();
                let kind = message.kind();
                // Every handled frame is logged with its refusal code, if any.
                let result = handle(&mut guard, &hello, enrollment.as_ref(), message);
                crate::ops::log(state_role(), kind, result.as_ref().err().map(|e| e.0), None);
                let reply = match result {
                    Ok(value) => Message::Ok { value },
                    Err(e) => Message::Rejected { code: e.0.into() },
                };
                (reply, stop(&guard))
            };
            let written = write_frame(&mut stream, &reply);
            crate::ops::record_metrics();
            if done {
                stopped.store(true, Ordering::SeqCst);
            }
            if written.is_err() || done {
                break;
            }
        }
    };
    std::thread::scope(|scope| {
        while !stopped.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    scope.spawn(|| connection(stream));
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(10));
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
