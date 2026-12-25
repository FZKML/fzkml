//! Durable recipient share storage (OS-14 (#202)). A per-recipient 0600 SQLite file keyed
//! by (context, serial) that replays stored packets into the in-memory `Recipient` on
//! open, so a recipient that restarts after acknowledging still produces its aggregate
//! share. First-body pinning is kept: a second body for a serial is refused after
//! restart. `Recipient` itself (S01's `roles.rs`) is not changed; this wraps it.
//! Shares at rest are protected by file permissions only (S03 local decision 8); the
//! stored frames are the sealed OS-28 (#216) frames, opened again on replay with the
//! recipient's HPKE key, which sits beside the store under the same file permissions.
//!
//! Forgetting a context (#196, #259) deletes its frames and leaves no deleted byte in the
//! store files: the connection runs with `secure_delete=ON` and `temp_store=MEMORY`, and
//! every forget ends with `VACUUM` and `wal_checkpoint(TRUNCATE)`. The connection holds
//! the file in `locking_mode=EXCLUSIVE` (no `-shm` file, one process at a time), so an
//! operator cannot forget under a live recipient. A tombstone row (the public context id
//! only) refuses later packets and share requests for a forgotten context. Copies held
//! elsewhere (backups, freed filesystem blocks, swap) are out of scope.
use super::wire::{RecipientEncryptionKey, SealedPacket};
use super::{
    AggregateShare, Availability, Context, Contribution, Id, Parameters, Permit, Recipient, Result,
    encoded, ensure,
};
use crate::ContractError;
use ed25519_dalek::SigningKey;
use rusqlite::{Connection, ErrorCode, OptionalExtension, params};
use std::{fs::OpenOptions, path::Path, time::Duration};

fn database<T>(result: rusqlite::Result<T>) -> Result<T> {
    result.map_err(|e| match e.sqlite_error_code() {
        Some(ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked) => {
            ContractError("recipient-store-in-use")
        }
        _ => ContractError("recipient-store-operation"),
    })
}

/// Pragmas of every store connection. `locking_mode` comes before the first WAL access so
/// no shared-memory index is created and the lock is held until the connection closes.
const PRAGMAS: &str = "PRAGMA locking_mode=EXCLUSIVE; PRAGMA secure_delete=ON;
    PRAGMA temp_store=MEMORY; PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;";

/// Serial, share and blind of one opened packet (test only).
#[cfg(feature = "fault-injection")]
pub type PlaintextPacket = (Id, Vec<u8>, Vec<u8>);

#[cfg(feature = "fault-injection")]
impl super::roles::Packet {
    /// Test only: share and blind, so a client can leak them on purpose (#52).
    pub fn plaintext(&self) -> Result<(Vec<u8>, Vec<u8>)> {
        use super::crypto::scalar_bytes;
        Ok((scalar_bytes(self.share)?, scalar_bytes(self.blind)?))
    }
}

/// Refuse a symlink, a non-regular file, a group/world-accessible file or extra links.
fn check_file(path: &Path) -> Result<()> {
    let info =
        std::fs::symlink_metadata(path).map_err(|_| ContractError("recipient-store-metadata"))?;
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
    Ok(())
}

fn forgotten(connection: &Connection, context: Id) -> Result<bool> {
    database(
        connection
            .query_row(
                "SELECT 1 FROM forgotten WHERE context=?1",
                [context.as_slice()],
                |_| Ok(()),
            )
            .optional(),
    )
    .map(|row| row.is_some())
}

/// Delete a context's frames, record its tombstone, then overwrite what was freed: the
/// deleted pages are zeroed (`secure_delete`), `VACUUM` rebuilds the file without free
/// pages or stale cell bytes, and the TRUNCATE checkpoint copies the WAL back and empties
/// it. Rerunning it on a forgotten context removes nothing and purges again.
fn erase(connection: &mut Connection, context: Id) -> Result<usize> {
    let tx = database(connection.transaction())?;
    let removed =
        database(tx.execute("DELETE FROM packets WHERE context=?1", [context.as_slice()]))?;
    database(tx.execute("DELETE FROM contexts WHERE id=?1", [context.as_slice()]))?;
    database(tx.execute(
        "INSERT OR IGNORE INTO forgotten VALUES (?1)",
        [context.as_slice()],
    ))?;
    database(tx.commit())?;
    super::durable::fault_point("F1");
    database(connection.execute_batch("VACUUM"))?;
    let (busy, _, _): (i64, i64, i64) = database(connection.query_row(
        "PRAGMA wal_checkpoint(TRUNCATE)",
        [],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    ))?;
    ensure(busy == 0, "recipient-store-in-use")?;
    Ok(removed)
}

pub struct DurableRecipient {
    inner: Recipient,
    index: u8,
    key: SigningKey,
    encryption: RecipientEncryptionKey,
    connection: Connection,
}
impl DurableRecipient {
    /// Open (or create, mode 0600) the store and replay every stored packet. Each replay
    /// re-validates the contribution proof, so a tampered store is refused. The store is
    /// bound to the recipient's Ed25519 key, index and HPKE public key. A store another
    /// process holds open is refused with `recipient-store-in-use`.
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
        check_file(path)?;
        let connection = database(Connection::open(path))?;
        database(connection.busy_timeout(Duration::from_secs(10)))?;
        database(connection.execute_batch(PRAGMAS))?;
        database(connection.execute_batch(
            "CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS contexts (id BLOB PRIMARY KEY, context BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS packets (context BLOB NOT NULL, serial BLOB NOT NULL, body BLOB NOT NULL, contribution BLOB NOT NULL, frame BLOB NOT NULL, PRIMARY KEY(context,serial));
            CREATE TABLE IF NOT EXISTS forgotten (context BLOB PRIMARY KEY);",
        ))?;
        let binding = [
            key.verifying_key().to_bytes().as_slice(),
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
        let mut store = Self {
            inner: Recipient::new(index, key.clone())?,
            index,
            key,
            encryption,
            connection,
        };
        store.replay(parameters)?;
        Ok(store)
    }
    /// Rebuild the in-memory recipient from the stored frames.
    fn replay(&mut self, parameters: &Parameters) -> Result<()> {
        let rows: Vec<(Vec<u8>, Vec<u8>, Vec<u8>)> = {
            let mut query = database(self.connection.prepare(
                "SELECT contexts.context,packets.contribution,packets.frame FROM packets JOIN contexts ON contexts.id=packets.context ORDER BY packets.rowid",
            ))?;
            database(
                query
                    .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                    .and_then(|rows| rows.collect()),
            )?
        };
        let mut inner = Recipient::new(self.index, self.key.clone())?;
        for (context, contribution, frame) in rows {
            let context: Context = super::durable::parse(&context)?;
            let contribution: Contribution = super::durable::parse(&contribution)?;
            let packet = SealedPacket::from_bytes(frame)?.open(
                &self.encryption,
                &context,
                &contribution,
                self.index,
            )?;
            inner.receive(&context, parameters, &contribution, packet)?;
        }
        self.inner = inner;
        Ok(())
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
    /// A packet for a forgotten context is refused before it is opened or stored.
    pub fn receive(
        &mut self,
        context: &Context,
        parameters: &Parameters,
        c: &Contribution,
        frame: &SealedPacket,
        index: u8,
    ) -> Result<Availability> {
        let id = context.id()?;
        ensure(
            !forgotten(&self.connection, id)?,
            "recipient-context-forgotten",
        )?;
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
        ensure(
            !forgotten(&self.connection, context.id()?)?,
            "recipient-context-forgotten",
        )?;
        self.inner.aggregate(context, permit, accepted)
    }
    /// Delete every stored share for a context after its release or terminal abort and
    /// purge the freed bytes from the store files; the in-memory recipient is rebuilt
    /// from the remaining frames. The caller checks the round is terminal (the operator
    /// command `fzkml-run recipient-forget` checks the authority ledger).
    pub fn forget(&mut self, context: Id, parameters: &Parameters) -> Result<usize> {
        let removed = erase(&mut self.connection, context)?;
        self.replay(parameters)?;
        Ok(removed)
    }
    /// Forget a context in a store no process holds open, without the recipient keys or
    /// a replay. The file checks of `open` apply; a missing file is refused, not created,
    /// and a store a live recipient holds is refused with `recipient-store-in-use`.
    pub fn forget_stored(path: &Path, context: &Context) -> Result<usize> {
        check_file(path)?;
        let mut connection = database(Connection::open_with_flags(
            path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_WRITE | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
        ))?;
        database(connection.busy_timeout(Duration::from_secs(2)))?;
        // Check the recipient binding with a plain read before any pragma: `journal_mode=WAL`
        // would rewrite the header of a file that is not a recipient store.
        let bound: Option<Vec<u8>> = database(
            connection
                .query_row("SELECT value FROM meta WHERE name='recipient'", [], |r| {
                    r.get(0)
                })
                .optional(),
        )?;
        let bound = bound.ok_or(ContractError("recipient-store-operation"))?;
        ensure(bound.len() == 65, "recipient-store-key")?;
        let index = usize::from(bound[32]);
        ensure((1..=3).contains(&index), "recipient-store-key")?;
        ensure(
            bound[..32] == context.recipients[index - 1]
                && bound[33..] == context.recipient_encryption_keys[index - 1],
            "recipient-store-key",
        )?;
        database(connection.execute_batch(PRAGMAS))?;
        database(
            connection
                .execute_batch("CREATE TABLE IF NOT EXISTS forgotten (context BLOB PRIMARY KEY);"),
        )?;
        erase(&mut connection, context.id()?)
    }
    /// Test only: (serial, share, blind) of every stored packet of `context`, in plain
    /// form, so a disclosure scan can search for the bytes the runtime must keep sealed.
    #[cfg(feature = "fault-injection")]
    pub fn plaintext_packets(
        path: &Path,
        context: &Context,
        secret: &RecipientEncryptionKey,
        index: u8,
    ) -> Result<Vec<PlaintextPacket>> {
        use super::crypto::scalar_bytes;
        check_file(path)?;
        let connection = database(Connection::open_with_flags(
            path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
        ))?;
        let mut query = database(
            connection
                .prepare("SELECT contribution,frame FROM packets WHERE context=?1 ORDER BY serial"),
        )?;
        let rows =
            database(query.query_map([context.id()?.as_slice()], |r| Ok((r.get(0)?, r.get(1)?))))?;
        let mut found = Vec::new();
        for row in rows {
            let (contribution, frame): (Vec<u8>, Vec<u8>) = database(row)?;
            let contribution: Contribution = super::durable::parse(&contribution)?;
            let packet =
                SealedPacket::from_bytes(frame)?.open(secret, context, &contribution, index)?;
            found.push((
                packet.serial,
                scalar_bytes(packet.share)?,
                scalar_bytes(packet.blind)?,
            ));
        }
        Ok(found)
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
    use std::path::Path;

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
            // The roster names the encryption key the durable recipient 1 store uses, so
            // `forget_stored` can check the store's binding against the round.
            let mut f = Fixture::new();
            f.context.recipient_encryption_keys[0] = encryption().public_key();
            Self {
                directory,
                f,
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
        let id = r.f.context.id().unwrap();
        assert_eq!(durable.forget(id, &r.f.parameters).unwrap(), 3);
        // Refused in the same process (rebuilt memory, tombstone) and after a restart.
        let forgotten = Some(ContractError("recipient-context-forgotten"));
        assert_eq!(
            durable.aggregate(&r.f.context, &permit, &accepted).err(),
            forgotten
        );
        drop(durable);
        let mut durable = r.recipient();
        assert_eq!(durable.stored(id).unwrap(), 0);
        assert_eq!(
            durable.aggregate(&r.f.context, &permit, &accepted).err(),
            forgotten
        );
        // A redelivered packet for the forgotten round is not stored again.
        let (c, packets) = r.f.contribution(0);
        assert_eq!(
            durable
                .receive(&r.f.context, &r.f.parameters, &c, &seal1(&packets[0]), 1)
                .err(),
            forgotten
        );
        assert_eq!(durable.stored(id).unwrap(), 0);
    }

    /// Raw bytes of the store and its `-wal` and `-shm` files, when present.
    fn store_files(store: &Path) -> Vec<Vec<u8>> {
        ["", "-wal", "-shm"]
            .iter()
            .filter_map(|suffix| {
                let mut path = store.as_os_str().to_owned();
                path.push(suffix);
                std::fs::read(std::path::PathBuf::from(path)).ok()
            })
            .collect()
    }
    fn on_disk(files: &[Vec<u8>], needle: &[u8]) -> bool {
        files
            .iter()
            .any(|f| f.windows(needle.len()).any(|w| w == needle))
    }

    #[test]
    #[cfg_attr(
        debug_assertions,
        ignore = "Groth16 proofs; runs in release (scripts/validate-aggregation)"
    )]
    fn forget_leaves_no_deleted_scalar_bytes_in_store_files() {
        let r = Round::new();
        let mut durable = r.recipient();
        let id = r.f.context.id().unwrap();
        // The sealed share and blind (ciphertext offsets of wire.rs) of every frame, and
        // the plaintext scalars, which are never written at all.
        let mut sealed: Vec<Vec<u8>> = Vec::new();
        let mut plain: Vec<Vec<u8>> = Vec::new();
        for i in 0..3 {
            let (c, packets) = r.f.contribution(i);
            let frame = seal1(&packets[0]);
            durable
                .receive(&r.f.context, &r.f.parameters, &c, &frame, 1)
                .unwrap();
            sealed.push(frame.as_bytes()[35..67].to_vec());
            sealed.push(frame.as_bytes()[67..99].to_vec());
            plain.push(crate::aggregation::crypto::scalar_bytes(packets[0].share).unwrap());
            plain.push(crate::aggregation::crypto::scalar_bytes(packets[0].blind).unwrap());
        }
        let before = store_files(&r.store);
        assert!(sealed.iter().all(|s| on_disk(&before, s)), "not stored");
        assert!(!plain.iter().any(|s| on_disk(&before, s)));
        // An unknown context removes nothing and keeps the stored frames.
        assert_eq!(durable.forget([9; 32], &r.f.parameters).unwrap(), 0);
        assert_eq!(durable.stored(id).unwrap(), 3);
        assert_eq!(durable.forget(id, &r.f.parameters).unwrap(), 3);
        let after = store_files(&r.store);
        let left = sealed.iter().filter(|s| on_disk(&after, s)).count();
        assert_eq!(
            left,
            0,
            "{left} of {} deleted scalars on disk",
            sealed.len()
        );
        assert!(!plain.iter().any(|s| on_disk(&after, s)));
        drop(durable);
        // Closed store: the same files, and the store still opens with its binding.
        let closed = store_files(&r.store);
        assert!(!sealed.iter().any(|s| on_disk(&closed, s)));
        assert_eq!(r.recipient().stored(id).unwrap(), 0);
        // Offline forget of the closed store: idempotent, still nothing on disk.
        assert_eq!(
            DurableRecipient::forget_stored(&r.store, &r.f.context).unwrap(),
            0
        );
        assert!(!sealed.iter().any(|s| on_disk(&store_files(&r.store), s)));
    }

    #[test]
    fn store_held_open_refuses_offline_forget() {
        let r = Round::new();
        let held = r.recipient();
        assert_eq!(
            DurableRecipient::forget_stored(&r.store, &r.f.context).err(),
            Some(ContractError("recipient-store-in-use"))
        );
        drop(held);
        assert_eq!(
            DurableRecipient::forget_stored(&r.store, &r.f.context).unwrap(),
            0
        );
        let missing = r.directory.0.join("absent.sqlite");
        assert_eq!(
            DurableRecipient::forget_stored(&missing, &r.f.context).err(),
            Some(ContractError("recipient-store-metadata"))
        );
        assert!(!missing.exists());
    }

    #[test]
    fn offline_forget_leaves_a_file_that_is_not_a_store_unchanged() {
        let r = Round::new();
        let private = |name: &str| {
            let path = r.directory.0.join(name);
            std::fs::File::create(&path).unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
            }
            path
        };
        let empty = private("empty.sqlite");
        let other = private("other.sqlite");
        {
            let c = Connection::open(&other).unwrap();
            c.execute_batch(
                "PRAGMA journal_mode=DELETE; CREATE TABLE t (x); INSERT INTO t VALUES (1);",
            )
            .unwrap();
        }
        for path in [&empty, &other] {
            let before = std::fs::read(path).unwrap();
            assert_eq!(
                DurableRecipient::forget_stored(path, &r.f.context).err(),
                Some(ContractError("recipient-store-operation"))
            );
            assert_eq!(std::fs::read(path).unwrap(), before, "{path:?} changed");
            let wal = format!("{}-wal", path.display());
            assert!(!std::path::Path::new(&wal).exists(), "{wal} created");
        }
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
        // The header cannot route recipient 1’s frame to another recipient.
        let mut rerouted = p1.as_bytes().to_vec();
        rerouted[1] = 2;
        assert_eq!(
            reopen(&rerouted),
            Some(ContractError("sealed-packet-recipient"))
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
