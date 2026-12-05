# Clean environment reproduction and retention

Start on a clean Ubuntu 24.04 runner with Git, CPython 3.11.14, Rust 1.85.1 and
the reviewed source commit. The hosted image is mutable: record ImageOS and
ImageVersion, CPU/memory and OS in each run. Toolchains are version pinned;
Python packages and uv use lockfiles with artifact hashes, Rust uses Cargo.lock.
No immutable container image is claimed. Setup uses the same reviewed action SHAs
and bootstrap as `.github/workflows/cpu.yml`.

Run `./scripts/reproduce --contract-only` for an isolated source checkout, new
virtual environments and hash-locked package install. It regenerates and verifies
CI-04 semantic summaries/reports using the synthetic reference fixture. This is
metadata pipeline reproduction only. Run `./scripts/reproduce --full` for the
reference proof gate; missing backend/authorized input returns UNREPRODUCIBLE
and a nonzero exit. The reviewed public-arithmetic adapter is now available;
full mode covers that bounded reference, not a private/protected deployment.
Large datasets
and weights stay outside git. No third-party model or dataset is required by the
contract fixture. Later external inputs need version, digest, retrieval URL,
license/authorization and preprocessing instructions in the shared result plus
asset registry before use. Missing/changed inputs must fail, not fall back.

Compare declared accepted outputs, relation identities, numerical tolerances and
repeated measurement distributions. Randomized proof bytes need not match. The
artifact verifier checks byte integrity for the bundle that was actually published;
that does not impose byte-identical proofs on a new reproduction.

Tagged evidence is published only from protected version tags whose commit is an
ancestor of the protected default branch, after `release-evidence` environment
approval, actual validation and real proof success. The bundle includes a Rust
library, source archive, hosted proof receipt, schema-valid results, transitive
SPDX inventory, reproduction instructions and a version 2 digest manifest.
It records experimental limits.
Routine PR artifacts are never all attested or promoted to a release.

Independently obtain the expected SHA and version tag from a reviewed release.
Fetch the pinned source commit into the verifier's local Git repository before
checking the bundle.

```sh
gh release download vX.Y.Z --repo FZKML/fzkml --dir release-bundle
./scripts/release-evidence verify release-bundle --tag vX.Y.Z --commit EXPECTED_40_HEX_SHA
```

The command first checks the allowed file set, inventory digests, publication
status, hosted receipt, and result-to-source binding. It compares the bounded
decompressed archive with the exact Git archive of the expected commit, then
recomputes the SPDX inventory from the archived lockfiles. It checks relation
and fixture digests and the common proof execution identity. It then requires real
attestations for the manifest and library separately, constraining GitHub
repository, signer workflow, independently expected source SHA/ref and hosted
runner identity using `gh attestation verify`. A consumer can run verification
locally once the hosted release job has produced signed artifacts; this does not
require running the consumer inside the release environment.
Failure to retrieve attestations is failure; a local digest-only check cannot label
the release verified. See the [GitHub verifier manual](https://cli.github.com/manual/gh_attestation_verify).

The [integration audit](CI-INTEGRATION-AUDIT.md) exercises local synthetic byte
fixtures, source substitution and missing-artifact rejection. Those fixtures use
dummy artifacts and made-up result metadata, not a genuine or approved release.
Actual hosted attestation generation, publication authorization and independent
verification of a signed release remain pending; no tag/release is created by
the audit.

Keep tagged release evidence indefinitely at the manifest's release URL. Mirror
the exact bundle and attestations before deleting/moving assets; record replacement
location/digests in the release and never silently replace a version. Retention is
a maintainer obligation, not a GitHub availability guarantee. Short-lived research
diagnostics use 7 days, reconciliation 14 days. No tagged release or independent
external attestation verification has occurred as part of this implementation.

## Round export bundle (OS-24, #241)

`./scripts/export-evidence` exports the public projection of an accepted pilot-a1
round (profile `protected-aggregation-v1-candidate`: three training clients, three
aggregation recipients, threshold 2) and verifies a retrieved bundle. It reads two
input formats; any other fails closed. Relative paths are taken from the caller's
directory.

**A protocol run with synthetic inputs (#241).** A round directory holding the
receipt-v1 `receipt.json` and the `anchors.json` that `scripts/demo-multiprocess`
writes. The receipt is checked against `specs/run/receipt-v1.json`, then verified by
the separate `fzkml-verify receipt <receipt> --trust <anchors>` process; the
exporter does not reimplement that check. Exit 0 records `receipt-verification`
as `passed`; exit 3 refuses the export (`code=export-receipt-rejected` with the
verifier's code); exit 2, a missing binary or unexpected output gives exit 2 and no
bundle, never `passed`. The row records the binary's SHA-256, the commit and
tracked-file state of the checkout the exporter runs in (the binary is expected to
be built from it; that is not proven), and the receipt and anchors digests. The
`release-certificate` row carries the SHA-256 of the receipt's `certificate` member
(sorted-key compact JSON) and is `passed` only when the certificate, the released
result and the permit name the same release_id, context, accepted root and parent,
and the verifier printed that release_id. The projection has format
`fzkml-round-projection-protocol-run-synthetic-inputs-v1` and `synthetic: true`:
the demo's client inputs are fixture values and no participant data is claimed.
It keeps only the allowlisted fields: release_id and the four roots from the
certificate, positional `client-N` and `recipient-N` labels from the receipt's
counts (the role keys are not copied), threshold = recipients minus tolerated
unavailable recipients, and `model_id: null`, because receipt-v1 carries no model
identifier. The weighted sum, the aggregate shares, the accepted contributions,
proofs, signatures and the verifying key stay in the receipt.

```sh
cargo build --release --locked -p fzkml-core --bin fzkml-verify
./scripts/demo-multiprocess "$PWD/.tools/export-demo"
mkdir -p round && cp .tools/export-demo/receipt.json .tools/export-demo/anchors.json round/
./scripts/export-evidence build round --output out   # --verifier <path>; default target/release/fzkml-verify
./scripts/export-evidence verify out                  # exit 0, verdict=accepted approved=false
./scripts/export-evidence verify out --for-publication   # exit 3: export-publication-human-review-pending
```

The receipt holds the aggregate shares and the weighted sum, so neither it nor a
fixture made from it is checked in; `tests/test_export.py` runs
`scripts/demo-multiprocess` once (building the release binaries) and exports that
round. A receipt with its released model changed exits 3 with
`verifier_code=release-certificate-mismatch` and no bundle; a round directory
without `anchors.json` exits 2.

**The SYNTHETIC stand-in.** `ci/fixtures/export-round-pilot-a1-synthetic-v1` (made-up
values, not a receipt-v1 document); its receipt check stays `unsupported`.

```sh
./scripts/export-evidence build ci/fixtures/export-round-pilot-a1-synthetic-v1 --output out
./scripts/export-evidence verify out          # exit 0, verdict=accepted approved=false
./scripts/export-evidence verify out --expected-manifest-sha256 "sha256:$(cut -d' ' -f1 out/manifest.sha256)"
./scripts/export-evidence verify out --for-publication   # exit 3: no approval
./scripts/export-evidence withdraw out receipt-projection.json --reason "retention exercise" --date 2026-12-04
./scripts/export-evidence verify out          # exit 3, verdict=withdrawn naming the path
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_export.py -v
```

`verify` re-derives every digest from the bytes on disk and follows the OS-02
convention: 0 accepted, 3 rejected with a named code and the bundle path (a
substituted file, a forbidden or unlisted field, a missing evidence row, a receipt
check claimed without a recorded exit-0 verifier run, a withdrawn payload), 2 usage
or input/output error such as a missing bundle, with no verdict. The bundle holds
`receipt-projection.json` (closed allowlist, marked
`provisional-until-observer-table`), `evidence.json` (passed, failed, missing and
unsupported rows; none is dropped), `limitations.txt`, an optional `policy.json`,
`manifest.json` (SHA-256 per file, `approval_state` `none` or `approved` with the
policy digest) and `manifest.sha256`, written last. Re-running an interrupted
build into the same directory resumes it with identical bytes; different content
is refused. `withdraw` deletes one payload and keeps a digest tombstone and a dated
correction record. When `specs/privacy/observer-views-pilot-a1-v1.json` exists,
`build` and `verify` require its "Public / verifier" column to equal the allowlist
(`export-allowlist-differs-from-observer-public-column` otherwise), as
`publication.round_candidate` does for the round policy. The bundle makes no
privacy, differential-privacy or security statement, and provenance is not
security evidence. Without a separately published `manifest.sha256`, a
consistently rewritten bundle is not detected.

Measured on the protocol-run round (4-CPU x86_64 container, release binaries
already built, warm uv cache, three runs each; wall time and peak resident set of
the process tree from Python's `resource.getrusage(RUSAGE_CHILDREN)` because
`/usr/bin/time` is not installed there): `build` 0.23-0.30 s wall and 35.4-35.8 MB,
including the `fzkml-verify receipt` run; `verify` 0.20-0.22 s and 35.4-36.0 MB;
bundle 11,605 bytes in 6 files. The demo run that produced the round took 13.0 s.
Earlier measurements of the synthetic stand-in with `/usr/bin/time -v` (same
container type): `build` 0.14-0.19 s wall and 44.9-46.6 MB, bundle 7,135 bytes in 5
files; `verify` 0.19 s and 45.0 MB.

Still blocked, so no round can be published:

- the S02 observer table `specs/privacy/observer-views-pilot-a1-v1.json`; until it is
  on `main` the allowlist stays `provisional-until-observer-table` and the
  `observer-table` row is `missing`;
- DEC-9 (what leaves the coordinator, including whether a model identifier is
  projected; receipt-v1 has none, the signed run manifest binds it, OS-33) and DEC-10
  (an approver who is not the producer's author);
- publication: `ci/publication-policy-round-v1.json` (OS-32, #219) is `proposed` with
  `human_approval` null, so `approval_state` stays `none` and `verify
  --for-publication` exits 3. There is no approved retrieval location (OS-34, #221).
