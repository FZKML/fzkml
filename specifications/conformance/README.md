# Capability, arithmetic and connected-history reconciliation

Original engineering evidence for #21, #34 and #51. Reviewed on 2026-12-01.
Current `main` is `1a8192fb1552ae4e124ef305841e81f540079d43` (governance only).
This specification follows the authoritative registry branch at
`aa29909b7c498e3376f49849f6cf1e9dd235af82`; executable sources remain in
[PR #75](https://github.com/FZKML/fzkml/pull/75) at
`9af2c3d46af36e29766e24596b51c54a2fdcc3ba` and
[PR #70](https://github.com/FZKML/fzkml/pull/70) at
`859c3128538d2070067ff536b68bffa18b9be147`. Their current heads and issue/PR
comments were read. #69/#72/#73/#121/#124, the independent numeric contract,
and linked prerequisite issue specifications were also inspected. These changes
are specification metadata, documentation and reference checks only. No runtime
interface or shared workflow change is proposed; s01 coordination is required
before any future adapter/interface change.

## #21 — Configuration capability evidence

The [configuration supplement](../../experiments/m0/capability-evidence-v1.json)
records two configurations without changing the historical 12-family/6-mode M0
plan. The prior semantic validator allowed a family cell to become `implemented`
with no implementation evidence (reproduced after refreshing its content hash).
The new check rejects this broad promotion. It also binds each configuration to
its retained observation's source, content digest, execution mode and evidence
kind. Regression tests reject promotion, reference-to-proof relabeling and source
substitution. Content consistency is not independent review or proof authenticity.

| Configuration | Supported function / mode | Evidence scope and excluded inference |
| --- | --- | --- |
| `fzk-private-2.0.0` / `fzknum-1.0.0` | CPU BN254 Groth16, three ordered clients, one scalar feature/sample each, fixed16, one stateless SGD step at rate 1/4, ties-even divisions and full-state weighted aggregate. | Actual proof generation/verification plus bounded circuit/oracle checks at the pinned source. Prover sees all three synthetic witnesses; public counts, parent value and output remain visible. No four-client M0 adoption, general training, real participation, aggregate privacy, DP or security review. |
| `protocol-reference-v1` | Python complete-state/certificate path checks, fixed four-client M0 state, ideal membership verifier and optional in-memory trusted CAS. | Connected-state control/reference checks and synthetic fork/withholding counterexamples. No actual proof verification, cryptographic certified-history composition, durable authority or deployment guarantee. |

The proof's context binds model/preprocessing/initialization/optimizer IDs and the
parent receipt/value; the initial private weight equals the public parent value
in-circuit. Only full-state payloads are supported. Native tests already reject
moving rounding across the state/delta boundary (2 versus 1) and continuing a
valid output 34 as a next initial value outside [-32,32]. The reference binds
complete public state roots but assumes that its ideal verifier validates the
intended edge. It does not prove numerical training or initialization provenance.
Unproved preprocessing, feature extraction, optimization, randomness and lineage
are listed separately in both catalog rows. No mode/claim status is promoted.

Outstanding: configuration-specific independent review and deployment composition;
additional runtime configurations need their own source/evidence entries. This
sampled inventory does not certify every branch or turn family-level targets into
implemented modes. Keep #21 open.

## #34 — Independent arithmetic coverage

Use the exact source pinned above; do not reuse old PR #75 v1 envelope/constraint
counts for the current v2 configuration. The independent Python oracle uses
`Fraction` and stdlib serialization, never imports Rust or circuit helpers. Rust
uses checked bounded integer arithmetic; constraints use finite-field gadgets.
They share the declared contract and vectors, not an oracle implementation.
Native witness generation and circuit code are in the same crate: this is
three-way implementation conformance, not three independent security reviews.

| Fixture / check | Expected | Observed | Unsupported or unestablished |
| --- | --- | --- | --- |
| `numeric-v1`: five named boundary/golden cases plus 256 seed-20261124 cases | All 261 Python exact outputs equal Rust outputs and satisfy the public/private constrained relations | All agree; golden output 9, local states [10,10,6] | Exhaustive input-domain proof; different shapes/scales/optimizers |
| Native `conformance.py --extra-random 32`, seed 20261125 | 293 accepted; 11 invalid wire cases reject | 293 accepted / 11 rejected | These extra 32 are not the private audit's differently seeded cases |
| `private_conformance.py`, seed 20261126 | 261 shared + 32 private-audit cases satisfy constraints | 293 satisfied; fixed circuit shape | This audit checks constraint satisfaction, not 293 independently generated Groth16 proofs |
| Native rounding grid n=-32..32, d=1..16 | 1,040 results equal exact Fraction RNE including signed ties | 1,040 agree; -6/4=-2, -2/4=0, 6/4=2 | Grid is not the complete intermediate domain; wider behavior needs range reasoning |
| `numeric-v1.invalid_hex` | Empty, truncated, trailing, wrong header/shape, ±33, i64 minimum, count 0/5/u32 maximum reject | 11/11 rejected by Python and native decoder | Out-of-domain witnesses are rejected before private circuit audit; no alternate float wire format |
| Existing Rust canonical-context and parser/subgroup tests | Canonical roundtrip; altered length/config/points/subgroup fail | Existing release tests pass | Framing acceptance is weaker than arithmetic representability; v2 context permits parent ±80 but prepare/circuit require initial ±32 |
| Existing Rust remainder/zero-divisor/range mutants | Missing bounds admit counterexamples; actual bounded gadget rejects | Existing release tests pass | This is a targeted underconstraint audit, not a completeness or soundness proof |
| Existing state/delta and continuation regressions | Full state 2 differs from parent+rounded delta 1; output 34 cannot continue unchanged | Existing release tests pass | No silent clipping, widening, resetting or equivalence to M0 half-up |
| Python float conversion contract | Exact binary-rational quantization; NaN/Inf/out-of-range reject | Focused stdlib boundary check passes | No fresh wheel/FFI/PyTorch/GPU run in this pass; those have separate #72 evidence |

Canonical numeric wire is 84 bytes, signed little-endian i64, no padding, counts
u32 in 1..4. Endianness is explicit; the existing #72 mutation harness detects a
big-endian decoder using the shared golden fixtures. No new arithmetic fixture is
needed for this pass: signed ties, boundary values, encodings, remainder range,
state/delta and continuation cases already exist. The historical mutation receipt
is not relabeled as a newly run mutant build. Native negative tests and literal
endian checks are reproduced here. Numeric bounds and no-wrap rationale remain
in the pinned `specs/NUMERIC-CONTRACT.md` and S03 relation descriptor.

Reproduce in a clean checkout of PR #75's pinned SHA (Rust 1.85.1, locked deps):

```sh
cargo build --release --locked -p fzkml-core --bins
python scripts/conformance.py target/release/fzkml-contract --extra-random 32
python scripts/private_conformance.py target/release/fzkml-private
cargo test --release --locked -p fzkml-core --lib
target/release/fzkml-private smoke 32
```

The smoke performs genuine proofs, altered-statement rejection, a two-transition
native chain and 32 seeded byte mutations. Its times are single synthetic local
diagnostics, not a performance comparison. The retained observations name this
source and literal outputs. There is no production setup ceremony, general
cryptographic audit, FFI/compiler/platform matrix or formal arithmetic proof.
The independent fzknum specification is distinct from manuscript/M0 two-feature,
four-client half-up arithmetic. Keep #34 open for those review/integration gaps.

## #51 — Joining accepted steps into one history

The invariant checked by `fzkml_protocol.histories.assess` is a path from an
externally trusted genesis: each retrievable certificate hashes to its supplied
ID, names exactly the preceding and following complete-state roots, preserves
session/policy/relation/key epoch/ordered roster, advances sequence and model
version by one, and appends exactly one unique release ID to the ledger root.
The explicit verifier must return Boolean `True` for that exact certificate.
A different valid certificate for a different parent cannot bridge the path.
The entire path is validated before the optional ledger selects its edges.

The ordinary fixture is [(8,4), (6,5), (5,5)] at versions/sequences [0,1,2], with
release IDs [], [step1], [step1,step2]. These model values are deliberately supplied
synthetic states, not claimed numerical training outputs. Two certificates are
available to a deliberate ideal membership oracle. The existing `assess` entry
point returns local valid, connected, ledger-selected, available and
observed-complete. The full states, roots and certificate IDs are retained in
[history-observation-v1.json](history-observation-v1.json).

```sh
# In the S03 specification checkout; argument is clean pinned PR70 source.
python specifications/conformance/history_check.py /path/to/pr70-checkout
# In that PR70 checkout:
PYTHONPATH=.:src python -m unittest tests.test_protocol_privacy.HistoryTests -v
PYTHONPATH=.:src python -m fzkml_protocol --check --output /tmp/new-history-output
```

All seven existing history tests pass; retained observation regeneration agrees.
The disconnected-valid-edge fixture rejects, both alternative locally valid
histories remain globally unresolved without selection, one trusted ledger selects
one and reports conflict for the other, and withheld certificate bytes yield
unavailable/stalled. A recreated ledger accepts a previously conflicting history:
this explicitly demonstrates the missing durability assumption.

Local validity does not imply global non-equivocation. `TrustedLedger` is one
locked in-memory authority. Deployment must authenticate trusted genesis and
verifier inputs, persist accepted edges before acknowledgement, recover them
atomically with anti-rollback protection, and make certificates available. A
quorum alternative requires independently reviewed identity/intersection,
anti-double-sign and timing/liveness assumptions; a quorum formula alone is not
an implementation. Fixed roster, empty optimizer, no key rotation and at most
1,000 transitions are model limits. Existing native two-step proofs are separate
evidence, not an adapter connecting that backend to this four-client model.
Keep #51 open for genuine verifier integration for this profile, durable authority,
certificate dissemination and independent distributed/protocol review.

The focused float/endian reproduction (stdlib oracle and the same native CLI,
inside the pinned PR #75 checkout) is:

```sh
python - <<'PY'
import math, subprocess
from reference.numeric import quantize, encode, decode
assert [quantize(x) for x in [-2.0, 2.0, -0.03125, 0.03125, 0.09375]] == [-32, 32, 0, 0, 2]
for x in [math.nan, math.inf, -math.inf, 2.1, -2.1]:
    try:
        quantize(x)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid float accepted')
raw = encode(8, [16, -8, 24], [16, -16, 8], [1, 2, 1])
bad = raw[:16] + raw[16:24][::-1] + raw[24:]
try:
    decode(bad)
except ValueError:
    pass
else:
    raise AssertionError('big-endian weight accepted')
r = subprocess.run(['target/release/fzkml-contract', 'evaluate'],
                   input=bad.hex().encode() + b'\n', capture_output=True)
assert r.returncode != 0
PY
```

Retained [proof-observation-v1.json](proof-observation-v1.json) records the actual
v2 proof smoke and arithmetic outputs: 196,140 constraints, 102 public fields,
128 proof bytes and 652 envelope bytes. The smoke checks 18 changed statement
fields, 32 seeded byte mutants, fresh allowed proofs and a two-step native chain.
Its CLI does not retain proof/key bytes, so this JSON is an execution receipt,
not a portable cryptographically re-verifiable artifact. Reproduction generates
fresh local setup/proofs; timings and digests will differ. The history receipt is
deterministic and can be compared byte-for-byte. The catalog's hashes bind these
observations; no publication approval or scientific evidence status is inferred.

For the new registry validation and its three regression checks, run from the
S03 checkout:

```sh
PYTHONPATH=.:src python -m unittest tests.test_research -v
PYTHONPATH=.:src python scripts/check_research.py
./scripts/validate
```
