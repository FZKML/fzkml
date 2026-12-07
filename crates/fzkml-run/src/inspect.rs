//! Read-only run inspection for operators (OS-16 (#204)): human-readable `status` and
//! `events`. Both open the ledger with `SQLITE_OPEN_READ_ONLY` and never write ledger
//! data; in WAL mode SQLite may create or update the `-wal`/`-shm` side files.
use crate::api::{Hello, Status, build_status, events};
use crate::{Result, ensure};
use ed25519_dalek::SigningKey;
use fzkml_core::ContractError;
use fzkml_core::aggregation::{Event, Id, LedgerRead, LedgerView, hex};
use std::fmt::Write;
use std::path::Path;

/// Status for an operator key, reading the manifest stored with the run.
pub fn operator_status(ledger: &Path, run_id: Id, operator: &SigningKey) -> Result<Status> {
    let view = LedgerView::open(ledger)?;
    let run = view.run(run_id)?.ok_or(ContractError("unknown-run"))?;
    let manifest = crate::api::Manifest::decode(&run.manifest)?;
    let hello = Hello::new(&manifest, "operator", "status", operator)?;
    crate::api::status(&view, &hello, None)
}
/// Events for an operator key (chain verified first).
pub fn operator_events(ledger: &Path, run_id: Id, operator: &SigningKey) -> Result<Vec<Event>> {
    let view = LedgerView::open(ledger)?;
    let run = view.run(run_id)?.ok_or(ContractError("unknown-run"))?;
    let manifest = crate::api::Manifest::decode(&run.manifest)?;
    ensure(
        manifest
            .operators
            .contains(&operator.verifying_key().to_bytes()),
        "unauthorized-operator",
    )?;
    events(&view, run_id)
}
/// Status of every run in the ledger (operator overview).
pub fn all(ledger: &Path) -> Result<Vec<Status>> {
    let view = LedgerView::open(ledger)?;
    view.runs()?
        .into_iter()
        .map(|run| {
            let manifest = crate::api::Manifest::decode(&run.manifest)?;
            build_status(&view, &manifest, run.context, None)
        })
        .collect()
}

pub fn human_status(s: &Status) -> String {
    let mut out = String::new();
    let _ = writeln!(out, "run         {}", s.run_id);
    let _ = writeln!(out, "profile     {}   view: {}", s.profile, s.view);
    let _ = writeln!(out, "phase       {}", s.phase);
    let _ = writeln!(
        out,
        "terminal    {}   retry_safe: {}",
        yes(s.terminal),
        yes(s.retry_safe)
    );
    let _ = writeln!(out, "next action {}", s.next_action);
    let _ = writeln!(out, "disclosure  {}", s.disclosure_class);
    match &s.release {
        None => {
            let _ = writeln!(out, "release     none");
        }
        Some(r) => {
            let _ = writeln!(
                out,
                "release     {}  model {} = {}/{}  (outbox: {})",
                r.release_id, r.model, r.weighted_sum, r.denominator, s.outbox
            );
        }
    }
    let _ = writeln!(out, "export      {}", s.export);
    let _ = writeln!(out, "evidence    {}", s.evidence_scope);
    let _ = writeln!(out, "submissions");
    for sub in &s.submissions {
        let _ = write!(out, "  {}…  {:<9}", &sub.serial[..12], sub.state);
        if let Some(code) = &sub.code {
            let _ = write!(out, " {code}");
        }
        let _ = writeln!(out);
        if let Some(explanation) = &sub.explanation {
            let _ = writeln!(out, "      {explanation}");
        }
    }
    let _ = writeln!(out, "event head  {}", s.event_head);
    out
}
fn yes(v: bool) -> &'static str {
    if v { "yes" } else { "no" }
}
pub fn human_events(events: &[Event]) -> String {
    let mut out = String::from("seq  kind                  subject\n");
    for e in events {
        let _ = writeln!(
            out,
            "{:<4} {:<21} {}…",
            e.sequence,
            e.kind,
            &hex(&e.subject)[..16]
        );
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testkit::Kit;

    #[test]
    fn status_explains_rejected_submission_code() {
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let hello = Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        let (run_id, _) = crate::api::start(&mut ledger, &kit.manifest, &hello).unwrap();
        ledger.revoke(kit.context.clients[2]).unwrap();
        assert!(kit.submit(&mut ledger, 2).is_err());
        drop(ledger);
        let status = operator_status(&kit.ledger_path(), run_id, &kit.operator).unwrap();
        let text = human_status(&status);
        assert!(text.contains("rejected  revoked-credential"), "{text}");
        assert!(
            text.contains("The issuer revoked this credential"),
            "{text}"
        );
        let events = operator_events(&kit.ledger_path(), run_id, &kit.operator).unwrap();
        assert!(human_events(&events).contains("submission-rejected"));
        println!("{text}");
    }

    #[test]
    fn status_marks_consumed_parent_terminal() {
        // Two runs over the same parent; the first release consumes it.
        let mut kit = Kit::new();
        let mut ledger = kit.writer();
        let hello = Hello::new(&kit.manifest, "operator", "start", &kit.operator).unwrap();
        crate::api::start(&mut ledger, &kit.manifest, &hello).unwrap();
        let mut second = kit.manifest.clone();
        second.session = [55; 32];
        second.context.session = [55; 32];
        kit.recertify(&mut second);
        second.sign(&kit.authority).unwrap();
        let hello2 = Hello::new(&second, "operator", "start", &kit.operator).unwrap();
        let (run2, _) = crate::api::start(&mut ledger, &second, &hello2).unwrap();
        kit.finish_registered(&mut ledger);
        drop(ledger);
        let status = operator_status(&kit.ledger_path(), run2, &kit.operator).unwrap();
        assert_eq!(status.phase, "open");
        assert!(status.terminal);
        assert!(!status.retry_safe);
        assert!(
            status.next_action.contains("consumed"),
            "{}",
            status.next_action
        );
        assert_eq!(all(&kit.ledger_path()).unwrap().len(), 2);
    }
}
