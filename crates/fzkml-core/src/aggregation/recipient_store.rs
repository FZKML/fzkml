//! Durable recipient share storage (OS-14 (#202)). A per-recipient 0600 SQLite file keyed
//! by (context, serial) that replays stored packets into the in-memory `Recipient` on
//! open, so a recipient that restarts after acknowledging still produces its aggregate
//! share. First-body pinning is kept: a second body for a serial is refused after
//! restart. `Recipient` itself (S01's `roles.rs`) is not changed; this wraps it.
//! Shares at rest are protected by file permissions only (S03 local decision 8); the
//! stored frames are the sealed OS-28 (#216) frames, opened again on replay with the
//! recipient's HPKE key, which sits beside the store under the same file permissions.
use super::wire::{RecipientEncryptionKey, SealedPacket};
use super::{
    AggregateShare, Availability, Context, Contribution, Id, Parameters, Permit, Recipient, Result,
    encoded, ensure,
};
use crate::ContractError;
use ed25519_dalek::SigningKey;
use rusqlite::{Connection, OptionalExtension, params};
use std::{fs::OpenOptions, path::Path, time::Duration};

fn database<T>(result: rusqlite::Result<T>) -> Result<T> {
    result.map_err(|_| ContractError("recipient-store-operation"))
}

pub struct DurableRecipient {
    inner: Recipient,
    encryption: RecipientEncryptionKey,
    connection: Connection,
}
impl DurableRecipient {
    /// Open (or create, mode 0600) the store and replay every stored packet. Each replay
    /// re-validates the contribution proof, so a tampered store is refused. The store is
    /// bound to the recipient's Ed25519 key, index and HPKE public key.
    pub fn open(
        path: &Path,
        index: u8,
        key: SigningKey,
        encryption: RecipientEncryptionKey,
        parameters: &Parameters,
    ) -> Result<Self> {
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
                .map_err(|_| ContractError("recipient-store-create"))?;
        }
        let info = std::fs::symlink_metadata(path)
            .map_err(|_| ContractError("recipient-store-metadata"))?;
        ensure(
            info.is_file() && !info.file_type().is_symlink(),
            "recipient-store-path",
        )?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            ensure(
                info.mode() & 0o077 == 0 && info.nlink() == 1,
                "recipient-store-permissions",
            )?;
        }
        let connection = database(Connection::open(path))?;
        database(connection.busy_timeout(Duration::from_secs(10)))?;
        database(connection.execute_batch(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS contexts (id BLOB PRIMARY KEY, context BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS packets (context BLOB NOT NULL, serial BLOB NOT NULL, body BLOB NOT NULL, contribution BLOB NOT NULL, frame BLOB NOT NULL, PRIMARY KEY(context,serial));",
        ))?;
        let mut inner = Recipient::new(index, key)?;
        let binding = [
            inner.public_key().as_slice(),
            &[index],
            &encryption.public_key(),
        ]
        .concat();
        let stored: Option<Vec<u8>> = database(
            connection
                .query_row("SELECT value FROM meta WHERE name='recipient'", [], |r| {
                    r.get(0)
                })
                .optional(),
        )?;
        match stored {
            Some(stored) => ensure(stored == binding, "recipient-store-key")?,
            None => {
                database(connection.execute(
                    "INSERT INTO meta VALUES ('recipient',?1)",
                    [binding.as_slice()],
                ))?;
            }
        }
        let rows: Vec<(Vec<u8>, Vec<u8>, Vec<u8>)> = {
            let mut query = database(connection.prepare(
                "SELECT contexts.context,packets.contribution,packets.frame FROM packets JOIN contexts ON contexts.id=packets.context ORDER BY packets.rowid",
            ))?;
            database(
                query
                    .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                    .and_then(|rows| rows.collect()),
            )?
        };
        for (context, contribution, frame) in rows {
            let context: Context = super::durable::parse(&context)?;
            let contribution: Contribution = super::durable::parse(&contribution)?;
            let packet = SealedPacket::from_bytes(frame)?.open(
                &encryption,
                &context,
                &contribution,
                index,
            )?;
            inner.receive(&context, parameters, &contribution, packet)?;
        }
        Ok(Self {
            inner,
            encryption,
            connection,
        })
    }
    pub fn public_key(&self) -> [u8; 32] {
        self.inner.public_key()
    }
    /// The HPKE public key clients seal this recipient's packets to.
    pub fn encryption_public_key(&self) -> [u8; 32] {
        self.encryption.public_key()
    }
    /// Store first (durably), then acknowledge. A crash between the two leaves the
    /// packet stored; redelivery returns the identical deterministic Ed25519 ack.
    pub fn receive(
        &mut self,
        context: &Context,
        parameters: &Parameters,
        c: &Contribution,
        frame: &SealedPacket,
        index: u8,
    ) -> Result<Availability> {
        let id = context.id()?;
        let packet = frame.open(&self.encryption, context, c, index)?;
        let previous: Option<Vec<u8>> = database(
            self.connection
                .query_row(
                    "SELECT body FROM packets WHERE context=?1 AND serial=?2",
                    params![id.as_slice(), c.credential.serial.as_slice()],
                    |r| r.get(0),
                )
                .optional(),
        )?;
        if let Some(previous) = previous {
            ensure(previous == c.body()?, "recipient-equivocation")?;
        }
        // Validates proof, routing and payload commitment before anything is stored.
        let ack = self.inner.receive(context, parameters, c, packet)?;
        let tx = database(self.connection.transaction())?;
        database(tx.execute(
            "INSERT OR IGNORE INTO contexts VALUES (?1,?2)",
            params![id.as_slice(), encoded(context)?],
        ))?;
        database(tx.execute(
            "INSERT OR IGNORE INTO packets VALUES (?1,?2,?3,?4,?5)",
            params![
                id.as_slice(),
                c.credential.serial.as_slice(),
                c.body()?.as_slice(),
                encoded(c)?,
                frame.as_bytes()
            ],
        ))?;
        database(tx.commit())?;
        super::durable::fault_point("S1");
        Ok(ack)
    }
    pub fn aggregate(
        &self,
        context: &Context,
        permit: &Permit,
        accepted: &[Contribution],
    ) -> Result<AggregateShare> {
        self.inner.aggregate(context, permit, accepted)
    }
    /// Delete every stored share for a context after its release or abort.
    pub fn forget(&mut self, context: Id) -> Result<usize> {
        let tx = database(self.connection.transaction())?;
        let removed =
            database(tx.execute("DELETE FROM packets WHERE context=?1", [context.as_slice()]))?;
        database(tx.execute("DELETE FROM contexts WHERE id=?1", [context.as_slice()]))?;
        database(tx.commit())?;
        Ok(removed)
    }
    pub fn stored(&self, context: Id) -> Result<usize> {
        database(self.connection.query_row(
            "SELECT count(*) FROM packets WHERE context=?1",
            [context.as_slice()],
            |r| r.get(0),
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::{Directory, Fixture};
    use super::*;
    use crate::aggregation::{Ledger, Packet};
    use ark_ed_on_bn254::Fr;

    /// Fixed test-only HPKE secret of recipient 1.
    const ENCRYPTION: [u8; 32] = [0x51; 32];
    fn encryption() -> RecipientEncryptionKey {
        RecipientEncryptionKey::from_bytes(&ENCRYPTION).unwrap()
    }
    fn seal1(packet: &Packet) -> SealedPacket {
        SealedPacket::seal(packet, &encryption().public_key()).unwrap()
    }
    struct Round {
        directory: Directory,
        f: Fixture,
        store: std::path::PathBuf,
    }
    impl Round {
        fn new() -> Self {
            let directory = Directory::new();
            let store = directory.0.join("recipient-1.sqlite");
            Self {
                directory,
                f: Fixture::new(),
                store,
            }
        }
        fn recipient(&self) -> DurableRecipient {
            DurableRecipient::open(
                &self.store,
                1,
                self.f.recipient_keys[0].clone(),
                encryption(),
                &self.f.parameters,
            )
            .unwrap()
        }
        /// Deliver all three contributions: recipient 1 durable, 2 and 3 in memory.
        fn deliver(&mut self, ledger: &mut Ledger, durable: &mut DurableRecipient) {
            for i in 0..3 {
                let (c, packets) = self.f.contribution(i);
                let [p1, p2, p3] = packets;
                let a1 = durable
                    .receive(&self.f.context, &self.f.parameters, &c, &seal1(&p1), 1)
                    .unwrap();
                let a2 = self.f.recipients[1]
                    .receive(&self.f.context, &self.f.parameters, &c, p2)
                    .unwrap();
                let a3 = self.f.recipients[2]
                    .receive(&self.f.context, &self.f.parameters, &c, p3)
                    .unwrap();
                ledger
                    .admit(&self.f.context, &self.f.parameters, &c, &[a1, a2, a3])
                    .unwrap();
            }
        }
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn recipient_restart_after_ack_still_aggregates() {
        let mut r = Round::new();
        let mut ledger = r.f.ledger(&r.directory.db());
        ledger.begin(&r.f.context).unwrap();
        let mut durable = r.recipient();
        r.deliver(&mut ledger, &mut durable);
        drop(durable); // host reboot after acknowledging
        let durable = r.recipient();
        assert_eq!(durable.stored(r.f.context.id().unwrap()).unwrap(), 3);
        let (root, accepted) = ledger.freeze(&r.f.context).unwrap();
        let permit = ledger.reserve(&r.f.context, root, [1; 32]).unwrap();
        let s1 = durable.aggregate(&r.f.context, &permit, &accepted).unwrap();
        let s2 = r.f.recipients[1]
            .aggregate(&r.f.context, &permit, &accepted)
            .unwrap();
        let released = ledger
            .finish(&r.f.context, &permit, &[s1, s2], [1; 32])
            .unwrap();
        assert_eq!((released.weighted_sum, released.model), (36, 9));
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn second_body_for_same_serial_rejected_after_restart() {
        let mut r = Round::new();
        let mut ledger = r.f.ledger(&r.directory.db());
        ledger.begin(&r.f.context).unwrap();
        let mut durable = r.recipient();
        r.deliver(&mut ledger, &mut durable);
        drop(durable);
        let mut durable = r.recipient();
        let (other, packets) = r.f.contribution(0);
        let p1 = seal1(&packets[0]);
        assert_eq!(
            durable
                .receive(&r.f.context, &r.f.parameters, &other, &p1, 1)
                .err(),
            Some(ContractError("recipient-equivocation"))
        );
    }

    #[test]
    fn store_with_wrong_recipient_key_refused() {
        let r = Round::new();
        drop(r.recipient());
        let open = |index: u8, key: usize, encryption: RecipientEncryptionKey| {
            DurableRecipient::open(
                &r.store,
                index,
                r.f.recipient_keys[key].clone(),
                encryption,
                &r.f.parameters,
            )
            .err()
        };
        let expected = Some(ContractError("recipient-store-key"));
        assert_eq!(open(1, 1, encryption()), expected);
        assert_eq!(open(2, 0, encryption()), expected);
        assert_eq!(open(1, 0, RecipientEncryptionKey::generate()), expected);
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn shares_deleted_after_release() {
        let mut r = Round::new();
        let mut ledger = r.f.ledger(&r.directory.db());
        ledger.begin(&r.f.context).unwrap();
        let mut durable = r.recipient();
        r.deliver(&mut ledger, &mut durable);
        let (root, accepted) = ledger.freeze(&r.f.context).unwrap();
        let permit = ledger.reserve(&r.f.context, root, [1; 32]).unwrap();
        let shares = vec![
            durable.aggregate(&r.f.context, &permit, &accepted).unwrap(),
            r.f.recipients[1]
                .aggregate(&r.f.context, &permit, &accepted)
                .unwrap(),
        ];
        ledger
            .finish(&r.f.context, &permit, &shares, [1; 32])
            .unwrap();
        assert_eq!(durable.forget(r.f.context.id().unwrap()).unwrap(), 3);
        drop(durable);
        let durable = r.recipient();
        assert_eq!(durable.stored(r.f.context.id().unwrap()).unwrap(), 0);
        assert_eq!(
            durable.aggregate(&r.f.context, &permit, &accepted).err(),
            Some(ContractError("committed-payload-unavailable"))
        );
    }

    #[derive(serde::Serialize, serde::Deserialize)]
    struct WorkerInput {
        key: [u8; 32],
        context: Context,
        contribution: Contribution,
        frame: Vec<u8>,
        proving_key: String,
    }

    // Subprocess entry point: stores the packet, then exits before the ack leaves.
    #[test]
    fn store_then_exit_worker() {
        let Ok(dir) = std::env::var("FZKML_RECIPIENT_STORE_WORKER") else {
            return;
        };
        let dir = std::path::PathBuf::from(dir);
        let input: WorkerInput =
            serde_json::from_slice(&std::fs::read(dir.join("input.json")).unwrap()).unwrap();
        // OS-03 (#192) proving-key file written by the parent test.
        let (parameters, _) = Parameters::load(&dir.join(&input.proving_key)).unwrap();
        let mut durable = DurableRecipient::open(
            &dir.join("recipient-1.sqlite"),
            1,
            SigningKey::from_bytes(&input.key),
            encryption(),
            &parameters,
        )
        .unwrap();
        let frame = SealedPacket::from_bytes(input.frame).unwrap();
        let _ack = durable
            .receive(&input.context, &parameters, &input.contribution, &frame, 1)
            .unwrap();
        std::process::exit(79); // killed after the store commit, before the ack is sent
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn recipient_killed_between_store_and_ack_resends_same_ack() {
        let r = Round::new();
        let (c, packets) = r.f.contribution(0);
        let p1 = seal1(&packets[0]);
        let files =
            r.f.parameters
                .write(
                    &r.directory.0,
                    r.f.context.relation_id,
                    r.f.context.key_epoch,
                )
                .unwrap();
        std::fs::write(
            r.directory.0.join("input.json"),
            serde_json::to_vec(&WorkerInput {
                key: r.f.recipient_keys[0].to_bytes(),
                context: r.f.context.clone(),
                contribution: c.clone(),
                frame: p1.as_bytes().to_vec(),
                proving_key: files.proving.clone(),
            })
            .unwrap(),
        )
        .unwrap();
        let status = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "aggregation::recipient_store::tests::store_then_exit_worker",
                "--nocapture",
            ])
            .env("FZKML_RECIPIENT_STORE_WORKER", &r.directory.0)
            .status()
            .unwrap();
        assert_eq!(status.code(), Some(79));
        let mut durable = r.recipient();
        assert_eq!(durable.stored(r.f.context.id().unwrap()).unwrap(), 1);
        let resent = durable
            .receive(&r.f.context, &r.f.parameters, &c, &p1, 1)
            .unwrap();
        // Deterministic Ed25519: the ack an uninterrupted recipient would have sent.
        let fresh = Recipient::new(1, r.f.recipient_keys[0].clone())
            .unwrap()
            .receive(
                &r.f.context,
                &r.f.parameters,
                &c,
                p1.open(&encryption(), &r.f.context, &c, 1).unwrap(),
            )
            .unwrap();
        assert_eq!(resent, fresh);
        assert_eq!(durable.stored(r.f.context.id().unwrap()).unwrap(), 1);
    }

    /// S1-G3: after a durable ack and a restart, redelivery of the same frame returns the
    /// ack that was actually sent before the restart, and the packet is stored once.
    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn redelivery_after_ack_and_restart_returns_identical_ack() {
        let r = Round::new();
        let id = r.f.context.id().unwrap();
        let (c, packets) = r.f.contribution(0);
        let p1 = seal1(&packets[0]);
        let mut durable = r.recipient();
        let sent = durable
            .receive(&r.f.context, &r.f.parameters, &c, &p1, 1)
            .unwrap();
        assert_eq!(durable.stored(id).unwrap(), 1);
        drop(durable); // host reboot after the ack left
        let mut durable = r.recipient();
        assert_eq!(durable.stored(id).unwrap(), 1);
        let resent = durable
            .receive(&r.f.context, &r.f.parameters, &c, &p1, 1)
            .unwrap();
        assert_eq!(resent, sent);
        assert_eq!(durable.stored(id).unwrap(), 1);
    }

    /// S6-G2 (a): an older copy of the store, missing packets acknowledged after it was
    /// taken, cannot produce the aggregate share: `committed-payload-unavailable`.
    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn older_store_copy_missing_acked_packets_cannot_aggregate() {
        let mut r = Round::new();
        let id = r.f.context.id().unwrap();
        let old = r.directory.0.join("recipient-1-old.sqlite");
        let mut ledger = r.f.ledger(&r.directory.db());
        ledger.begin(&r.f.context).unwrap();
        let mut durable = r.recipient();
        for i in 0..3 {
            let (c, packets) = r.f.contribution(i);
            let [p1, p2, p3] = packets;
            let a1 = durable
                .receive(&r.f.context, &r.f.parameters, &c, &seal1(&p1), 1)
                .unwrap();
            let a2 = r.f.recipients[1]
                .receive(&r.f.context, &r.f.parameters, &c, p2)
                .unwrap();
            let a3 = r.f.recipients[2]
                .receive(&r.f.context, &r.f.parameters, &c, p3)
                .unwrap();
            ledger
                .admit(&r.f.context, &r.f.parameters, &c, &[a1, a2, a3])
                .unwrap();
            if i == 0 {
                // Close (checkpoints the WAL into the file), copy, reopen.
                drop(durable);
                std::fs::copy(&r.store, &old).unwrap();
                durable = r.recipient();
            }
        }
        assert_eq!(durable.stored(id).unwrap(), 3);
        let (root, accepted) = ledger.freeze(&r.f.context).unwrap();
        let permit = ledger.reserve(&r.f.context, root, [1; 32]).unwrap();
        // The current store aggregates; the older copy put in its place does not.
        durable.aggregate(&r.f.context, &permit, &accepted).unwrap();
        drop(durable);
        for suffix in ["-wal", "-shm"] {
            let mut side = r.store.as_os_str().to_owned();
            side.push(suffix);
            let _ = std::fs::remove_file(std::path::PathBuf::from(side));
        }
        std::fs::rename(&old, &r.store).unwrap();
        let durable = r.recipient();
        assert_eq!(durable.stored(id).unwrap(), 1);
        assert_eq!(
            durable.aggregate(&r.f.context, &permit, &accepted).err(),
            Some(ContractError("committed-payload-unavailable"))
        );
    }

    /// S6-G2 (b): a tampered stored frame is refused when the store is opened. The replay
    /// opens every frame again (HPKE, with context, serial, body and recipient index in
    /// the associated data) and re-checks the payload commitment.
    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn tampered_stored_frame_refused_at_open() {
        let r = Round::new();
        let (c, packets) = r.f.contribution(0);
        let (_, other) = r.f.contribution(1);
        let p1 = seal1(&packets[0]);
        let mut durable = r.recipient();
        durable
            .receive(&r.f.context, &r.f.parameters, &c, &p1, 1)
            .unwrap();
        drop(durable);
        let reopen = |frame: &[u8]| {
            let connection = Connection::open(&r.store).unwrap();
            assert_eq!(
                connection
                    .execute("UPDATE packets SET frame=?1", [frame])
                    .unwrap(),
                1
            );
            drop(connection);
            DurableRecipient::open(
                &r.store,
                1,
                r.f.recipient_keys[0].clone(),
                encryption(),
                &r.f.parameters,
            )
            .err()
        };
        // A frame that authenticates under the recipient's key but carries another
        // share fails the payload commitment.
        let mut substituted = packets[0].clone();
        substituted.share += Fr::from(1u64);
        assert_eq!(
            reopen(seal1(&substituted).as_bytes()),
            Some(ContractError("proved-payload-substitution"))
        );
        // One flipped ciphertext bit fails authentication.
        let mut flipped = p1.as_bytes().to_vec();
        let last = flipped.len() - 1;
        flipped[last] ^= 1;
        assert_eq!(
            reopen(&flipped),
            Some(ContractError("sealed-packet-authentication"))
        );
        // A valid frame of another contribution, moved into this row, fails
        // authentication: its serial and body are in the associated data.
        assert_eq!(
            reopen(seal1(&other[0]).as_bytes()),
            Some(ContractError("sealed-packet-authentication"))
        );
        // The original frame opens again.
        assert_eq!(reopen(p1.as_bytes()), None);
    }

    /// S6-G2 (c): a group/other-readable, hard-linked, symlinked or non-file store is
    /// refused with the exact path/permission codes.
    #[cfg(unix)]
    #[test]
    fn store_permissions_and_path_checks() {
        use std::os::unix::fs::PermissionsExt;
        let r = Round::new();
        let open = |path: &Path| {
            DurableRecipient::open(
                path,
                1,
                r.f.recipient_keys[0].clone(),
                encryption(),
                &r.f.parameters,
            )
            .err()
        };
        drop(r.recipient());
        assert_eq!(
            std::fs::metadata(&r.store).unwrap().permissions().mode() & 0o777,
            0o600
        );
        std::fs::set_permissions(&r.store, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(
            open(&r.store),
            Some(ContractError("recipient-store-permissions"))
        );
        std::fs::set_permissions(&r.store, std::fs::Permissions::from_mode(0o600)).unwrap();
        drop(r.recipient());
        let link = r.directory.0.join("hard-link.sqlite");
        std::fs::hard_link(&r.store, &link).unwrap();
        assert_eq!(
            open(&r.store),
            Some(ContractError("recipient-store-permissions"))
        );
        std::fs::remove_file(&link).unwrap();
        drop(r.recipient());
        let symlink = r.directory.0.join("symlink.sqlite");
        std::os::unix::fs::symlink(&r.store, &symlink).unwrap();
        assert_eq!(open(&symlink), Some(ContractError("recipient-store-path")));
        let directory = r.directory.0.join("directory.sqlite");
        std::fs::create_dir(&directory).unwrap();
        assert_eq!(
            open(&directory),
            Some(ContractError("recipient-store-path"))
        );
    }
}
