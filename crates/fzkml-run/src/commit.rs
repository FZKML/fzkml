//! Release worker (OS-12 (#200)): drive one reserved round to a committed release and
//! publish the outbox. Fault points K0–K6 (`fault-injection` feature, `FZKML_FAULT`):
//!
//! | point | where the process exits |
//! |-------|-------------------------|
//! | K0 | inside the disclosure reservation, immediately before commit |
//! | K1 | after the disclosure reservation commits, before shares are requested |
//! | K2 | after the verified clean sum is observed, before the finish transaction |
//! | K3 | inside the finish transaction, before commit (in `fzkml-core`) |
//! | K4 | after the release commits, before the publication file is written |
//! | K5 | after the publication file is written, before the outbox row is marked |
//! | K6 | after the outbox row is marked published |
//!
//! Every restart converges on the same release id: `reserve` and `finish` are idempotent
//! and the outbox republishes the committed payload unchanged.
//!
//! The publication file is public (DEC-9, #234): model, release id and roots only
//! ([`Publication`]). The weighted sum, denominator, shares and certificate stay in the
//! ledger and the receipt (coordinator view).
use crate::{Result, ensure};
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    AggregateShare, Context, Contribution, Id, Ledger, LedgerRead, Permit, Publication,
    ReleaseCertificate, Released, fault_point, hex,
};
use std::path::{Path, PathBuf};

pub fn publication_path(dir: &Path, release_id: Id) -> PathBuf {
    dir.join(format!("{}.publication.json", hex(&release_id)))
}

/// Write `bytes` at `path` atomically; an existing file must hold identical bytes.
pub fn write_atomic(path: &Path, bytes: &[u8]) -> Result<()> {
    install_publication(path, bytes, None)
}

fn install_publication(path: &Path, bytes: &[u8], legacy: Option<&[u8]>) -> Result<()> {
    use std::io::{ErrorKind, Write};
    match std::fs::symlink_metadata(path) {
        Ok(info) => {
            ensure(
                info.is_file()
                    && (info.len() == bytes.len() as u64
                        || legacy.is_some_and(|old| info.len() == old.len() as u64)),
                "publication-conflict",
            )?;
            let existing = std::fs::read(path).map_err(|_| ContractError("publication-write"))?;
            if existing == bytes {
                return Ok(());
            }
            ensure(legacy == Some(existing.as_slice()), "publication-conflict")?;
        }
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(_) => return Err(ContractError("publication-write")),
    }
    let tmp = path.with_extension("tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut file = std::fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&tmp)
        .map_err(|_| ContractError("publication-write"))?;
    file.write_all(bytes)
        .and_then(|_| file.sync_all())
        .map_err(|_| ContractError("publication-write"))?;
    std::fs::rename(&tmp, path).map_err(|_| ContractError("publication-write"))?;
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    std::fs::File::open(parent)
        .and_then(|dir| dir.sync_all())
        .map_err(|_| ContractError("publication-write"))
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct LegacyPublication {
    certificate: ReleaseCertificate,
    released: Released,
}

fn check_legacy(ledger: &Ledger, payload: &[u8], release: Id) -> Result<()> {
    let legacy: LegacyPublication =
        serde_json::from_slice(payload).map_err(|_| ContractError("publication-conflict"))?;
    let round = ledger.round(legacy.released.context)?;
    let record = ledger.release_for(legacy.released.context)?;
    ensure(
        legacy.released.release_id == release
            && round.is_some_and(|round| round.result.as_ref() == Some(&legacy.released))
            && record.is_some_and(|record| {
                record.release_id == release && record.certificate == legacy.certificate
            }),
        "publication-conflict",
    )
}

/// Publish every pending outbox entry to `dir`; returns the release ids published now.
pub fn publish_pending(ledger: &mut Ledger, dir: &Path) -> Result<Vec<Id>> {
    let mut published = Vec::new();
    for entry in ledger.outbox()? {
        if entry.state != "pending" {
            continue;
        }
        fault_point("K4");
        std::fs::create_dir_all(dir).map_err(|_| ContractError("publication-write"))?;
        // K5 may have installed a legacy file at this path. Replace it only if
        // its exact bytes match the committed legacy payload for this release.
        let bytes = Publication::public_bytes(&entry.payload)?;
        let legacy = if serde_json::from_slice::<Publication>(&entry.payload).is_err() {
            check_legacy(ledger, &entry.payload, entry.release_id)?;
            Some(entry.payload.as_slice())
        } else {
            None
        };
        install_publication(&publication_path(dir, entry.release_id), &bytes, legacy)?;
        fault_point("K5");
        if ledger.mark_published(entry.release_id)? {
            published.push(entry.release_id);
        }
        fault_point("K6");
    }
    Ok(published)
}

/// Reserve, collect shares, observe, finish and publish. Safe to call again after any
/// stop: it returns the committed release and republishes it if needed.
pub fn drive_release(
    ledger: &mut Ledger,
    context: &Context,
    root: Id,
    attempt: Id,
    shares: impl FnOnce(&Permit, &[Contribution]) -> Result<Vec<AggregateShare>>,
    publish_dir: &Path,
) -> Result<Released> {
    let permit = ledger.reserve(context, root, attempt)?;
    fault_point("K1");
    let accepted = ledger.accepted_contributions(context.id()?)?;
    let shares = shares(&permit, &accepted)?;
    ledger.observe_sum(context, &permit, &shares, attempt)?;
    fault_point("K2");
    let released = ledger.finish(context, &permit, &shares, attempt)?;
    publish_pending(ledger, publish_dir)?;
    Ok(released)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::{Kit, Saved, parameters};
    use ed25519_dalek::SigningKey;
    use fzkml_core::aggregation::{
        DurableRecipient, LedgerView, Parameters, SealedPacket, Witness, hash,
    };
    use serde::{Deserialize, Serialize};

    #[derive(Serialize, Deserialize)]
    struct WorkerInput {
        saved: Saved,
        authority: [u8; 32],
        recipients: Vec<[u8; 32]>,
        context: Context,
        root: Id,
        proving_key: String,
    }

    fn stores(dir: &Path, keys: &[[u8; 32]], parameters: &Parameters) -> Vec<DurableRecipient> {
        keys.iter()
            .enumerate()
            .map(|(i, k)| {
                DurableRecipient::open(
                    &dir.join(format!("recipient-{}.sqlite", i + 1)),
                    i as u8 + 1,
                    SigningKey::from_bytes(k),
                    crate::testkit::encryption_key(i as u8 + 1),
                    parameters,
                )
                .unwrap()
            })
            .collect()
    }
    fn shares_from<'a>(
        stores: &'a [DurableRecipient],
        context: &Context,
    ) -> impl FnOnce(&Permit, &[Contribution]) -> Result<Vec<AggregateShare>> + 'a {
        let context = context.clone();
        move |permit, accepted| {
            stores[..2]
                .iter()
                .map(|s| s.aggregate(&context, permit, accepted))
                .collect()
        }
    }

    #[test]
    fn restart_worker() {
        let Ok(dir) = std::env::var("FZKML_COMMIT_WORKER") else {
            return;
        };
        let dir = PathBuf::from(dir);
        let input: WorkerInput =
            serde_json::from_slice(&std::fs::read(dir.join("worker.json")).unwrap()).unwrap();
        let (parameters, _) = Parameters::load(&dir.join(&input.proving_key)).unwrap();
        let stores = stores(&dir, &input.recipients, &parameters);
        let mut ledger = Ledger::open_writer(
            &dir.join("ledger.sqlite"),
            SigningKey::from_bytes(&input.authority),
            input.saved.issuer,
            &input.saved.genesis,
        )
        .unwrap();
        let _ = drive_release(
            &mut ledger,
            &input.context,
            input.root,
            [7; 32],
            shares_from(&stores, &input.context),
            &dir.join("published"),
        );
        std::process::exit(1); // reached only if the fault point did not fire
    }

    /// `(attempt, outcome)` rows of the attempts table for `round`, read-only.
    fn attempts(ledger: &Path, round: Id) -> Vec<(Id, String)> {
        let db = rusqlite::Connection::open_with_flags(
            ledger,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let mut query = db
            .prepare("SELECT attempt,outcome FROM attempts WHERE round=?1 ORDER BY outcome,attempt")
            .unwrap();
        query
            .query_map([round.as_slice()], |row| {
                let attempt: Vec<u8> = row.get(0)?;
                Ok((attempt.try_into().unwrap(), row.get(1)?))
            })
            .unwrap()
            .collect::<std::result::Result<_, _>>()
            .unwrap()
    }

    /// Events of `kind` in the whole event log.
    fn event_count(view: &impl LedgerRead, kind: &str) -> usize {
        view.events(None)
            .unwrap()
            .iter()
            .filter(|e| e.kind == kind)
            .count()
    }

    struct After {
        phase: &'static str,
        releases: usize,
        outbox: &'static str,
        file: bool,
        observation: &'static str,
        /// Observation rows (OS-06): 9 at reservation, +2 at the observed sum, +3 at release.
        rows: usize,
    }

    fn restart(point: &str, after: After) {
        let kit = Kit::new();
        let dir = kit.dir();
        let mut ledger = kit.writer();
        let hello =
            crate::api::Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        crate::api::start(&mut ledger, &kit.manifest, &hello).unwrap();
        let keys: Vec<[u8; 32]> = kit.recipient_keys.iter().map(|k| k.to_bytes()).collect();
        let params = parameters();
        let mut durable = stores(&dir, &keys, &params);
        for i in 0..3 {
            let (x, y) = crate::testkit::INPUTS[i];
            let (c, packets) = kit.clients[i]
                .contribute(&kit.context, &params, Witness::new(x, y))
                .unwrap();
            let acks: Vec<_> = packets
                .iter()
                .enumerate()
                .map(|(j, p)| {
                    durable[j]
                        .receive(
                            &kit.context,
                            &params,
                            &c,
                            &SealedPacket::seal(
                                p,
                                &kit.manifest.encryption_key(j as u8 + 1).unwrap(),
                            )
                            .unwrap(),
                            j as u8 + 1,
                        )
                        .unwrap()
                })
                .collect();
            ledger.admit(&kit.context, &params, &c, &acks).unwrap();
        }
        drop(durable);
        let (root, _) = ledger.freeze(&kit.context).unwrap();
        drop(ledger);
        let context_id = kit.context.id().unwrap();
        // The ledger before the worker reserves: no attempt row, no reservation event.
        let pre_attempts = attempts(&kit.ledger_path(), context_id);
        assert!(pre_attempts.is_empty(), "{point} {pre_attempts:?}");
        let pre_events = LedgerView::open(&kit.ledger_path())
            .unwrap()
            .events(None)
            .unwrap();
        assert!(!pre_events.iter().any(|e| e.kind == "disclosure-reserved"));
        // The worker process loads the OS-03 (#192) proving-key file.
        let files = params
            .write(&dir, Parameters::relation_id().unwrap(), 1)
            .unwrap();
        let input = WorkerInput {
            saved: kit.saved(),
            authority: kit.authority.to_bytes(),
            recipients: keys.clone(),
            context: kit.context.clone(),
            root,
            proving_key: files.proving.clone(),
        };
        std::fs::write(dir.join("worker.json"), serde_json::to_vec(&input).unwrap()).unwrap();
        let status = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "commit::tests::restart_worker", "--nocapture"])
            .env("FZKML_COMMIT_WORKER", &dir)
            .env("FZKML_FAULT", point)
            .status()
            .unwrap();
        assert_eq!(status.code(), Some(86), "{point} did not fire");
        // Before any recovery: K0 exits inside the reservation transaction, so neither
        // its attempt row nor its `disclosure-reserved` event is durable; every later
        // point holds the committed reservation (and, from K4, the release) once.
        let reserved = after.rows > 0;
        let crashed_attempts = attempts(&kit.ledger_path(), context_id);
        assert_eq!(
            crashed_attempts.len(),
            pre_attempts.len() + usize::from(reserved) + after.releases,
            "{point} attempts {crashed_attempts:?}"
        );
        let crashed = LedgerView::open(&kit.ledger_path()).unwrap();
        assert_eq!(
            event_count(&crashed, "disclosure-reserved"),
            usize::from(reserved),
            "{point} disclosure-reserved events before recovery"
        );
        if !reserved {
            assert_eq!(
                crashed.events(None).unwrap(),
                pre_events,
                "{point} event log changed"
            );
        }
        drop(crashed);
        let release_id = hash("one-release-v1", &(context_id, root)).unwrap();
        let published = dir.join("published");
        // State observed immediately after the crash.
        let view = LedgerView::open(&kit.ledger_path()).unwrap();
        let round = view.round(context_id).unwrap().unwrap();
        assert_eq!(round.phase, after.phase, "{point} phase");
        assert_eq!(
            view.releases().unwrap().len(),
            after.releases,
            "{point} releases"
        );
        let outbox = view.outbox().unwrap();
        assert_eq!(outbox.len(), after.releases, "{point} outbox count");
        assert_eq!(
            outbox.first().map_or("none", |entry| entry.state.as_str()),
            after.outbox,
            "{point} outbox"
        );
        assert_eq!(
            publication_path(&published, release_id).exists(),
            after.file,
            "{point} file"
        );
        assert_eq!(
            view.disclosure_class(context_id).unwrap(),
            after.observation,
            "{point} observation"
        );
        let rows = view.observations(context_id).unwrap();
        assert_eq!(rows.len(), after.rows, "{point} rows");
        assert_eq!(
            round.permit.as_ref().map(|permit| permit.release_id),
            reserved.then_some(release_id),
            "{point} permit"
        );
        let db = rusqlite::Connection::open_with_flags(
            kit.ledger_path(),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let slots: i64 = db
            .query_row(
                "SELECT count(*) FROM disclosure_slots WHERE round=?1",
                [context_id.as_slice()],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(slots, i64::from(reserved), "{point} disclosure slot");
        drop(db);
        let observers: std::collections::BTreeSet<_> =
            rows.iter().map(|o| o.observer.as_str()).collect();
        let expected_observers = if reserved {
            fzkml_core::aggregation::OBSERVERS.into_iter().collect()
        } else {
            std::collections::BTreeSet::new()
        };
        assert_eq!(observers, expected_observers, "{point} observer scope");
        assert!(rows.iter().all(|o| o.release_id == release_id));
        let expected_head = if after.releases == 1 {
            round.result.clone().unwrap().child
        } else {
            kit.context.parent.clone()
        };
        assert_eq!(view.current_head().unwrap(), expected_head, "{point} head");
        view.verify_events().unwrap();
        drop(view);
        // Restart: resume publication, then drive the round again.
        let start = std::time::Instant::now();
        let mut ledger = kit.writer();
        publish_pending(&mut ledger, &published).unwrap();
        let durable = stores(&dir, &keys, &params);
        let released = drive_release(
            &mut ledger,
            &kit.context,
            root,
            [8; 32],
            shares_from(&durable, &kit.context),
            &published,
        )
        .unwrap();
        eprintln!(
            "{point} recovery seconds {:.3}",
            start.elapsed().as_secs_f64()
        );
        assert_eq!(released.release_id, release_id);
        assert_eq!(ledger.release_count().unwrap(), 1);
        assert_eq!(ledger.releases().unwrap().len(), 1);
        assert_eq!(ledger.current_head().unwrap(), released.child);
        assert_eq!(
            ledger.disclosure_class(context_id).unwrap(),
            "exposed-clean-sum"
        );
        // Recovery re-entered reserve/observe/finish: no row was added twice or replaced.
        let recovered = ledger.observations(context_id).unwrap();
        assert_eq!(recovered.len(), 14, "{point} rows after recovery");
        assert_eq!(
            recovered[..after.rows],
            rows[..],
            "{point} rows kept unchanged"
        );
        assert_eq!(ledger.outbox().unwrap()[0].state, "published");
        let publication: Publication = serde_json::from_slice(
            &std::fs::read(publication_path(&published, release_id)).unwrap(),
        )
        .unwrap();
        assert_eq!(publication, Publication::of(&released).unwrap());
        let record = ledger.release_for(context_id).unwrap().unwrap();
        record.certificate.verify(kit.context.authority).unwrap();
        record.certificate.matches(&kit.context, &released).unwrap();
        ledger.verify_events().unwrap();
        let kinds: Vec<_> = ledger
            .events(Some(context_id))
            .unwrap()
            .into_iter()
            .map(|e| e.kind)
            .collect();
        assert_eq!(
            kinds.iter().filter(|k| *k == "disclosure-reserved").count(),
            1
        );
        assert_eq!(event_count(&ledger, "disclosure-reserved"), 1, "{point}");
        if !reserved {
            // The recovery attempt is the only one the ledger knows.
            assert_eq!(
                attempts(&kit.ledger_path(), context_id),
                [([8; 32], "released".into()), ([8; 32], "reserved".into())],
                "{point} attempts after recovery"
            );
        }
        assert_eq!(kinds.iter().filter(|k| *k == "round-released").count(), 1);
        assert_eq!(
            kinds.iter().filter(|k| *k == "release-published").count(),
            1
        );
        println!(
            "{{\"point\":\"{point}\",\"exit\":86,\"phase_after_restart\":\"{}\",\"release_id\":\"{}\"}}",
            after.phase,
            hex(&release_id)
        );
    }

    #[test]
    fn restart_k0_inside_reserve_before_commit() {
        restart(
            "K0",
            After {
                phase: "frozen",
                releases: 0,
                outbox: "none",
                file: false,
                observation: "none",
                rows: 0,
            },
        );
    }
    #[test]
    fn restart_k1_after_reservation() {
        restart(
            "K1",
            After {
                phase: "observing",
                releases: 0,
                outbox: "none",
                file: false,
                observation: "possibly-exposed-clean-sum",
                rows: 9,
            },
        );
    }
    #[test]
    fn restart_k2_after_observed_sum() {
        restart(
            "K2",
            After {
                phase: "observing",
                releases: 0,
                outbox: "none",
                file: false,
                observation: "exposed-clean-sum",
                rows: 11,
            },
        );
    }
    #[test]
    fn restart_k3_inside_finish_before_commit() {
        restart(
            "K3",
            After {
                phase: "observing",
                releases: 0,
                outbox: "none",
                file: false,
                observation: "exposed-clean-sum",
                rows: 11,
            },
        );
    }
    #[test]
    fn restart_k4_after_commit_before_publication() {
        restart(
            "K4",
            After {
                phase: "released",
                releases: 1,
                outbox: "pending",
                file: false,
                observation: "exposed-clean-sum",
                rows: 14,
            },
        );
    }
    #[test]
    fn restart_k5_after_publication_before_mark() {
        restart(
            "K5",
            After {
                phase: "released",
                releases: 1,
                outbox: "pending",
                file: true,
                observation: "exposed-clean-sum",
                rows: 14,
            },
        );
    }
    #[test]
    fn restart_k6_after_mark_published() {
        restart(
            "K6",
            After {
                phase: "released",
                releases: 1,
                outbox: "published",
                file: true,
                observation: "exposed-clean-sum",
                rows: 14,
            },
        );
    }

    /// DEC-9 (#234): the published file carries the model, release id and roots only.
    #[test]
    fn publication_file_omits_weighted_sum() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let hello =
            crate::api::Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        crate::api::start(&mut ledger, &kit.manifest, &hello).unwrap();
        let released = kit.finish_registered(&mut ledger);
        let dir = kit.dir().join("published");
        assert_eq!(
            publish_pending(&mut ledger, &dir).unwrap(),
            vec![released.release_id]
        );
        let bytes = std::fs::read(publication_path(&dir, released.release_id)).unwrap();
        let text = std::str::from_utf8(&bytes).unwrap();
        let certificate = ledger
            .release_for(released.context)
            .unwrap()
            .unwrap()
            .certificate;
        for word in [
            "weighted_sum",
            "denominator",
            "certificate",
            "signature",
            "share",
            "envelope",
            "witness",
        ] {
            assert!(!text.contains(word), "{word} in {text}");
        }
        assert!(!text.contains(&hex(&certificate.id().unwrap())), "{text}");
        let value: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(
            value,
            serde_json::json!({
                "version": fzkml_core::aggregation::PUBLICATION_VERSION,
                "release_id": hex(&released.release_id),
                "model_id": released.child.model_id,
                "model": released.model,
                "roots": {
                    "context": hex(&released.context),
                    "accepted_root": hex(&released.accepted_root),
                    "parent_state": hex(&released.parent),
                    "child_state": hex(&released.child.id().unwrap()),
                },
            })
        );
        assert_ne!(released.weighted_sum, released.model);
        // The file has exactly the fields `run-api-v1.json#/$defs/publication` requires.
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let schema: serde_json::Value =
            serde_json::from_slice(&std::fs::read(root.join("specs/run/run-api-v1.json")).unwrap())
                .unwrap();
        let def = &schema["$defs"]["publication"];
        let names = |v: &serde_json::Value| {
            let mut k: Vec<String> = v.as_object().unwrap().keys().cloned().collect();
            k.sort();
            k
        };
        let required = |v: &serde_json::Value| {
            let mut k: Vec<String> = v["required"]
                .as_array()
                .unwrap()
                .iter()
                .map(|x| x.as_str().unwrap().to_string())
                .collect();
            k.sort();
            k
        };
        assert_eq!(names(&value), required(def));
        assert_eq!(
            names(&value["roots"]),
            required(&def["properties"]["roots"])
        );
        assert_eq!(
            def["properties"]["version"]["const"],
            fzkml_core::aggregation::PUBLICATION_VERSION
        );
        // The outbox row holds the same public bytes; republishing is byte-identical.
        assert_eq!(ledger.outbox().unwrap()[0].payload, bytes);
        assert_eq!(ledger.outbox().unwrap()[0].state, "published");
    }

    #[test]
    fn publication_conflict_refused() {
        let kit = Kit::new();
        let path = kit.dir().join("x.publication.json");
        write_atomic(&path, b"a").unwrap();
        write_atomic(&path, b"a").unwrap();
        assert_eq!(
            write_atomic(&path, b"b").err(),
            Some(ContractError("publication-conflict"))
        );
    }
}
