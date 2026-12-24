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
reference proof gate. Any failed step, including a missing or changed authorized
input and an unavailable backend, prints `UNREPRODUCIBLE: phase=... exit=...` on
stderr and exits nonzero. `./scripts/reproduce-models` prints the same verdict and
also writes it to `status.txt`. The reviewed public-arithmetic adapter is now available;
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

After the proof gate, full mode runs the `weekly-proof` profile: three more genuine
proofs, each with a fresh setup. A failed proof fails the reproduction. It then
prints the count, minimum, median, maximum and raw values of the setup, witness,
prove, verify and end-to-end times. This timing distribution is a diagnostic and never decides
acceptance. A declared distribution would be `rep-N-proof-results.json` records in
`evidence/reference-proof-timing-v1/`. **None is recorded today**, so the command
says so and makes no comparison. If one is added, it is printed next to the new
one, with a note when the recorded hardware differs. `tests/test_benchmark_evidence.py`
checks the refusals of both scripts with stubbed installers and no native toolchain.

Full mode was run once on 2026-12-23 from the branch that added this diagnostic, in a
4-CPU x86_64 container shared with other work: exit 0 in 165 s, with four genuine
proofs. The three repeated prove times were 0.0387 to 0.0403 s. This shows that the
command works; it is not a declared distribution.

Tagged evidence is published only from protected version tags whose commit is an
ancestor of the protected default branch, after `release-evidence` environment
approval and a locked, successful reports run that includes validation and a real
proof. The bundle includes the two pilot binaries with their license notices, the
source archive, hosted proof receipt, schema-valid results, transitive SPDX
inventory, the approved evidence archive, reproduction instructions and a version 4
digest manifest that names the run whose tests passed. It records experimental limits.
Routine PR artifacts are never all attested or promoted to a release.

Independently obtain the expected SHA, the version tag and the reviewed evidence
lock ([handoff](RELEASE-EVIDENCE-HANDOFF.md)) from a reviewed release.
Fetch the pinned source commit into the verifier's local Git repository before
checking the bundle.

```sh
gh release download vX.Y.Z --repo FZKML/fzkml --dir release-bundle
./scripts/release-evidence verify release-bundle --tag vX.Y.Z --commit EXPECTED_40_HEX_SHA \
  --evidence-lock REVIEWED_LOCK.json
```

The command first checks the allowed file set, inventory digests, publication
status, hosted receipt, and result-to-source binding. It compares the bounded
decompressed archive with the exact Git archive of the expected commit, then
recomputes the SPDX inventory from the archived lockfiles. It checks relation
and fixture digests and the common proof execution identity. It then requires real
attestations for the manifest and pilot archive separately, constraining GitHub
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

## Clean-clone prerequisites (#43)

These were measured on 2026-12-09 from fresh clones of `https://github.com/FZKML/fzkml`.

- **Full clone with network access.** `./scripts/claim-evidence-report` unshallows
  the checkout and fetches four historical revisions: `1a8192fb1552ae4e124ef305841e81f540079d43`,
  `be22d33427c8e4ff4abaec41467447482668e633`, `ce978906529e6d9307fc9d02dc2565c4ca8a765b`
  and `9b2550023ec84f68c9ea703f0a7304e4c535830c`. `./scripts/validate` also needs
  `8eeb3ed371f7dd34df1fb02731c74c741cf3a393` for the archived queue-recovery check.
  In a shallow clone whose origin cannot be reached, these steps now exit 2 with
  `claim-evidence-history-unavailable` or `queue-recovery-history-unavailable`.
  Before, they failed with git's raw `fatal: Could not read from remote repository`
  (exit 128). `ce978906…` is on no branch, so it is retrievable only while GitHub
  keeps the object. Preserving it on a protected ref is a maintainer decision.
- **Python 3.11.14.** This is the pinned interpreter, and results from 3.12 or
  later are diagnostics. The clean run below used 3.11.18 for the bootstrap
  `python3.11`, while `uv` selected 3.11.14 for the project environment.
- **Rust 1.85.1** from `rust-toolchain.toml`.
- **Leave `CARGO_TARGET_DIR` unset.** `scripts/demo-multiprocess` runs
  `target/release/fzkml-run` and `fzkml-verify` from the checkout. With the
  variable pointing elsewhere, the multi-process round failed after 0.4 s, and the
  lane reported `failed`.
- **Checkout path of about 50 bytes or less for the multi-process lane.** The demo
  binds Unix sockets under `<checkout>/.tools/multiprocess-ci`. The longest is
  `other-ledger/run/recipient-3.sock`, and Linux limits a socket path to 107 bytes.
  From a 51-byte checkout path the round failed with `role-unavailable`. The lane
  now refuses before starting any role, with `multiprocess-work-path-too-long` and
  the byte count in the report's limitation. The hosted checkout
  `/home/runner/work/fzkml/fzkml` is 29 bytes.

### One bounded run reproduced: the multi-process round at `6bf5c64`

The clean environment was a fresh clone at
`6bf5c64463dd7bc508f8f199e00d532de09d4eb6`, with an empty `UV_CACHE_DIR` and
`CARGO_HOME` and a clean tree before and after. It ran on Linux x86_64 with 4 CPUs
and 16 GB of memory. This is the revision of the hosted scheduled
[run 48084056504](https://github.com/FZKML/fzkml/actions/runs/48084056504/job/147539604594).

```sh
./scripts/reproduce --contract-only      # exit 0, 7 s
./scripts/research init multiprocess-round
./scripts/research run multiprocess-round
./scripts/research verify-demo-report
```

`--contract-only` exited 0. The multi-process round ran three times. The first run
took 54 s including the release build, and the next two took 21 s each. Every run
printed the same line as the hosted job:
`completed source_sha=6bf5c64463dd7bc508f8f199e00d532de09d4eb6 rounds=2 models=9,10 mutations_rejected=10/10 chain_mutations=5`.
The declared semantic fields of `demo-report.json` were identical across the three
runs: `status`, `rounds`, `mutations`, `profile`, `source_sha` and `limitations`. Only `processes`
differs, because it holds measured wall time, peak RSS and socket bytes. That is
why the report files have different SHA-256 values (`fe369a72…`, `313a1457…`,
`555cdefb…`), and byte equality is not the criterion. The hosted artifact
(`demo-report-1`, `sha256:e675d8f4021f073b26bb3806498fac689eb9b9e0eb84e40d195d698f54cc6996`)
could not be downloaded in that environment, so the comparison with the hosted run
is of the logged evidence line only.

This shows that the round, its oracle check and its mutation rejections reproduce
outside the hosted runner. It is not a security, privacy or performance finding,
and one machine is not a performance study.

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
unavailable recipients, and the `model_id` of the released child state (State v2),
which the verifier recomputes from the proved context; the model value itself is not
exported. The weighted sum, the aggregate shares, the accepted contributions,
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
`receipt-projection.json` (closed allowlist, equal to the observer table's public
column), `evidence.json` (passed, failed, missing and
unsupported rows; none is dropped), `limitations.txt`, an optional `policy.json`,
`manifest.json` (SHA-256 per file, `approval_state` `none` or `approved` with the
policy digest) and `manifest.sha256`, written last. Re-running an interrupted
build into the same directory resumes it with identical bytes; different content
is refused. `withdraw` deletes one payload and keeps a digest tombstone and a dated
correction record. `build` and `verify` require the "Public / verifier" column of
`specs/privacy/observer-views-pilot-a1-v1.json` to equal the allowlist
(`export-allowlist-differs-from-observer-public-column` otherwise; exit 2 without the
table), as `publication.round_candidate` does for the round policy. The table's
unresolved cells are named in the `observer-table` row, which stays `unsupported`
until they are decided; none of them is exported.

A bundle is verified under the `schema_version` it declares. New bundles declare
`export-2.0.0`. An `export-1.0.0` bundle keeps its own allowlist
(`round-projection-allowlist-v0`), limitation text and null `model_id`, and still
verifies and withdraws; it is not compared with the live observer table, and it must be
rebuilt before publication (`export-publication-superseded-version`). An undeclared or
unknown version is `export-schema-version-unsupported`. One gap: a bundle built from
`main` between 0382e2d (#382) and this change declares `export-1.0.0` but carries the
later allowlist, and is rejected with `export-manifest-schema`; rebuild it from its round
directory. No workflow builds or retains export bundles. The bundle makes no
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

- DEC-10, an approver who is not the producer's author. DEC-9 (what leaves the
  coordinator) was decided at the default on 2026-12-04; receipt-v1 projects no model
  identifier, which the signed run manifest binds (OS-33);
- publication: `ci/publication-policy-round-v1.json` (OS-32, #219) is `proposed` with
  `human_approval` null, so `approval_state` stays `none` and `verify
  --for-publication` exits 3. There is no approved retrieval location (OS-34, #221);
- the release certificate (OS-12, #200).
