# Auditor guide: one pilot-a1 round receipt and one export bundle

Scope: #221 (OS-34). Profile `protected-aggregation-v1-candidate`, label pilot-a1.
Audience: one named person outside the four implementation sessions, working on a
clean machine from this guide alone. One auditor is not an audit, and nothing in
this guide is a security review (#107).

Status: the round receipt and `fzkml-verify receipt` (OS-13, #201) are on `main`;
steps 2 and 3 run the multi-process demo to produce a receipt when the operator has
not handed one over. The export bundle command (OS-24, #212; real rounds since #241)
builds step 4's bundle from that same receipt and its `anchors.json`, and checks the
receipt with `fzkml-verify` before it writes anything. The round's inputs are
synthetic fixture values, and the bundle says so (`synthetic: true`). Steps marked `pending` below name the issue that adds their command;
`tests/test_auditor_guide.py` fails as soon as a pending command appears on `main`
so that this guide is switched to `available` and re-checked, never left stale.
Steps marked `available` run on `main` today and are executed verbatim by that test.

## Inputs

| Input | Source | Who supplies it |
| --- | --- | --- |
| Source revision | a commit of `FZKML/fzkml` recorded in the walkthrough record | the operator |
| Round receipt `<release_id>.json` (also copied to `receipt.json`) | `scripts/demo-multiprocess` output (OS-13) | the operator (DEC-9, decided 2026-12-04: the auditor may receive the receipt, never the accepted envelopes, shares or weighted sum); step 2 can produce one locally |
| Trust anchors `anchors.json` | authority, issuer and recipient verifying keys of the run | the operator |
| Export bundle directory `out/` | `scripts/export-evidence` output (OS-24); built in step 4 from the receipt and anchors of step 2 (#241) | the operator, handed over; there is no approved retrieval location |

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

<!-- auditor-step: available -->
```bash
./scripts/demo-multiprocess "$AUDIT_DIR/demo" > "$AUDIT_DIR/demo.log"
cp "$AUDIT_DIR/demo/receipt.json" "$AUDIT_DIR/demo/anchors.json" "$AUDIT_DIR/"
cargo build --release --locked -p fzkml-core --bin fzkml-verify
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt.json" --trust "$AUDIT_DIR/anchors.json"
```

The first two lines run one synthetic multi-process round (one host, one user; no
independence is claimed) and copy its receipt and trust anchors. With a receipt and
`anchors.json` handed over by the operator, skip them and place those files in
`$AUDIT_DIR`. Expected output: exit 0 and one JSON line with `"accepted":true`,
`weighted_sum` 36, `denominator` 4 and `model` 9, plus the release, run and profile
identifiers.

### 3. See the receipt check reject one mutation

<!-- auditor-step: available -->
```bash
python3 -c 'import json, sys; r = json.load(open(sys.argv[1])); r["released"]["model"] += 1; json.dump(r, open(sys.argv[2], "w"))' "$AUDIT_DIR/receipt.json" "$AUDIT_DIR/receipt-mutated.json"
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt-mutated.json" --trust "$AUDIT_DIR/anchors.json"; test $? -eq 3
target/release/fzkml-verify receipt "$AUDIT_DIR/receipt.json" --trust "$AUDIT_DIR/absent-anchors.json"; test $? -eq 2
```

Expected output: the receipt with its released model changed from 9 to 10 exits 3
with `{"accepted":false,"code":"release-certificate-mismatch"}`; the missing trust
anchor file exits 2 (`input-io` and the usage text). Each `test` turns the expected
exit code into exit 0.

### 4. Verify the export bundle and see it reject a substituted file

<!-- auditor-step: available -->
```bash
mkdir -p "$AUDIT_DIR/round" && cp "$AUDIT_DIR/receipt.json" "$AUDIT_DIR/anchors.json" "$AUDIT_DIR/round/"
./scripts/export-evidence build "$AUDIT_DIR/round" --output "$AUDIT_DIR/out"
./scripts/export-evidence verify "$AUDIT_DIR/out"
cp -R "$AUDIT_DIR/out" "$AUDIT_DIR/out-substituted"
printf '{}\n' > "$AUDIT_DIR/out-substituted/receipt-projection.json"
./scripts/export-evidence verify "$AUDIT_DIR/out-substituted"; test $? -eq 3
```

The first line puts step 2's receipt and trust anchors (or the ones the operator
handed over) into a round directory. `build` re-runs `fzkml-verify receipt` on them and
refuses with exit 3 (`code=export-receipt-rejected`) if the receipt does not verify;
it copies only the allowlisted public fields into `receipt-projection.json`
(format `fzkml-round-projection-protocol-run-synthetic-inputs-v1`), never the shares,
weighted sum, proofs or signatures.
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
(out of scope). `cargo build` wall time and peak RSS are measured with
`/usr/bin/time -v` where available.

## Limitations

One auditor is not an audit. Trust anchors come from the operator. Without an
approved location the bundle is handed over, not retrieved.
