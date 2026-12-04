# Independent cryptography and arithmetic review packet v2

**Candidate: `b602197104d810bc1a41a2ea24085b25484272b7`. Status: pending independent review.**

This expands the v1 packet from PR133 without changing its candidate. It is a
maintainer-review draft, not an audit, endorsement or production release label.
No reviewer is appointed or contacted. External distribution/assignment requires
maintainer approval. Test success cannot change this status.

The machine-readable [packet](packet.json) fixes the exact configuration,
statements, arithmetic assumptions, verifier behavior and 37 public artifact
hashes/immutable links. It covers only these three relations:

| ID | Statement under review | Boundary |
| --- | --- | --- |
| R-PUBLIC | Exact three-client one-step fixed16/RNE update and weighted aggregate with bounded intermediates | All inputs and output public; no replay/authentication service |
| R-PRIVATE-SHA256 | Same arithmetic plus SHA256 commitments to constrained model/data witnesses and context | Trusted expected context/commitments; output is proved, not a preselected utility target |
| R-PROTECTED-VSS | Private local step bound to Pedersen output/data commitments, then VSS delivery and threshold aggregate | Three clients/recipients, threshold2; proof verification alone does not establish admission, consumption or availability |

Review the [arithmetic fields and full statements](packet.json), not this summary
alone. Input w/x/y are [-32, 32], counts 1–4, output/update [-80, 80]. RNE uses
Euclidean n=dq+r with 0 ≤ r < d and rounds exact ties to even. Every integer-to-field
and scalar interpretation needs a non-wrap/range argument. A valid one-step
32→34 result does not authorize a second step under the unchanged input bound 32.
RNE(.5)=0/RNE(1.5)=2 also requires care in translation/sensitivity arguments.

The private verifier compares the independently supplied ExpectedTransition's
context and commitments; it does not independently preselect output. Reusing a
valid proof may pass cryptographic verification; consumption is separately
stateful. The aggregation verifier additionally composes signatures, fixed
roster/weights/root, recipient openings, availability and durable release state.
Those obligations must be audited separately. Coordinator clean-sum disclosure,
one corrupt recipient, trusted issuer/authority/private delivery assumptions and
all-three-before-freeze/two-for-release availability restrictions remain explicit.

No review coverage extends to ridge/adapters, other backends/shapes, M0's distinct
half-up/two-feature relation, later commits, real data/identity/utility, DP,
production setup, malicious rollback or consensus. This candidate uses local
randomized research setup and a custom Pedersen H derivation, not an RFC 9380
suite or an asserted 128-bit security level. The reviewer must supply/check the
concrete proof-system/library/group/composition assumptions; no formal reduction
is invented by this packet.

## Applying the review to a release candidate

Start with the pinned commit and dependency inventory in the packet. Record
the compiler, lockfiles and proof relation used for each finding. If the
release candidate differs, compare its reachable implementation and
dependencies with the pinned candidate. Mark each reviewed obligation as
carried forward with a written rationale or reopened with a named change.
A dependency migration that changes proof encodings, keys, arithmetic or
the binding interface reopens the affected obligations. Preserve the
original candidate and disposition in the review record.

The packet contains no recorded vulnerability findings. The volatile
private-transition consumption state, custom generator derivation, trusted
release authority and restricted observer/collusion model are explicit
scope limitations and review obligations. Ask which limitations prevent the
proposed release scope and record the answer against a checklist item and
exact code revision. Route any confirmed sensitive vulnerability through
the repository's private disclosure process.

## Clean reproduction

From a clean checkout of this packet branch, with pinned uv 0.9.11,
Python 3.11.14 and Rust 1.85.1 installed:

```sh
./scripts/review-packet verify
./scripts/review-packet reproduce --output "$PWD/reports/review107"
```

The reproduction driver clones a fresh detached candidate checkout and asserts
its exact SHA and clean source before/after. It runs locked release core tests,
builds the three native CLIs, compares Python/Rust numerical goldens, audits the
private circuit, generates/verifies a real private proof, and executes one
three-client threshold aggregation fixture. It also checks RNE ties and the
32→34 successor-domain boundary. Cargo build workers and per-proof Rayon pools
are bounded to 2; the Rust test harness retains its normal concurrency, including
intentional adversarial thread/process tests. Set `RUST_TEST_THREADS=1` for a
lower-memory sequential replay. Individual commands have bounded timeouts. Tools
and command exits/log hashes are recorded. Missing tools, failing commands or
unavailable artifacts fail the reproduction. No mocked/skipped
proof may substitute for these steps. Compilation/setup and bounded tests are
functional evidence, not security or external-review certification.

Bootstrap from a new machine by installing Python 3.11.14, installing uv with the
candidate's hash-locked tools-requirements.txt, and using the candidate's checked
scripts/install-rust-toolchain if Rust 1.85.1 is absent. The checker never changes
locks/tool pins. No paid/GPU jobs or branch settings are involved.

Reproduction output is private local working material by default. Do not send
SQLite state, private openings, secret keys, setup secrets or private manuscript
content. Only public source/fixtures and sanitized functional receipts belong in
a review handoff. No private manuscript is needed or included.

## Local functional reproduction

The [sanitized functional receipt](functional-reproduction.json) records a clean
local reproduction of the candidate above using Rust 1.85.1, Python 3.11.14 and
uv 0.9.11. All seven commands exited successfully. The public oracle comparison
accepted 261 cases, rejected 11 out-of-domain cases and checked 1,040 rounding
cases. The private circuit comparison satisfied 293 cases against the independent
Python oracle. A fresh genuine private proof verified; all 12 statement
substitutions, wrong expectations, replay and 256 malformed-envelope cases were
rejected as expected. The three-client threshold fixture returned model 9 and
matched the reference. RNE ties and the 32→34/re-admission boundary also passed.

These counts describe bounded functional checks. They do not establish
cryptographic security, production readiness or independent review. The receipt
pins the driver and packet hashes and contains sanitized command/log hashes;
random proof bytes and raw log hashes need not recur on a new run. The synthetic
SQLite state, private openings, raw timing logs and secret material are excluded.

## Reviewer checklist and dispositions

Copy [checklist.json](checklist.json), [finding.template.json](finding.template.json)
and [disposition.template.json](disposition.template.json) into reviewer-owned
working files. Every entry remains bound to the candidate SHA above. The blank
templates are not findings or review evidence. Checklist obligations A01–R01
cover encoding/ranges, RNE, non-wrap, domain re-admission, Groth16/setup,
commitment entropy/binding, Pedersen composition, verifier expectations,
identity/population, consumption/crash semantics, observer privacy/availability
and release scope. Record source path/line, severity, rationale, reproduction,
unresolved obligations and targeted regression evidence for each finding.

Use critical/high/medium/low/informational severity and open/fixed/refuted/deferred
disposition. A refutation needs a written argument; a deferral needs an owner and
release limitation; a fix needs the remediation SHA and targeted regression plus
independent reverification. Code changes require a new candidate packet and
scope/digest comparison. A fix on a later SHA does not retroactively review this
SHA. A maintainer verifies the reviewer identity, independence/appointment and
written disposition before changing a review/release label. No script, green CI,
filled blank form or author self-review is that decision.

`./scripts/review-packet verify --require-reviewed` deliberately fails while this
packet is pending. Independent disposition and unresolved obligations remain
pending until an appointed independent reviewer records them. No reviewer is
assigned by this packet.

## Required expertise

A reviewer or complementary team needs practical Groth16/R1CS/arkworks and Rust
cryptography experience; finite-field/fixed-point and signed division/rounding
expertise; elliptic-curve subgroup/encoding/Pedersen/VSS knowledge; and protocol,
SQLite crash/replay, authorization and observer/privacy-composition expertise.
Require demonstrated work in these areas, conflict disclosures and agreement to
written severity findings/remediation verification before appointment. A separate
mathematical/scientific-claim review may be needed; no specialist firm's name or
academic endorsement is presumed.
