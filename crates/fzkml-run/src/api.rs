//! Operator run API (OS-10 (#198)): signed manifest, signed `hello`, and the four
//! operations `start`, `status`, `cancel`, `resume`. Schemas: `specs/run/run-api-v1.json`
//! and `specs/run/run-event-v1.json`. Every state change emits exactly one hash-chained
//! event, written in the same ledger transaction as the change.
use crate::keys::Enrollment;
use crate::{Result, ensure, hash, profile, sign, verify};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    Availability, Context, Contribution, Credential, Event, Id, Ledger, LedgerRead, Parameters,
    ReleaseBinding, State, VerifiedAdmission, Verifier, hex, verify_encryption_keys,
};
use serde::{Deserialize, Serialize};

pub const MANIFEST_VERSION: &str = "fzkml-run-manifest-v1";
pub const HELLO_VERSION: &str = "fzkml-hello-v1";
/// v2 since DEC-9 (#234): `release` carries the release id and model only and refuses
/// unknown fields; a v1 status also carried `certificate_id`, `weighted_sum` and
/// `denominator`.
pub const STATUS_VERSION: &str = "fzkml-run-status-v2";
pub const OPERATIONS: [&str; 5] = ["hello", "start", "status", "cancel", "resume"];

/// Model identifiers of a run (OS-33 (#220)): model ID, model version, optimizer ID and
/// initialization digest, each as registered in `specs/models/model-registry-v1.json`.
/// Since Context/State v2 (OS-27 (#215), DEC-7) the proved context binds them
/// (`State.model_id`, `model_version`, `optimizer`, `initialization`); the manifest copy
/// must equal what the context binds, and `start` refuses any difference.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelBinding {
    pub model_id: String,
    pub version: String,
    pub optimizer: String,
    pub initialization_digest: String,
}
/// The checked-in model registry, embedded so `start` reads no file at run time.
const MODEL_REGISTRY: &str = include_str!(concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../specs/models/model-registry-v1.json"
));
impl ModelBinding {
    /// Registered models: one entry per `models[]` row whose optimizer is registered.
    pub fn registered() -> Result<Vec<Self>> {
        let registry: serde_json::Value = serde_json::from_str(MODEL_REGISTRY)
            .map_err(|_| ContractError("unregistered-model"))?;
        let optimizers: Vec<&str> = registry["optimizers"]
            .as_array()
            .map(|a| a.iter().filter_map(|o| o["id"].as_str()).collect())
            .unwrap_or_default();
        let mut models = Vec::new();
        for row in registry["models"].as_array().into_iter().flatten() {
            let field = |name: &str| row[name].as_str().map(String::from);
            if let (Some(model_id), Some(version), Some(optimizer), Some(digest)) = (
                field("model_id"),
                field("version"),
                field("optimizer"),
                field("initialization_digest"),
            ) {
                if optimizers.contains(&optimizer.as_str()) {
                    models.push(Self {
                        model_id,
                        version,
                        optimizer,
                        initialization_digest: digest,
                    });
                }
            }
        }
        Ok(models)
    }
    /// What a v2 state binds, in the registry's notation.
    pub fn of_state(state: &State) -> Self {
        Self {
            model_id: state.model_id.clone(),
            version: state.model_version.clone(),
            optimizer: state.optimizer.clone(),
            initialization_digest: format!("sha256:{}", hex(&state.initialization)),
        }
    }
    /// The pilot-a1 model (`pilot-a1-scalar`, version 1).
    pub fn pilot() -> Result<Self> {
        Self::registered()?
            .into_iter()
            .find(|m| m.model_id == "pilot-a1-scalar" && m.version == "1")
            .ok_or(ContractError("unregistered-model"))
    }
}

/// Authority-signed run manifest. Since Context/State v2 (OS-27 (#215), DEC-7) profile
/// digest, relation, key epoch and the model identifiers are bound by the proved context;
/// the manifest repeats them and `start` refuses a manifest whose copy differs.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub version: String,
    pub profile: String,
    pub registry_profile: String,
    pub relation_id: Id,
    pub proof_key: Id,
    pub key_epoch: u32,
    pub session: Id,
    pub context: Context,
    /// Keys allowed to start, cancel, resume and read the full status.
    pub operators: Vec<[u8; 32]>,
    pub coordinator: [u8; 32],
    /// Enrollment validity in seconds (OS-11); a manifest value, no default proposed.
    pub enrollment_validity_seconds: u64,
    /// Registered model identifiers (OS-33 (#220)); `start` refuses any other, and any
    /// that differ from `context.parent` (`manifest-context-mismatch`).
    pub model: ModelBinding,
    /// Ed25519 signatures by recipient i over its HPKE public key
    /// `context.recipient_encryption_keys[i]` for this session (`recipient-encryption-key-v1`).
    pub recipient_encryption_certificates: [Vec<u8>; 3],
    #[serde(default)]
    pub retired_issuers: Vec<[u8; 32]>,
    pub signature: Vec<u8>,
}
impl Manifest {
    fn body(&self) -> Result<Id> {
        let mut unsigned = self.clone();
        unsigned.signature = vec![];
        hash("run-manifest-v1", &unsigned)
    }
    pub fn run_id(&self) -> Result<Id> {
        hash("run-id-v1", &self.body()?)
    }
    pub fn sign(&mut self, authority: &SigningKey) -> Result<()> {
        self.signature = sign(authority, self.body()?);
        Ok(())
    }
    pub fn binding(&self) -> Result<ReleaseBinding> {
        Ok(ReleaseBinding {
            profile: self.profile.clone(),
            relation_id: self.relation_id,
            key_epoch: self.key_epoch,
            run_id: self.run_id()?,
        })
    }
    pub fn encode(&self) -> Result<Vec<u8>> {
        serde_json::to_vec(self).map_err(|_| ContractError("manifest-encoding"))
    }
    pub fn decode(bytes: &[u8]) -> Result<Self> {
        ensure(bytes.len() <= 65_536, "manifest-encoding")?;
        serde_json::from_slice(bytes).map_err(|_| ContractError("manifest-encoding"))
    }
    /// Everything `start` checks before anything is written.
    pub fn check(&self) -> Result<()> {
        ensure(self.version == MANIFEST_VERSION, "manifest-version")?;
        ensure(
            self.profile == profile::PROFILE && self.registry_profile == profile::REGISTRY_PROFILE,
            "unsupported-profile",
        )?;
        ensure(
            ModelBinding::registered()?.contains(&self.model),
            "unregistered-model",
        )?;
        // OS-33 (#220) in-proof half: the proved context's model identifiers are
        // registry rows (`unregistered-model`, `initialization-digest-mismatch`) ...
        self.context.parent.registered_model()?;
        // ... and the manifest says the same as the context it signs.
        ensure(
            ModelBinding::of_state(&self.context.parent) == self.model,
            "manifest-context-mismatch",
        )?;
        ensure(
            self.relation_id == Parameters::relation_id()?
                && self.context.relation_id == self.relation_id,
            "relation-mismatch",
        )?;
        ensure(
            self.context.session == self.session
                && self.context.proof_key == self.proof_key
                && self.context.key_epoch == self.key_epoch,
            "manifest-context-mismatch",
        )?;
        profile::check(&self.context)?;
        verify_encryption_keys(&self.context, &self.recipient_encryption_certificates)?;
        ensure(
            !self.retired_issuers.contains(&self.context.issuer),
            "retired-issuer",
        )?;
        let roles = [
            self.context.recipients[0],
            self.context.recipients[1],
            self.context.recipients[2],
            self.context.issuer,
            self.context.authority,
        ];
        ensure(
            !self.operators.is_empty() && self.operators.len() <= 8,
            "unauthorized-operator",
        )?;
        for (i, key) in self.operators.iter().chain([&self.coordinator]).enumerate() {
            ensure(!roles.contains(key), "operator-role-key-reuse")?;
            ensure(
                !self.operators[..i.min(self.operators.len())].contains(key),
                "operator-role-key-reuse",
            )?;
        }
        verify(self.context.authority, self.body()?, &self.signature)
    }
    /// The HPKE public key of recipient `index` (1..=3) a client seals to (OS-28 (#216)):
    /// the proved context's key, which `check` has verified the recipient certified.
    pub fn encryption_key(&self, index: u8) -> Result<[u8; 32]> {
        ensure((1..=3).contains(&index), "recipient-index")?;
        Ok(self.context.recipient_encryption_keys[index as usize - 1])
    }
    /// The fixed key a role must present in `hello`; `None` for clients (enrollment).
    pub fn role_key(&self, role: &str) -> Result<Option<[u8; 32]>> {
        Ok(Some(match role {
            "authority" => self.context.authority,
            "coordinator" => self.coordinator,
            "recipient-1" => self.context.recipients[0],
            "recipient-2" => self.context.recipients[1],
            "recipient-3" => self.context.recipients[2],
            "client" | "operator" | "verifier" => return Ok(None),
            _ => return Err(ContractError("unknown-role")),
        }))
    }
}

/// Signed handshake and request envelope. `operation` is `hello` for a role connection
/// and one of the four operations for an operator request.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hello {
    pub version: String,
    pub profile: String,
    pub relation_id: Id,
    pub proof_key: Id,
    pub key_epoch: u32,
    pub run_id: Id,
    pub role: String,
    pub key: [u8; 32],
    pub operation: String,
    pub signature: Vec<u8>,
}
impl Hello {
    fn body(&self) -> Result<Id> {
        hash(
            "run-hello-v1",
            &(
                &self.version,
                &self.profile,
                self.relation_id,
                self.proof_key,
                self.key_epoch,
                self.run_id,
                &self.role,
                self.key,
                &self.operation,
            ),
        )
    }
    pub fn new(manifest: &Manifest, role: &str, operation: &str, key: &SigningKey) -> Result<Self> {
        let mut hello = Self {
            version: HELLO_VERSION.into(),
            profile: manifest.profile.clone(),
            relation_id: manifest.relation_id,
            proof_key: manifest.proof_key,
            key_epoch: manifest.key_epoch,
            run_id: manifest.run_id()?,
            role: role.into(),
            key: key.verifying_key().to_bytes(),
            operation: operation.into(),
            signature: vec![],
        };
        hello.resign(key)?;
        Ok(hello)
    }
    pub fn resign(&mut self, key: &SigningKey) -> Result<()> {
        self.signature = sign(key, self.body()?);
        Ok(())
    }
    /// Negotiation check, in a fixed order so the first mismatch names the code.
    pub fn check(&self, manifest: &Manifest) -> Result<()> {
        ensure(
            self.version == HELLO_VERSION && OPERATIONS.contains(&self.operation.as_str()),
            "hello-version",
        )?;
        ensure(self.profile == manifest.profile, "profile-mismatch")?;
        ensure(
            self.relation_id == manifest.relation_id,
            "relation-mismatch",
        )?;
        ensure(self.proof_key == manifest.proof_key, "unknown-proof-key")?;
        ensure(self.key_epoch == manifest.key_epoch, "key-epoch-mismatch")?;
        ensure(self.run_id == manifest.run_id()?, "run-mismatch")?;
        if let Some(expected) = manifest.role_key(&self.role)? {
            ensure(self.key == expected, "unknown-role-key")?;
        }
        if self.role == "operator" {
            ensure(
                manifest.operators.contains(&self.key),
                "unauthorized-operator",
            )?;
        }
        verify(self.key, self.body()?, &self.signature)
    }
    fn operator(&self, manifest: &Manifest, operation: &str) -> Result<()> {
        ensure(
            self.role == "operator" && self.operation == operation,
            "unauthorized-operator",
        )?;
        self.check(manifest)
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct SubmissionStatus {
    pub serial: String,
    pub state: String,
    pub code: Option<String>,
    pub explanation: Option<String>,
}
/// Release as operator and client keys see it (DEC-9, #234): release id and model only.
/// The weighted sum and denominator stay in the coordinator view (ledger, receipt). The
/// certificate id is left out too: it hashes the weighted sum, a value small enough to
/// recover by enumeration from the id and fields these keys can read (events, manifest).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReleaseStatus {
    pub release_id: String,
    pub model: i64,
}
/// Status document (`run-api-v1.json#/$defs/status`). `release` and `outbox` are `none`
/// until OS-12's release table and outbox hold a row for this run.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Status {
    pub version: String,
    pub run_id: String,
    pub profile: String,
    pub view: String,
    pub phase: String,
    pub submissions: Vec<SubmissionStatus>,
    pub release: Option<ReleaseStatus>,
    pub outbox: String,
    pub disclosure_class: String,
    pub retry_safe: bool,
    pub terminal: bool,
    pub next_action: String,
    pub evidence_scope: String,
    pub export: String,
    pub event_head: String,
}

/// Human explanation for codes a submitter or operator commonly sees (OS-16 (#204)).
pub fn explain(code: &str) -> &'static str {
    match code {
        "enrollment-expired" => {
            "The client's enrollment is outside its validity window at the authority's clock; re-enroll and resubmit."
        }
        "enrollment-out-of-scope" => {
            "The enrollment names another run session or role; enroll for this run."
        }
        "revoked-credential" => "The issuer revoked this credential; it cannot contribute.",
        "credential-expired" => "The credential's round range excludes this round.",
        "uninvited-credential" => "The serial is not on this run's client roster.",
        "invalid-private-transition-proof" => {
            "The Groth16 proof does not verify for this context; the client must re-prove."
        }
        "payload-availability-incomplete" | "availability-scope" => {
            "Not every recipient acknowledged the private packet; redeliver packets, then resubmit."
        }
        "closed-or-stale-admission" => "The round is no longer open for admission.",
        "duplicate-submission" => {
            "A different contribution for this serial was already accepted; only exact retries succeed."
        }
        "entity-contribution-quota" => "This entity already contributed in this round.",
        "role-key-reuse" => "The client key equals a recipient, issuer or authority key.",
        "verification-queue-full" => {
            "The role has as many waiting submissions or reserved bytes as it accepts; nothing was verified or recorded. Run the same client command again."
        }
        "connection-limit" => {
            "The role serves as many connections as it accepts; nothing was verified or recorded. Run the same command again."
        }
        "role-unavailable" => {
            "A role process did not answer on its socket; check that it runs (runbook: recipient stopped, authority stopped). With the authority stopped, read status with --ledger."
        }
        "stale-ledger" => {
            "The ledger is older than the signed checkpoint; restore a newer backup (runbook: ledger restore refused)."
        }
        "missing-release" => {
            "The ledger lacks a release the checkpoint names; restore a newer backup (runbook: ledger restore refused)."
        }
        "stale-writer-fenced" => {
            "Another authority opened the ledger after this one; stop this process (runbook: authority stopped)."
        }
        "unknown-role-key" => "The signing key is not the manifest's key for this role.",
        "unauthorized-operator" => "The operator key is not listed in the run manifest.",
        "socket-directory" => {
            "The sockets directory must exist as a real directory with mode 0700; create it with `install -d -m 0700 run`."
        }
        "private-file-permissions" => {
            "A role key file is readable by group or others; it must be mode 0600 (chmod 600)."
        }
        "parent-already-released" => {
            "Another run already released from this parent; this run cannot release."
        }
        "recipient-forget-not-terminal" => {
            "The round is not released, aborted or skipped; a recipient forgets a round only after it ends (runbook: forget a round's recipient shares)."
        }
        "no-release-successor-state" => {
            "Only a round that aborted after reserving a disclosure, and whose parent came from a release, can be skipped (runbook: disclosure reserved, round aborted)."
        }
        "recipient-store-in-use" => {
            "A recipient process holds this store open; stop it, then forget again (runbook: forget a round's recipient shares)."
        }
        _ => "See specs/rejection-codes-v1.json and the runbook.",
    }
}

fn run_and_manifest(ledger: &impl LedgerRead, run_id: Id) -> Result<(Manifest, Id)> {
    let run = ledger.run(run_id)?.ok_or(ContractError("unknown-run"))?;
    Ok((Manifest::decode(&run.manifest)?, run.context))
}

/// `start`: idempotent for the identical manifest; the operator's hello is checked against
/// the manifest before anything is written, so a mismatch never opens a round.
pub fn start(ledger: &mut Ledger, manifest: &Manifest, hello: &Hello) -> Result<(Id, bool)> {
    manifest.check()?;
    hello.operator(manifest, "start")?;
    let created =
        ledger.register_run(&manifest.encode()?, &manifest.binding()?, &manifest.context)?;
    Ok((manifest.run_id()?, created))
}

/// Read-only. Operators see everything; a client (hello role `client` plus its own
/// credential) sees only its own submission.
pub fn status(
    ledger: &impl LedgerRead,
    hello: &Hello,
    credential: Option<&Credential>,
) -> Result<Status> {
    let (manifest, context_id) = run_and_manifest(ledger, hello.run_id)?;
    let own = if hello.role == "operator" {
        hello.operator(&manifest, "status")?;
        None
    } else {
        ensure(
            hello.role == "client" && hello.operation == "status",
            "unauthorized-reader",
        )?;
        let credential = credential.ok_or(ContractError("unauthorized-reader"))?;
        ensure(
            credential.public_key == hello.key && credential.verify(&manifest.context).is_ok(),
            "unauthorized-reader",
        )?;
        hello.check(&manifest)?;
        Some(credential.serial)
    };
    build_status(ledger, &manifest, context_id, own)
}

pub(crate) fn build_status(
    ledger: &impl LedgerRead,
    manifest: &Manifest,
    context_id: Id,
    own: Option<Id>,
) -> Result<Status> {
    let round = ledger
        .round(context_id)?
        .ok_or(ContractError("unknown-round"))?;
    let recorded = ledger.submissions(context_id)?;
    let mut submissions = Vec::new();
    for serial in manifest.context.clients {
        if own.is_some_and(|o| o != serial) {
            continue;
        }
        let found = recorded.iter().find(|s| s.serial == serial);
        let (state, code) = match found {
            Some(s) => (s.state.clone(), s.code.clone()),
            None => ("pending".into(), None),
        };
        submissions.push(SubmissionStatus {
            serial: hex(&serial),
            explanation: code.as_deref().map(|c| explain(c).to_string()),
            state,
            code,
        });
    }
    let release = ledger.release_for(context_id)?;
    let outbox = match &release {
        None => "none".to_string(),
        Some(r) => ledger
            .outbox()?
            .into_iter()
            .find(|o| o.release_id == r.release_id)
            .map(|o| o.state)
            .unwrap_or_else(|| "none".into()),
    };
    let disclosure_class = ledger.disclosure_class(context_id)?;
    let accepted = recorded.iter().filter(|s| s.state == "accepted").count();
    let consumed = round.phase != "released"
        && round.phase != "aborted"
        && round.phase != "skipped"
        && ledger.current_head()?.id()? != manifest.context.parent.id()?;
    let (terminal, retry_safe, next_action) = match round.phase.as_str() {
        _ if consumed => (
            true,
            false,
            "Parent state already consumed by another release; start a new run from the current head.".to_string(),
        ),
        "open" if accepted < 3 => (
            false,
            true,
            format!("Await submissions: {accepted} of 3 accepted. Retrying a submission is safe."),
        ),
        "open" => (false, true, "Freeze the accepted set.".into()),
        "frozen" => (false, true, "Reserve the disclosure (permit).".into()),
        "observing" => (
            false,
            true,
            "Collect at least two aggregate shares and finish; finish is idempotent.".into(),
        ),
        "released" if outbox == "pending" => (
            true,
            true,
            "Run `fzkml-run resume` to publish the committed release (same release id).".into(),
        ),
        "released" => (true, true, "None: released and published.".into()),
        "aborted" => (
            true,
            false,
            "None for this run. Disclosure class is retained; see the runbook section 'disclosure reserved, round aborted'.".into(),
        ),
        "skipped" => (
            true,
            false,
            "None for this run: skipped without a release. Disclosure class is retained; derive the next round with `fzkml-run next-round`.".into(),
        ),
        _ => (false, false, "Unknown phase; stop and escalate.".into()),
    };
    Ok(Status {
        version: STATUS_VERSION.into(),
        run_id: hex(&manifest.run_id()?),
        profile: manifest.profile.clone(),
        view: if own.is_some() { "client" } else { "operator" }.into(),
        phase: round.phase,
        submissions,
        release: release.map(|r| ReleaseStatus {
            release_id: hex(&r.release_id),
            model: r.certificate.model,
        }),
        outbox,
        disclosure_class,
        retry_safe,
        terminal,
        next_action,
        evidence_scope:
            "local synthetic round; one host, one user; no independence claimed (DEC-6)".into(),
        export: "none".into(),
        event_head: hex(&ledger.event_head()?),
    })
}

/// `cancel`: abort the round; refused with `immutable-release-decision` after release.
/// The reason is public (`operator-cancel`): it does not depend on the clean sum.
pub fn cancel(ledger: &mut Ledger, hello: &Hello) -> Result<Status> {
    let (manifest, context_id) = run_and_manifest(ledger, hello.run_id)?;
    hello.operator(&manifest, "cancel")?;
    ledger.abort(
        &manifest.context,
        hash("cancel-attempt-v1", &hello.signature)?,
        "operator-cancel",
    )?;
    build_status(ledger, &manifest, context_id, None)
}

/// `resume`: re-enter after any stop. Publishes a committed but unpublished release
/// (OS-12 worker); otherwise changes nothing and emits no event.
pub fn resume(ledger: &mut Ledger, hello: &Hello, publish_dir: &std::path::Path) -> Result<Status> {
    let (manifest, context_id) = run_and_manifest(ledger, hello.run_id)?;
    hello.operator(&manifest, "resume")?;
    crate::commit::publish_pending(ledger, publish_dir)?;
    build_status(ledger, &manifest, context_id, None)
}

/// Events of one run, after verifying the whole chain in the file.
pub fn events(ledger: &impl LedgerRead, run_id: Id) -> Result<Vec<Event>> {
    let (_, context_id) = run_and_manifest(ledger, run_id)?;
    ledger.verify_events()?;
    ledger.events(Some(context_id))
}

/// Admission with enrollment (OS-11) and rejection recording: a refused submission is
/// recorded so `status` reports `rejected` with its code instead of `pending`.
#[allow(clippy::too_many_arguments)]
pub fn submit(
    ledger: &mut Ledger,
    verifier: &Verifier,
    manifest: &Manifest,
    contribution: &Contribution,
    acks: &[Availability],
    enrollment: &Enrollment,
    now: u64,
) -> Result<()> {
    let checked = authorize(manifest, contribution, enrollment, now)
        .and_then(|_| verify_submission(verifier, manifest, contribution, acks));
    commit_submission(ledger, manifest, contribution, checked)
}

/// First step of `submit`, before any proof is checked: the client key is allowed in
/// this context and its enrollment holds at `now`.
pub fn authorize(
    manifest: &Manifest,
    contribution: &Contribution,
    enrollment: &Enrollment,
    now: u64,
) -> Result<()> {
    let context = &manifest.context;
    profile::check_client_key(context, contribution.credential.public_key)?;
    enrollment.check(
        context.issuer,
        &manifest.retired_issuers,
        manifest.session,
        "client",
        contribution.credential.public_key,
        now,
    )
}

/// Second step: the proof and the acknowledgements. Needs no ledger, so the authority
/// runs it outside its state lock on a bounded number of workers (#77).
pub fn verify_submission(
    verifier: &Verifier,
    manifest: &Manifest,
    contribution: &Contribution,
    acks: &[Availability],
) -> Result<VerifiedAdmission> {
    VerifiedAdmission::verify(
        verifier,
        manifest.context.clone(),
        contribution.clone(),
        acks.to_vec(),
    )
}

/// Last step: commit a verified submission, or record why it was refused. The ledger
/// checks epoch, deadline, phase, parent, revocation and uniqueness again.
pub fn commit_submission(
    ledger: &mut Ledger,
    manifest: &Manifest,
    contribution: &Contribution,
    checked: Result<VerifiedAdmission>,
) -> Result<()> {
    let context = &manifest.context;
    match checked.and_then(|verified| ledger.commit_verified_admission(&verified)) {
        Ok(()) => Ok(()),
        Err(ContractError(code))
            if code == "durable-ledger-operation" || code == "stale-writer-fenced" =>
        {
            Err(ContractError(code))
        }
        Err(ContractError(code)) => {
            if context.index(contribution.credential.serial).is_ok() {
                ledger.reject(context, contribution.credential.serial, code)?;
            }
            Err(ContractError(code))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::Kit;
    use fzkml_core::aggregation::LedgerView;

    fn operator(kit: &Kit, operation: &str) -> Hello {
        Hello::new(&kit.manifest, "operator", operation, &kit.operator).unwrap()
    }

    #[test]
    fn start_twice_same_manifest_same_run_id() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        let (a, created) = start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let head = ledger.event_head().unwrap();
        let (b, again) = start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        assert!(created && !again);
        assert_eq!(a, b);
        assert_eq!(ledger.event_head().unwrap(), head);
        assert_eq!(ledger.runs().unwrap().len(), 1);
    }

    #[test]
    fn start_same_session_different_manifest_rejected() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let mut other = kit.manifest.clone();
        other.enrollment_validity_seconds += 1;
        other.sign(&kit.authority).unwrap();
        let hello = Hello::new(&other, "operator", "start", &kit.operator).unwrap();
        assert_eq!(
            start(&mut ledger, &other, &hello).err(),
            Some(ContractError("run-session-equivocation"))
        );
    }

    #[test]
    fn status_distinguishes_pending_accepted_rejected() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        kit.submit(&mut ledger, 0).unwrap();
        // Client 1 presents an expired enrollment: rejected with a registry code.
        let expired = kit.enrollment(1, 0, 10);
        assert_eq!(
            kit.submit_with(&mut ledger, 1, &expired).err(),
            Some(ContractError("enrollment-expired"))
        );
        let status = status(&ledger, &operator(&kit, "status"), None).unwrap();
        let states: Vec<_> = status
            .submissions
            .iter()
            .map(|s| s.state.as_str())
            .collect();
        assert_eq!(states, ["accepted", "rejected", "pending"]);
        assert_eq!(
            status.submissions[1].code.as_deref(),
            Some("enrollment-expired")
        );
        assert_eq!(status.phase, "open");
        assert_eq!((&status.release, status.outbox.as_str()), (&None, "none"));
        println!("{}", serde_json::to_string_pretty(&status).unwrap());
    }

    #[test]
    fn resume_is_noop_in_every_phase() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let out = kit.dir().join("published");
        let check = |ledger: &mut Ledger, kit: &Kit| {
            let head = ledger.event_head().unwrap();
            let before = status(ledger, &operator(kit, "status"), None).unwrap();
            let after = resume(ledger, &operator(kit, "resume"), &out).unwrap();
            assert_eq!(ledger.event_head().unwrap(), head, "phase {}", before.phase);
            assert_eq!(before, after);
            println!("{}", serde_json::to_string(&after).unwrap());
        };
        check(&mut ledger, &kit);
        kit.admit_all(&mut ledger);
        check(&mut ledger, &kit);
        let (root, accepted) = ledger.freeze(&kit.context).unwrap();
        check(&mut ledger, &kit);
        let permit = ledger.reserve(&kit.context, root, [1; 32]).unwrap();
        check(&mut ledger, &kit);
        let shares: Vec<_> = kit
            .recipients
            .iter()
            .map(|r| r.aggregate(&kit.context, &permit, &accepted).unwrap())
            .collect();
        ledger
            .finish(&kit.context, &permit, &shares, [1; 32])
            .unwrap();
        // The first resume after commit publishes (a state change); the next is a no-op.
        resume(&mut ledger, &operator(&kit, "resume"), &out).unwrap();
        check(&mut ledger, &kit);
        // Aborted run: separate session.
        let kit2 = Kit::new();
        let mut ledger2 = kit2.writer();
        start(&mut ledger2, &kit2.manifest, &operator(&kit2, "start")).unwrap();
        cancel(&mut ledger2, &operator(&kit2, "cancel")).unwrap();
        check(&mut ledger2, &kit2);
    }

    #[test]
    fn status_non_operator_key_unauthorized() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let stranger = SigningKey::generate(&mut rand::rngs::OsRng);
        let hello = Hello::new(&kit.manifest, "operator", "status", &stranger).unwrap();
        assert_eq!(
            status(&ledger, &hello, None).err(),
            Some(ContractError("unauthorized-operator"))
        );
        let as_recipient = Hello::new(
            &kit.manifest,
            "recipient-1",
            "status",
            &kit.recipient_keys[0],
        )
        .unwrap();
        assert_eq!(
            status(&ledger, &as_recipient, None).err(),
            Some(ContractError("unauthorized-reader"))
        );
        let client = Hello::new(&kit.manifest, "client", "status", &kit.client_keys[0]).unwrap();
        assert_eq!(
            status(&ledger, &client, None).err(),
            Some(ContractError("unauthorized-reader"))
        );
    }

    #[test]
    fn client_key_cannot_read_other_submission() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        kit.submit(&mut ledger, 0).unwrap();
        kit.submit(&mut ledger, 1).unwrap();
        let hello = Hello::new(&kit.manifest, "client", "status", &kit.client_keys[1]).unwrap();
        let own = status(&ledger, &hello, Some(&kit.clients[1].credential)).unwrap();
        assert_eq!(own.view, "client");
        assert_eq!(own.submissions.len(), 1);
        assert_eq!(own.submissions[0].serial, hex(&kit.context.clients[1]));
        // Presenting another client's credential with one's own key is refused.
        assert_eq!(
            status(&ledger, &hello, Some(&kit.clients[0].credential)).err(),
            Some(ContractError("unauthorized-reader"))
        );
    }

    #[test]
    fn hello_profile_mismatch_refused_before_round_open() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        let mut hello = operator(&kit, "start");
        hello.profile = "pilot-a2".into();
        hello.resign(&kit.operator).unwrap();
        assert_eq!(
            start(&mut ledger, &kit.manifest, &hello).err(),
            Some(ContractError("profile-mismatch"))
        );
        assert!(ledger.round(kit.context.id().unwrap()).unwrap().is_none());
        assert!(ledger.events(None).unwrap().is_empty());
    }

    #[test]
    fn hello_relation_or_key_mismatch_refused() {
        let kit = Kit::new();
        let mut hello =
            Hello::new(&kit.manifest, "coordinator", "hello", &kit.coordinator).unwrap();
        hello.check(&kit.manifest).unwrap();
        hello.relation_id[0] ^= 1;
        hello.resign(&kit.coordinator).unwrap();
        assert_eq!(
            hello.check(&kit.manifest).err(),
            Some(ContractError("relation-mismatch"))
        );
        let mut hello =
            Hello::new(&kit.manifest, "coordinator", "hello", &kit.coordinator).unwrap();
        hello.proof_key[0] ^= 1;
        hello.resign(&kit.coordinator).unwrap();
        assert_eq!(
            hello.check(&kit.manifest).err(),
            Some(ContractError("unknown-proof-key"))
        );
        let wrong = Hello::new(&kit.manifest, "coordinator", "hello", &kit.operator).unwrap();
        assert_eq!(
            wrong.check(&kit.manifest).err(),
            Some(ContractError("unknown-role-key"))
        );
    }

    #[test]
    fn hello_key_epoch_mismatch_refused() {
        let kit = Kit::new();
        let mut hello = Hello::new(
            &kit.manifest,
            "recipient-2",
            "hello",
            &kit.recipient_keys[1],
        )
        .unwrap();
        hello.key_epoch += 1;
        hello.resign(&kit.recipient_keys[1]).unwrap();
        assert_eq!(
            hello.check(&kit.manifest).err(),
            Some(ContractError("key-epoch-mismatch"))
        );
    }

    #[test]
    fn cancel_after_release_immutable() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        kit.finish_registered(&mut ledger);
        let head = ledger.event_head().unwrap();
        assert_eq!(
            cancel(&mut ledger, &operator(&kit, "cancel")).err(),
            Some(ContractError("immutable-release-decision"))
        );
        assert_eq!(ledger.event_head().unwrap(), head);
        let status = status(&ledger, &operator(&kit, "status"), None).unwrap();
        assert_eq!(status.phase, "released");
        assert!(status.release.is_some());
    }

    /// DEC-9 (#234): bytes an operator or client key can read carry no weighted sum, no
    /// denominator and no certificate id (which hashes the sum), under any key or value.
    fn assert_no_clean_sum(bytes: &[u8], ledger: &Ledger) {
        let record = ledger.releases().unwrap().pop().unwrap();
        let c = &record.certificate;
        let text = std::str::from_utf8(bytes).unwrap();
        for word in [
            "weighted_sum",
            "denominator",
            "certificate",
            "share",
            "envelope",
        ] {
            assert!(!text.contains(word), "{word} in {text}");
        }
        assert!(
            !text.contains(&hex(&c.id().unwrap())),
            "certificate id in {text}"
        );
        fn numbers(v: &serde_json::Value, out: &mut Vec<i64>) {
            match v {
                serde_json::Value::Number(n) => out.extend(n.as_i64()),
                // Byte arrays (32-byte ids in events) are identifiers, not values.
                serde_json::Value::Array(a) => a
                    .iter()
                    .filter(|x| !x.is_number())
                    .for_each(|x| numbers(x, out)),
                serde_json::Value::Object(o) => o.values().for_each(|x| numbers(x, out)),
                _ => {}
            }
        }
        let mut found = vec![];
        numbers(&serde_json::from_slice(bytes).unwrap(), &mut found);
        assert_ne!(c.weighted_sum, c.model);
        assert!(
            !found.contains(&c.weighted_sum),
            "weighted sum value in {text}"
        );
    }

    #[test]
    fn operator_status_omits_weighted_sum() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let (run_id, _) = start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let released = kit.finish_registered(&mut ledger);
        let status = status(&ledger, &operator(&kit, "status"), None).unwrap();
        assert_eq!(status.view, "operator");
        assert_eq!(
            status.release,
            Some(ReleaseStatus {
                release_id: hex(&released.release_id),
                model: released.model,
            })
        );
        assert_no_clean_sum(&serde_json::to_vec(&status).unwrap(), &ledger);
        // Operator events (JSON) and the human renderings of both.
        let events = events(&ledger, run_id).unwrap();
        assert_no_clean_sum(&serde_json::to_vec(&events).unwrap(), &ledger);
        for text in [
            crate::inspect::human_status(&status),
            crate::inspect::human_events(&events),
        ] {
            assert!(
                !text.contains(&format!("{}/", released.weighted_sum)),
                "{text}"
            );
            assert!(!text.contains("weighted"), "{text}");
        }
        assert_eq!(status.version, STATUS_VERSION);
        // A status read back with the removed fields is refused, not silently accepted.
        let mut value = serde_json::to_value(&status).unwrap();
        value["release"]["weighted_sum"] = serde_json::json!(released.weighted_sum);
        assert!(serde_json::from_value::<Status>(value).is_err());
    }

    #[test]
    fn client_status_omits_weighted_sum() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let released = kit.finish_registered(&mut ledger);
        for i in 0..3 {
            let hello = Hello::new(&kit.manifest, "client", "status", &kit.client_keys[i]).unwrap();
            let own = status(&ledger, &hello, Some(&kit.clients[i].credential)).unwrap();
            assert_eq!(
                (own.view.as_str(), own.phase.as_str()),
                ("client", "released")
            );
            assert_eq!(own.release.as_ref().map(|r| r.model), Some(released.model));
            assert_no_clean_sum(&serde_json::to_vec(&own).unwrap(), &ledger);
            assert!(!crate::inspect::human_status(&own).contains("weighted"));
        }
    }

    #[test]
    fn cancel_after_reservation_records_operator_cancel_and_keeps_rows() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        kit.reserved(&mut ledger);
        let id = kit.context.id().unwrap();
        let reserved = ledger.observations(id).unwrap();
        assert_eq!(reserved.len(), 9);
        let status = cancel(&mut ledger, &operator(&kit, "cancel")).unwrap();
        assert_eq!(status.phase, "aborted");
        assert_eq!(status.disclosure_class, "possibly-exposed-clean-sum");
        let rows = ledger.observations(id).unwrap();
        assert_eq!(rows[..9], reserved[..]);
        assert_eq!(rows.len(), 10);
        assert_eq!(
            (rows[9].observer.as_str(), rows[9].kind.as_str()),
            ("public", "abort-public-reason")
        );
        assert_eq!(rows[9].value, "{\"reason\":\"operator-cancel\"}");
    }

    #[test]
    fn start_manifest_failing_profile_check_unsupported_profile() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        let mut manifest = kit.manifest.clone();
        manifest.context.issuer = manifest.context.authority; // issuer == authority
        manifest.sign(&kit.authority).unwrap();
        let hello = Hello::new(&manifest, "operator", "start", &kit.operator).unwrap();
        assert_eq!(
            start(&mut ledger, &manifest, &hello).err(),
            Some(ContractError("unsupported-profile"))
        );
        let mut manifest = kit.manifest.clone();
        manifest.profile = "pilot-b".into();
        manifest.sign(&kit.authority).unwrap();
        assert_eq!(
            manifest.check().err(),
            Some(ContractError("unsupported-profile"))
        );
    }

    #[test]
    fn manifest_with_unregistered_model_version_refused_at_start() {
        let kit = Kit::new();
        assert_eq!(kit.manifest.model, ModelBinding::pilot().unwrap());
        let mut ledger = kit.writer();
        for change in [
            |m: &mut ModelBinding| m.version = "2".into(),
            |m: &mut ModelBinding| m.model_id = "pilot-a1-other".into(),
            |m: &mut ModelBinding| m.optimizer = "adam-v1".into(),
            |m: &mut ModelBinding| m.initialization_digest = format!("sha256:{}", "0".repeat(64)),
        ] {
            let mut manifest = kit.manifest.clone();
            change(&mut manifest.model);
            manifest.sign(&kit.authority).unwrap();
            let hello = Hello::new(&manifest, "operator", "start", &kit.operator).unwrap();
            assert_eq!(
                start(&mut ledger, &manifest, &hello).err(),
                Some(ContractError("unregistered-model"))
            );
        }
        assert!(ledger.runs().unwrap().is_empty());
        // The registered model starts, and it is part of the signed body and the run id.
        let hello = Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        let (run_id, _) = start(&mut ledger, &kit.manifest, &hello).unwrap();
        let mut other = kit.manifest.clone();
        other.model.version = "2".into();
        assert_ne!(other.run_id().unwrap(), run_id);
        assert!(other.check().is_err());
    }

    /// OS-27 (#215) / OS-33 (#220): the manifest's model binding is what the proved
    /// context binds; `start` refuses a manifest whose copy or context differs, and a
    /// context naming an unregistered model or a wrong initialization digest.
    #[test]
    fn manifest_model_binding_must_equal_proved_context() {
        let kit = Kit::new();
        assert_eq!(
            kit.manifest.model,
            ModelBinding::of_state(&kit.manifest.context.parent)
        );
        let mut ledger = kit.writer();
        let refuse = |ledger: &mut Ledger, manifest: &Manifest, code: &'static str| {
            let hello = Hello::new(manifest, "operator", "start", &kit.operator).unwrap();
            assert_eq!(
                start(ledger, manifest, &hello).err(),
                Some(ContractError(code))
            );
        };
        // Context names an unregistered version; the manifest still names version 1.
        let mut manifest = kit.manifest.clone();
        manifest.context.parent.model_version = "2".into();
        manifest.sign(&kit.authority).unwrap();
        refuse(&mut ledger, &manifest, "unregistered-model");
        // Context carries another initialization digest than the registry row.
        let mut manifest = kit.manifest.clone();
        manifest.context.parent.initialization[0] ^= 1;
        manifest.sign(&kit.authority).unwrap();
        refuse(&mut ledger, &manifest, "initialization-digest-mismatch");
        // Context relation or key epoch differs from the manifest's.
        let mut manifest = kit.manifest.clone();
        manifest.key_epoch += 1;
        manifest.sign(&kit.authority).unwrap();
        refuse(&mut ledger, &manifest, "manifest-context-mismatch");
        let mut manifest = kit.manifest.clone();
        manifest.context.relation_id = Parameters::relation_v1_id().unwrap();
        manifest.sign(&kit.authority).unwrap();
        refuse(&mut ledger, &manifest, "relation-mismatch");
        // Recipient encryption keys must be certified by the recipients for this session.
        let mut manifest = kit.manifest.clone();
        manifest.recipient_encryption_certificates.swap(0, 1);
        manifest.sign(&kit.authority).unwrap();
        refuse(
            &mut ledger,
            &manifest,
            "recipient-encryption-key-uncertified",
        );
        assert!(ledger.runs().unwrap().is_empty());
        let hello = Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        start(&mut ledger, &kit.manifest, &hello).unwrap();
    }

    #[test]
    fn operator_key_equal_to_role_key_refused_at_start() {
        let kit = Kit::new();
        let mut ledger = kit.writer();
        let mut manifest = kit.manifest.clone();
        manifest.operators = vec![manifest.context.recipients[2]];
        manifest.sign(&kit.authority).unwrap();
        let hello = Hello::new(&manifest, "operator", "start", &kit.recipient_keys[2]).unwrap();
        assert_eq!(
            start(&mut ledger, &manifest, &hello).err(),
            Some(ContractError("operator-role-key-reuse"))
        );
        assert!(ledger.runs().unwrap().is_empty());
    }

    /// Every literal code the run crate can return (`ContractError("…")` or the last
    /// argument of `ensure(…, "…")`, outside test modules) is in the rejection
    /// registry, so an operator can always look a refusal up.
    #[test]
    fn every_code_emitted_by_run_source_is_registered() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let doc: serde_json::Value = serde_json::from_slice(
            &std::fs::read(root.join("specs/rejection-codes-v1.json")).unwrap(),
        )
        .unwrap();
        let known: std::collections::BTreeSet<String> = doc["codes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|entry| entry["code"].as_str().unwrap().to_string())
            .collect();
        let is_code = |c: &str| {
            !c.is_empty()
                && c.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        };
        let mut emitted = std::collections::BTreeSet::new();
        for entry in std::fs::read_dir(root.join("crates/fzkml-run/src")).unwrap() {
            let path = entry.unwrap().path();
            if path.extension().is_none_or(|e| e != "rs") || path.ends_with("testkit.rs") {
                continue;
            }
            let text = std::fs::read_to_string(&path).unwrap();
            let text = text.split("#[cfg(test)]").next().unwrap();
            for part in text.split("ContractError(\"").skip(1) {
                let code = part.split('"').next().unwrap();
                if is_code(code) {
                    emitted.insert(code.to_string());
                }
            }
            // `ensure(cond, "code")`: the last argument, found by matching brackets and
            // skipping string contents, when it is a string literal.
            for part in text.split("ensure(").skip(1) {
                let (mut depth, mut in_string, mut last_arg) = (0i32, false, String::new());
                let mut current = String::new();
                for ch in part.chars() {
                    if in_string {
                        current.push(ch);
                        in_string = ch != '"';
                        continue;
                    }
                    match ch {
                        '"' => {
                            in_string = true;
                            current.push(ch);
                        }
                        '(' | '[' | '{' => {
                            depth += 1;
                            current.push(ch);
                        }
                        ')' | ']' | '}' if depth == 0 => {
                            last_arg = current.clone();
                            break;
                        }
                        ')' | ']' | '}' => {
                            depth -= 1;
                            current.push(ch);
                        }
                        ',' if depth == 0 => current.clear(),
                        _ => current.push(ch),
                    }
                }
                let arg = last_arg.trim();
                if let Some(code) = arg.strip_prefix('"').and_then(|a| a.strip_suffix('"')) {
                    if is_code(code) {
                        emitted.insert(code.to_string());
                    }
                }
            }
        }
        assert!(emitted.len() > 50, "scan found too few codes: {emitted:?}");
        let missing: Vec<_> = emitted.iter().filter(|c| !known.contains(*c)).collect();
        assert!(
            missing.is_empty(),
            "codes emitted by fzkml-run but not registered: {missing:?}"
        );
    }

    #[test]
    fn status_version_matches_run_schema() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let schema: serde_json::Value =
            serde_json::from_slice(&std::fs::read(root.join("specs/run/run-api-v1.json")).unwrap())
                .unwrap();
        // The status shape changed incompatibly under DEC-9, so both versions moved.
        assert_eq!(schema["version"], "2.0.0");
        assert_eq!(
            schema["$defs"]["status"]["properties"]["version"]["const"],
            STATUS_VERSION
        );
        assert_eq!(
            schema["$defs"]["status"]["properties"]["release"]["anyOf"][1]["required"],
            serde_json::json!(["release_id", "model"])
        );
    }

    #[test]
    fn every_code_in_run_schema_is_in_rejection_registry() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let schema: serde_json::Value =
            serde_json::from_slice(&std::fs::read(root.join("specs/run/run-api-v1.json")).unwrap())
                .unwrap();
        assert_eq!(
            schema["rejection_registry"],
            "specs/rejection-codes-v1.json"
        );
        let codes: Vec<String> = schema["$defs"]["rejection_code"]["enum"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| c.as_str().unwrap().to_string())
            .collect();
        assert!(!codes.is_empty());
        // The registry is S01's (OS-02 (#191)) and the only list of codes (#243): the
        // run-level request file was folded into it and must not come back.
        assert!(
            !root
                .join("specs/run/rejection-codes-request-v1.json")
                .exists()
        );
        let registry: serde_json::Value = serde_json::from_slice(
            &std::fs::read(root.join("specs/rejection-codes-v1.json")).unwrap(),
        )
        .unwrap();
        let known: std::collections::BTreeSet<String> = registry["codes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|entry| entry["code"].as_str().unwrap().to_string())
            .collect();
        let missing: Vec<_> = codes.iter().filter(|c| !known.contains(*c)).collect();
        assert!(
            missing.is_empty(),
            "codes missing from registry: {missing:?}"
        );
        // Every code is one the Rust source can actually emit.
        let mut source = String::new();
        for dir in ["crates/fzkml-run/src", "crates/fzkml-core/src/aggregation"] {
            for entry in std::fs::read_dir(root.join(dir)).unwrap() {
                source.push_str(&std::fs::read_to_string(entry.unwrap().path()).unwrap());
            }
        }
        for code in &codes {
            assert!(
                source.contains(&format!("\"{code}\"")),
                "code {code} not emitted"
            );
        }
    }

    #[test]
    fn event_chain_verifies_after_reopen() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let (run_id, _) = start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        kit.finish_registered(&mut ledger);
        let head = ledger.verify_events().unwrap();
        drop(ledger);
        let view = LedgerView::open(&kit.ledger_path()).unwrap();
        assert_eq!(view.verify_events().unwrap(), head);
        let events = events(&view, run_id).unwrap();
        assert_eq!(events.first().unwrap().kind, "round-opened");
        assert_eq!(events[1].kind, "run-started");
        assert_eq!(events.last().unwrap().kind, "round-released");
        drop(view);
        let ledger = kit.writer();
        assert_eq!(ledger.verify_events().unwrap(), head);
    }

    // Subprocess entry: finish with fault point K3 armed (exit before commit).
    #[test]
    fn crash_before_commit_worker() {
        let Ok(dir) = std::env::var("FZKML_API_CRASH_WORKER") else {
            return;
        };
        crate::testkit::finish_worker(std::path::Path::new(&dir));
    }

    #[test]
    fn no_event_without_state_change_after_crash_before_commit() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let (permit, shares) = kit.reserved(&mut ledger);
        // Make the observation change now so the crashing finish has only its own writes.
        ledger
            .observe_sum(&kit.context, &permit, &shares, [1; 32])
            .unwrap();
        let before = ledger.events(None).unwrap();
        drop(ledger);
        kit.save_finish_input(&permit, &shares);
        let status = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "api::tests::crash_before_commit_worker",
                "--nocapture",
            ])
            .env("FZKML_API_CRASH_WORKER", kit.dir())
            .env("FZKML_FAULT", "K3")
            .status()
            .unwrap();
        assert_eq!(status.code(), Some(86));
        let ledger = kit.writer();
        assert_eq!(ledger.events(None).unwrap(), before);
        assert_eq!(
            ledger
                .round(kit.context.id().unwrap())
                .unwrap()
                .unwrap()
                .phase,
            "observing"
        );
        assert!(ledger.releases().unwrap().is_empty());
    }

    /// S2-G2 (a): cancelling a reserved round does not erase the exposure record; the
    /// class is still reported after the writer is reopened.
    #[test]
    fn cancel_after_reservation_keeps_disclosure_class() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        start(&mut ledger, &kit.manifest, &operator(&kit, "start")).unwrap();
        let _ = kit.reserved(&mut ledger);
        let reserved = status(&ledger, &operator(&kit, "status"), None).unwrap();
        assert_eq!(
            (reserved.phase.as_str(), reserved.disclosure_class.as_str()),
            ("observing", "possibly-exposed-clean-sum")
        );
        let cancelled = cancel(&mut ledger, &operator(&kit, "cancel")).unwrap();
        assert_eq!(cancelled.phase, "aborted");
        assert_eq!(cancelled.disclosure_class, "possibly-exposed-clean-sum");
        assert_eq!((cancelled.terminal, cancelled.retry_safe), (true, false));
        assert_eq!(
            (&cancelled.release, cancelled.outbox.as_str()),
            (&None, "none")
        );
        drop(ledger);
        let ledger = kit.writer();
        assert_eq!(
            status(&ledger, &operator(&kit, "status"), None).unwrap(),
            cancelled
        );
        drop(ledger);
        let view = LedgerView::open(&kit.ledger_path()).unwrap();
        assert_eq!(
            status(&view, &operator(&kit, "status"), None)
                .unwrap()
                .disclosure_class,
            "possibly-exposed-clean-sum"
        );
    }

    /// S4-G2: a fenced writer's submit fails with `stale-writer-fenced` and records
    /// nothing, also when the submission itself would have been rejected; the current
    /// writer reports both submissions as pending.
    #[test]
    fn fenced_writer_submit_not_recorded_as_rejection() {
        let mut kit = Kit::new();
        let mut fenced = kit.writer();
        start(&mut fenced, &kit.manifest, &operator(&kit, "start")).unwrap();
        let mut current = kit.writer();
        let head = current.event_head().unwrap();
        assert_eq!(
            kit.submit(&mut fenced, 0).err(),
            Some(ContractError("stale-writer-fenced"))
        );
        let expired = kit.enrollment(1, 0, 10);
        assert_eq!(
            kit.submit_with(&mut fenced, 1, &expired).err(),
            Some(ContractError("stale-writer-fenced"))
        );
        assert_eq!(current.event_head().unwrap(), head);
        let view = status(&current, &operator(&kit, "status"), None).unwrap();
        let states: Vec<_> = view
            .submissions
            .iter()
            .map(|s| (s.state.as_str(), s.code.as_deref()))
            .collect();
        assert_eq!(
            states,
            [("pending", None), ("pending", None), ("pending", None)]
        );
        // The current writer still admits.
        kit.submit(&mut current, 2).unwrap();
        let view = status(&current, &operator(&kit, "status"), None).unwrap();
        let states: Vec<_> = view.submissions.iter().map(|s| s.state.as_str()).collect();
        assert_eq!(states, ["pending", "pending", "accepted"]);
    }
}
