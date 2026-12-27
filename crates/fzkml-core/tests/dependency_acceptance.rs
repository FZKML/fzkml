//! Dependency acceptance suite (`docs/DEPENDENCY-ACCEPTANCE.md`): genuine signatures,
//! keys and proofs written by an earlier build must keep their exact verdicts when a
//! cryptographic dependency changes. A build that compiles shows none of this.
#[path = "acceptance/ed25519.rs"]
mod ed25519;

use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    Client, Context, Contribution, Credential, FIRST_V2_KEY_EPOCH, Parameters, Receipt,
    TrustAnchors, Verifier, Witness, hex, unhex, verify_chain, verify_receipt,
};
use serde::de::DeserializeOwned;
use std::path::{Path, PathBuf};

fn vectors() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../specs/vectors")
}
fn read<T: DeserializeOwned>(path: &Path) -> T {
    serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap()
}
fn frozen(key_epoch: u32) -> (Vec<Receipt>, TrustAnchors) {
    let dir = vectors().join(format!("receipts-v2/key-epoch-{key_epoch}"));
    let receipts = (0..2).map(|i| read(&dir.join(format!("receipt-{i}.json"))));
    (receipts.collect(), read(&dir.join("anchors.json")))
}
/// Offset of the arkworks key in a verifying-key file (`specs/key-file-v1.md`): magic,
/// version, kind, backend, relation ID, epoch, key ID and length come first.
const BODY: usize = 8 + 2 + 1 + (1 + 26) + (1 + 32) + 4 + 32 + 4;
const EPOCHS: [u32; 2] = [FIRST_V2_KEY_EPOCH, FIRST_V2_KEY_EPOCH + 1];

/// Release IDs and certificate IDs as they were when the receipts were written.
const FROZEN_IDS: [[[&str; 2]; 2]; 2] = [
    [
        [
            "8def2dca30653d9347d35718a82f46376b91420935eed55fb66a98d8070a4f3f",
            "fb3fa66c6c2666acfe0020a1231388909690d57ec5ceb93b4d37be5fdd5157bd",
        ],
        [
            "f0794e10cb67a8436a4416d36fb8f57a4981afa5f7ede27e50fab9be92a84d33",
            "5f38f9d75aef284c03dc94a2567a07d8119d6ffe1dbcdd4c451524efab38a2be",
        ],
    ],
    [
        [
            "db67a2f7c10f5760ccd830529a003b50a70d7365e759e8eba5a3b6847534f664",
            "14f03502f00b3cd8a1c27822f0eb38a8b6793990288d4c6876002aee2da1e5f7",
        ],
        [
            "52df4c26aa3055eb270496e261430b958a26dfd6442593a1095a04e89fc02ca6",
            "b987477fe46e90efcc42b90fc36fec6212941f593e537ac472ac3ee8b27cbf09",
        ],
    ],
];

#[test]
fn historical_signed_receipts_keep_their_verdict_and_identifiers() {
    for (key_epoch, ids) in EPOCHS.into_iter().zip(FROZEN_IDS) {
        let (receipts, anchors) = frozen(key_epoch);
        for (receipt, [release, certificate]) in receipts.iter().zip(ids) {
            assert_eq!(hex(&verify_receipt(receipt, &anchors).unwrap()), release);
            assert_eq!(hex(&receipt.certificate.id().unwrap()), certificate);
        }
        verify_chain(&receipts[0], &receipts[1], &anchors).unwrap();
    }
}

/// Every signature in a receipt, changed in one bit, and every key replaced by another.
#[test]
fn changed_signatures_and_wrong_signers_are_refused() {
    type Edit = fn(&mut Receipt);
    let signatures: [(&str, Edit); 6] = [
        ("certificate", |r| r.certificate.signature[0] ^= 1),
        ("permit", |r| r.permit.signature[0] ^= 1),
        ("contribution", |r| r.accepted[1].signature[0] ^= 1),
        ("credential", |r| r.accepted[1].credential.signature[0] ^= 1),
        ("share", |r| r.shares[0].signature[0] ^= 1),
        ("hand-over", |r| r.authority_chain[0].old_signature[0] ^= 1),
    ];
    let (receipts, anchors) = frozen(FIRST_V2_KEY_EPOCH);
    for (name, edit) in signatures {
        let mut changed = receipts[1].clone();
        edit(&mut changed);
        assert_eq!(
            verify_receipt(&changed, &anchors),
            Err(ContractError("authentication-failed")),
            "{name}"
        );
    }
    // A signature by a real key that is not the signer's.
    let mut swapped = receipts[1].clone();
    swapped.accepted[1].signature = receipts[1].accepted[0].signature.clone();
    assert_eq!(
        verify_receipt(&swapped, &anchors),
        Err(ContractError("authentication-failed"))
    );
}

/// The byte constants in `acceptance/ed25519.rs` are the certificates of the vectors.
#[test]
fn standalone_certificate_constants_match_the_vectors() {
    let mut rows = ed25519::CERTIFICATES.iter();
    for key_epoch in EPOCHS {
        for receipt in frozen(key_epoch).0 {
            let c = receipt.certificate;
            let expected = [hex(&c.authority), hex(&c.id().unwrap()), hex(&c.signature)];
            assert_eq!(expected.as_slice(), rows.next().unwrap());
        }
    }
    assert!(rows.next().is_none());
}

/// An issuer key of small order would let anyone sign credentials for it. The library
/// has to use the strict check that `acceptance/ed25519.rs` shows to be the difference.
#[test]
fn small_order_issuer_is_refused_by_the_library() {
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let mut context = receipts[0].context.clone();
    let mut credential = receipts[0].accepted[0].credential.clone();
    credential.verify(&context).unwrap();
    context.issuer = std::array::from_fn(|i| u8::from(i == 0));
    credential.signature = (0..64).map(|i| u8::from(i == 0)).collect();
    assert_eq!(
        credential.verify(&context),
        Err(ContractError("authentication-failed"))
    );
}

fn verifying(receipt: &Receipt) -> (Vec<u8>, Verifier) {
    let bytes = unhex(&receipt.verifying_key).unwrap();
    let verifier = Verifier::from_bytes(&bytes).unwrap();
    (bytes, verifier)
}

/// Arkworks 0.5 compressed encodings: 32-byte G1 and 64-byte G2 with two flag bits in the
/// last byte (0x80 y sign, 0x40 infinity). Proof is A (G1), B (G2), C (G1).
#[test]
fn malformed_proofs_are_refused() {
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let context = &receipts[0].context;
    let (_, verifier) = verifying(&receipts[0]);
    let good = &receipts[0].accepted[0];
    assert_eq!(verifier.verify(context, good), Ok(true));
    let verdict = |edit: &dyn Fn(&mut Vec<u8>)| {
        let mut changed: Contribution = good.clone();
        edit(&mut changed.proof);
        assert_ne!(changed.proof, good.proof);
        verifier.verify(context, &changed)
    };
    let refused = |code| Err(ContractError(code));
    assert_eq!(
        verdict(&|p| {
            p.pop();
        }),
        refused("proof-length")
    );
    assert_eq!(verdict(&|p| p.push(0)), refused("proof-length"));
    assert_eq!(verdict(&|p| p.clear()), refused("proof-length"));
    let canonical = || refused("proof-canonical-encoding");
    for (start, end) in [(0, 32), (32, 96), (96, 128)] {
        // Coordinate at or above the field modulus, both flags at once, and the identity
        // with leftover coordinate bits.
        assert_eq!(verdict(&|p| p[start..end].fill(0x3f)), canonical());
        assert_eq!(verdict(&|p| p[end - 1] |= 0xc0), canonical());
        assert_eq!(
            verdict(&|p| p[end - 1] = (p[end - 1] & 0x3f) | 0x40),
            canonical()
        );
        // Well-formed but wrong: the negated point, and the canonical identity.
        assert_eq!(verdict(&|p| p[end - 1] ^= 0x80), Ok(false));
        assert_eq!(
            verdict(&|p| {
                p[start..end].fill(0);
                p[end - 1] = 0x40;
            }),
            Ok(false)
        );
    }
    // A and C exchanged; another contribution's proof; a proof under another key.
    assert_eq!(
        verdict(&|p| {
            let (a, c) = (p[..32].to_vec(), p[96..].to_vec());
            p[..32].copy_from_slice(&c);
            p[96..].copy_from_slice(&a);
        }),
        Ok(false)
    );
    let foreign = receipts[0].accepted[1].proof.clone();
    assert_eq!(verdict(&|p| p.clone_from(&foreign)), Ok(false));
    let foreign = frozen(FIRST_V2_KEY_EPOCH + 1).0[0].accepted[0]
        .proof
        .clone();
    assert_eq!(verdict(&|p| p.clone_from(&foreign)), Ok(false));
}

/// The verdict depends on every public input: context, parent model, output, data.
#[test]
fn proof_is_bound_to_each_public_input() {
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let (_, verifier) = verifying(&receipts[0]);
    let (context, good) = (&receipts[0].context, &receipts[0].accepted[0]);
    let other = &receipts[0].accepted[1];
    for output in [true, false] {
        let mut changed = good.clone();
        if output {
            changed.output.clone_from(&other.output);
        } else {
            changed.data.clone_from(&other.data);
        }
        assert_eq!(verifier.verify(context, &changed), Ok(false));
    }
    let edits: [fn(&mut Context); 2] = [|c| c.expires_at -= 1, |c| c.parent.model = 9];
    for edit in edits {
        let mut context = context.clone();
        edit(&mut context);
        let mut changed = good.clone();
        assert_eq!(
            verifier.verify(&context, &changed),
            Err(ContractError("proof-context"))
        );
        // Relabelled for the changed context, only the proof can refuse it.
        changed.context = context.id().unwrap();
        assert_eq!(verifier.verify(&context, &changed), Ok(false));
    }
}

#[test]
fn malformed_verifying_keys_are_refused() {
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let (bytes, verifier) = verifying(&receipts[0]);
    assert_eq!(verifier.encoded(), bytes);
    let refusal = |edit: &dyn Fn(&mut Vec<u8>)| {
        let mut changed = bytes.clone();
        edit(&mut changed);
        assert_ne!(changed, bytes);
        Verifier::from_bytes(&changed).err().unwrap().0
    };
    assert_eq!(refusal(&|b| b[0] ^= 1), "key-file-header");
    assert_eq!(refusal(&|b| b[8] = 2), "key-file-header");
    assert_eq!(refusal(&|b| b[BODY - 5] ^= 1), "key-file-digest");
    for (name, edit) in [
        (
            "cut",
            (|b: &mut Vec<u8>| {
                b.pop();
            }) as fn(&mut Vec<u8>),
        ),
        ("extended", |b| b.push(0)),
        ("empty", |b| b.clear()),
    ] {
        assert!(refusal(&edit).starts_with("key-file-"), "{name}");
    }
    // alpha (G1): modulus overflow, both flags, identity with leftover bits.
    assert_eq!(
        refusal(&|b| b[BODY..BODY + 32].fill(0x3f)),
        "key-file-encoding"
    );
    assert_eq!(refusal(&|b| b[BODY + 31] |= 0xc0), "key-file-encoding");
    assert_eq!(
        refusal(&|b| b[BODY + 31] = (b[BODY + 31] & 0x3f) | 0x40),
        "key-file-encoding"
    );
    // The negated alpha is a valid point, but no longer the key its ID names.
    assert_eq!(refusal(&|b| b[BODY + 31] ^= 0x80), "key-file-digest");
}

/// A point of BN254's twist outside the prime-order subgroup must not decode: the
/// smallest x = (n, 0) whose compressed encoding is on the curve is almost surely one.
#[test]
fn verifying_key_with_a_point_outside_the_subgroup_is_refused() {
    use ark_bn254::G2Affine;
    use ark_ec::AffineRepr;
    use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
    let point = (1u64..)
        .find_map(|n| {
            let x = ark_bn254::Fq2::new(n.into(), 0.into());
            G2Affine::get_point_from_x_unchecked(x, false)
        })
        .unwrap();
    assert!(point.is_on_curve() && !point.is_zero());
    assert!(!point.is_in_correct_subgroup_assuming_on_curve());
    let mut encoded = Vec::new();
    point.serialize_compressed(&mut encoded).unwrap();
    assert!(G2Affine::deserialize_compressed(encoded.as_slice()).is_err());
    assert!(G2Affine::deserialize_compressed_unchecked(encoded.as_slice()).is_ok());
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let (bytes, verifier) = verifying(&receipts[0]);
    let good = &receipts[0].accepted[0];
    let mut changed = good.clone();
    changed.proof[32..96].copy_from_slice(&encoded);
    assert_eq!(
        verifier.verify(&receipts[0].context, &changed),
        Err(ContractError("proof-canonical-encoding"))
    );
    let beta = BODY + 32;
    let mut key = bytes.clone();
    key[beta..beta + 64].copy_from_slice(&encoded);
    assert_eq!(
        Verifier::from_bytes(&key).err(),
        Some(ContractError("key-file-encoding"))
    );
}

/// Fresh keys, credential, proof and signature with the dependencies under test.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 setup; runs in release (scripts/validate-aggregation)"
)]
fn fresh_setup_proof_and_signature_verify() {
    let (receipts, _) = frozen(FIRST_V2_KEY_EPOCH);
    let parameters = Parameters::setup().unwrap();
    let issuer = SigningKey::from_bytes(&[51; 32]);
    let key = SigningKey::from_bytes(&[52; 32]);
    let public = key.verifying_key().to_bytes();
    let credential = Credential::issue(&issuer, [1; 32], [11; 32], public, 0, 1000).unwrap();
    let mut context = receipts[0].context.clone();
    context.issuer = issuer.verifying_key().to_bytes();
    context.proof_key = parameters.key_id;
    let client = Client::new(key, credential).unwrap();
    let file = parameters
        .verifying_key_file(context.relation_id, context.key_epoch)
        .unwrap();
    let verifier = Verifier::from_bytes(&file).unwrap();
    let mut proofs = Vec::new();
    for (x, y) in [(16, 16), (-32, 32), (0, 0)] {
        let (contribution, _) = client
            .contribute(&context, &parameters, Witness::new(x, y))
            .unwrap();
        verifier
            .validate_contribution(&context, &contribution)
            .unwrap();
        proofs.push(contribution);
    }
    // The old verifying key refuses the new proof, and the new key the old proof.
    let (_, old) = verifying(&receipts[0]);
    let mut relabelled = proofs[0].clone();
    relabelled.context = receipts[0].context.id().unwrap();
    assert_eq!(old.verify(&receipts[0].context, &relabelled), Ok(false));
    let mut relabelled = receipts[0].accepted[0].clone();
    relabelled.context = context.id().unwrap();
    assert_eq!(verifier.verify(&context, &relabelled), Ok(false));
}
