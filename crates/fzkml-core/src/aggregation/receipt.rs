//! Release receipt export and independent re-check (OS-13 (#201)); schema
//! `specs/run/receipt-v1.json`. The receipt is internal: it carries the coordinator view
//! (accepted contributions, permit and the aggregate shares used at release). It never
//! carries a private packet, witness or recipient-held share opening beyond what the
//! coordinator already received.
use super::crypto::VerifyingParameters;
use super::durable::{
    LedgerRead, ReleaseCertificate, Released, RotationRecord, decode_sum, verify_authority_chain,
};
use super::roles::{accepted_root, reconstruct, verify_signature};
use super::{AggregateShare, Context, Contribution, Id, Permit, Result, ensure, hash, hex};
use crate::ContractError;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const RECEIPT_VERSION: &str = "fzkml-receipt-v1";
pub const ACCOUNTING_ATTESTATION_VERSION: &str = "fzkml-release-accounting-attestation-v1";
const MAX_ACCOUNTING_ATTESTATION_BYTES: usize = 2048;
const PILOT_A1_FINAL_ACCOUNTING_ROWS: u32 = 14;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AccountingAttestationBody {
    // Declaration order is the lexicographic signing order.
    pub accountant_root: String,
    pub context_id: String,
    pub observer_policy_sha256: String,
    pub receipt_sha256: String,
    pub release_id: String,
    pub row_count: u32,
    pub version: String,
}

impl AccountingAttestationBody {
    pub fn signing_digest(&self) -> Result<Id> {
        hash("release-accounting-attestation-v1", self)
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AccountingAttestation {
    pub body: AccountingAttestationBody,
    /// Lowercase hex of the 64-byte Ed25519 signature.
    pub signature: String,
}

/// The auditor's independently replayed terminal result. Supply this from the
/// authorized rows and trusted starting journal, never from the attestation.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FinalAccountingReplay {
    pub context_id: Id,
    pub release_id: Id,
    pub observer_policy_sha256: Id,
    pub row_count: u32,
    pub accountant_root: Id,
}

fn lowercase_hex(text: &str, bytes: usize) -> bool {
    text.len() == bytes * 2
        && text
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

/// Verify the original receipt and detached accountant attestation. The replay
/// and accountant key are trusted independently of both supplied documents.
/// This checks a completed accounting claim, without granting any DP property.
pub fn verify_accounting_attestation(
    receipt_bytes: &[u8],
    anchors: &TrustAnchors,
    attestation_bytes: &[u8],
    accountant_key: [u8; 32],
    replay: &FinalAccountingReplay,
) -> Result<Id> {
    ensure(
        attestation_bytes.len() <= MAX_ACCOUNTING_ATTESTATION_BYTES,
        "accounting-attestation-encoding",
    )?;
    let attestation: AccountingAttestation = serde_json::from_slice(attestation_bytes)
        .map_err(|_| ContractError("accounting-attestation-encoding"))?;
    let body = &attestation.body;
    ensure(
        body.version == ACCOUNTING_ATTESTATION_VERSION,
        "accounting-attestation-version",
    )?;
    ensure(
        [
            &body.accountant_root,
            &body.context_id,
            &body.observer_policy_sha256,
            &body.receipt_sha256,
            &body.release_id,
        ]
        .iter()
        .all(|value| lowercase_hex(value, 32))
            && lowercase_hex(&attestation.signature, 64),
        "accounting-attestation-encoding",
    )?;
    verify_signature(
        accountant_key,
        body.signing_digest()?,
        &unhex(&attestation.signature)?,
    )?;
    let receipt: Receipt =
        serde_json::from_slice(receipt_bytes).map_err(|_| ContractError("receipt-encoding"))?;
    let release_id = verify_receipt(&receipt, anchors)?;
    let context_id = receipt.context.id()?;
    ensure(
        body.receipt_sha256 == hex(&Sha256::digest(receipt_bytes))
            && body.release_id == hex(&release_id)
            && body.context_id == hex(&context_id),
        "accounting-attestation-receipt",
    )?;
    ensure(
        body.observer_policy_sha256 == hex(&replay.observer_policy_sha256),
        "accounting-attestation-policy",
    )?;
    ensure(
        replay.release_id == release_id
            && replay.context_id == context_id
            && replay.row_count == PILOT_A1_FINAL_ACCOUNTING_ROWS
            && body.row_count == replay.row_count
            && body.accountant_root == hex(&replay.accountant_root),
        "accounting-attestation-final-replay",
    )?;
    Ok(release_id)
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Receipt {
    pub version: String,
    pub certificate: ReleaseCertificate,
    pub released: Released,
    pub context: Context,
    pub accepted: Vec<Contribution>,
    pub permit: Permit,
    pub shares: Vec<AggregateShare>,
    /// Hex of the compressed Groth16 verifying key.
    pub verifying_key: String,
    /// Every authority hand-over from the ledger's first key (OS-17).
    pub authority_chain: Vec<RotationRecord>,
}

/// What the verifier trusts, delivered out of band (`anchors.json`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrustAnchors {
    pub version: String,
    /// The authority key the ledger was created with.
    pub authority: [u8; 32],
    pub issuer: [u8; 32],
    pub proof_key: Id,
    pub relation_id: Id,
    pub profile: String,
    pub key_epoch: u32,
    /// Issuer keys that were retired by manifest (OS-17); credentials they signed fail.
    #[serde(default)]
    pub retired_issuers: Vec<[u8; 32]>,
}

pub fn unhex(text: &str) -> Result<Vec<u8>> {
    ensure(text.len() % 2 == 0 && text.len() <= 131_072, "hex-encoding")?;
    (0..text.len())
        .step_by(2)
        .map(|i| {
            u8::from_str_radix(text.get(i..i + 2).unwrap_or("zz"), 16)
                .map_err(|_| ContractError("hex-encoding"))
        })
        .collect()
}

/// Build the receipt for one released context from any ledger handle.
pub fn export_receipt(
    ledger: &impl LedgerRead,
    context: Id,
    verifying: &VerifyingParameters,
) -> Result<Receipt> {
    let round = ledger
        .round(context)?
        .ok_or(ContractError("unknown-round"))?;
    let released = round.result.ok_or(ContractError("release-not-committed"))?;
    let release = ledger
        .release_for(context)?
        .ok_or(ContractError("release-certificate-missing"))?;
    Ok(Receipt {
        version: RECEIPT_VERSION.into(),
        certificate: release.certificate,
        released,
        context: round.context,
        accepted: ledger.accepted_contributions(context)?,
        permit: round
            .permit
            .ok_or(ContractError("release-permit-missing"))?,
        shares: release.shares,
        verifying_key: hex(&verifying.to_bytes()?),
        authority_chain: ledger.rotations()?,
    })
}

/// Fresh-process recheck. Returns the release id on acceptance; a registry code otherwise.
pub fn verify_receipt(receipt: &Receipt, anchors: &TrustAnchors) -> Result<Id> {
    ensure(
        receipt.version == super::receipt::RECEIPT_VERSION && anchors.version == "fzkml-anchors-v1",
        "receipt-version",
    )?;
    let verifying = VerifyingParameters::from_bytes(&unhex(&receipt.verifying_key)?)?;
    ensure(
        verifying.key_id == anchors.proof_key && receipt.context.proof_key == anchors.proof_key,
        "wrong-verifying-key",
    )?;
    let context = &receipt.context;
    context.validate()?;
    // The proved context binds relation and key epoch (v2); both must be the anchors'.
    ensure(
        context.relation_id == anchors.relation_id && context.key_epoch == anchors.key_epoch,
        "release-certificate-binding",
    )?;
    ensure(
        context.issuer == anchors.issuer && !anchors.retired_issuers.contains(&context.issuer),
        "untrusted-issuer",
    )?;
    let authority = verify_authority_chain(anchors.authority, &receipt.authority_chain)?;
    let certificate = &receipt.certificate;
    ensure(
        context.authority == certificate.authority,
        "untrusted-round-authority",
    )?;
    // The signing key must be the anchor or appear in the verified hand-over chain.
    ensure(
        certificate.authority == anchors.authority
            || receipt
                .authority_chain
                .iter()
                .any(|r| r.new == certificate.authority),
        "untrusted-round-authority",
    )?;
    let _ = authority;
    certificate.verify(certificate.authority)?;
    let chain_ids = receipt
        .authority_chain
        .iter()
        .map(RotationRecord::id)
        .collect::<Result<Vec<_>>>()?;
    ensure(
        certificate.rotations.iter().all(|r| chain_ids.contains(r)),
        "authority-rotation-chain",
    )?;
    ensure(
        certificate.relation_id == anchors.relation_id
            && certificate.profile == anchors.profile
            && certificate.key_epoch == anchors.key_epoch,
        "release-certificate-binding",
    )?;
    certificate.matches(context, &receipt.released)?;
    // Each contribution: credential, lineage, signature and genuine proof.
    for c in &receipt.accepted {
        c.credential.verify(context)?;
        ensure(
            c.context == context.id()?
                && c.weight == context.weights[context.index(c.credential.serial)?]
                && c.child_state == c.child(context)?,
            "contribution-lineage-weight",
        )?;
        verify_signature(c.credential.public_key, c.body()?, &c.signature)?;
        ensure(
            verifying.verify(context, c)?,
            "invalid-private-transition-proof",
        )?;
    }
    let root = accepted_root(context, &receipt.accepted)?;
    receipt.permit.verify(context)?;
    ensure(
        root == receipt.permit.accepted_root && root == certificate.accepted_root,
        "released-accepted-set",
    )?;
    ensure(
        receipt.shares.len() >= 3 - context.max_unavailable_recipients as usize
            && receipt.shares.len() <= 3,
        "threshold-unavailable",
    )?;
    for share in &receipt.shares {
        share.verify(context, &receipt.permit, &receipt.accepted)?;
    }
    let (sum, denominator, model) = decode_sum(context, reconstruct(&receipt.shares)?)?;
    let mut child = context.parent.clone();
    child.model = model;
    child.sequence += 1;
    ensure(
        receipt.released.weighted_sum == sum
            && receipt.released.denominator == denominator
            && receipt.released.model == model
            && receipt.released.child == child,
        "release-decision-substitution",
    )?;
    Ok(certificate.release_id)
}

/// Two-receipt chain (OS-29 (#217)): `second` is the round released from `first`'s
/// child on the same authority ledger. The links are checked first, so each broken
/// variant names its rule; acceptance still requires both receipts to verify in full.
/// A chain shows order under one trusted, non-rollbackable authority: not global
/// consistency, not liveness, and nothing beyond these two rounds.
pub fn verify_chain(first: &Receipt, second: &Receipt, anchors: &TrustAnchors) -> Result<[Id; 2]> {
    ensure(
        first.context.round.checked_add(1) == Some(second.context.round)
            && first.released.child.sequence.checked_add(1) == Some(second.released.child.sequence),
        "receipt-chain-order",
    )?;
    ensure(
        second.context.parent == first.released.child
            && second.certificate.parent == first.certificate.child
            && second.released.parent == first.certificate.child,
        "receipt-chain-parent",
    )?;
    // Receipt 1's released child must be a parent the next context accepts (+-32; v2
    // releases only such children).
    second.context.validate()?;
    // The certificate link: the same parent state released on another ledger differs here.
    ensure(
        second.certificate.predecessor == Some(first.certificate.id()?),
        "receipt-chain-predecessor",
    )?;
    // v2: the proved context of round 2 names the release that produced its parent.
    // Checked after the certificate link so a certificate from another ledger keeps its
    // OS-29 code.
    ensure(
        second.context.parent_release == Some(first.certificate.release_id),
        "receipt-chain-parent",
    )?;
    Ok([
        verify_receipt(first, anchors)?,
        verify_receipt(second, anchors)?,
    ])
}
