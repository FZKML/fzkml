use super::roles::{accepted_root, reconstruct, sign, validate_contribution, verify_signature};
use super::{
    AggregateShare, Availability, Context, Contribution, Id, PARENT_RANGE, Parameters, Permit,
    Result, State, Verifier, encoded, ensure, hash, hex,
};
use crate::{ContractError, round_even};
use ark_ed_on_bn254::Fr as Scalar;
use ark_ff::{BigInteger, PrimeField};
use ed25519_dalek::SigningKey;
use rusqlite::{
    Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior, params,
};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::{fs::OpenOptions, path::Path, time::Duration};

/// Ledger schema written by this code. A ledger without a schema row is v1 (pre-OS-12)
/// and is migrated on writable open; any other value fails closed.
///
/// v3 (OS-06, #194) keys observation rows by `(round, observer, kind)`. A ledger written
/// with the single-row `observations` table (v2, or a pre-OS-12 v1 file) is not migrated
/// in place: it is refused at open with `superseded-ledger-schema`.
///
/// v4 (#296) adds the `skips` table. A v3 binary would not refuse a ledger holding a skip:
/// its `abort` would rewrite the skipped round, so the schema changes with the first
/// binary that can write one. A v3 ledger is upgraded in place on writable open (the
/// table is added, no row is rewritten); the view reads v3 and v4. A v3 binary refuses a
/// v4 ledger with `unknown-ledger-schema`.
pub const LEDGER_SCHEMA: &str = "fzkml-ledger-v4";
/// The previous schema: same tables without `skips`.
const PRIOR_SCHEMA: &str = "fzkml-ledger-v3";
const LEGACY_SCHEMA: &str = "fzkml-ledger-v1";
/// Schemas this code recognizes but refuses (one observation row per round).
const SUPERSEDED_SCHEMAS: [&str; 1] = ["fzkml-ledger-v2"];
/// Release certificate format (OS-12). The field list is provisional until S02's rule 7.
pub const CERTIFICATE_VERSION: &str = "fzkml-release-certificate-v1";
/// No-release successor certificate format (OS-07 rule D, #195).
pub const SKIP_CERTIFICATE_VERSION: &str = "fzkml-skip-certificate-v1";
const ZERO: Id = [0; 32];

fn database<T>(result: rusqlite::Result<T>) -> Result<T> {
    result.map_err(|_| ContractError("durable-ledger-operation"))
}
pub(crate) fn parse<T: DeserializeOwned>(data: &[u8]) -> Result<T> {
    ensure(data.len() <= 65_536, "ledger-record-size")?;
    serde_json::from_slice(data).map_err(|_| ContractError("ledger-record-encoding"))
}
fn id_from(bytes: Vec<u8>) -> Result<Id> {
    bytes
        .try_into()
        .map_err(|_| ContractError("ledger-record-encoding"))
}

/// Exit the process at a named fault point when built with `fault-injection` and
/// `FZKML_FAULT` names that point. Without the feature this is a no-op.
pub fn fault_point(name: &str) {
    #[cfg(feature = "fault-injection")]
    if std::env::var("FZKML_FAULT").as_deref() == Ok(name) {
        std::process::exit(86);
    }
    #[cfg(not(feature = "fault-injection"))]
    let _ = name;
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Released {
    pub release_id: Id,
    pub context: Id,
    pub accepted_root: Id,
    pub weighted_sum: i64,
    pub denominator: u32,
    pub model: i64,
    pub parent: Id,
    pub child: State,
}
/// One observation row (`specs/privacy/release-identity-v1.md`, OS-06): what one declared
/// observer may have seen of one release. Rows are append-only; only `status` changes
/// (`recorded` -> `accounted`, by [`Ledger::mark_accounted`]).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    pub observer: String,
    pub kind: String,
    pub release_id: Id,
    /// Insertion order across the whole ledger (the accountant replay order).
    pub ordinal: u64,
    /// Compact JSON payload, as in the Python reference model (`release_identity.py`).
    pub value: String,
    pub status: String,
}

/// Identity-only replay export. No observation value is read by this projection.
pub struct ObservationMetadata {
    pub observer: String,
    pub kind: String,
    pub release_id: Id,
    pub ordinal: u64,
    pub status: String,
}

/// Declared observers with ledger rows (pilot-a1 trust model).
pub const OBSERVERS: [&str; 6] = [
    "authority",
    "coordinator",
    "public",
    "recipient-1",
    "recipient-2",
    "recipient-3",
];
/// Rows written in the reservation transaction, one per (observer, kind).
pub const RESERVATION_ROWS: [(&str, &str); 9] = [
    ("authority", "possibly-exposed-clean-sum"),
    ("coordinator", "possibly-exposed-clean-sum"),
    ("public", "reservation-metadata"),
    ("recipient-1", "permit-and-context"),
    ("recipient-1", "held-shares-and-aggregate-share"),
    ("recipient-2", "permit-and-context"),
    ("recipient-2", "held-shares-and-aggregate-share"),
    ("recipient-3", "permit-and-context"),
    ("recipient-3", "held-shares-and-aggregate-share"),
];
const CLEAN_SUM_OBSERVERS: [&str; 2] = ["authority", "coordinator"];
/// Abort reasons that depend on public events only (`abort-public-reason`). Any other
/// reason may depend on the clean sum and is recorded as `abort-private-reason`.
pub const PUBLIC_ABORT_REASONS: [&str; 4] = [
    "operator-cancel",
    "recipient-timeout",
    "credential-revoked",
    "authority-shutdown",
];
/// #57 class of every (observer, kind) pair the ledger may write. A pair not listed is
/// refused with `unclassified-observation`.
pub const OBSERVATION_CLASSES: [(&str, &str, &str); 17] = [
    (
        "authority",
        "possibly-exposed-clean-sum",
        "explicitly-unprotected",
    ),
    (
        "coordinator",
        "possibly-exposed-clean-sum",
        "explicitly-unprotected",
    ),
    ("public", "reservation-metadata", "post-processing"),
    ("recipient-1", "permit-and-context", "post-processing"),
    ("recipient-2", "permit-and-context", "post-processing"),
    ("recipient-3", "permit-and-context", "post-processing"),
    (
        "recipient-1",
        "held-shares-and-aggregate-share",
        "computationally-hidden",
    ),
    (
        "recipient-2",
        "held-shares-and-aggregate-share",
        "computationally-hidden",
    ),
    (
        "recipient-3",
        "held-shares-and-aggregate-share",
        "computationally-hidden",
    ),
    ("authority", "exposed-clean-sum", "explicitly-unprotected"),
    ("coordinator", "exposed-clean-sum", "explicitly-unprotected"),
    ("authority", "released-child-state", "post-processing"),
    ("coordinator", "released-child-state", "post-processing"),
    ("public", "released-child-state", "explicitly-unprotected"),
    ("public", "abort-public-reason", "post-processing"),
    ("public", "abort-private-reason", "explicitly-unprotected"),
    ("public", "no-release-successor", "post-processing"),
];
/// The #57 class of one (observer, kind) pair, or `unclassified-observation`.
pub fn observation_class(observer: &str, kind: &str) -> Result<&'static str> {
    OBSERVATION_CLASSES
        .iter()
        .find(|(o, k, _)| *o == observer && *k == kind)
        .map(|(_, _, class)| *class)
        .ok_or(ContractError("unclassified-observation"))
}
/// Insert one observation row inside the caller's transaction (`INSERT OR IGNORE`:
/// an existing `(round, observer, kind)` row is kept unchanged). Returns whether a
/// row was added.
pub(crate) fn record_observation(
    c: &Connection,
    round: Id,
    release: Id,
    observer: &str,
    kind: &str,
    value: &serde_json::Value,
) -> Result<bool> {
    observation_class(observer, kind)?;
    let ordinal: i64 =
        database(c.query_row("SELECT count(*) FROM observations", [], |r| r.get(0)))?;
    let value =
        serde_json::to_string(value).map_err(|_| ContractError("ledger-record-encoding"))?;
    Ok(database(c.execute(
        "INSERT OR IGNORE INTO observations(round,observer,kind,release,ordinal,value) VALUES (?1,?2,?3,?4,?5,?6)",
        params![
            round.as_slice(),
            observer,
            kind,
            release.as_slice(),
            ordinal,
            value.as_bytes()
        ],
    ))? == 1)
}
/// Refuse a ledger whose `observations` table has the pre-OS-06 single-row shape.
/// Reads only; run before any table is created.
fn check_observation_table(c: &Connection) -> Result<()> {
    let mut query = database(c.prepare("SELECT name FROM pragma_table_info('observations')"))?;
    let columns: Vec<String> = database(
        query
            .query_map([], |r| r.get(0))
            .and_then(|rows| rows.collect()),
    )?;
    ensure(
        columns.is_empty() || columns.iter().any(|c| c == "observer"),
        "superseded-ledger-schema",
    )
}

/// One hash-chained state-change event (`specs/run/run-event-v1.json`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub sequence: u64,
    pub kind: String,
    pub context: Id,
    pub subject: Id,
    pub previous: Id,
    pub hash: Id,
}
impl Event {
    fn digest(sequence: u64, kind: &str, context: Id, subject: Id, previous: Id) -> Result<Id> {
        hash(
            "run-event-v1",
            &(sequence, kind, context, subject, previous),
        )
    }
    pub fn verify(&self) -> Result<()> {
        ensure(
            self.hash
                == Self::digest(
                    self.sequence,
                    &self.kind,
                    self.context,
                    self.subject,
                    self.previous,
                )?,
            "event-chain-broken",
        )
    }
}
/// Verify a complete chain from its first event; returns the head hash.
pub fn verify_event_chain(events: &[Event]) -> Result<Id> {
    let mut previous = ZERO;
    for (i, event) in events.iter().enumerate() {
        event.verify()?;
        ensure(
            event.sequence == i as u64 + 1 && event.previous == previous,
            "event-chain-broken",
        )?;
        previous = event.hash;
    }
    Ok(previous)
}

/// Run-level values bound into the release certificate (registered with the run).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReleaseBinding {
    pub profile: String,
    pub relation_id: Id,
    pub key_epoch: u32,
    pub run_id: Id,
}
impl ReleaseBinding {
    /// A round opened without a run manifest: relation and epoch are the context's own.
    fn unregistered(context: &Context) -> Self {
        Self {
            profile: "unregistered".into(),
            relation_id: context.relation_id,
            key_epoch: context.key_epoch,
            run_id: ZERO,
        }
    }
}

/// Signed authority hand-over (OS-17): old key and new key both sign the body.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RotationRecord {
    pub version: u32,
    pub sequence: u64,
    pub old: [u8; 32],
    pub new: [u8; 32],
    pub issuer: [u8; 32],
    pub genesis: Id,
    pub previous: Id,
    pub old_signature: Vec<u8>,
    pub new_signature: Vec<u8>,
}
impl RotationRecord {
    fn body(&self) -> Result<Id> {
        hash(
            "authority-rotation-v1",
            &(
                self.version,
                self.sequence,
                self.old,
                self.new,
                self.issuer,
                self.genesis,
                self.previous,
            ),
        )
    }
    pub fn id(&self) -> Result<Id> {
        hash("authority-rotation-id-v1", self)
    }
    pub fn verify(&self) -> Result<()> {
        ensure(
            self.version == 1 && self.old != self.new,
            "rotation-record-scope",
        )?;
        verify_signature(self.old, self.body()?, &self.old_signature)?;
        verify_signature(self.new, self.body()?, &self.new_signature)
    }
}
/// Follow hand-over records from a trusted anchor; returns the current authority key.
pub fn verify_authority_chain(anchor: [u8; 32], chain: &[RotationRecord]) -> Result<[u8; 32]> {
    let mut current = anchor;
    let mut previous = ZERO;
    for (i, record) in chain.iter().enumerate() {
        record.verify()?;
        ensure(
            record.sequence == i as u64 + 1 && record.old == current && record.previous == previous,
            "authority-rotation-chain",
        )?;
        current = record.new;
        previous = record.id()?;
    }
    Ok(current)
}

/// Authority-signed release certificate (the only release signature, OS-12).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReleaseCertificate {
    pub version: String,
    pub profile: String,
    pub relation_id: Id,
    pub proof_key: Id,
    pub key_epoch: u32,
    pub run_id: Id,
    pub context: Id,
    pub session: Id,
    pub round: u32,
    pub parent: Id,
    pub child: Id,
    pub accepted_root: Id,
    pub release_id: Id,
    pub weighted_sum: i64,
    pub denominator: u32,
    pub model: i64,
    pub observation: String,
    pub observer_ledger_root: Id,
    /// Required in the encoding: an absent field is refused, `null` means first release.
    #[serde(deserialize_with = "Option::deserialize")]
    pub predecessor: Option<Id>,
    pub writer_epoch: u64,
    pub rotations: Vec<Id>,
    pub authority: [u8; 32],
    pub signature: Vec<u8>,
}
impl ReleaseCertificate {
    fn body(&self) -> Result<Id> {
        let mut unsigned = self.clone();
        unsigned.signature = vec![];
        hash("release-certificate-v1", &unsigned)
    }
    pub fn id(&self) -> Result<Id> {
        self.body()
    }
    /// Signature and internal consistency; `authority` must already be trusted.
    pub fn verify(&self, authority: [u8; 32]) -> Result<()> {
        ensure(
            self.version == CERTIFICATE_VERSION
                && self.authority == authority
                && self.release_id == hash("one-release-v1", &(self.context, self.accepted_root))?,
            "release-certificate-scope",
        )?;
        verify_signature(authority, self.body()?, &self.signature)
    }
    /// Check that the certificate describes exactly this release under this context.
    pub fn matches(&self, context: &Context, released: &Released) -> Result<()> {
        ensure(
            self.context == context.id()?
                && self.session == context.session
                && self.round == context.round
                && self.proof_key == context.proof_key
                && self.relation_id == context.relation_id
                && self.key_epoch == context.key_epoch
                && self.parent == context.parent.id()?
                && released.context == self.context
                && released.parent == self.parent
                && released.release_id == self.release_id
                && released.accepted_root == self.accepted_root
                && released.weighted_sum == self.weighted_sum
                && released.denominator == self.denominator
                && released.model == self.model
                && released.child.id()? == self.child,
            "release-certificate-mismatch",
        )
    }
}

/// Authority-signed no-release successor certificate (OS-07 rule D, #195;
/// `specs/privacy/aborted-reservation-v1.md`). It records that the round `context`,
/// aborted after it reserved `release_id`, released nothing, and that the ledger head
/// moved from `parent` to `child`: the same state with `sequence + 1`. It joins the
/// ledger's single certificate chain through `predecessor`, so the next release names
/// it, and it carries no sum, model or share. The next round names `release_id` as both
/// `parent_release` and `supersedes`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SkipCertificate {
    pub version: String,
    pub relation_id: Id,
    pub proof_key: Id,
    pub key_epoch: u32,
    pub context: Id,
    pub session: Id,
    pub round: u32,
    pub parent: Id,
    pub child: Id,
    pub accepted_root: Id,
    pub release_id: Id,
    pub observation: String,
    pub observer_ledger_root: Id,
    /// Required in the encoding: an absent field is refused, `null` means no earlier
    /// certificate on this ledger.
    #[serde(deserialize_with = "Option::deserialize")]
    pub predecessor: Option<Id>,
    pub writer_epoch: u64,
    pub authority: [u8; 32],
    pub signature: Vec<u8>,
}
/// The only observation a skip certificate records (the public post-processing row).
pub const SKIP_OBSERVATION: &str = "no-release-successor";
impl SkipCertificate {
    fn body(&self) -> Result<Id> {
        let mut unsigned = self.clone();
        unsigned.signature = vec![];
        hash("skip-certificate-v1", &unsigned)
    }
    pub fn id(&self) -> Result<Id> {
        self.body()
    }
    /// Signature and internal consistency; `authority` must already be trusted.
    pub fn verify(&self, authority: [u8; 32]) -> Result<()> {
        ensure(
            self.version == SKIP_CERTIFICATE_VERSION
                && self.authority == authority
                && self.observation == SKIP_OBSERVATION
                && self.child != self.parent
                && self.release_id == hash("one-release-v1", &(self.context, self.accepted_root))?,
            "skip-certificate-scope",
        )?;
        verify_signature(authority, self.body()?, &self.signature)
    }
    /// Check that the certificate skips exactly this aborted context to `successor`.
    pub fn matches(&self, context: &Context, successor: &State) -> Result<()> {
        let mut expected = context.parent.clone();
        expected.sequence = expected
            .sequence
            .checked_add(1)
            .ok_or(ContractError("skip-certificate-scope"))?;
        ensure(
            self.context == context.id()?
                && self.session == context.session
                && self.round == context.round
                && self.proof_key == context.proof_key
                && self.relation_id == context.relation_id
                && self.key_epoch == context.key_epoch
                && self.parent == context.parent.id()?
                && *successor == expected
                && self.child == successor.id()?,
            "skip-certificate-scope",
        )
    }
}
/// The state a skip moves the head to: the parent with `sequence + 1`, nothing else
/// changed (rule D, step 1). `unsupported-complete-state` past the sequence bound.
pub fn skip_successor(parent: &State) -> Result<State> {
    let mut successor = parent.clone();
    successor.sequence = successor
        .sequence
        .checked_add(1)
        .ok_or(ContractError("unsupported-complete-state"))?;
    successor.validate()?;
    Ok(successor)
}

/// Publication file format (DEC-9, #234).
pub const PUBLICATION_VERSION: &str = "fzkml-release-publication-v2";
/// Public roots of one release, hex encoded: the ids of the round context, the accepted
/// set, the parent state and the child state. None of them depends on the clean sum.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PublicationRoots {
    pub context: String,
    pub accepted_root: String,
    pub parent_state: String,
    pub child_state: String,
}
/// What the outbox publishes for one release (DEC-9, recorded on #234): the model, the
/// release id and the roots only. The weighted sum, the denominator, the aggregate shares
/// and the release certificate stay in the coordinator view (ledger and receipt). The
/// certificate is left out as a whole: its id hashes the weighted sum, a value small
/// enough to recover by enumeration from the id and the other public fields.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Publication {
    pub version: String,
    pub release_id: String,
    pub model_id: String,
    pub model: i64,
    pub roots: PublicationRoots,
}
/// Outbox payload written before DEC-9: certificate and released result, both of which
/// carry the weighted sum. Read only to project it; never published as is.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LegacyPublication {
    #[serde(rename = "certificate")]
    _certificate: serde::de::IgnoredAny,
    released: Released,
}
impl Publication {
    pub fn of(released: &Released) -> Result<Self> {
        Ok(Self {
            version: PUBLICATION_VERSION.into(),
            release_id: hex(&released.release_id),
            model_id: released.child.model_id.clone(),
            model: released.model,
            roots: PublicationRoots {
                context: hex(&released.context),
                accepted_root: hex(&released.accepted_root),
                parent_state: hex(&released.parent),
                child_state: hex(&released.child.id()?),
            },
        })
    }
    /// The bytes to publish for an outbox payload. A payload in this format is checked and
    /// re-encoded; a pre-DEC-9 payload (`{certificate, released}`) is projected to this
    /// format, so a ledger with a pending legacy row never publishes the weighted sum.
    pub fn public_bytes(payload: &[u8]) -> Result<Vec<u8>> {
        let publication = match parse::<Self>(payload) {
            Ok(p) => p,
            Err(_) => Self::of(&parse::<LegacyPublication>(payload)?.released)?,
        };
        ensure(
            publication.version == PUBLICATION_VERSION,
            "ledger-record-encoding",
        )?;
        encoded(&publication)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RoundRecord {
    pub context: Context,
    pub phase: String,
    pub root: Option<Id>,
    pub permit: Option<Permit>,
    pub result: Option<Released>,
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Submission {
    pub serial: Id,
    pub state: String,
    pub code: Option<String>,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RunRecord {
    pub run_id: Id,
    pub session: Id,
    pub context: Id,
    pub manifest: Vec<u8>,
    pub binding: ReleaseBinding,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReleaseRecord {
    pub parent: Id,
    pub release_id: Id,
    pub context: Id,
    pub certificate: ReleaseCertificate,
    pub shares: Vec<AggregateShare>,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OutboxRecord {
    pub release_id: Id,
    pub state: String,
    pub payload: Vec<u8>,
}

fn meta(c: &Connection, name: &str) -> Result<Option<Vec<u8>>> {
    database(
        c.query_row("SELECT value FROM meta WHERE name=?1", [name], |r| r.get(0))
            .optional(),
    )
}
fn set_meta(c: &Connection, name: &str, value: &[u8]) -> Result<()> {
    database(c.execute(
        "INSERT INTO meta VALUES (?1,?2) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        params![name, value],
    ))
    .map(|_| ())
}
fn epoch_of(c: &Connection) -> Result<u64> {
    match meta(c, "writer_epoch")? {
        None => Ok(0),
        Some(bytes) => Ok(u64::from_le_bytes(
            bytes
                .try_into()
                .map_err(|_| ContractError("ledger-record-encoding"))?,
        )),
    }
}
fn head_of(c: &Connection) -> Result<State> {
    parse(&meta(c, "head")?.ok_or(ContractError("durable-ledger-operation"))?)
}
fn event_head_of(c: &Connection) -> Result<(u64, Id)> {
    let row: Option<(u64, Vec<u8>)> = database(
        c.query_row(
            "SELECT sequence,hash FROM events ORDER BY sequence DESC LIMIT 1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional(),
    )?;
    match row {
        None => Ok((0, ZERO)),
        Some((sequence, hash)) => Ok((sequence, id_from(hash)?)),
    }
}
fn append_event(c: &Connection, context: Id, kind: &str, subject: Id) -> Result<Event> {
    let (last, previous) = event_head_of(c)?;
    let sequence = last + 1;
    let event = Event {
        sequence,
        kind: kind.into(),
        context,
        subject,
        previous,
        hash: Event::digest(sequence, kind, context, subject, previous)?,
    };
    database(c.execute(
        "INSERT INTO events VALUES (?1,?2,?3,?4,?5,?6)",
        params![
            sequence,
            kind,
            context.as_slice(),
            subject.as_slice(),
            previous.as_slice(),
            event.hash.as_slice()
        ],
    ))?;
    Ok(event)
}
const V2_TABLES: &str = "CREATE TABLE IF NOT EXISTS runs (run_id BLOB PRIMARY KEY, session BLOB NOT NULL UNIQUE, context BLOB NOT NULL UNIQUE, manifest BLOB NOT NULL, binding BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, context BLOB NOT NULL, subject BLOB NOT NULL, previous BLOB NOT NULL, hash BLOB NOT NULL UNIQUE);
    CREATE TABLE IF NOT EXISTS rejections (round BLOB NOT NULL, serial BLOB NOT NULL, code TEXT NOT NULL, PRIMARY KEY(round,serial));
    CREATE TABLE IF NOT EXISTS releases (parent BLOB PRIMARY KEY, release_id BLOB NOT NULL UNIQUE, round BLOB NOT NULL UNIQUE, certificate BLOB NOT NULL, shares BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS outbox (release_id BLOB PRIMARY KEY REFERENCES releases(release_id), state TEXT NOT NULL CHECK(state IN ('pending','published')), payload BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS rotations (sequence INTEGER PRIMARY KEY, record BLOB NOT NULL, certificate BLOB);
    CREATE TABLE IF NOT EXISTS skips (release_id BLOB PRIMARY KEY, round BLOB NOT NULL UNIQUE, parent BLOB NOT NULL UNIQUE, child BLOB NOT NULL UNIQUE, certificate BLOB NOT NULL);";

/// Read operations shared by the writer and the read-only view.
pub trait LedgerRead {
    #[doc(hidden)]
    fn connection(&self) -> &Connection;
    fn schema(&self) -> Result<String> {
        Ok(match meta(self.connection(), "schema")? {
            None => LEGACY_SCHEMA.into(),
            Some(value) => {
                String::from_utf8(value).map_err(|_| ContractError("unknown-ledger-schema"))?
            }
        })
    }
    fn writer_epoch(&self) -> Result<u64> {
        epoch_of(self.connection())
    }
    fn current_head(&self) -> Result<State> {
        head_of(self.connection())
    }
    fn round(&self, context: Id) -> Result<Option<RoundRecord>> {
        type Row = (
            Vec<u8>,
            String,
            Option<Vec<u8>>,
            Option<Vec<u8>>,
            Option<Vec<u8>>,
        );
        let row: Option<Row> = database(
            self.connection()
                .query_row(
                    "SELECT context,phase,root,permit,result FROM rounds WHERE id=?1",
                    [context.as_slice()],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
                )
                .optional(),
        )?;
        row.map(|(c, phase, root, permit, result)| {
            Ok(RoundRecord {
                context: parse(&c)?,
                phase,
                root: root.map(id_from).transpose()?,
                permit: permit.map(|p| parse(&p)).transpose()?,
                result: result.map(|r| parse(&r)).transpose()?,
            })
        })
        .transpose()
    }
    fn accepted_contributions(&self, context: Id) -> Result<Vec<Contribution>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT contribution FROM accepted WHERE round=?1 ORDER BY serial"),
        )?;
        let rows = database(query.query_map([context.as_slice()], |r| r.get::<_, Vec<u8>>(0)))?;
        rows.map(|row| parse(&database(row)?)).collect()
    }
    fn availability(&self, context: Id) -> Result<Vec<Vec<Availability>>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT availability FROM accepted WHERE round=?1 ORDER BY serial"),
        )?;
        let rows = database(query.query_map([context.as_slice()], |r| r.get::<_, Vec<u8>>(0)))?;
        rows.map(|row| parse(&database(row)?)).collect()
    }
    /// Accepted and rejected submissions; an invited serial absent from both is pending.
    fn submissions(&self, context: Id) -> Result<Vec<Submission>> {
        let mut out = Vec::new();
        for c in self.accepted_contributions(context)? {
            out.push(Submission {
                serial: c.credential.serial,
                state: "accepted".into(),
                code: None,
            });
        }
        let mut query = database(self.connection().prepare(
            "SELECT serial,code FROM rejections WHERE round=?1 AND serial NOT IN (SELECT serial FROM accepted WHERE round=?1) ORDER BY serial",
        ))?;
        let rows = database(query.query_map([context.as_slice()], |r| {
            Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?))
        }))?;
        for row in rows {
            let (serial, code) = database(row)?;
            out.push(Submission {
                serial: id_from(serial)?,
                state: "rejected".into(),
                code: Some(code),
            });
        }
        Ok(out)
    }
    fn events(&self, context: Option<Id>) -> Result<Vec<Event>> {
        let mut query = database(self.connection().prepare(
            "SELECT sequence,kind,context,subject,previous,hash FROM events ORDER BY sequence",
        ))?;
        let rows = database(query.query_map([], |r| {
            Ok((
                r.get::<_, u64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, Vec<u8>>(2)?,
                r.get::<_, Vec<u8>>(3)?,
                r.get::<_, Vec<u8>>(4)?,
                r.get::<_, Vec<u8>>(5)?,
            ))
        }))?;
        let mut out = Vec::new();
        for row in rows {
            let (sequence, kind, c, subject, previous, hash) = database(row)?;
            let event = Event {
                sequence,
                kind,
                context: id_from(c)?,
                subject: id_from(subject)?,
                previous: id_from(previous)?,
                hash: id_from(hash)?,
            };
            if context.is_none_or(|x| x == event.context) {
                out.push(event);
            }
        }
        Ok(out)
    }
    /// Verify the whole event chain stored in this file; returns its head.
    fn verify_events(&self) -> Result<Id> {
        verify_event_chain(&self.events(None)?)
    }
    fn event_head(&self) -> Result<Id> {
        Ok(event_head_of(self.connection())?.1)
    }
    fn run(&self, run_id: Id) -> Result<Option<RunRecord>> {
        let rows = self.runs()?;
        Ok(rows.into_iter().find(|r| r.run_id == run_id))
    }
    fn runs(&self) -> Result<Vec<RunRecord>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT run_id,session,context,manifest,binding FROM runs ORDER BY rowid"),
        )?;
        let rows = database(query.query_map([], |r| {
            Ok((
                r.get::<_, Vec<u8>>(0)?,
                r.get::<_, Vec<u8>>(1)?,
                r.get::<_, Vec<u8>>(2)?,
                r.get::<_, Vec<u8>>(3)?,
                r.get::<_, Vec<u8>>(4)?,
            ))
        }))?;
        let mut out = Vec::new();
        for row in rows {
            let (run_id, session, context, manifest, binding) = database(row)?;
            out.push(RunRecord {
                run_id: id_from(run_id)?,
                session: id_from(session)?,
                context: id_from(context)?,
                manifest,
                binding: parse(&binding)?,
            });
        }
        Ok(out)
    }
    fn releases(&self) -> Result<Vec<ReleaseRecord>> {
        let mut query = database(self.connection().prepare(
            "SELECT parent,release_id,round,certificate,shares FROM releases ORDER BY rowid",
        ))?;
        let rows = database(query.query_map([], |r| {
            Ok((
                r.get::<_, Vec<u8>>(0)?,
                r.get::<_, Vec<u8>>(1)?,
                r.get::<_, Vec<u8>>(2)?,
                r.get::<_, Vec<u8>>(3)?,
                r.get::<_, Vec<u8>>(4)?,
            ))
        }))?;
        let mut out = Vec::new();
        for row in rows {
            let (parent, release_id, context, certificate, shares) = database(row)?;
            out.push(ReleaseRecord {
                parent: id_from(parent)?,
                release_id: id_from(release_id)?,
                context: id_from(context)?,
                certificate: parse(&certificate)?,
                shares: parse(&shares)?,
            });
        }
        Ok(out)
    }
    fn release_for(&self, context: Id) -> Result<Option<ReleaseRecord>> {
        Ok(self.releases()?.into_iter().find(|r| r.context == context))
    }
    /// Skip certificates in ledger order (OS-07 rule D). Empty for a file written before
    /// the `skips` table existed and not reopened for writing since.
    fn skips(&self) -> Result<Vec<SkipCertificate>> {
        let present: bool = database(self.connection().query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='skips')",
            [],
            |r| r.get(0),
        ))?;
        if !present {
            return Ok(Vec::new());
        }
        let mut query = database(
            self.connection()
                .prepare("SELECT certificate FROM skips ORDER BY rowid"),
        )?;
        let rows: Vec<Vec<u8>> = database(
            query
                .query_map([], |r| r.get(0))
                .and_then(|rows| rows.collect()),
        )?;
        rows.iter().map(|c| parse(c)).collect()
    }
    fn skip_for(&self, context: Id) -> Result<Option<SkipCertificate>> {
        Ok(self.skips()?.into_iter().find(|s| s.context == context))
    }
    fn outbox(&self) -> Result<Vec<OutboxRecord>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT release_id,state,payload FROM outbox ORDER BY rowid"),
        )?;
        let rows = database(query.query_map([], |r| {
            Ok((
                r.get::<_, Vec<u8>>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, Vec<u8>>(2)?,
            ))
        }))?;
        let mut out = Vec::new();
        for row in rows {
            let (release_id, state, payload) = database(row)?;
            out.push(OutboxRecord {
                release_id: id_from(release_id)?,
                state,
                payload,
            });
        }
        Ok(out)
    }
    fn rotations(&self) -> Result<Vec<RotationRecord>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT record FROM rotations ORDER BY sequence"),
        )?;
        let rows = database(query.query_map([], |r| r.get::<_, Vec<u8>>(0)))?;
        rows.map(|row| parse(&database(row)?)).collect()
    }
    fn revoked(&self) -> Result<Vec<Id>> {
        let mut query = database(
            self.connection()
                .prepare("SELECT serial FROM revoked ORDER BY serial"),
        )?;
        let rows = database(query.query_map([], |r| r.get::<_, Vec<u8>>(0)))?;
        rows.map(|row| id_from(database(row)?)).collect()
    }
    /// Identity and ordering metadata for the local accountant.
    fn observation_metadata(&self, context: Id) -> Result<Vec<ObservationMetadata>> {
        let mut query = database(self.connection().prepare(
            "SELECT observer,kind,release,ordinal,status FROM observations WHERE round=?1 ORDER BY ordinal,rowid",
        ))?;
        let rows = database(query.query_map([context.as_slice()], |r| {
            Ok((
                r.get(0)?,
                r.get(1)?,
                r.get::<_, Vec<u8>>(2)?,
                r.get(3)?,
                r.get(4)?,
            ))
        }))?;
        rows.map(|row| {
            let (observer, kind, release, ordinal, status) = database(row)?;
            Ok(ObservationMetadata {
                observer,
                kind,
                release_id: id_from(release)?,
                ordinal,
                status,
            })
        })
        .collect()
    }
    /// Every observation row of one round, in insertion order (OS-06).
    fn observations(&self, context: Id) -> Result<Vec<Observation>> {
        let mut query = database(self.connection().prepare(
            "SELECT observer,kind,release,ordinal,value,status FROM observations WHERE round=?1 ORDER BY ordinal,rowid",
        ))?;
        let rows = database(query.query_map([context.as_slice()], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, Vec<u8>>(2)?,
                r.get::<_, u64>(3)?,
                r.get::<_, Vec<u8>>(4)?,
                r.get::<_, String>(5)?,
            ))
        }))?;
        let mut out = Vec::new();
        for row in rows {
            let (observer, kind, release, ordinal, value, status) = database(row)?;
            out.push(Observation {
                observer,
                kind,
                release_id: id_from(release)?,
                ordinal,
                value: String::from_utf8(value)
                    .map_err(|_| ContractError("ledger-record-encoding"))?,
                status,
            });
        }
        Ok(out)
    }
    /// Strongest clean-sum disclosure recorded for the round: `exposed-clean-sum`,
    /// `possibly-exposed-clean-sum` or `none`. Never decreases (rows are append-only).
    fn disclosure_class(&self, context: Id) -> Result<String> {
        let kinds: Vec<String> = self
            .observations(context)?
            .into_iter()
            .map(|o| o.kind)
            .collect();
        Ok(["exposed-clean-sum", "possibly-exposed-clean-sum"]
            .into_iter()
            .find(|k| kinds.iter().any(|x| x == k))
            .unwrap_or("none")
            .into())
    }
    /// Accountant root stored by [`Ledger::mark_accounted`], if any.
    fn accountant_root(&self, context: Id) -> Result<Option<Id>> {
        let row: Option<Option<Vec<u8>>> = database(
            self.connection()
                .query_row(
                    "SELECT accountant_root FROM rounds WHERE id=?1",
                    [context.as_slice()],
                    |r| r.get(0),
                )
                .optional(),
        )?;
        row.flatten().map(id_from).transpose()
    }
    /// Consistent online copy (`VACUUM INTO`) to a new 0600 file (OS-15 backup).
    fn backup_to(&self, destination: &Path) -> Result<()> {
        ensure(!destination.exists(), "backup-exists")?;
        let mut options = OpenOptions::new();
        options.create_new(true).write(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        drop(
            options
                .open(destination)
                .map_err(|_| ContractError("backup-create"))?,
        );
        // `VACUUM INTO` fills an existing empty file and keeps its mode, so the copy is
        // never readable by others, also while it is written.
        let target = destination.to_str().ok_or(ContractError("backup-create"))?;
        database(self.connection().execute("VACUUM INTO ?1", [target]))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(destination, std::fs::Permissions::from_mode(0o600))
                .map_err(|_| ContractError("backup-create"))?;
        }
        Ok(())
    }
    fn released_count(&self) -> Result<u32> {
        database(self.connection().query_row(
            "SELECT count(*) FROM rounds WHERE phase='released'",
            [],
            |r| r.get(0),
        ))
    }
}

/// Read-only open for status, events and receipt export. Holds no key and cannot write.
pub struct LedgerView {
    connection: Connection,
}
impl LedgerView {
    pub fn open(path: &Path) -> Result<Self> {
        let info = std::fs::symlink_metadata(path)
            .map_err(|_| ContractError("private-ledger-metadata"))?;
        ensure(
            info.is_file() && !info.file_type().is_symlink(),
            "private-ledger-path",
        )?;
        let connection = database(Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        ))?;
        database(connection.busy_timeout(Duration::from_secs(10)))?;
        let view = Self { connection };
        let schema = view.schema()?;
        ensure(
            !SUPERSEDED_SCHEMAS.contains(&schema.as_str()),
            "superseded-ledger-schema",
        )?;
        ensure(
            [LEDGER_SCHEMA, PRIOR_SCHEMA, LEGACY_SCHEMA].contains(&schema.as_str()),
            "unknown-ledger-schema",
        )?;
        check_observation_table(&view.connection)?;
        ensure(
            meta(&view.connection, "relation")? == Some(Parameters::relation_id()?.to_vec()),
            "ledger-relation-mismatch",
        )?;
        Ok(view)
    }
}
impl LedgerRead for LedgerView {
    fn connection(&self) -> &Connection {
        &self.connection
    }
}

/// Owned proof and availability verification result for one exact admission.
/// Private fields bind the worker result to the inputs that passed verification.
pub struct VerifiedAdmission {
    context: Context,
    contribution: Contribution,
    acks: Vec<Availability>,
}

impl VerifiedAdmission {
    pub fn verify(
        verifier: &Verifier,
        context: Context,
        contribution: Contribution,
        acks: Vec<Availability>,
    ) -> Result<Self> {
        check_admission_deadline(&context)?;
        verifier.validate_contribution(&context, &contribution)?;
        check_availability(&context, &contribution, &acks)?;
        Ok(Self {
            context,
            contribution,
            acks,
        })
    }
}

fn check_admission_deadline(context: &Context) -> Result<()> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| ContractError("round-expired"))?
        .as_secs();
    ensure(now <= context.expires_at, "round-expired")
}

fn check_availability(context: &Context, c: &Contribution, acks: &[Availability]) -> Result<()> {
    ensure(acks.len() == 3, "payload-availability-incomplete")?;
    for (i, ack) in acks.iter().enumerate() {
        ensure(
            ack.recipient as usize == i + 1,
            "availability-duplicate-order",
        )?;
        ack.verify(context, c)?;
    }
    Ok(())
}

/// Single trusted, non-rollbackable SQLite authority. Not distributed consensus.
pub struct Ledger {
    connection: Connection,
    authority: SigningKey,
    issuer: [u8; 32],
    genesis: Id,
    epoch: u64,
}
impl LedgerRead for Ledger {
    fn connection(&self) -> &Connection {
        &self.connection
    }
}
impl Ledger {
    /// Shared open: joins the current writer epoch without fencing earlier handles.
    pub fn open(
        path: &Path,
        authority: SigningKey,
        issuer: [u8; 32],
        genesis: &State,
    ) -> Result<Self> {
        Self::open_inner(path, authority, issuer, genesis, false)
    }
    /// Exclusive writer open (OS-12): increments `meta.writer_epoch`, so every handle
    /// opened earlier is refused with `stale-writer-fenced` on its next write.
    pub fn open_writer(
        path: &Path,
        authority: SigningKey,
        issuer: [u8; 32],
        genesis: &State,
    ) -> Result<Self> {
        Self::open_inner(path, authority, issuer, genesis, true)
    }
    fn open_inner(
        path: &Path,
        authority: SigningKey,
        issuer: [u8; 32],
        genesis: &State,
        exclusive: bool,
    ) -> Result<Self> {
        genesis.validate()?;
        if !path.exists() {
            let mut options = OpenOptions::new();
            options.create_new(true).write(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::OpenOptionsExt;
                options.mode(0o600);
            }
            options
                .open(path)
                .map_err(|_| ContractError("private-ledger-create"))?;
        }
        let info = std::fs::symlink_metadata(path)
            .map_err(|_| ContractError("private-ledger-metadata"))?;
        ensure(
            info.is_file() && !info.file_type().is_symlink(),
            "private-ledger-path",
        )?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            ensure(
                info.mode() & 0o077 == 0 && info.nlink() == 1,
                "private-ledger-permissions",
            )?;
        }
        let connection = database(Connection::open(path))?;
        database(connection.busy_timeout(Duration::from_secs(10)))?;
        check_observation_table(&connection)?;
        database(connection.execute_batch("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS rounds (id BLOB PRIMARY KEY, context BLOB NOT NULL, phase TEXT NOT NULL, root BLOB, permit BLOB, result BLOB);
            CREATE TABLE IF NOT EXISTS accepted (round BLOB NOT NULL, serial BLOB NOT NULL, entity BLOB NOT NULL, nullifier BLOB NOT NULL, contribution BLOB NOT NULL, availability BLOB NOT NULL, PRIMARY KEY(round,serial), UNIQUE(round,entity), UNIQUE(round,nullifier));
            CREATE TABLE IF NOT EXISTS revoked (serial BLOB PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS observations (round BLOB NOT NULL, observer TEXT NOT NULL, kind TEXT NOT NULL, release BLOB NOT NULL, ordinal INTEGER NOT NULL, value BLOB NOT NULL, status TEXT NOT NULL DEFAULT 'recorded' CHECK(status IN ('recorded','accounted')), PRIMARY KEY(round,observer,kind));
            CREATE TABLE IF NOT EXISTS attempts (round BLOB NOT NULL, attempt BLOB NOT NULL, outcome TEXT NOT NULL, PRIMARY KEY(round,attempt,outcome));"))?;
        database(connection.execute_batch("CREATE TABLE IF NOT EXISTS session_slots (session BLOB NOT NULL, sequence INTEGER NOT NULL, round BLOB NOT NULL, PRIMARY KEY(session,sequence));
            CREATE TABLE IF NOT EXISTS disclosure_slots (parent BLOB PRIMARY KEY, round BLOB NOT NULL UNIQUE);"))?;
        let mut ledger = Self {
            connection,
            authority,
            issuer,
            genesis: genesis.id()?,
            epoch: 0,
        };
        let tx = database(Transaction::new_unchecked(
            &ledger.connection,
            TransactionBehavior::Immediate,
        ))?;
        let schema = meta(&tx, "schema")?;
        if let Some(schema) = &schema {
            ensure(
                !SUPERSEDED_SCHEMAS
                    .iter()
                    .any(|s| s.as_bytes() == schema.as_slice()),
                "superseded-ledger-schema",
            )?;
            ensure(
                [LEDGER_SCHEMA, PRIOR_SCHEMA]
                    .iter()
                    .any(|s| s.as_bytes() == schema.as_slice()),
                "unknown-ledger-schema",
            )?;
        }
        // OS-27 (#215): a ledger serves one relation. A ledger written by v1 code has no
        // relation row and refuses every v2 context, also after reopen; nothing is written.
        let relation = Parameters::relation_id()?;
        match meta(&tx, "relation")? {
            Some(stored) => ensure(stored == relation, "ledger-relation-mismatch")?,
            None => {
                ensure(meta(&tx, "binding")?.is_none(), "ledger-relation-mismatch")?;
                set_meta(&tx, "relation", &relation)?;
            }
        }
        let binding = Self::binding(&ledger.authority, issuer, ledger.genesis)?;
        let existing = meta(&tx, "binding")?;
        if let Some(old) = existing {
            ensure(old == binding, "wrong-ledger-authority-or-genesis")?;
        } else {
            database(tx.execute(
                "INSERT INTO meta VALUES ('binding',?1)",
                [binding.as_slice()],
            ))?;
            database(tx.execute("INSERT INTO meta VALUES ('head',?1)", [encoded(genesis)?]))?;
        }
        database(tx.execute_batch(V2_TABLES))?;
        // OS-06: the accountant root is a column of `rounds` (as in the Python reference
        // model), added to the existing table so its definition stays unchanged.
        let accounted: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_table_info('rounds') WHERE name='accountant_root')",
            [],
            |r| r.get(0),
        ))?;
        if !accounted {
            database(tx.execute_batch("ALTER TABLE rounds ADD COLUMN accountant_root BLOB;"))?;
        }
        if schema.is_none() {
            // v1 -> v4 migration (a v1 view whose observation table already has the
            // per-observer shape, checked above): tables added above; backfill releases.
            Self::backfill_releases(&tx, &ledger.authority, epoch_of(&tx)?)?;
            set_meta(&tx, "schema", LEDGER_SCHEMA.as_bytes())?;
        } else if schema.as_deref() == Some(PRIOR_SCHEMA.as_bytes()) {
            // v3 -> v4: `skips` was created above, in this transaction; no row changes.
            set_meta(&tx, "schema", LEDGER_SCHEMA.as_bytes())?;
        }
        let mut epoch = epoch_of(&tx)?;
        if exclusive {
            epoch += 1;
            set_meta(&tx, "writer_epoch", &epoch.to_le_bytes())?;
        }
        ledger.epoch = epoch;
        database(tx.commit())?;
        Ok(ledger)
    }
    fn binding(authority: &SigningKey, issuer: [u8; 32], genesis: Id) -> Result<Id> {
        hash(
            "ledger-authority-v1",
            &(authority.verifying_key().to_bytes(), issuer, genesis),
        )
    }
    /// Backfill `releases`/`outbox` for rounds released by v1 code (no certificate yet).
    fn backfill_releases(c: &Connection, authority: &SigningKey, epoch: u64) -> Result<()> {
        let mut query = database(c.prepare(
            "SELECT context,result FROM rounds WHERE phase='released' AND id NOT IN (SELECT round FROM releases) ORDER BY rowid",
        ))?;
        let rows: Vec<(Vec<u8>, Vec<u8>)> = database(
            query
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                .and_then(|rows| rows.collect()),
        )?;
        drop(query);
        for (context, result) in rows {
            let context: Context = parse(&context)?;
            let released: Released = parse(&result)?;
            let certificate = Self::certify(
                c,
                authority,
                epoch,
                &context,
                &released,
                &ReleaseBinding::unregistered(&context),
                "exposed-clean-sum",
            )?;
            Self::insert_release(c, &context, &released, &certificate, &[])?;
        }
        Ok(())
    }
    /// Write the v1 view of this ledger in place (rollback rehearsal, OS-15): removes the
    /// schema and writer-epoch rows. Rounds, results, head and v2 tables are kept, so a
    /// later open migrates back without changing any release id or certificate.
    pub fn downgrade_to_v1(path: &Path) -> Result<()> {
        let connection = database(Connection::open(path))?;
        database(connection.busy_timeout(Duration::from_secs(10)))?;
        database(connection.execute(
            "DELETE FROM meta WHERE name IN ('schema','writer_epoch')",
            [],
        ))?;
        Ok(())
    }
    fn fence(&self, c: &Connection) -> Result<()> {
        ensure(epoch_of(c)? == self.epoch, "stale-writer-fenced")
    }
    pub fn epoch(&self) -> u64 {
        self.epoch
    }
    pub fn authority_key(&self) -> [u8; 32] {
        self.authority.verifying_key().to_bytes()
    }
    pub fn head(&self) -> Result<State> {
        head_of(&self.connection)
    }
    fn begin_in(&self, tx: &Connection, context: &Context) -> Result<bool> {
        context.validate()?;
        ensure(
            context.authority == self.authority.verifying_key().to_bytes()
                && context.issuer == self.issuer,
            "untrusted-round-authority",
        )?;
        let id = context.id()?;
        ensure(head_of(tx)?.id()? == context.parent.id()?, "stale-parent")?;
        Self::check_lineage(tx, context)?;
        let slot: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT round FROM session_slots WHERE session=?1 AND sequence=?2",
                params![context.session.as_slice(), context.round],
                |r| r.get(0),
            )
            .optional(),
        )?;
        if let Some(slot) = slot {
            ensure(slot == id, "session-round-equivocation")?;
        } else {
            database(tx.execute(
                "INSERT INTO session_slots VALUES (?1,?2,?3)",
                params![context.session.as_slice(), context.round, id.as_slice()],
            ))?;
        }
        let existing: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT context FROM rounds WHERE id=?1",
                [id.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        if let Some(existing) = existing {
            ensure(existing == encoded(context)?, "round-equivocation")?;
            Ok(false)
        } else {
            // A reservation survives abort. Refuse a new context before it can
            // admit packets to a round that can never reserve this parent.
            let reserved: bool = database(tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM disclosure_slots WHERE parent=?1)",
                [context.parent.id()?.as_slice()],
                |row| row.get(0),
            ))?;
            ensure(!reserved, "parent-already-authorized-other-disclosure")?;
            database(tx.execute(
                "INSERT INTO rounds(id,context,phase) VALUES (?1,?2,'open')",
                params![id.as_slice(), encoded(context)?],
            ))?;
            append_event(tx, id, "round-opened", context.session)?;
            Ok(true)
        }
    }
    /// v2 lineage fields. `parent_release` names the release or the skip of this ledger
    /// whose child is the parent. `supersedes`, when set, names an aborted (or skipped)
    /// reservation of this ledger. OS-07 rule D (#195): `supersedes` is set exactly when
    /// the parent is a skip successor, and then equals `parent_release`.
    fn check_lineage(tx: &Connection, context: &Context) -> Result<()> {
        let mut from_skip = false;
        if let Some(release) = context.parent_release {
            let certificate: Option<Vec<u8>> = database(
                tx.query_row(
                    "SELECT certificate FROM releases WHERE release_id=?1",
                    [release.as_slice()],
                    |r| r.get(0),
                )
                .optional(),
            )?;
            let mut child = certificate
                .map(|c| parse::<ReleaseCertificate>(&c).map(|c| c.child))
                .transpose()?;
            if child.is_none() {
                let skip: Option<Vec<u8>> = database(
                    tx.query_row(
                        "SELECT certificate FROM skips WHERE release_id=?1",
                        [release.as_slice()],
                        |r| r.get(0),
                    )
                    .optional(),
                )?;
                child = skip
                    .map(|c| parse::<SkipCertificate>(&c).map(|c| c.child))
                    .transpose()?;
                from_skip = child.is_some();
            }
            ensure(
                child == Some(context.parent.id()?),
                "parent-release-mismatch",
            )?;
        }
        if let Some(superseded) = context.supersedes {
            let mut query = database(tx.prepare(
                "SELECT permit FROM rounds WHERE phase IN ('aborted','skipped') AND permit IS NOT NULL",
            ))?;
            let permits: Vec<Vec<u8>> = database(
                query
                    .query_map([], |r| r.get(0))
                    .and_then(|rows| rows.collect()),
            )?;
            let mut known = false;
            for permit in permits {
                known |= parse::<Permit>(&permit)?.release_id == superseded;
            }
            ensure(known, "supersedes-unknown-release")?;
        }
        ensure(
            context.supersedes.is_some() == from_skip
                && (context.supersedes.is_none() || context.supersedes == context.parent_release),
            "supersedes-lineage-mismatch",
        )
    }
    pub fn begin(&mut self, context: &Context) -> Result<()> {
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        self.begin_in(&tx, context)?;
        database(tx.commit())
    }
    /// Register one run (OS-10) and open its round in the same transaction.
    /// Returns false when the identical run already exists (idempotent `start`).
    pub fn register_run(
        &mut self,
        manifest: &[u8],
        binding: &ReleaseBinding,
        context: &Context,
    ) -> Result<bool> {
        let run_id = binding.run_id;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let existing: Option<(Vec<u8>, Vec<u8>)> = database(
            tx.query_row(
                "SELECT run_id,manifest FROM runs WHERE session=?1",
                [context.session.as_slice()],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional(),
        )?;
        if let Some((old_id, old_manifest)) = existing {
            ensure(
                old_id == run_id && old_manifest == manifest,
                "run-session-equivocation",
            )?;
            return Ok(false);
        }
        self.begin_in(&tx, context)?;
        database(tx.execute(
            "INSERT INTO runs VALUES (?1,?2,?3,?4,?5)",
            params![
                run_id.as_slice(),
                context.session.as_slice(),
                context.id()?.as_slice(),
                manifest,
                encoded(binding)?
            ],
        ))
        .map_err(|_| ContractError("run-session-equivocation"))?;
        append_event(&tx, context.id()?, "run-started", run_id)?;
        fault_point("G0");
        database(tx.commit())?;
        Ok(true)
    }
    pub fn revoke(&mut self, serial: Id) -> Result<()> {
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        if database(tx.execute(
            "INSERT OR IGNORE INTO revoked VALUES (?1)",
            [serial.as_slice()],
        ))? == 1
        {
            append_event(&tx, ZERO, "credential-revoked", serial)?;
        }
        database(tx.commit())
    }
    /// Record a refused submission so status can tell rejected from pending.
    pub fn reject(&mut self, context: &Context, serial: Id, code: &str) -> Result<()> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let known: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM rounds WHERE id=?1)",
            [id.as_slice()],
            |r| r.get(0),
        ))?;
        ensure(known, "unknown-round")?;
        let accepted: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM accepted WHERE round=?1 AND serial=?2)",
            params![id.as_slice(), serial.as_slice()],
            |r| r.get(0),
        ))?;
        let old: Option<String> = database(
            tx.query_row(
                "SELECT code FROM rejections WHERE round=?1 AND serial=?2",
                params![id.as_slice(), serial.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        if !accepted && old.as_deref() != Some(code) {
            database(tx.execute(
                "INSERT OR REPLACE INTO rejections VALUES (?1,?2,?3)",
                params![id.as_slice(), serial.as_slice(), code],
            ))?;
            append_event(&tx, id, "submission-rejected", serial)?;
        }
        database(tx.commit())
    }
    /// Idempotent: an identical redelivery of an accepted contribution succeeds without
    /// a second row or event; a different body for the same serial is refused.
    pub fn admit(
        &mut self,
        context: &Context,
        parameters: &Parameters,
        c: &Contribution,
        acks: &[Availability],
    ) -> Result<()> {
        check_admission_deadline(context)?;
        validate_contribution(context, parameters, c)?;
        check_availability(context, c, acks)?;
        self.commit_admission(context, c, acks)
    }

    /// Only a validated job can reach the durable commit path. The transaction
    /// rechecks writer epoch, expiry, phase, parent, revocation and uniqueness.
    pub fn commit_verified_admission(&mut self, verified: &VerifiedAdmission) -> Result<()> {
        self.commit_admission(&verified.context, &verified.contribution, &verified.acks)
    }

    fn commit_admission(
        &mut self,
        context: &Context,
        c: &Contribution,
        acks: &[Availability],
    ) -> Result<()> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        check_admission_deadline(context)?;
        let existing: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT contribution FROM accepted WHERE round=?1 AND serial=?2",
                params![id.as_slice(), c.credential.serial.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        if let Some(existing) = existing {
            ensure(existing == encoded(c)?, "duplicate-submission")?;
            return database(tx.commit());
        }
        let (phase,parent):(String,Vec<u8>)=database(tx.query_row("SELECT rounds.phase,meta.value FROM rounds CROSS JOIN meta WHERE rounds.id=?1 AND meta.name='head'",[id.as_slice()],|r|Ok((r.get(0)?,r.get(1)?))))?;
        ensure(
            phase == "open" && parse::<State>(&parent)?.id()? == context.parent.id()?,
            "closed-or-stale-admission",
        )?;
        let revoked: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM revoked WHERE serial=?1)",
            [c.credential.serial.as_slice()],
            |r| r.get(0),
        ))?;
        ensure(!revoked, "revoked-credential")?;
        let entity: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM accepted WHERE round=?1 AND (entity=?2 OR nullifier=?3))",
            params![
                id.as_slice(),
                c.credential.entity.as_slice(),
                c.nullifier(context)?.as_slice()
            ],
            |r| r.get(0),
        ))?;
        ensure(!entity, "entity-contribution-quota")?;
        database(tx.execute(
            "INSERT INTO accepted VALUES (?1,?2,?3,?4,?5,?6)",
            params![
                id.as_slice(),
                c.credential.serial.as_slice(),
                c.credential.entity.as_slice(),
                c.nullifier(context)?.as_slice(),
                encoded(c)?,
                encoded(&acks)?
            ],
        ))?;
        database(tx.execute(
            "DELETE FROM rejections WHERE round=?1 AND serial=?2",
            params![id.as_slice(), c.credential.serial.as_slice()],
        ))?;
        append_event(&tx, id, "submission-accepted", c.credential.serial)?;
        fault_point("A0");
        database(tx.commit())
    }
    pub fn accepted_count(&self, context: &Context) -> Result<u32> {
        database(self.connection.query_row(
            "SELECT count(*) FROM accepted WHERE round=?1",
            [context.id()?.as_slice()],
            |r| r.get(0),
        ))
    }
    fn accepted(&self, id: Id) -> Result<Vec<Contribution>> {
        self.accepted_contributions(id)
    }
    pub fn freeze(&mut self, context: &Context) -> Result<(Id, Vec<Contribution>)> {
        let id = context.id()?;
        let accepted = self.accepted(id)?;
        let root = accepted_root(context, &accepted)?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        ensure(
            head_of(&tx)?.id()? == context.parent.id()?,
            "stale-frozen-parent",
        )?;
        let revoked: i64 = database(tx.query_row(
            "SELECT count(*) FROM accepted JOIN revoked USING(serial) WHERE round=?1",
            [id.as_slice()],
            |r| r.get(0),
        ))?;
        ensure(revoked == 0, "revocation-before-freeze")?;
        ensure(
            database(tx.execute(
                "UPDATE rounds SET phase='frozen',root=?1 WHERE id=?2 AND phase='open'",
                params![root.as_slice(), id.as_slice()],
            ))? == 1,
            "round-already-frozen",
        )?;
        append_event(&tx, id, "round-frozen", root)?;
        fault_point("Z0");
        database(tx.commit())?;
        Ok((root, accepted))
    }
    /// Commit possible-disclosure evidence BEFORE any recipient reveals an aggregate share.
    pub fn reserve(&mut self, context: &Context, root: Id, attempt: Id) -> Result<Permit> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let (phase, stored, old): (String, Vec<u8>, Option<Vec<u8>>) = database(tx.query_row(
            "SELECT phase,root,permit FROM rounds WHERE id=?1",
            [id.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        ))?;
        ensure(
            stored == root && (phase == "frozen" || phase == "observing" || phase == "released"),
            "reserve-round-state",
        )?;
        if phase == "frozen" {
            ensure(
                head_of(&tx)?.id()? == context.parent.id()?,
                "stale-disclosure-parent",
            )?;
            let revoked: i64 = database(tx.query_row(
                "SELECT count(*) FROM accepted JOIN revoked USING(serial) WHERE round=?1",
                [id.as_slice()],
                |r| r.get(0),
            ))?;
            ensure(revoked == 0, "revocation-before-disclosure")?;
        }
        let parent = context.parent.id()?;
        let selected: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT round FROM disclosure_slots WHERE parent=?1",
                [parent.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        if let Some(selected) = selected {
            ensure(selected == id, "parent-already-authorized-other-disclosure")?;
        } else {
            database(tx.execute(
                "INSERT INTO disclosure_slots VALUES (?1,?2)",
                params![parent.as_slice(), id.as_slice()],
            ))?;
        }
        let permit = if let Some(old) = old {
            parse(&old)?
        } else {
            Permit::issue(&self.authority, id, root)?
        };
        // OS-06: one row per declared observer, in the transaction that holds the slot
        // and the permit. A later reserve for this round (new attempt) adds no row.
        let value = serde_json::json!({ "accepted_root": hex(&root) });
        for (observer, kind) in RESERVATION_ROWS {
            record_observation(&tx, id, permit.release_id, observer, kind, &value)?;
        }
        database(tx.execute(
            "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'reserved')",
            params![id.as_slice(), attempt.as_slice()],
        ))?;
        if phase == "frozen" {
            database(tx.execute(
                "UPDATE rounds SET phase='observing',permit=?1 WHERE id=?2",
                params![encoded(&permit)?, id.as_slice()],
            ))?;
            append_event(&tx, id, "disclosure-reserved", permit.release_id)?;
            fault_point("K0");
        }
        database(tx.commit())?;
        Ok(permit)
    }
    pub fn observe_sum(
        &mut self,
        context: &Context,
        permit: &Permit,
        shares: &[AggregateShare],
        _attempt: Id,
    ) -> Result<(i64, u32, i64)> {
        permit.verify(context)?;
        let (phase, stored): (String, Option<Vec<u8>>) = database(self.connection.query_row(
            "SELECT phase,permit FROM rounds WHERE id=?1",
            [context.id()?.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ))?;
        ensure(
            (phase == "observing" || phase == "released") && stored == Some(encoded(permit)?),
            "unreserved-or-aborted-observation",
        )?;
        ensure(
            shares.len() >= 3 - context.max_unavailable_recipients as usize && shares.len() <= 3,
            "unsupported-dropout-threshold",
        )?;
        let accepted = self.accepted(context.id()?)?;
        ensure(
            accepted_root(context, &accepted)? == permit.accepted_root,
            "released-accepted-set",
        )?;
        for share in shares {
            share.verify(context, permit, &accepted)?;
        }
        let (sum, denominator, model) = decode_sum(context, reconstruct(shares)?)?;
        #[cfg(test)]
        if let Some(hook) = OBSERVE_SUM_GAP.with(|h| h.borrow_mut().take()) {
            hook();
        }
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        // Re-check inside the transaction: an abort between the read above and here
        // must not be followed by new exposure rows.
        let (phase, stored): (String, Option<Vec<u8>>) = database(tx.query_row(
            "SELECT phase,permit FROM rounds WHERE id=?1",
            [context.id()?.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ))?;
        ensure(
            (phase == "observing" || phase == "released") && stored == Some(encoded(permit)?),
            "unreserved-or-aborted-observation",
        )?;
        let value = serde_json::json!({ "sum": sum });
        let mut added = false;
        for observer in CLEAN_SUM_OBSERVERS {
            added |= record_observation(
                &tx,
                context.id()?,
                permit.release_id,
                observer,
                "exposed-clean-sum",
                &value,
            )?;
        }
        if added {
            append_event(&tx, context.id()?, "clean-sum-observed", permit.release_id)?;
        }
        database(tx.commit())?;
        Ok((sum, denominator, model))
    }
    #[allow(clippy::too_many_arguments)]
    fn certify(
        c: &Connection,
        authority: &SigningKey,
        epoch: u64,
        context: &Context,
        released: &Released,
        binding: &ReleaseBinding,
        observation: &str,
    ) -> Result<ReleaseCertificate> {
        let predecessor = meta(c, "last_certificate")?.map(id_from).transpose()?;
        let mut query = database(
            c.prepare("SELECT record FROM rotations WHERE certificate IS NULL ORDER BY sequence"),
        )?;
        let rotations: Vec<Vec<u8>> = database(
            query
                .query_map([], |r| r.get(0))
                .and_then(|rows| rows.collect()),
        )?;
        let rotations = rotations
            .iter()
            .map(|r| parse::<RotationRecord>(r)?.id())
            .collect::<Result<Vec<_>>>()?;
        let mut certificate = ReleaseCertificate {
            version: CERTIFICATE_VERSION.into(),
            profile: binding.profile.clone(),
            relation_id: binding.relation_id,
            proof_key: context.proof_key,
            key_epoch: binding.key_epoch,
            run_id: binding.run_id,
            context: released.context,
            session: context.session,
            round: context.round,
            parent: released.parent,
            child: released.child.id()?,
            accepted_root: released.accepted_root,
            release_id: released.release_id,
            weighted_sum: released.weighted_sum,
            denominator: released.denominator,
            model: released.model,
            observation: observation.into(),
            observer_ledger_root: event_head_of(c)?.1,
            predecessor,
            writer_epoch: epoch,
            rotations,
            authority: authority.verifying_key().to_bytes(),
            signature: vec![],
        };
        certificate.signature = sign(authority, certificate.body()?);
        let id = certificate.id()?;
        set_meta(c, "last_certificate", &id)?;
        database(c.execute(
            "UPDATE rotations SET certificate=?1 WHERE certificate IS NULL",
            [id.as_slice()],
        ))?;
        Ok(certificate)
    }
    fn insert_release(
        c: &Connection,
        context: &Context,
        released: &Released,
        certificate: &ReleaseCertificate,
        shares: &[AggregateShare],
    ) -> Result<()> {
        database(c.execute(
            "INSERT INTO releases VALUES (?1,?2,?3,?4,?5)",
            params![
                released.parent.as_slice(),
                released.release_id.as_slice(),
                context.id()?.as_slice(),
                encoded(certificate)?,
                encoded(&shares)?
            ],
        ))
        .map_err(|_| ContractError("parent-already-released"))?;
        let publication = Publication::of(released)?;
        database(c.execute(
            "INSERT INTO outbox VALUES (?1,'pending',?2)",
            params![released.release_id.as_slice(), encoded(&publication)?],
        ))?;
        Ok(())
    }
    pub fn finish(
        &mut self,
        context: &Context,
        permit: &Permit,
        shares: &[AggregateShare],
        attempt: Id,
    ) -> Result<Released> {
        let (sum, denominator, model) = self.observe_sum(context, permit, shares, attempt)?;
        if !(PARENT_RANGE.0..=PARENT_RANGE.1).contains(&model) {
            return self.abort_out_of_range(context, attempt);
        }
        let mut child = context.parent.clone();
        child.model = model;
        child.sequence += 1;
        child.validate()?;
        let result = Released {
            release_id: permit.release_id,
            context: context.id()?,
            accepted_root: permit.accepted_root,
            weighted_sum: sum,
            denominator,
            model,
            parent: context.parent.id()?,
            child,
        };
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let (phase, old, stored): (String, Option<Vec<u8>>, Vec<u8>) = database(tx.query_row(
            "SELECT phase,result,permit FROM rounds WHERE id=?1",
            [result.context.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        ))?;
        ensure(stored == encoded(permit)?, "unreserved-reconstruction")?;
        if let Some(old) = old {
            ensure(old == encoded(&result)?, "release-decision-substitution")?;
            database(tx.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'redelivered')",
                params![result.context.as_slice(), attempt.as_slice()],
            ))?;
            database(tx.commit())?;
            return parse(&old);
        }
        ensure(phase == "observing", "immutable-abort-decision")?;
        ensure(
            head_of(&tx)?.id()? == context.parent.id()?,
            "stale-release-parent",
        )?;
        let binding: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT binding FROM runs WHERE context=?1",
                [result.context.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        let binding = match binding {
            Some(b) => parse(&b)?,
            None => ReleaseBinding::unregistered(context),
        };
        let child = serde_json::json!({ "child": hex(&result.child.id()?) });
        for observer in ["authority", "coordinator", "public"] {
            record_observation(
                &tx,
                result.context,
                permit.release_id,
                observer,
                "released-child-state",
                &child,
            )?;
        }
        let certificate = Self::certify(
            &tx,
            &self.authority,
            self.epoch,
            context,
            &result,
            &binding,
            "exposed-clean-sum",
        )?;
        Self::insert_release(&tx, context, &result, &certificate, shares)?;
        database(tx.execute(
            "UPDATE rounds SET phase='released',result=?1 WHERE id=?2",
            params![encoded(&result)?, result.context.as_slice()],
        ))?;
        database(tx.execute(
            "UPDATE meta SET value=?1 WHERE name='head'",
            [encoded(&result.child)?],
        ))?;
        database(tx.execute(
            "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'released')",
            params![result.context.as_slice(), attempt.as_slice()],
        ))?;
        append_event(&tx, result.context, "round-released", result.release_id)?;
        fault_point("K3");
        database(tx.commit())?;
        Ok(result)
    }
    /// Parent-range option A (OS-27, #215): a child outside the next round's parent range
    /// is never released. The reserved round is aborted; its observation rows (the clean
    /// sum was reconstructed) are kept, and the head does not move. The reason depends on
    /// the clean sum, so the public abort row is `abort-private-reason`.
    fn abort_out_of_range<T>(&mut self, context: &Context, attempt: Id) -> Result<T> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let (phase, permit): (String, Option<Vec<u8>>) = database(tx.query_row(
            "SELECT phase,permit FROM rounds WHERE id=?1",
            [id.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ))?;
        ensure(phase == "observing", "immutable-abort-decision")?;
        Self::abort_in(
            &tx,
            id,
            permit,
            attempt,
            "released-model-outside-parent-range",
        )?;
        database(tx.commit())?;
        Err(ContractError("released-model-outside-parent-range"))
    }
    /// Move a round to `aborted` inside `tx`. After a reservation (a permit exists) the
    /// public abort row is added; reservation and exposure rows are never removed.
    fn abort_in(
        tx: &Connection,
        id: Id,
        permit: Option<Vec<u8>>,
        attempt: Id,
        reason: &str,
    ) -> Result<()> {
        if let Some(permit) = permit {
            let permit: Permit = parse(&permit)?;
            let kind = if PUBLIC_ABORT_REASONS.contains(&reason) {
                "abort-public-reason"
            } else {
                "abort-private-reason"
            };
            record_observation(
                tx,
                id,
                permit.release_id,
                "public",
                kind,
                &serde_json::json!({ "reason": reason }),
            )?;
        }
        database(tx.execute(
            "UPDATE rounds SET phase='aborted' WHERE id=?1",
            [id.as_slice()],
        ))?;
        database(tx.execute(
            "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'aborted')",
            params![id.as_slice(), attempt.as_slice()],
        ))?;
        append_event(tx, id, "round-aborted", attempt)?;
        Ok(())
    }
    /// Mark one outbox entry published (idempotent). Called after the worker wrote it.
    pub fn mark_published(&mut self, release_id: Id) -> Result<bool> {
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let (context, changed) = {
            let context: Vec<u8> = database(tx.query_row(
                "SELECT round FROM releases WHERE release_id=?1",
                [release_id.as_slice()],
                |r| r.get(0),
            ))?;
            let changed = database(tx.execute(
                "UPDATE outbox SET state='published' WHERE release_id=?1 AND state='pending'",
                [release_id.as_slice()],
            ))? == 1;
            (id_from(context)?, changed)
        };
        if changed {
            append_event(&tx, context, "release-published", release_id)?;
        }
        database(tx.commit())?;
        Ok(changed)
    }
    /// Abort a round that is not released. `reason` names why: one of
    /// [`PUBLIC_ABORT_REASONS`] when it depends on public events only (for example
    /// `operator-cancel`), otherwise a reason that may depend on the clean sum. After a
    /// reservation the first abort adds one public abort row (OS-06); a repeated abort
    /// adds an attempt row only.
    pub fn abort(&mut self, context: &Context, attempt: Id, reason: &str) -> Result<()> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let (phase, permit): (String, Option<Vec<u8>>) = database(tx.query_row(
            "SELECT phase,permit FROM rounds WHERE id=?1",
            [id.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ))?;
        ensure(phase != "released", "immutable-release-decision")?;
        ensure(phase != "skipped", "immutable-abort-decision")?;
        if phase == "aborted" {
            database(tx.execute(
                "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'aborted')",
                params![id.as_slice(), attempt.as_slice()],
            ))?;
        } else {
            Self::abort_in(&tx, id, permit, attempt, reason)?;
        }
        database(tx.commit())
    }
    /// OS-07 rule D (#195): end an aborted round that reserved disclosure without a
    /// release. The authority signs a [`SkipCertificate`] and moves the head from the
    /// round's parent to [`skip_successor`] (same state, `sequence + 1`) in one
    /// transaction. The disclosure slot of the old parent, every reservation and abort
    /// row, and the round's permit are kept; one public `no-release-successor` row is
    /// added, so the reservation stays counted as a possible exposure. Refused with
    /// `no-release-successor-state` unless the round is aborted after a reservation
    /// (so also when released or already skipped), and with `stale-parent` unless the
    /// head is still the round's parent. The next round names the returned
    /// `release_id` as both `parent_release` and `supersedes`.
    pub fn skip(&mut self, context: &Context, attempt: Id) -> Result<SkipCertificate> {
        let id = context.id()?;
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        type Row = (String, Option<Vec<u8>>, Option<Vec<u8>>);
        let row: Option<Row> = database(
            tx.query_row(
                "SELECT phase,root,permit FROM rounds WHERE id=?1",
                [id.as_slice()],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional(),
        )?;
        let (phase, root, permit) = row.ok_or(ContractError("unknown-round"))?;
        ensure(phase == "aborted", "no-release-successor-state")?;
        let (Some(root), Some(permit)) = (root, permit) else {
            return Err(ContractError("no-release-successor-state"));
        };
        let permit: Permit = parse(&permit)?;
        let root = id_from(root)?;
        ensure(
            permit.context == id && permit.accepted_root == root,
            "no-release-successor-state",
        )?;
        ensure(head_of(&tx)?.id()? == context.parent.id()?, "stale-parent")?;
        let successor = skip_successor(&context.parent)?;
        let child = successor.id()?;
        record_observation(
            &tx,
            id,
            permit.release_id,
            "public",
            SKIP_OBSERVATION,
            &serde_json::json!({ "successor": hex(&child) }),
        )?;
        let mut certificate = SkipCertificate {
            version: SKIP_CERTIFICATE_VERSION.into(),
            relation_id: context.relation_id,
            proof_key: context.proof_key,
            key_epoch: context.key_epoch,
            context: id,
            session: context.session,
            round: context.round,
            parent: context.parent.id()?,
            child,
            accepted_root: root,
            release_id: permit.release_id,
            observation: SKIP_OBSERVATION.into(),
            observer_ledger_root: event_head_of(&tx)?.1,
            predecessor: meta(&tx, "last_certificate")?.map(id_from).transpose()?,
            writer_epoch: self.epoch,
            authority: self.authority.verifying_key().to_bytes(),
            signature: vec![],
        };
        certificate.signature = sign(&self.authority, certificate.body()?);
        set_meta(&tx, "last_certificate", &certificate.id()?)?;
        database(tx.execute(
            "INSERT INTO skips VALUES (?1,?2,?3,?4,?5)",
            params![
                permit.release_id.as_slice(),
                id.as_slice(),
                certificate.parent.as_slice(),
                child.as_slice(),
                encoded(&certificate)?
            ],
        ))?;
        database(tx.execute(
            "UPDATE rounds SET phase='skipped' WHERE id=?1",
            [id.as_slice()],
        ))?;
        database(tx.execute(
            "UPDATE meta SET value=?1 WHERE name='head'",
            [encoded(&successor)?],
        ))?;
        database(tx.execute(
            "INSERT OR IGNORE INTO attempts VALUES (?1,?2,'skipped')",
            params![id.as_slice(), attempt.as_slice()],
        ))?;
        append_event(&tx, id, "round-skipped", permit.release_id)?;
        fault_point("D1");
        database(tx.commit())?;
        Ok(certificate)
    }
    /// Store the accountant root for one round after the observer accountants replayed
    /// its first `replayed` rows in ordinal order (OS-06 accountant bridge), and mark
    /// exactly those rows `accounted`. Rows committed after the bridge read them stay
    /// `recorded`, so a later replay that covers them is still accepted. Idempotent for
    /// the same root over the same rows. A different root is accepted only when the
    /// replay covers more rows than are already accounted; otherwise it is refused with
    /// `accountant-root-conflict`. A replay claiming more rows than the round holds is
    /// refused with `accountant-replay-rows`. Refused with `release-identity-conflict`
    /// when rows of rounds on the same parent carry more than one release ID. The
    /// receipt and the release certificate do not carry the root (S01 handoff).
    pub fn mark_accounted(&mut self, context: Id, root: Id, replayed: u64) -> Result<()> {
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let encoded_context: Option<Vec<u8>> = database(
            tx.query_row(
                "SELECT context FROM rounds WHERE id=?1",
                [context.as_slice()],
                |r| r.get(0),
            )
            .optional(),
        )?;
        let parent = parse::<Context>(&encoded_context.ok_or(ContractError("unknown-round"))?)?
            .parent
            .id()?;
        let (rows, accounted): (u64, u64) = database(tx.query_row(
            "SELECT count(*), COALESCE(SUM(status='accounted'),0) FROM observations WHERE round=?1",
            [context.as_slice()],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ))?;
        ensure(rows > 0 && replayed > 0, "missing-observation")?;
        ensure(replayed <= rows, "accountant-replay-rows")?;
        // Rule 2 (bridge side): every row of every round on this parent names one release.
        let mut query = database(tx.prepare(
            "SELECT r.context, o.release FROM observations o JOIN rounds r ON o.round=r.id",
        ))?;
        let all: Vec<(Vec<u8>, Vec<u8>)> = database(
            query
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                .and_then(|rows| rows.collect()),
        )?;
        drop(query);
        let mut releases = std::collections::BTreeSet::new();
        for (c, release) in all {
            if parse::<Context>(&c)?.parent.id()? == parent {
                releases.insert(release);
            }
        }
        ensure(releases.len() == 1, "release-identity-conflict")?;
        let old: Option<Vec<u8>> = database(tx.query_row(
            "SELECT accountant_root FROM rounds WHERE id=?1",
            [context.as_slice()],
            |r| r.get(0),
        ))?;
        // Accounted rows are always an ordinal prefix, so `accounted` rows are the rows
        // the stored root covers.
        ensure(
            replayed > accounted || (replayed == accounted && old.as_deref() == Some(&root[..])),
            "accountant-root-conflict",
        )?;
        database(tx.execute(
            "UPDATE rounds SET accountant_root=?1 WHERE id=?2",
            params![root.as_slice(), context.as_slice()],
        ))?;
        database(tx.execute(
            "UPDATE observations SET status='accounted' WHERE rowid IN \
             (SELECT rowid FROM observations WHERE round=?1 ORDER BY ordinal,rowid LIMIT ?2)",
            params![context.as_slice(), replayed],
        ))?;
        database(tx.commit())
    }
    /// Hand the authority role to `new` (OS-17). Both keys sign the record; the ledger
    /// binding moves to the new key, so the old key can no longer open this ledger.
    /// Refused while any round is open, frozen or observing.
    pub fn rotate_authority(&mut self, new: &SigningKey) -> Result<RotationRecord> {
        let tx = database(Transaction::new_unchecked(
            &self.connection,
            TransactionBehavior::Immediate,
        ))?;
        self.fence(&tx)?;
        let active: bool = database(tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM rounds WHERE phase IN ('open','frozen','observing'))",
            [],
            |r| r.get(0),
        ))?;
        ensure(!active, "rotation-with-active-round")?;
        let (sequence, previous): (u64, Id) = match database(
            tx.query_row(
                "SELECT sequence,record FROM rotations ORDER BY sequence DESC LIMIT 1",
                [],
                |r| Ok((r.get::<_, u64>(0)?, r.get::<_, Vec<u8>>(1)?)),
            )
            .optional(),
        )? {
            None => (1, ZERO),
            Some((s, r)) => (s + 1, parse::<RotationRecord>(&r)?.id()?),
        };
        let mut record = RotationRecord {
            version: 1,
            sequence,
            old: self.authority.verifying_key().to_bytes(),
            new: new.verifying_key().to_bytes(),
            issuer: self.issuer,
            genesis: self.genesis,
            previous,
            old_signature: vec![],
            new_signature: vec![],
        };
        ensure(record.old != record.new, "rotation-record-scope")?;
        record.old_signature = sign(&self.authority, record.body()?);
        record.new_signature = sign(new, record.body()?);
        database(tx.execute(
            "INSERT INTO rotations(sequence,record) VALUES (?1,?2)",
            params![sequence, encoded(&record)?],
        ))?;
        set_meta(
            &tx,
            "binding",
            &Self::binding(new, self.issuer, self.genesis)?,
        )?;
        append_event(&tx, ZERO, "authority-rotated", record.id()?)?;
        fault_point("R1");
        database(tx.commit())?;
        self.authority = new.clone();
        Ok(record)
    }
    pub fn release_count(&self) -> Result<u32> {
        self.released_count()
    }
    pub fn recovered(&self, context: &Context) -> Result<Option<Released>> {
        Ok(self.round(context.id()?)?.and_then(|r| r.result))
    }
}

#[cfg(test)]
thread_local! {
    /// Test hook run once by [`Ledger::observe_sum`] between its first phase read and
    /// its write transaction, so a test can commit a concurrent abort in that gap.
    pub(crate) static OBSERVE_SUM_GAP: std::cell::RefCell<Option<Box<dyn FnOnce()>>> =
        const { std::cell::RefCell::new(None) };
}

/// Decode a reconstructed offset aggregate into (weighted sum, denominator, model).
pub(crate) fn decode_sum(context: &Context, scalar: Scalar) -> Result<(i64, u32, i64)> {
    let bytes = scalar.into_bigint().to_bytes_le();
    ensure(
        bytes[8..].iter().all(|b| *b == 0),
        "aggregate-range-overflow",
    )?;
    let encoded_sum = u64::from_le_bytes(
        bytes[..8]
            .try_into()
            .map_err(|_| ContractError("aggregate-integer"))?,
    );
    let denominator: u32 = context.weights.iter().sum();
    ensure(
        encoded_sum <= 160 * u64::from(denominator),
        "aggregate-range-overflow",
    )?;
    let sum = i64::try_from(encoded_sum).map_err(|_| ContractError("aggregate-integer"))?
        - 80 * i64::from(denominator);
    let model = i64::try_from(round_even(sum.into(), denominator.into())?)
        .map_err(|_| ContractError("aggregate-rounding"))?;
    Ok((sum, denominator, model))
}
