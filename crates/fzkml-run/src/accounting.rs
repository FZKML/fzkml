//! Local accounting replay handoff and detached receipt signing. The caller supplies
//! the trusted external replay and pins. This module does not calculate DP or replay
//! S02's journal and never changes the receipt or release.
use crate::keys::{RoleKeyFile, read_private, write_private};
use crate::{ContractError, Result, ensure, hex_id, sign};
use ed25519_dalek::SigningKey;
use fzkml_core::aggregation::{
    ACCOUNTING_ATTESTATION_VERSION, AccountingAttestation, AccountingAttestationBody,
    FinalAccountingReplay, Id, Ledger, LedgerRead, ObservationMetadata, Receipt, TrustAnchors, hex,
    verify_accounting_attestation,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
};

/// Local operator authorization against the manifest already stored in this ledger.
pub fn context_for_operator(
    ledger: &impl LedgerRead,
    run: Id,
    operator: &SigningKey,
) -> Result<Id> {
    let run = ledger.run(run)?.ok_or(ContractError("unknown-run"))?;
    let manifest = crate::api::Manifest::decode(&run.manifest)?;
    manifest.check()?;
    ensure(
        manifest
            .operators
            .contains(&operator.verifying_key().to_bytes()),
        "unauthorized-operator",
    )?;
    ensure(
        manifest.context.id()? == run.context,
        "manifest-context-mismatch",
    )?;
    Ok(run.context)
}

#[derive(Serialize)]
pub struct AccountingState {
    pub context_id: String,
    pub phase: String,
    pub row_count: usize,
    pub accounted_count: usize,
    pub accountant_root: Option<String>,
    pub rows: Vec<ReplayRow>,
}

#[derive(Serialize)]
pub struct ReplayRow {
    pub observer: String,
    pub kind: String,
    pub release_id: String,
    pub ordinal: u64,
    pub status: String,
}

pub fn state(ledger: &impl LedgerRead, context: Id) -> Result<AccountingState> {
    let round = ledger
        .round(context)?
        .ok_or(ContractError("unknown-round"))?;
    let rows = ledger.observation_metadata(context)?;
    let accounted_count = rows
        .iter()
        .take_while(|row| row.status == "accounted")
        .count();
    ensure(
        rows[accounted_count..]
            .iter()
            .all(|row| row.status == "recorded"),
        "accountant-replay-rows",
    )?;
    Ok(AccountingState {
        context_id: hex(&context),
        phase: round.phase,
        row_count: rows.len(),
        accounted_count,
        accountant_root: ledger.accountant_root(context)?.map(|root| hex(&root)),
        rows: rows
            .into_iter()
            .map(
                |ObservationMetadata {
                     observer,
                     kind,
                     release_id,
                     ordinal,
                     status,
                 }| ReplayRow {
                    observer,
                    kind,
                    release_id: hex(&release_id),
                    ordinal,
                    status,
                },
            )
            .collect(),
    })
}

pub fn acknowledge(
    ledger: &mut Ledger,
    context: Id,
    trusted: &TrustedReplay,
) -> Result<AccountingState> {
    let current = state(ledger, context)?;
    trusted.check_coverage(&current, context)?;
    ledger.mark_accounted(
        context,
        trusted.replay.accountant_root,
        u64::from(trusted.replay.row_count),
    )?;
    state(ledger, context)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReplayArtifact {
    pub context_id: String,
    pub release_id: String,
    pub observer_policy_sha256: String,
    pub row_count: u32,
    pub accountant_root: String,
    pub final_release: bool,
}

fn digest(bytes: &[u8]) -> Id {
    Sha256::digest(bytes).into()
}

pub struct TrustedReplay {
    replay: FinalAccountingReplay,
    final_release: bool,
}

impl TrustedReplay {
    pub fn check_coverage(&self, state: &AccountingState, context: Id) -> Result<()> {
        ensure(
            self.replay.context_id == context,
            "manifest-context-mismatch",
        )?;
        let count = self.replay.row_count as usize;
        ensure(
            count > 0 && count <= state.row_count,
            "accountant-replay-rows",
        )?;
        if self.final_release {
            ensure(
                state.phase == "released"
                    && count == state.row_count
                    && self.replay.row_count == 14,
                "accounting-attestation-final-replay",
            )?;
        }
        let release = hex(&self.replay.release_id);
        ensure(
            state.rows[..count]
                .iter()
                .all(|row| row.release_id == release),
            "release-identity-conflict",
        )?;
        let root = hex(&self.replay.accountant_root);
        ensure(
            count > state.accounted_count
                || (count == state.accounted_count
                    && state.accountant_root.as_deref() == Some(&root)),
            "accountant-root-conflict",
        )
    }

    pub fn terminal(&self) -> Result<&FinalAccountingReplay> {
        ensure(self.final_release, "accounting-attestation-final-replay")?;
        Ok(&self.replay)
    }
}

impl ReplayArtifact {
    pub fn checked(
        bytes: &[u8],
        trusted_digest: Id,
        policy: &[u8],
        policy_pin: Id,
    ) -> Result<TrustedReplay> {
        ensure(
            digest(policy) == policy_pin,
            "accounting-attestation-policy",
        )?;
        ensure(digest(bytes) == trusted_digest, "authentication-failed")?;
        let input: Self = serde_json::from_slice(bytes)
            .map_err(|_| ContractError("accounting-attestation-encoding"))?;
        ensure(
            input.observer_policy_sha256 == hex(&policy_pin),
            "accounting-attestation-policy",
        )?;
        Ok(TrustedReplay {
            replay: FinalAccountingReplay {
                context_id: hex_id(&input.context_id)?,
                release_id: hex_id(&input.release_id)?,
                observer_policy_sha256: policy_pin,
                row_count: input.row_count,
                accountant_root: hex_id(&input.accountant_root)?,
            },
            final_release: input.final_release,
        })
    }
}

pub fn signer(path: &Path, expected: Id) -> Result<SigningKey> {
    let (key, file) = RoleKeyFile::load(path)?;
    ensure(
        file.role == "accountant" && key.verifying_key().to_bytes() == expected,
        "key-file-mismatch",
    )?;
    Ok(key)
}

/// Sign only the fully acknowledged terminal state checked by S01's verifier.
pub fn attest(
    ledger: &impl LedgerRead,
    receipt_bytes: &[u8],
    anchors: &TrustAnchors,
    replay: &FinalAccountingReplay,
    key: &SigningKey,
    ledger_dir: &Path,
) -> Result<PathBuf> {
    let terminal = state(ledger, replay.context_id)?;
    let release = ledger
        .release_for(replay.context_id)?
        .ok_or(ContractError("release-not-committed"))?;
    let receipt: Receipt =
        serde_json::from_slice(receipt_bytes).map_err(|_| ContractError("receipt-encoding"))?;
    ensure(
        receipt.certificate == release.certificate && release.release_id == replay.release_id,
        "accounting-attestation-receipt",
    )?;
    let root = hex(&replay.accountant_root);
    let release_id = hex(&replay.release_id);
    ensure(
        terminal.phase == "released"
            && terminal.row_count == replay.row_count as usize
            && terminal.accounted_count == terminal.row_count
            && terminal.accountant_root.as_deref() == Some(&root)
            && terminal.rows.iter().all(|row| row.release_id == release_id),
        "accounting-attestation-final-replay",
    )?;
    let body = AccountingAttestationBody {
        accountant_root: root,
        context_id: terminal.context_id,
        observer_policy_sha256: hex(&replay.observer_policy_sha256),
        receipt_sha256: hex(&digest(receipt_bytes)),
        release_id,
        row_count: replay.row_count,
        version: ACCOUNTING_ATTESTATION_VERSION.into(),
    };
    let slot = format!("{}-{}", body.receipt_sha256, body.observer_policy_sha256);
    let signature = hex(&sign(key, body.signing_digest()?));
    let bytes = serde_json::to_vec(&AccountingAttestation { body, signature })
        .map_err(|_| ContractError("accounting-attestation-encoding"))?;
    verify_accounting_attestation(
        receipt_bytes,
        anchors,
        &bytes,
        key.verifying_key().to_bytes(),
        replay,
    )?;
    persist(ledger_dir, &slot, &bytes)
}

fn persist(ledger_dir: &Path, slot: &str, bytes: &[u8]) -> Result<PathBuf> {
    let root = ledger_dir.join("accounting-attestations");
    crate::keys::private_directory(&root, true)?;
    crate::keys::sync_directory(ledger_dir)?;
    let dest = root.join(slot);
    let output = dest.join("attestation.json");
    let stage = root.join(format!(".stage-{}", hex(&rand::random::<[u8; 16]>())));
    if !crate::keys::path_exists(&dest)? {
        crate::keys::private_directory(&stage, true)?;
        let installed = (|| {
            write_private(&stage.join("attestation.json"), bytes)?;
            crate::keys::sync_directory(&stage)?;
            match fs::rename(&stage, &dest) {
                Ok(()) => Ok(()),
                Err(_) if crate::keys::path_exists(&dest)? => Ok(()),
                Err(_) => Err(ContractError("private-file-write")),
            }
        })();
        if crate::keys::path_exists(&stage)? {
            let _ = fs::remove_dir_all(&stage);
        }
        installed?;
    }
    crate::keys::private_directory(&dest, false)?;
    crate::keys::sync_directory(&root)?;
    ensure(read_private(&output)? == bytes, "publication-conflict")?;
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::Kit;
    use fzkml_core::aggregation::export_receipt;

    #[test]
    fn detached_attestation_requires_the_final_ack_and_retries_identically() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let released = kit.release(&mut ledger);
        let context = kit.context.id().unwrap();
        let anchors = kit.anchors(kit.first_authority());
        let verifier = kit.verifying();
        let receipt = || export_receipt(&ledger, context, &verifier);
        let issued = serde_json::to_vec_pretty(&receipt().unwrap()).unwrap();
        let key = SigningKey::from_bytes(&[9; 32]);
        let root = [41; 32];
        let policy = b"local synthetic policy fixture";
        let policy_pin = digest(policy);
        let claim = |round: Id, release: Id, root: Id, row_count: u32, final_release: bool| {
            serde_json::to_vec(&serde_json::json!({
                "context_id": hex(&round),
                "release_id": hex(&release),
                "observer_policy_sha256": hex(&policy_pin),
                "row_count": row_count,
                "accountant_root": hex(&root),
                "final_release": final_release
            }))
            .unwrap()
        };
        let checked = |bytes: &[u8]| {
            ReplayArtifact::checked(bytes, digest(bytes), policy, policy_pin).unwrap()
        };
        let release = released.release_id;
        let claim_bytes = claim(context, release, root, 14, true);
        assert_eq!(
            ReplayArtifact::checked(&claim_bytes, [0; 32], policy, policy_pin).err(),
            Some(ContractError("authentication-failed"))
        );
        assert_eq!(
            ReplayArtifact::checked(&claim_bytes, digest(&claim_bytes), b"other", policy_pin).err(),
            Some(ContractError("accounting-attestation-policy"))
        );
        let trusted_final = checked(&claim_bytes);
        let replay = trusted_final.terminal().unwrap();
        let before = state(&ledger, context).unwrap();
        assert_eq!((before.row_count, before.accounted_count), (14, 0));
        assert!(
            before
                .rows
                .windows(2)
                .all(|pair| pair[0].ordinal < pair[1].ordinal)
        );
        let projected = serde_json::to_value(before).unwrap();
        assert!(
            projected["rows"]
                .as_array()
                .unwrap()
                .iter()
                .all(|r| r.get("value").is_none())
        );

        let wrong_release = checked(&claim(context, [8; 32], root, 9, false));
        assert_eq!(
            acknowledge(&mut ledger, context, &wrong_release).err(),
            Some(ContractError("release-identity-conflict"))
        );
        let forged_final = checked(&claim(context, release, root, 9, true));
        assert_eq!(
            acknowledge(&mut ledger, context, &forged_final).err(),
            Some(ContractError("accounting-attestation-final-replay"))
        );
        assert_eq!(state(&ledger, context).unwrap().accounted_count, 0);
        let trusted_prefix = checked(&claim(context, release, [40; 32], 9, false));
        assert_eq!(
            trusted_prefix.terminal().err(),
            Some(ContractError("accounting-attestation-final-replay"))
        );
        let prefix = acknowledge(&mut ledger, context, &trusted_prefix).unwrap();
        assert_eq!(prefix.accounted_count, 9);
        assert_eq!(
            attest(&ledger, &issued, &anchors, replay, &key, &kit.dir()).err(),
            Some(ContractError("accounting-attestation-final-replay"))
        );
        assert!(!kit.dir().join("accounting-attestations").exists());
        assert_eq!(
            acknowledge(
                &mut ledger,
                context,
                &checked(&claim(context, release, [39; 32], 9, false)),
            )
            .err(),
            Some(ContractError("accountant-root-conflict"))
        );
        let final_state = acknowledge(&mut ledger, context, &trusted_final).unwrap();
        assert_eq!(final_state.accounted_count, 14);
        assert_eq!(
            acknowledge(&mut ledger, context, &trusted_final)
                .unwrap()
                .accountant_root,
            Some(hex(&root))
        );

        let output = attest(&ledger, &issued, &anchors, replay, &key, &kit.dir()).unwrap();
        let saved = read_private(&output).unwrap();
        drop(ledger);
        let reopened = fzkml_core::aggregation::LedgerView::open(&kit.ledger_path()).unwrap();
        let retry = attest(&reopened, &issued, &anchors, replay, &key, &kit.dir()).unwrap();
        assert_eq!(output, retry);
        assert!(
            saved == read_private(&retry).unwrap(),
            "retry changed sidecar bytes"
        );
        assert_eq!(
            attest(
                &reopened,
                &issued,
                &anchors,
                replay,
                &SigningKey::from_bytes(&[10; 32]),
                &kit.dir(),
            )
            .err(),
            Some(ContractError("publication-conflict"))
        );
        assert!(
            saved == read_private(&retry).unwrap(),
            "conflict replaced sidecar"
        );
        let reexported = export_receipt(&reopened, context, &verifier).unwrap();
        assert!(
            issued == serde_json::to_vec_pretty(&reexported).unwrap(),
            "receipt bytes changed"
        );
    }
}
