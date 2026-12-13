//! Release receipt export and independent re-check (OS-13 (#201)); schema
//! `specs/run/receipt-v1.json`. The receipt is internal: it carries the coordinator view
//! (accepted contributions, permit and the aggregate shares used at release). It never
//! carries a private packet, witness or recipient-held share opening beyond what the
//! coordinator already received.
use super::durable::{
    LedgerRead, ReleaseCertificate, Released, RotationRecord, SkipCertificate, decode_sum,
    skip_successor, verify_authority_chain,
};
use super::keys::Verifier;
use super::roles::{accepted_root, reconstruct, verify_signature};
use super::{AggregateShare, Context, Contribution, Id, Permit, Result, ensure, hex};
use crate::ContractError;
use serde::{Deserialize, Serialize};

pub const RECEIPT_VERSION: &str = "fzkml-receipt-v1";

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
    /// Hex of the OS-03 (#192) verifying-key file: key-file header (kind, backend,
    /// relation ID, `key_epoch`, key ID) followed by the compressed Groth16 key.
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
    verifier: &Verifier,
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
        verifying_key: hex(verifier.encoded()),
        authority_chain: ledger.rotations()?,
    })
}

/// Fresh-process recheck. Returns the release id on acceptance; a registry code otherwise.
pub fn verify_receipt(receipt: &Receipt, anchors: &TrustAnchors) -> Result<Id> {
    ensure(
        receipt.version == super::receipt::RECEIPT_VERSION && anchors.version == "fzkml-anchors-v1",
        "receipt-version",
    )?;
    let verifying = Verifier::from_bytes(&unhex(&receipt.verifying_key)?)?;
    ensure(
        verifying.key_id() == anchors.proof_key && receipt.context.proof_key == anchors.proof_key,
        "wrong-verifying-key",
    )?;
    // OS-03 (#192): the key file names its relation and epoch; both must be the anchors'.
    ensure(
        verifying.header.relation_id == anchors.relation_id
            && verifying.header.key_epoch == anchors.key_epoch,
        "key-epoch-mismatch",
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
    // A release certifies every rotation recorded since the previous release, in order,
    // and is signed by the key the last of them handed over to: a non-empty run is
    // contiguous in the chain and fixes the signing key (a retired key cannot sign it).
    if let Some(start) = run_start(&chain_ids, &certificate.rotations)? {
        let last = &receipt.authority_chain[start + certificate.rotations.len() - 1];
        ensure(
            last.new == certificate.authority,
            "untrusted-round-authority",
        )?;
    }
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
    keys_between(first, second, anchors)?;
    Ok([
        verify_receipt(first, anchors)?,
        verify_receipt(second, anchors)?,
    ])
}

/// Start of `run` in `ids`, which it must occupy contiguously (`None` for an empty run).
fn run_start(ids: &[Id], run: &[Id]) -> Result<Option<usize>> {
    match run.first() {
        None => Ok(None),
        Some(head) => ids
            .iter()
            .position(|id| id == head)
            .filter(|&start| ids.get(start..start + run.len()) == Some(run))
            .map(Some)
            .ok_or(ContractError("authority-rotation-chain")),
    }
}

/// The authority keys in force from receipt 1's release to receipt 2's, in hand-over
/// order (#234 follow-up to OS-29). Each release certifies every rotation recorded since
/// the previous release, so certificate 2's signed `rotations` are the hand-overs between
/// the two releases: a contiguous run of the verified chain that starts where release
/// 1's own run ends. Receipt 1's key is the key before the run and receipt 2's the key
/// after it; with no run both keys are equal. Positions come from certified runs, not
/// from a key search, so a key that recurs after a rotate-back cannot stand in for a key
/// retired before release 1. The two receipts' chains must agree (one is a prefix of the
/// other; either may have been exported later).
pub(crate) fn keys_between(
    first: &Receipt,
    second: &Receipt,
    anchors: &TrustAnchors,
) -> Result<Vec<[u8; 32]>> {
    let (a, b) = (&first.authority_chain, &second.authority_chain);
    let chain = if a.len() >= b.len() { a } else { b };
    ensure(
        chain.starts_with(if a.len() >= b.len() { b } else { a }),
        "receipt-chain-authority",
    )?;
    verify_authority_chain(anchors.authority, chain)?;
    let ids = chain
        .iter()
        .map(RotationRecord::id)
        .collect::<Result<Vec<_>>>()?;
    let key = |i: usize| match i {
        0 => anchors.authority,
        i => chain[i - 1].new,
    };
    let (one, two) = (&first.certificate, &second.certificate);
    let after_one = run_start(&ids, &one.rotations)?.map(|start| start + one.rotations.len());
    let window: Vec<_> = match run_start(&ids, &two.rotations)? {
        Some(start) => {
            ensure(
                after_one.is_none_or(|p| p == start)
                    && key(start) == one.authority
                    && key(start + two.rotations.len()) == two.authority,
                "receipt-chain-authority",
            )?;
            (start..=start + two.rotations.len()).map(key).collect()
        }
        None => {
            ensure(
                one.authority == two.authority && after_one.is_none_or(|p| key(p) == one.authority),
                "receipt-chain-authority",
            )?;
            vec![one.authority]
        }
    };
    Ok(window)
}

/// Two receipts with one no-release successor between them (OS-07 rule D, #195):
/// round `first` released, the next round reserved, was aborted and was skipped
/// (`skip`), and `second` is the round on the skip successor. Each link is checked as in
/// [`verify_chain`], with the skip certificate as the middle link: the skip names
/// receipt 1's child as its parent and certificate 1 as its predecessor; receipt 2's
/// parent is that child with `sequence + 1` (the model is unchanged), its certificate
/// names the skip certificate as predecessor, and its context names the skipped
/// release as both `parent_release` and `supersedes`. The skip must be signed by an
/// authority in force between the two releases ([`keys_between`], shared with
/// [`verify_chain`]; a skip certifies no rotation, so certificate 2's rotations are the
/// hand-overs between the releases), carry the anchors' relation, proof key and key
/// epoch, and both receipts must verify in full.
pub fn verify_chain_across_skip(
    first: &Receipt,
    skip: &SkipCertificate,
    second: &Receipt,
    anchors: &TrustAnchors,
) -> Result<[Id; 2]> {
    let skipped_round = first.context.round.checked_add(1);
    ensure(
        Some(skip.round) == skipped_round
            && skipped_round.and_then(|r| r.checked_add(1)) == Some(second.context.round)
            && first.released.child.sequence.checked_add(2) == Some(second.released.child.sequence),
        "receipt-chain-order",
    )?;
    // The skip key must be one in force between the two releases (see keys_between).
    ensure(
        keys_between(first, second, anchors)?.contains(&skip.authority),
        "skip-certificate-scope",
    )?;
    skip.verify(skip.authority)?;
    ensure(
        skip.relation_id == anchors.relation_id
            && skip.proof_key == anchors.proof_key
            && skip.key_epoch == anchors.key_epoch,
        "skip-certificate-scope",
    )?;
    let successor = skip_successor(&first.released.child)?;
    ensure(
        skip.parent == first.certificate.child
            && skip.child == successor.id()?
            && second.context.parent == successor
            && second.certificate.parent == skip.child
            && second.released.parent == skip.child,
        "receipt-chain-parent",
    )?;
    second.context.validate()?;
    ensure(
        skip.predecessor == Some(first.certificate.id()?)
            && second.certificate.predecessor == Some(skip.id()?),
        "receipt-chain-predecessor",
    )?;
    ensure(
        second.context.parent_release == Some(skip.release_id)
            && second.context.supersedes == Some(skip.release_id),
        "receipt-chain-parent",
    )?;
    Ok([
        verify_receipt(first, anchors)?,
        verify_receipt(second, anchors)?,
    ])
}
