# FZK-R044: HE and MPC-assisted product replay

Baseline reviewed before edits: merged PR126 head45345c6b5b0d222fe43979b90eaa4a8edec651dc.
Its HE and collaborative adapter files are unchanged on this branch. The current
S02 integration branch has identical adapter/runtime-lock bytes. This is one
public synthetic arithmetic subroutine a=3,b=11,y=33, not a training benchmark.
The historical HE baseline remains at evidence/s02/m4-local-v1/run.json, clean
source6ce9767228fe6d9755fd818dd70b47ef7eeb9e56. No historical timing is relabeled
as a new run or transferred to a different relation.

## What matches and what does not

An existing REAL adapter uses pinned coCircom0.10.0/REP3/Groth16, not the tiny
F17 sharing illustration. Independent parsing of the actual R1CS/witness checks
[1,33,3,11], one multiplication constraint over BN254 Fr, two private inputs,
zero public input variables and one public output33. Small fixture operands
match exact integer multiplication without wrap. The existing Paillier path
uses2048-bit keys, encrypts3, exponentiates by helper coefficient11, and decrypts33.
Both can be run on this numerically matched public synthetic fixture.

The existing adapter consumes the COMPLETE supplied witness, including y=33.
It does not implement secure multiplication followed by opening an initially
unknown product. Thus strict MPC evaluation is unsupported; the real proof replay
is supplementary diagnostics, not the HE-equivalent evaluation row.

This is NOT a fully matched protected input/verification contract. HE's helper
knows b. The MPC circuit treats b as a private witness input; the verifier sees
only y and cannot authenticate b=11 or a=3. A proof of some factors of33 is not
a proof about independently authorized original operands, and that circuit has
no signed-range constraint. The replay harness/dealer knows the exact pinned
witness, including b; declaring11 public in this synthetic run does not add a
public coefficient constraint to the existing R1CS. There is also no existing
standalone evaluate-and-open adapter with the HE ownership/output-opening API.
These strict configurations are explicitly unsupported, even though the numeric
product replay is available. No equivalent privacy/security guarantee is claimed.

The minimum missing strict adapter interface is:

- Public context/relation ID and AUTHORIZED b=11, integer domains |a|,|b|<=32,
  |y|<=1024, owner/recipient policy and input commitment/version.
- Owner-provided shares of a, public b, fixed field/signed decoding and range
  enforcement. Setup/dealer assumptions and authenticated private channels must
  be declared, with<=1 passive corruption of three workers or a new reviewed model.
- `evaluate(context, shares_of_a) -> output_shares` followed by
  `open_to(authorized_recipient) -> y`, with measured message/byte/opening phases.
- If publicly verified computation is required, a revised proof relation/key
  binding that PUBLIC coefficient/context, authorized input commitment and y,
  plus appropriate integer range constraints. A serialization-only adapter or
  hash outside the circuit cannot fill the gap.

Proposed concrete boundary (not an implemented wire profile): input owner supplies
`a:i64le` (8 bytes, [-32,32]); context includes `b:i64le`, recipient/session IDs,
authorized input commitment, fixed relation/version and policy digest. Encode
signed x as x for x>=0, otherwise p-|x| in BN254 Fr; require canonical32-byte
field elements and enforce the signed domains. Each of3 workers receives its
replicated two-share input view, never a supplied y witness. Evaluation produces
output shares; opening returns `y:i64le` (8 bytes, [-1024,1024]) to the context's
recipient with a context-bound receipt. The exact serialized share format and
commitment/opening protocol must be implemented and reviewed; existing upstream
.shared witness files are NOT this new input API. Optional proof must publicly
bind b/context, authorized input and y. Until then no strict matching evaluation
cost, communication/opening cost or publicly verified input-binding cost exists.

Implementing that interface/proof is a prerequisite for a strict HE/MPC input-
binding comparison; this pass does not silently modify peer circuits.

## Costs and interpretation

HE records fresh key generation, encryption/input preparation, public-exponent
computation and decryption/output recovery separately. Its cold/online fields
are CALCULATED sums of separately measured phase clocks. A measured whole-call
clock also includes malleation and malformed-ciphertext negatives, so it must
not be mistaken for the four-phase operational sum. Two512-byte ciphertext
payloads/one logical round trip are calculated encoding/flow counts; no HE
network or communication latency is measured. No zero communication time is
invented. Keys, ciphertexts and random tapes are not retained.

MPC records dealer witness splitting, concurrent proof+split wall, complete
wrapper wall, actual verifier duration, output-file read/parse and framed TCP
bytes. Per-worker backend proving-kernel clocks/RSS are diagnostics. Proving
kernels include communication waits; they are not pure arithmetic CPU clocks.
`proof_and_split_wall - split_seconds` is a CALCULATED residual including process,
relay, IO, computation and communication—not an independently measured compute
or communication phase. Split, verifier and artifact-read clocks can be shown
separately, but subtracting overlapping clocks does not produce pure communication
latency. Exclusive communication seconds and protocol rounds remain null.
The wrapper includes relay drain/teardown and verification. Reading the public
output artifact is NOT a separately instrumented MPC output-opening protocol.
Test SRS/key loading, process startup and IO are not a measured new ceremony.

There are three fresh repetitions with no exclusions and no injected network
delay. Loopback bytes exclude IP/link headers; HE calculated payloads and MPC
measured TCP traffic are different categories. Different assurance/work means
no speedup ratio, matched security level or statistical performance conclusion.
OS randomness, scheduling and page caches are uncontrolled; timings vary.

## Trust and observers

| Role | View/assumption |
| --- | --- |
| HE client/decryptor | Knows a, complete secret key and y; can decrypt any ciphertext it sees. Fixture b is public. |
| HE helper | Knows b, Enc(a), Enc(a*b). No HE integrity/range/computation proof or threshold key. |
| MPC synthetic dealer/harness | Sees the complete PUBLIC witness, all shares/files and local traffic. Not independent private input owners. |
| One passive worker | Holds two replicated additive shares per witness value; confidentiality is conditional on honest threshold and private authenticated channels. |
| Two-worker coalition | Can reconstruct witness; outside allowed threshold. Active security unsupported. |
| Verifier | Public33, proof, test key. Does not verify original3/11, input ownership or range. |
| Relay | Sees raw framed traffic. The installed backend uses plain TCP; this local replay supplies no authenticated private transport. |
| Setup | Pinned public test SRS/zkey; no reviewed ceremony or toxic-waste destruction evidence. |

The product and either nonzero operand determine the other operand; none of these
paths hides implications of its authorized output. The original variable-time
Python Paillier reference is unaudited. Its valid ciphertext malleation33→34 is
accepted by HE and caught only by the independent synthetic oracle. In contrast,
wrong public output34 is rejected by the real Groth16 verifier for the retained
proof. These are different assurance properties, not equivalent tests.

Hardware attestation remains **not-run**: no enclave, real quote/certificate chain,
measurement binding, verifier or trust root is present. `--require-attestation`
returns unsupported/exit2, never a mock pass. Missing optional MPC runtime/assets
is recorded as unsupported while retaining HE results; a failed real MPC replay
is failed, never reclassified as a successful proof.

## Reproduce and remaining acceptance criteria

From a locked Python3.11.14 checkout, install the optional backend only if absent:

```
.venv/bin/python scripts/bootstrap_s02_protected.py
PYTHONPATH=.:src .venv/bin/python scripts/run_s02_he_mpc.py .tools/fresh-he-mpc --repetitions 3
```

Bootstrap uses the existing pinned external source/archive/package locks and may
need network access. The comparison uses the existing installed runtime and
three localhost worker processes. No binary, upstream GPL source, shares, keys,
private configs or arbitrary logs are redistributed. Only schema-valid metrics
and allowed public proof/output JSON are retained. A fresh output directory is
required; raw failures remain explicit. Schema: schemas/s02-he-mpc-comparison-1.0.0.json.

Covered #82 slice: actual HE and numeric-fixture MPC proof replay, raw setup/work/
byte/output observations, exact input/output comparison and a disclosure matrix.
Remaining: strict public coefficient/authorized input binding and standalone MPC
opening interface, authenticated distributed private channels/owners, separated
communication/pure computation/ceremony measurements, real attestation and
independent security/domain review. Attestation is a different trust model,
not an encrypted computation proof. No scientific or issue status is promoted.
