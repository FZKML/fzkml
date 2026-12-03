# Scientific assurance and release readiness

## Capability inventory

The planning matrix covers 72 combinations of model family and assurance
mode. Keep those planning dispositions intact when a scoped implementation
becomes available. The current catalog projects the matrix and separately
records scoped achievements from the audited main revision
`167d1c300b0029c97c741ce0850c8b70148ddcfd`.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.capability_report
```

PR #166 merged into the authoritative registry branch. Its v2 private proof
and ideal history observations remain attached to those configurations and
their original tested revisions. The distinct v1 private gate, public proof
and model-certificate steps have exact hosted main receipts. The CPU queue
study records both the completed and failed attempts. The validator rejects a
unit-test reference relabelled as a genuine proof, mismatched job checkouts,
and foreign security or review assertions. No scoped achievement changes the
support level of an entire family.
[PR #166](https://github.com/FZKML/fzkml/pull/166),
[Main CPU run](https://github.com/FZKML/fzkml/actions/runs/47098090522).

## Conditional argument and obligations

| Component | Argument within the tested boundary | Open obligation |
| --- | --- | --- |
| Public arithmetic | Verification checks the public encoded transition against the circuit with the declared field and rounding rules. Independent golden vectors check bounded agreement. | Audit non-wrap bounds, canonical parsing, complete constraints and setup assurance for the exact relation. |
| Private transition | The statement binds the selected context and model/data digest under the commitment and proof-system assumptions. The verifier consumes a trusted expected context supplied by its caller. | Establish commitment entropy, binding and hiding assumptions, enforce authenticated expected state, and review the complete constraint and replay behavior. |
| Protected aggregation | Proof admission, recipient share verification, reconstruction and release are separate boundaries with declared participant and authority assumptions. | Review cross-layer composition, role views, setup and key lifecycle, durable rollback behavior, and full-observer privacy. |
| Model certificates and history | Tests cover the named endpoint or adapter, and the ideal history reference checks connected state under an ideal verifier. | Generality, authenticated provenance and production history agreement require additional implementation and evidence. |
| Release | Source and artifact digest matching has a bounded synthetic test. A tagged hosted release also requires an authorized environment and verified signed attestations. | Obtain independent review, real authorization and clean release verification against the actual protected tag. |

The [protocol contract](../specifications/protocol-v1.md) defines the
observer and trust settings. The [public assurance statement](assurance.md)
covers the security claim boundary. PR #163 fixes the independent reviewer’s
candidate at `b602197104d810bc1a41a2ea24085b25484272b7`. It includes the setup,
code and lock inventory, reproduction commands and blank finding and
disposition templates. It still needs an independent reviewer and
same-revision written disposition.
[Review packet PR #163](https://github.com/FZKML/fzkml/pull/163).

## Publication and reproduction

The manifest gate for [release evidence](REPRODUCE.md) has been exercised
locally against synthetic inputs. Successful local integrity checks do not
create a hosted release attestation. The evidence publication policy remains
proposed with no recorded human approval. A pending scientific bundle fails
the normal public-output gate. Preserve failures and unavailable results in
local records, and retain approved assets separately from short-lived
workflow artifacts. The maintainer’s [release policy](../RELEASING.md) lists
the approval and digest requirements.

The [model reproduction record](MODEL-CERTIFICATE-FOLLOWUP.md) documents a
fresh checkout and locked proof verification. The main CPU workflow
exercises the metadata-only reproduction path. The model command remains
a separate local CPU workload. The claim-linked preview and CI job summary
have their own proposed integrations in #153 and #173.
[Release and scheduled-lane audit](CI-INTEGRATION-AUDIT.md),
[Claim report PR #153](https://github.com/FZKML/fzkml/pull/153),
[Job summary PR #173](https://github.com/FZKML/fzkml/pull/173).

## Open acceptance criteria

| Issue | On main at the audit | Remaining |
| --- | --- | --- |
| #21 | Family matrix, payload types and unproved steps. Scoped synthetic references and implemented relations have separate sources. | Bind model version and declared initialization in every supported backend message. General family capability and other modes remain unverified or unsupported. |
| #23 | Versioned threat contract and named relation/observer boundaries. | Independent review of concrete setup, composition, arithmetic, authentication and recovery obligations. |
| #24 | Public assurance statement with registry and scope links. | Reviewed release-specific assurance statement and independently recorded disposition. |
| #25 | Proposed release policy, digest guard and protected workflows. | Identified authorization, exact approved bundle and actual hosted publication verification. |
| #107 | Candidate implementation and functional tests. | PR #163 and actual independent appointment, findings and remediation verification. |
| #108 and #120 | CI-25 synthetic gate and claim preview code. | Integrate the pinned evidence renderer, review exact manuscript mappings and retain approved artifacts. Eighteen of 23 historical claims still lack execution evidence. All 23 await independent review. |
| #149 | Both named gates entered main in #140 and passed on the audited SHA. | Land the offline reachability reporter in #174. The audited required-check policy lists governance and DCO. |
| #41 | Synthetic source and digest verification, including missing-artifact rejection. | Protected tag and approved evidence with signed attestations and independent retrieval. |
| #43 | Fresh-checkout model reproducer and local verification receipt in merged #171. | Hosted fresh model reproduction and approved long-term retention of release evidence. |

The subsequent main checkout `7a0f7457be694f066e08320f8fd134bfadeb8916`
added synthetic snapshot replay and passed CI-14 and CI-15. The job logs
identify that exact checkout. The catalog above retains its original audit
revision, and #174 records both observations.
[Main CPU run](https://github.com/FZKML/fzkml/actions/runs/47103069025).

On that newer commit the clean-checkout reproduction completed locally with
the pinned Python, Rust and uv. It created and reverified a fresh 128-byte
proof for each of `ridge-statistics-v1` and `fixed-factor-v1`. The recorded
negative-case rejection counts were 15 and 13. The manifest was bound to
the source and the `model-capacity-1.0.0` fixture
`0fa76ec2d6c6aa98f6095dce4f7d246aafc9ce8a435e7e7eb079b27671987584`.
The local manifest digest was
`b551dd33e2d9a4067182448f21c653d15f1b438ecb40515724c798b14394bd0a`.
The local verification receipt digest was
`1e514cb6d92c0f373eb3c9fdd5e8cb3826bced61741c17c5901c4f7d1f202ae8`.
New keys and fresh runtime measurements can produce different file hashes.

```sh
./scripts/reproduce-models "$PWD/reports/assurance-main-reproduction"
```

The run retained the manifest, results, verification receipt, and log
locally. Publication approval remains false and hosted clean model
reproduction is still pending.

## Dependency admission checks

| Candidate | Observed blocker | Regression evidence still needed |
| --- | --- | --- |
| PyO3 0.30.1 on PR #136, head `68ce4a6041d3e43cdbc0ff91689eff29da8ba22f` | On the hosted merge checkout `b12051f`, Rust rejected three calls to `Python::allow_threads`. The candidate failed compilation before a usable wheel could be exercised. | Port to the reviewed detach API, verify the module's code generation, import and public bindings with the pinned Python and maturin, and exercise concurrent call behavior. Run fresh genuine proof generation and verification, including negative cases. |
| ark-bn254 0.6.0 on PR #138, head `34ea14fdc225905f38987f60b3d35d9bf076a9fc` | On checkout `5ff8fbf`, the 0.6 field and curve types failed the 0.5 trait bounds used by the circuit and verifier. The build did not reach proof generation. | Evaluate the arkworks stack as a compatible set. Compare constraint/public-input behavior, canonical proof/key serialization and retained proof verification. Regenerate and check fresh proofs with independent goldens and mandatory negative cases. |

The candidate lockfiles corroborate the build failures. PyO3 moves its macro
and build-configuration crates to 0.30.1. The arkworks candidate retains
Groth16 and R1CS 0.5 while resolving both 0.5 and 0.6 field and curve crates.
Both candidates also had governance and DCO failures. Neither has successful
end-to-end upgrade evidence. Existing dependency lock, workflow digest,
security and proof checks remain admission requirements.
[PyO3 CI](https://github.com/FZKML/fzkml/actions/runs/47094314178/job/144211103729),
[PyO3 migration guide](https://github.com/PyO3/pyo3/blob/main/guide/src/migration.md),
[arkworks CI](https://github.com/FZKML/fzkml/actions/runs/47094289616/job/144211019742),
[ark-bn254 dependency manifest](https://docs.rs/crate/ark-bn254/0.6.0/source/Cargo.toml).

The other open updates cover the CodeQL action (#157), the release
attestation action (#137), and Python type stubs (#134 and #135). Their
observed PR checks include failures. A workflow action update also needs
an exact workflow review and digest refresh. An attestation update needs
the actual hosted signing and verification path. Type-stub updates need
locked dependency inventory and static checking. The proof migration
results above do not certify any of these candidates.
