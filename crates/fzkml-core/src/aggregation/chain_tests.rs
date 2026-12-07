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
