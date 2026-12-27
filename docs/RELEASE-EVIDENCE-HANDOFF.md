# Pilot release evidence handoff

The release consumer uses a reviewed lock and the matching reports artifact.
The lock is a trusted input retained by the release reviewer independently of
the archive and release manifest. Keep it in the protected release channel.
Use the target commit from that channel when retrieving, building, and
verifying. These commands require an exact clean checkout of the target.

The version 1 lock has these fields. Values here describe the types and source
of each value. They are placeholders and cannot authorize a release.

| Field | Expected value |
| --- | --- |
| `version` | Integer 1 |
| `repository` | `FZKML/fzkml` |
| `source_commit` | Exact 40-character commit reviewed for this release |
| `workflow` | `.github/workflows/reports.yml` |
| `run_id`, `run_attempt`, `artifact_id` | The three exact positive integer identities recorded by GitHub |
| `archive_sha256` | GitHub artifact digest with the `sha256:` prefix |
| `policy_digest` | Digest of the actual human-approved fixture policy at that commit |

The producer's ZIP has three flat regular members. The consumer checks the
approved output digest and the fixture policy's approval receipt. The proof
receipt and results must agree on the exact workflow run, source and relation.
The source archive, the dependency inventory, and both release binaries are
also covered by the release's digest manifest.

| Archive member | Producer path |
| --- | --- |
| `results.json` | `dist/results.json` |
| `proof-check.json` | `research/proof-check.json` |
| `s04-publication-receipt.json` | `reports/s04-publication-receipt.json` |

## S04 integration

Step 1 is in `reports.yml`: `fzkml_ci.release_input stage` applies the consumer's
approval check, copies only the three named files and uploads them, and the job
summary prints the artifact ID and digest for the lock. It cannot run until a human
approves the publication policy.

1. In `reports.yml` retain the existing policy preflight, protected
   `public-reports` environment, and verified public report step. After a
   successful proof run and public verification, stage only the three named
   files in a fresh runner temporary directory. Upload them as one artifact
   named `release-input-${{ github.sha }}-a${{ github.run_attempt }}`.
2. Retain the computed digest, artifact ID, and run attempt outside the
   artifact for the authorized reviewer to record in the lock. Keep the
   lock pinned through the protected release environment. The existing
   policy remains proposed until the actual approver acts.
3. In `release.yml` retain the protected repository, tag and environment
   rules. Grant read access to Actions artifacts for retrieval. Remove the
   tag job's report regeneration and its old library input. Build only
   the two pilot binary targets with the pinned toolchain. Generate the
   locked dependency inventory as before, then invoke the consumer.
4. Attest `release-bundle/manifest.json` and
   `release-bundle/fzkml-pilot.tar.gz` in the protected tag job. Run the
   independent verifier with the same externally reviewed lock. Verify
   the release assets again on a clean checkout after downloading them.
5. Refresh the workflow and approved producer digests with the actual
   composed source. Register this document and `src/fzkml_ci/release_input.py`
   in the shared compliance inventory. `test_ci_research.py` already holds
   the release cases. Keep the normal required validation coverage.

Integrate the workflow and consumer together before using the protected tag
job. The release CLI now requires the independent evidence lock. Local v2
fixtures still test their original verification behavior.

The following commands use an independently supplied lock at
`$REVIEWED_LOCK` and its exact `$SOURCE_SHA`. The local build is unattested.
The verify command requires hosted attestations for the expected tag ref,
repository, workflow and commit.

```sh
./scripts/release-evidence retrieve approved.zip --commit "$SOURCE_SHA" \
  --evidence-lock "$REVIEWED_LOCK"
cargo build --locked --release -p fzkml-run --bin fzkml-run
cargo build --locked --release -p fzkml-core --bin fzkml-verify
PYTHONPATH=src uv run --locked python -m fzkml_ci.inventory
./scripts/release-evidence build release-bundle --tag "$TAG" --commit "$SOURCE_SHA" \
  --evidence-lock "$REVIEWED_LOCK" --evidence-archive approved.zip
./scripts/release-evidence verify release-bundle --tag "$TAG" --commit "$SOURCE_SHA" \
  --evidence-lock "$REVIEWED_LOCK"
```

The pilot tar retains executable modes, normalized archive metadata, the
project license and the full locked workspace Rust notice set. The set
includes build-only or target-specific crates conservatively. The build
environment records the actual Rust, Cargo, Python and uv versions, platform
and runner image revision. A different linker or runner image can change
binary bytes. The report retains raw repetitions, limitations and its
benchmark artifact locations with the original run identity.

Retrieve the ZIP by exact ID while GitHub retains it. The command verifies the
successful workflow attempt and artifact digest using GitHub's API, then
checks the same immutable bytes and policy used in the offline verifier.
Retain the verified archive with the release, alongside the independent
lock and hosted attestations. Offline checking after the Actions artifact
expires still requires that retained lock and the exact reviewed source.
[Artifact API](https://docs.github.com/en/rest/actions/artifacts)

The synthetic tests cover retrieval with mocked GitHub responses, build
and ZIP verification, and rejection of wrong source, wrong producer,
missing entries, changed results, a substituted archive and an unapproved
policy. They do not produce a release tag, host attestation or policy
approval. Failed, skipped and unavailable science outcomes remain visible
in report artifacts. The release-specific proof gate requires all three
mandated proof records to have succeeded.
