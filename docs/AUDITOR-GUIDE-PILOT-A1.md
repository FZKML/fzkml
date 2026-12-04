# Auditor guide: one pilot-a1 round receipt and one export bundle

Scope: #221 (OS-34). Profile `protected-aggregation-v1-candidate`, label pilot-a1.
Audience: one named person outside the four implementation sessions, working on a
clean machine from this guide alone. One auditor is not an audit, and nothing in
this guide is a security review (#107).

Status: the receipt (OS-13, #201) is not on `main` yet. The export bundle command
(OS-24, #212) is, but no protocol run produces its input yet, so step 4 builds the
bundle from the synthetic stand-in round `ci/fixtures/export-round-pilot-a1-synthetic-v1`
(made-up values, not a receipt-v1 document). Steps marked `pending` below name the issue that adds their command;
`tests/test_auditor_guide.py` fails as soon as a pending command appears on `main`
so that this guide is switched to `available` and re-checked, never left stale.
Steps marked `available` run on `main` today and are executed verbatim by that test.

## Inputs

| Input | Source | Who supplies it |
| --- | --- | --- |
| Source revision | a commit of `FZKML/fzkml` recorded in the walkthrough record | the operator |
| Round receipt `<release_id>.json` | `scripts/demo-multiprocess` output (OS-13) | the operator (DEC-9 decides whether the auditor may receive it) |
| Trust anchors `anchors.json` | authority, issuer and recipient verifying keys of the run | the operator |
| Export bundle directory `out/` | `scripts/export-evidence` output (OS-24); until OS-13, built in step 4 from the synthetic stand-in round | the operator, handed over; there is no approved retrieval location |

Trust anchors come from the operator. A verifier that accepts a receipt shows that
the receipt is consistent with those anchors, not that the anchors are the right ones.

## Exit codes

Every verifier command follows the OS-02 (#191) convention: `0` accepted,
`3` rejected (the message names a registry code or the offending path),
`2` usage or input/output error (for example a missing trust anchor file).

## Steps

### 1. Build and run the in-process reference round

<!-- auditor-step: available -->
```bash
cargo build --release --locked -p fzkml-core --bin fzkml-aggregate-demo
target/release/fzkml-aggregate-demo "$AUDIT_DIR/reference-ledger.db" > "$AUDIT_DIR/reference.json"
```

Expected output: exit 0; `reference.json` reports `weighted_sum` 36, `denominator`
4, `model` 9 and `reference_match` true. These are the fixture values that the
receipt of step 2 must repeat. All roles run in one process here; no independence
is claimed.

### 2. Verify the round receipt

<!-- auditor-step: pending OS-13 (#201) -->
```bash
cargo build --release --locked -p fzkml-core --bin fzkml-verify
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt.json" --trust "$AUDIT_DIR/anchors.json"
```

Expected output: exit 0 and a line reporting sum 36, denominator 4, model 9.

### 3. See the receipt check reject one mutation

<!-- auditor-step: pending OS-13 (#201) -->
```bash
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt-mutated.json" --trust "$AUDIT_DIR/anchors.json"
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt.json" --trust "$AUDIT_DIR/absent-anchors.json"
```

Expected output: the mutated receipt (one byte of a signature or of the model
changed) exits 3 with a registry code; the missing trust anchor exits 2.

### 4. Verify the export bundle and see it reject a substituted file

<!-- auditor-step: available -->
```bash
./scripts/export-evidence build ci/fixtures/export-round-pilot-a1-synthetic-v1 --output "$AUDIT_DIR/out"
./scripts/export-evidence verify "$AUDIT_DIR/out"
cp -R "$AUDIT_DIR/out" "$AUDIT_DIR/out-substituted"
printf '{}\n' > "$AUDIT_DIR/out-substituted/receipt-projection.json"
./scripts/export-evidence verify "$AUDIT_DIR/out-substituted"; test $? -eq 3
```

Expected output: `build` prints `status=exported` with `approval_state=none` and
`approved=false`, because the round publication policy has no human approval. The
bundle verifies with exit 0 (`verdict=accepted approved=false`). The copy with one
file replaced exits 3 with `verdict=rejected code=export-digest-mismatch
path=receipt-projection.json`; the last line turns that expected rejection into exit 0.
When the operator hands over a bundle, skip `build` and verify the handed-over
directory instead, with `--expected-manifest-sha256` set to the digest the operator
published.

## Not established by verification

A passing run of the steps above does not establish the following, and the
walkthrough record lists them as unverifiable properties:

1. **History from one trusted authority.** The released history comes from a single
   trusted, non-rollbackable SQLite authority, not distributed consensus
   (`crates/fzkml-core/src/aggregation/durable.rs`, `Ledger`). A verifier cannot
   detect an authority that forks or rolls back its own history.
2. **Operator-run setup, not a ceremony.** The Groth16 setup is run locally by the
   operator; it is not a multiparty ceremony (`docs/PROTECTED-AGGREGATION.md`,
   "Exact proved relation and payload"). Whoever ran it could forge proofs.
3. **Input truthfulness is outside the relation.** Data provenance, feature extraction
   and truthfulness are not proved: a client can prove an allowed transition on
   adversarial but in-range inputs (`docs/PROTECTED-AGGREGATION.md`, same section).
4. **One shared Rust core.** Prover and verifier share one Rust implementation
   (`crates/fzkml-core`); a bug common to both is not detected by verification.

## Operator rule

The checklist and this guide quote the recipient-operator rule verbatim:

> Local synthetic round: roles may be co-located on one host and no independence is claimed. Any multi-institution run: three distinct operators, none of which operates a training client or the coordinator. A recipient is always a separate role with its own key and is never identified with a training client.

## Walkthrough record

The auditor fills `evidence/auditor-walkthrough-v1.json` (auditor, revision,
platform, the exit code of every step, every point where help was requested,
elapsed time) and signs it with a commit. The auditor is not an author of the
implementation sessions or a listed maintainer (`MAINTAINERS.md`);
`scripts/check_auditor_guide.py` rejects such a record. The record is not published
(out of scope; DEC-9). `cargo build` wall time and peak RSS are measured with
`/usr/bin/time -v` where available.

## Limitations

One auditor is not an audit. Trust anchors come from the operator. Without an
approved location the bundle is handed over, not retrieved.
