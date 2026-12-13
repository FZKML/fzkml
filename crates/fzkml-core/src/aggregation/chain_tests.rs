//! OS-29 (#217), in-process half: two connected rounds on one durable authority.
//! These tests pin the ledger rules the receipt chain relies on; the multi-process
//! demo and `fzkml-verify receipt --chain` are tested in `crates/fzkml-run/tests/chain.rs`.
use super::*;
use ed25519_dalek::SigningKey;
use rand::{RngCore, rngs::OsRng};
use std::path::PathBuf;

struct Directory(PathBuf);
impl Directory {
    fn new() -> Self {
        let mut id = [0u8; 16];
        OsRng.fill_bytes(&mut id);
        let path = std::env::temp_dir().join(format!("fzkml-chain-{:x}", u128::from_le_bytes(id)));
        std::fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn db(&self) -> PathBuf {
        self.0.join("ledger.sqlite")
    }
}
impl Drop for Directory {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Chain {
    parameters: Parameters,
    authority: SigningKey,
    issuer: SigningKey,
    clients: Vec<Client>,
    recipients: Vec<Recipient>,
    genesis: Context,
}
impl Chain {
    fn new() -> Self {
        let authority = SigningKey::generate(&mut OsRng);
        let issuer = SigningKey::generate(&mut OsRng);
        let recipients: Vec<_> = (1u8..=3)
            .map(|i| Recipient::new(i, SigningKey::generate(&mut OsRng)).unwrap())
            .collect();
        let clients = (1u8..=3)
            .map(|i| {
                let key = SigningKey::generate(&mut OsRng);
                let credential = Credential::issue(
                    &issuer,
                    [i; 32],
                    [i + 10; 32],
                    key.verifying_key().to_bytes(),
                    0,
                    1000,
                )
                .unwrap();
                Client::new(key, credential).unwrap()
            })
            .collect();
        let parameters = Parameters::setup().unwrap();
        let genesis = super::tests::context_v2(
            State::new(8),
            std::array::from_fn(|i| recipients[i].public_key()),
            issuer.verifying_key().to_bytes(),
            authority.verifying_key().to_bytes(),
            parameters.key_id,
        );
        Self {
            parameters,
            authority,
            issuer,
            clients,
            recipients,
            genesis,
        }
    }
    fn ledger(&self, path: &std::path::Path) -> Result<Ledger> {
        Ledger::open(
            path,
            self.authority.clone(),
            self.issuer.verifying_key().to_bytes(),
            &self.genesis.parent,
        )
    }
    /// The next round's context takes the released child as its parent and names the
    /// release that produced it (`parent_release`, v2).
    fn next(&self, released: &Released) -> Context {
        let mut context = self.genesis.clone();
        context.parent = released.child.clone();
        context.round = released.child.sequence;
        context.parent_release = Some(released.release_id);
        context
    }
    fn round(&mut self, ledger: &mut Ledger, context: &Context, attempt: u8) -> Released {
        ledger.begin(context).unwrap();
        let values = [(16, 16), (-8, -16), (24, 8)];
        for (index, (x, y)) in values.into_iter().enumerate() {
            let (contribution, packets) = self.clients[index]
                .contribute(context, &self.parameters, Witness::new(x, y))
                .unwrap();
            let acks: Vec<_> = packets
                .into_iter()
                .zip(self.recipients.iter_mut())
                .map(|(packet, recipient)| {
                    recipient
                        .receive(context, &self.parameters, &contribution, packet)
                        .unwrap()
                })
                .collect();
            ledger
                .admit(context, &self.parameters, &contribution, &acks)
                .unwrap();
        }
        let (root, accepted) = ledger.freeze(context).unwrap();
        let permit = ledger.reserve(context, root, [attempt; 32]).unwrap();
        let shares: Vec<_> = self
            .recipients
            .iter()
            .map(|r| r.aggregate(context, &permit, &accepted).unwrap())
            .collect();
        ledger
            .finish(context, &permit, &shares[..2], [attempt; 32])
            .unwrap()
    }
}

fn code<T>(result: Result<T>) -> &'static str {
    match result {
        Ok(_) => panic!("expected a rejection"),
        Err(error) => error.0,
    }
}

#[test]
fn two_round_chain_in_process_releases_twice_and_rejects_stale_parent() {
    let mut chain = Chain::new();
    let directory = Directory::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let first_context = chain.genesis.clone();
    let first = chain.round(&mut ledger, &first_context, 1);
    assert_eq!(
        (first.weighted_sum, first.denominator, first.model),
        (36, 4, 9)
    );
    assert_eq!(ledger.head().unwrap(), first.child);

    // round2_with_stale_parent_rejected: genesis again, and a forged round-1 parent.
    assert_eq!(code(ledger.begin(&first_context)), "stale-parent");
    let second_context = chain.next(&first);
    let mut forged = second_context.clone();
    forged.parent.model += 1;
    assert_eq!(code(ledger.begin(&forged)), "stale-parent");

    let second = chain.round(&mut ledger, &second_context, 2);
    assert_eq!(
        (second.weighted_sum, second.denominator, second.model),
        (40, 4, 10)
    );
    assert_eq!(second.parent, first.child.id().unwrap());
    assert_eq!(second.context, second_context.id().unwrap());
    assert_eq!(second.child.sequence, 2);
    assert_ne!(second.release_id, first.release_id);
    assert_eq!(ledger.head().unwrap(), second.child);
    assert_eq!(ledger.release_count().unwrap(), 2);
    // A completed round cannot be begun again, in either order.
    assert_eq!(code(ledger.begin(&first_context)), "stale-parent");
    assert_eq!(code(ledger.begin(&second_context)), "stale-parent");
    eprintln!(
        "two-round chain models {} -> {} -> {}",
        first_context.parent.model, first.model, second.model
    );
}

#[test]
fn authority_restart_between_rounds_keeps_head_and_chain() {
    let mut chain = Chain::new();
    let directory = Directory::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let first_context = chain.genesis.clone();
    let first = chain.round(&mut ledger, &first_context, 1);
    drop(ledger);

    let wrong = Ledger::open(
        &directory.db(),
        SigningKey::generate(&mut OsRng),
        chain.issuer.verifying_key().to_bytes(),
        &chain.genesis.parent,
    );
    assert_eq!(code(wrong), "wrong-ledger-authority-or-genesis");

    let mut reopened = chain.ledger(&directory.db()).unwrap();
    assert_eq!(reopened.head().unwrap(), first.child);
    assert_eq!(
        reopened.recovered(&first_context).unwrap(),
        Some(first.clone())
    );
    assert_eq!(code(reopened.begin(&first_context)), "stale-parent");
    let second_context = chain.next(&first);
    let second = chain.round(&mut reopened, &second_context, 2);
    assert_eq!(second.parent, first.child.id().unwrap());
    drop(reopened);

    let reopened = chain.ledger(&directory.db()).unwrap();
    assert_eq!(reopened.head().unwrap(), second.child);
    assert_eq!(reopened.recovered(&first_context).unwrap(), Some(first));
    assert_eq!(reopened.recovered(&second_context).unwrap(), Some(second));
    assert_eq!(reopened.release_count().unwrap(), 2);
}

#[test]
fn second_round_must_name_the_release_of_its_parent() {
    let mut chain = Chain::new();
    let directory = Directory::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let first_context = chain.genesis.clone();
    let first = chain.round(&mut ledger, &first_context, 1);
    let second = chain.next(&first);
    let mut wrong = second.clone();
    wrong.parent_release = Some([7; 32]);
    assert_eq!(code(ledger.begin(&wrong)), "parent-release-mismatch");
    wrong.parent_release = None;
    assert_eq!(code(wrong.validate()), "parent-release-mismatch");
    ledger.begin(&second).unwrap();
}

/// Receipts, verifier and anchors for the authority-rotation chain tests.
impl Chain {
    fn verifier(&self) -> Verifier {
        Verifier::from_bytes(
            &self
                .parameters
                .verifying_key_file(self.genesis.relation_id, self.genesis.key_epoch)
                .unwrap(),
        )
        .unwrap()
    }
    fn anchors(&self) -> TrustAnchors {
        TrustAnchors {
            version: "fzkml-anchors-v1".into(),
            authority: self.genesis.authority,
            issuer: self.genesis.issuer,
            proof_key: self.genesis.proof_key,
            relation_id: self.genesis.relation_id,
            profile: "unregistered".into(),
            key_epoch: self.genesis.key_epoch,
            retired_issuers: Vec::new(),
        }
    }
    fn receipt(&self, ledger: &Ledger, context: &Context) -> Receipt {
        export_receipt(ledger, context.id().unwrap(), &self.verifier()).unwrap()
    }
}

/// `receipt` with its certificate re-signed by the round's authority after a test changed it:
/// a faulty authority, not a forgery.
fn resign(chain: &Chain, receipt: &Receipt) -> Receipt {
    let mut faulty = receipt.clone();
    faulty.certificate.signature = vec![];
    faulty.certificate.signature = roles::sign(&chain.authority, faulty.certificate.id().unwrap());
    faulty
}

/// A named edit to an exported receipt and the code the receipt verifier must refuse it with.
type ReceiptEdit = (&'static str, fn(&mut Receipt), &'static str);

/// #48 at the receipt verifier: the accepted set, its weights, the decryption shares and the
/// released aggregate are conserved from the certified round. Dropping, duplicating or
/// reordering an accepted contribution, changing a weight or the context, withholding or
/// duplicating a share, or changing the released sum or denominator is refused, including
/// when the round's own authority re-signs the altered sum or denominator. Share order is
/// not part of the statement (shares are a keyed set), so reordering them is accepted.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn receipt_refuses_unconserved_accepted_set_and_aggregate() {
    let directory = Directory::new();
    let mut chain = Chain::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let genesis = chain.genesis.clone();
    chain.round(&mut ledger, &genesis, 1);
    let receipt = chain.receipt(&ledger, &genesis);
    let anchors = chain.anchors();
    verify_receipt(&receipt, &anchors).unwrap();
    assert_eq!((receipt.accepted.len(), receipt.shares.len()), (3, 2));
    let code = |r: &Receipt| verify_receipt(r, &anchors).unwrap_err().0;

    let edits: [ReceiptEdit; 11] = [
        (
            "omit last",
            |r| drop(r.accepted.pop()),
            "accepted-set-incomplete",
        ),
        (
            "omit first",
            |r| drop(r.accepted.remove(0)),
            "accepted-set-incomplete",
        ),
        (
            "duplicate",
            |r| r.accepted.push(r.accepted[0].clone()),
            "accepted-set-incomplete",
        ),
        (
            "reorder",
            |r| r.accepted.swap(0, 1),
            "accepted-set-order-weight-or-duplicate",
        ),
        (
            "weight",
            |r| r.accepted[1].weight += 1,
            "contribution-lineage-weight",
        ),
        (
            "session",
            |r| r.context.session = [9; 32],
            "release-certificate-mismatch",
        ),
        (
            "context weights",
            |r| r.context.weights = [2, 1, 1],
            "release-certificate-mismatch",
        ),
        (
            "withheld share",
            |r| r.shares.truncate(1),
            "threshold-unavailable",
        ),
        (
            "duplicate share",
            |r| r.shares[1] = r.shares[0].clone(),
            "duplicate-recipient",
        ),
        (
            "extra share",
            |r| r.shares.push(r.shares[0].clone()),
            "duplicate-recipient",
        ),
        (
            "denominator",
            |r| r.released.denominator += 1,
            "release-certificate-mismatch",
        ),
    ];
    for (name, edit, expected) in edits {
        let mut altered = receipt.clone();
        edit(&mut altered);
        assert_eq!(code(&altered), expected, "{name}");
    }

    let resigned: [ReceiptEdit; 3] = [
        (
            "denominator",
            |r| {
                r.released.denominator += 1;
                r.certificate.denominator += 1;
            },
            "release-decision-substitution",
        ),
        (
            "weighted sum",
            |r| {
                r.released.weighted_sum += 1;
                r.certificate.weighted_sum += 1;
            },
            "release-decision-substitution",
        ),
        (
            "omit last",
            |r| drop(r.accepted.pop()),
            "accepted-set-incomplete",
        ),
    ];
    for (name, edit, expected) in resigned {
        let mut altered = receipt.clone();
        edit(&mut altered);
        assert_eq!(
            code(&resign(&chain, &altered)),
            expected,
            "re-signed {name}"
        );
    }

    let mut reordered = receipt.clone();
    reordered.shares.swap(0, 1);
    verify_receipt(&reordered, &anchors).unwrap();
}

/// A receipt whose certificate claims `rotations` and is re-signed by `key` (a forgery by
/// that key's holder), with its authority chain cut to `chain` records.
fn forge(receipt: &Receipt, rotations: Vec<Id>, chain: usize, key: &SigningKey) -> Receipt {
    let mut forged = receipt.clone();
    forged.authority_chain.truncate(chain);
    forged.certificate.rotations = rotations;
    forged.certificate.signature = vec![];
    forged.certificate.signature = roles::sign(key, forged.certificate.id().unwrap());
    forged
}

/// #234 follow-up to OS-29: a certificate's rotations fix its signing key, and a chain's
/// release keys sit where the certified rotations place them. Release 1 under K1, rotate
/// to K2, release 2 under K2, then rotate to K3 and K4; receipts exported before and
/// after the later rotations all chain.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn certified_rotations_fix_release_keys_in_a_chain() {
    let mut chain = Chain::new();
    let directory = Directory::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let anchors = chain.anchors();
    let first_context = chain.genesis.clone();
    let first = chain.round(&mut ledger, &first_context, 1);
    let k2 = SigningKey::generate(&mut OsRng);
    let rec1 = ledger.rotate_authority(&k2).unwrap();
    let mut second_context = chain.next(&first);
    second_context.authority = k2.verifying_key().to_bytes();
    let second = chain.round(&mut ledger, &second_context, 2);
    let early = chain.receipt(&ledger, &second_context);
    assert_eq!(early.certificate.rotations, vec![rec1.id().unwrap()]);
    let k3 = SigningKey::generate(&mut OsRng);
    let rec2 = ledger.rotate_authority(&k3).unwrap();
    let rec3 = ledger
        .rotate_authority(&SigningKey::generate(&mut OsRng))
        .unwrap();
    let one = chain.receipt(&ledger, &first_context);
    let two = chain.receipt(&ledger, &second_context);
    assert_eq!(one.authority_chain.len(), 3);
    let released = [first.release_id, second.release_id];
    assert_eq!(verify_chain(&one, &two, &anchors).unwrap(), released);
    // Receipt 1 exported later than receipt 2: the chains still agree.
    assert_eq!(verify_chain(&one, &early, &anchors).unwrap(), released);
    assert_eq!(
        super::receipt::keys_between(&one, &two, &anchors).unwrap(),
        vec![chain.genesis.authority, k2.verifying_key().to_bytes()]
    );

    // Single receipt: K2 claiming the K2 -> K3 hand-over too signs for a key it handed
    // over; a gap in the claimed run is not a chain run. Both were accepted before.
    let ids = [rec1.id().unwrap(), rec2.id().unwrap(), rec3.id().unwrap()];
    let past_own_key = forge(&two, ids[..2].to_vec(), 3, &k2);
    assert_eq!(
        code(verify_receipt(&past_own_key, &anchors)),
        "untrusted-round-authority"
    );
    let gap = forge(&two, vec![ids[0], ids[2]], 3, &k2);
    assert_eq!(
        code(verify_receipt(&gap, &anchors)),
        "authority-rotation-chain"
    );
    // Chains that disagree are refused.
    let mut other = two.clone();
    other.authority_chain.swap(1, 2);
    assert_eq!(
        code(verify_chain(&one, &other, &anchors)),
        "receipt-chain-authority"
    );
}

/// A rotate-back (K1 -> K2 -> K1) before release 1, which certifies both rotations, puts
/// K2 between two K1 positions of the chain although it was retired before release 1. A
/// receipt 2 re-signed by K2 with no new rotations verifies on its own (K2 is in the
/// chain) but cannot follow release 1: both releases would need the same key.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn key_retired_before_release_one_cannot_sign_release_two() {
    let mut chain = Chain::new();
    let directory = Directory::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let anchors = chain.anchors();
    let k2 = SigningKey::generate(&mut OsRng);
    ledger.rotate_authority(&k2).unwrap();
    ledger.rotate_authority(&chain.authority.clone()).unwrap();
    let first_context = chain.genesis.clone();
    let first = chain.round(&mut ledger, &first_context, 1);
    let one = chain.receipt(&ledger, &first_context);
    assert_eq!(one.certificate.rotations.len(), 2);
    // An honest release 2 under K2 needs a new hand-over to K2.
    ledger.rotate_authority(&k2).unwrap();
    let mut second_context = chain.next(&first);
    second_context.authority = k2.verifying_key().to_bytes();
    let second = chain.round(&mut ledger, &second_context, 2);
    let two = chain.receipt(&ledger, &second_context);
    assert_eq!(
        verify_chain(&one, &two, &anchors).unwrap(),
        [first.release_id, second.release_id]
    );
    // The forgery: K2 signs release 2 as if no hand-over followed release 1.
    let forged = forge(&two, Vec::new(), 2, &k2);
    assert_eq!(
        verify_receipt(&forged, &anchors).unwrap(),
        second.release_id
    );
    assert_eq!(
        code(verify_chain(&one, &forged, &anchors)),
        "receipt-chain-authority"
    );
}

/// An edit of a state and the code a receipt carrying it must produce.
type StateEdit = (fn(&mut State), &'static str);

/// OS-33 (#220), #45 consumer check at the receipt: a receipt whose released child state
/// or round context names another model ID, model version, optimizer or initialization
/// digest than the registered row is refused by `verify_receipt`, whether the change is
/// in the released child or in the context's parent.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn receipt_refuses_altered_model_identifiers() {
    let directory = Directory::new();
    let mut chain = Chain::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let genesis = chain.genesis.clone();
    chain.round(&mut ledger, &genesis, 1);
    let receipt = chain.receipt(&ledger, &genesis);
    let anchors = chain.anchors();
    verify_receipt(&receipt, &anchors).unwrap();
    // Registry row → context parent → released child: the same identifiers throughout.
    let registered = genesis.parent.registered_model().unwrap();
    for state in [&receipt.context.parent, &receipt.released.child] {
        assert_eq!(
            (
                state.model_id.as_str(),
                state.model_version.as_str(),
                state.optimizer.as_str(),
                state.initialization,
            ),
            (
                registered.model_id.as_str(),
                registered.version.as_str(),
                registered.optimizer.as_str(),
                registered.initialization,
            )
        );
    }
    let edits: [StateEdit; 4] = [
        (
            |s| s.model_id = "pilot-a1-other".into(),
            "unregistered-model",
        ),
        (|s| s.model_version = "2".into(), "unregistered-model"),
        (
            |s| s.optimizer = "adam-v1".into(),
            "unsupported-complete-state",
        ),
        (
            |s| s.initialization[0] ^= 1,
            "initialization-digest-mismatch",
        ),
    ];
    for (edit, expected) in edits {
        let mut altered = receipt.clone();
        edit(&mut altered.released.child);
        assert_eq!(code(verify_receipt(&altered, &anchors)), expected);
        let mut altered = receipt.clone();
        edit(&mut altered.context.parent);
        assert_eq!(code(verify_receipt(&altered, &anchors)), expected);
    }
}

/// #45 ("the accepted transition links exactly to the declared parent and authorized
/// output") at the receipt: a well-formed released child that is not the parent's
/// successor under the reconstructed model is refused even when the round's own
/// authority re-signs the certificate over it (a faulty authority, not a forgery).
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
)]
fn receipt_refuses_resigned_child_that_is_not_the_parents_successor() {
    let directory = Directory::new();
    let mut chain = Chain::new();
    let mut ledger = chain.ledger(&directory.db()).unwrap();
    let genesis = chain.genesis.clone();
    chain.round(&mut ledger, &genesis, 1);
    let receipt = chain.receipt(&ledger, &genesis);
    let anchors = chain.anchors();
    let edits: [fn(&mut State); 3] = [|s| s.sequence += 1, |s| s.model += 1, |s| s.sequence -= 1];
    for edit in edits {
        let mut faulty = receipt.clone();
        edit(&mut faulty.released.child);
        // Without re-signing, the certificate no longer matches.
        assert_eq!(
            code(verify_receipt(&faulty, &anchors)),
            "release-certificate-mismatch"
        );
        faulty.certificate.child = faulty.released.child.id().unwrap();
        faulty.certificate.model = faulty.released.child.model;
        faulty.released.model = faulty.released.child.model;
        faulty.certificate.signature = vec![];
        faulty.certificate.signature =
            roles::sign(&chain.authority, faulty.certificate.id().unwrap());
        assert_eq!(
            code(verify_receipt(&faulty, &anchors)),
            "release-decision-substitution"
        );
    }
}
