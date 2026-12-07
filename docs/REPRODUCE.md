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

## Round export bundle (OS-24, synthetic only)

`./scripts/export-evidence` exports the public projection of an accepted pilot-a1
round (profile `protected-aggregation-v1-candidate`: three training clients, three
aggregation recipients, threshold 2) and verifies a retrieved bundle. Until the
accepted-round receipt exists it only reads the SYNTHETIC stand-in round directory
`ci/fixtures/export-round-pilot-a1-synthetic-v1`; any other input format fails closed.
Relative paths are taken from the caller's directory.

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
substituted file, a forbidden or unlisted field, a missing evidence row, a
withdrawn payload), 2 usage or input/output error such as a missing bundle, with
no verdict. The bundle holds `receipt-projection.json` (closed allowlist, marked
`provisional-until-observer-table`), `evidence.json` (passed, failed, missing and
unsupported rows; none is dropped), `limitations.txt`, an optional `policy.json`,
`manifest.json` (SHA-256 per file, `approval_state` `none` or `approved` with the
policy digest) and `manifest.sha256`, written last. Re-running an interrupted
build into the same directory resumes it with identical bytes; different content
is refused. `withdraw` deletes one payload and keeps a digest tombstone and a dated
correction record. Receipt verification is delegated to `fzkml-verify receipt`;
while it does not exist the bundle records that check as `unsupported`. The bundle
makes no privacy, differential-privacy or security statement, and provenance is
not security evidence. Without a separately published `manifest.sha256`, a
consistently rewritten bundle is not detected.

Measured on the synthetic fixture with `/usr/bin/time -v ./scripts/export-evidence
build ci/fixtures/export-round-pilot-a1-synthetic-v1 --output out` (4-CPU x86_64
container, three runs, warm uv cache): 0.14-0.19 s wall, 0.10-0.12 s user, maximum
resident set 44.9-46.6 MB, bundle 7,135 bytes in 5 files. `verify` took 0.19 s and
45.0 MB.

Blocked on, so no real round can be exported or published yet:

- accepted-round receipt and its schema `specs/run/receipt-v1.json` (OS-13, #201; S03);
- the S02 observer table `specs/privacy/observer-views-pilot-a1-v1.json`, whose
  "Public / verifier" column replaces the provisional allowlist;
- the `fzkml-verify receipt` subcommand (S01; OS-02, #191 and OS-13, #201);
- the publication policy for this producer, `ci/publication-policy-round-v1.json`
  (OS-32, #219), so `approval_state` stays `none` and publication is refused;
- maintainer decision DEC-10 (publication approver; DEC-9, what leaves the
  coordinator, was decided at the default on 2026-12-04), plus the release certificate (OS-12, #200).
