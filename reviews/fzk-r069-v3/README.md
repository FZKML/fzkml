# Independent review packet v3

Candidate `69378c0797e6f249aaacdeede034381c8b14fa37` is the main pilot-a1
receipt-v1 starting point. Its observer contract includes the landed #249
reference integration. The v2 protocol and runtime stack still await
integration. Select and hash that source in its own packet once the
maintainer identifies the final configuration.

The [historical packet](../fzk-r069-v2/README.md) retains candidate
`b602197104d810bc1a41a2ea24085b25484272b7` and origin
`468ef1a36a0cc1af7926753a542b675b4aba8814`. Its functional receipt
remains evidence for that candidate. This packet does not attach new
functional runs or an independent disposition.

## Configuration and reproduction

The [profile](../../specs/profiles/pilot-a1.json) pins relation ID
`94ef9d86671a50935b00a9d0462aa4d26e8a3f4de13fa1cf0e30bc83acb2afc6`.
The [aggregation relation](../../specs/aggregation-v1.json) exposes the
context, parent, output commitment and data commitment to a BN254 Groth16
verifier. The bounded witnesses and commitment blindings are private. It
uses scale 16, nearest-ties-to-even, input range `[-32,32]`, output range
`[-80,80]`, weights `[1,4]`, and dense full-state sharing. The setup is
operator-generated. The declared deployment assumes the issuer and single
non-rollbackable authority are trusted, the coordinator is honest but
curious, and at most one of three recipients colludes. The one-host fixture
does not demonstrate deployment role independence.

At the candidate SHA, the bounded verifier corpus includes a checked-in
valid envelope and wrong-key, stale-parent, profile, version, trailing-byte
and size negatives. The [receipt contract](../../specs/run/receipt-v1.json)
describes independent caller trust anchors, exact OS-03 verifying-key
identity, the signed authority chain, per-contribution proof checks and
threshold reconstruction. Exit codes are 0 accepted, 3 rejected and 2 for
usage or I/O errors. The separate process uses the Rust core shared with the
producer. The observer reference checks the declared synthetic projection.

From a clean checkout of the candidate, with the pinned toolchain and
locked dependencies, run the bounded checks below. Record actual exits,
tool versions and any unavailable fixture against that SHA.

```sh
CARGO_BUILD_JOBS=2 RAYON_NUM_THREADS=2 cargo test --locked --release \
  -p fzkml-core --test verify_cli
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_release_identity.py
PYTHONPATH=src uv run --locked python -m unittest discover -s tests -p test_observer_views.py
```

Validate this packet from the branch containing the packet and with the
candidate Git object available.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.pilot_review_packet
```

The command verifies source identities and artifact byte digests, and
requires review to remain pending.

## Reviewer-owned records

Use the [packet obligations](packet.json) to investigate whether the range
and rounding circuit matches the arithmetic contract, whether authenticated
key and receipt inputs bind the same release, whether role views match their
declared allowances, and which crash and rollback assumptions are still
required. The reviewer should have Groth16/R1CS, finite-field arithmetic,
Rust cryptography and protocol composition expertise.

| Finding field | Reviewer records |
| --- | --- |
| Identity | Exact candidate SHA above, reviewer identity and conflicts, date, obligation ID and source path/line. |
| Severity | Critical, high, medium, low or informational, with impact and affected assumptions. |
| Reproduction | Commands, fixture and exact evidence digests with observed results. |
| Disposition | Open, fixed, refuted or deferred, with rationale, unresolved obligations and limits. |
| Remediation | Fix SHA, targeted regression receipt and independent verification disposition. |

The maintainer still needs to appoint an independent reviewer. No outside
recipient or distribution approval has been recorded.
