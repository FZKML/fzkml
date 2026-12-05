//! Release worker (OS-12 (#200)): drive one reserved round to a committed release and
//! publish the outbox. Fault points K1–K6 (`fault-injection` feature, `FZKML_FAULT`):
//!
//! | point | where the process exits |
//! |-------|-------------------------|
//! | K1 | after the disclosure reservation commits, before shares are requested |
//! | K2 | after the verified clean sum is observed, before the finish transaction |
//! | K3 | inside the finish transaction, before commit (in `fzkml-core`) |
//! | K4 | after the release commits, before the publication file is written |
//! | K5 | after the publication file is written, before the outbox row is marked |
//! | K6 | after the outbox row is marked published |
//!
//! Every restart converges on the same release id: `reserve` and `finish` are idempotent
//! and the outbox republishes the committed payload unchanged.
use crate::{Result, ensure};
use fzkml_core::ContractError;
use fzkml_core::aggregation::{
    AggregateShare, Context, Contribution, Id, Ledger, LedgerRead, Permit, Released, fault_point,
    hex,
};
use std::path::{Path, PathBuf};

pub fn publication_path(dir: &Path, release_id: Id) -> PathBuf {
    dir.join(format!("{}.publication.json", hex(&release_id)))
}

/// Write `bytes` at `path` atomically; an existing file must hold identical bytes.
pub fn write_atomic(path: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write;
    if let Ok(existing) = std::fs::read(path) {
        return ensure(existing == bytes, "publication-conflict");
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
    std::fs::rename(&tmp, path).map_err(|_| ContractError("publication-write"))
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
        write_atomic(&publication_path(dir, entry.release_id), &entry.payload)?;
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
        DurableRecipient, LedgerView, Parameters, Publication, SealedPacket, Witness, hash,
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

    struct After {
        phase: &'static str,
        releases: usize,
        outbox: &'static str,
        file: bool,
        observation: &'static str,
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
        let context_id = kit.context.id().unwrap();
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
        let outbox = view.outbox().unwrap().first().map(|o| o.state.clone());
        assert_eq!(
            outbox.as_deref().unwrap_or("none"),
            after.outbox,
            "{point} outbox"
        );
        assert_eq!(
            publication_path(&published, release_id).exists(),
            after.file,
            "{point} file"
        );
        assert_eq!(
            view.observation_for(context_id).unwrap().unwrap().kind,
            after.observation,
            "{point} observation"
        );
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
            ledger.observation_for(context_id).unwrap().unwrap().kind,
            "exposed-clean-sum"
        );
        assert_eq!(ledger.outbox().unwrap()[0].state, "published");
        let publication: Publication = serde_json::from_slice(
            &std::fs::read(publication_path(&published, release_id)).unwrap(),
        )
        .unwrap();
        assert_eq!(publication.released, released);
        publication
            .certificate
            .verify(kit.context.authority)
            .unwrap();
        ledger.verify_events().unwrap();
        let kinds: Vec<_> = ledger
            .events(Some(context_id))
            .unwrap()
            .into_iter()
            .map(|e| e.kind)
            .collect();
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
    fn restart_k1_after_reservation() {
        restart(
            "K1",
            After {
                phase: "observing",
                releases: 0,
                outbox: "none",
                file: false,
                observation: "possibly-exposed-clean-sum",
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
            },
        );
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
