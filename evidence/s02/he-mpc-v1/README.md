# #82 clean-source raw measurements

Tested source:d7b80275fb0d0602a6f9c833d000a17a155ac7ac, clean at run start.
Raw SHA256:468afb909d6774f0777c14c7f93ed75847a40df300fb31a8a6a77923def8b3db. Three fresh repetitions, no exclusions, same PUBLIC synthetic
3/11/33 fixture. Python/runtime/platform and code/lock/binary/relation hashes
are recorded in run.json. Keys, ciphertexts, private shares/configs and arbitrary
backend logs are not retained. Only3 verified public proof/output pairs are
archived by the explicit public_proofs allowlist; the adapter's retained_artifacts
hash map describes backend workdir outputs, not additional archive files.

## Comparison by support and trust

| Configuration | Setup | Computation | Communication | Output recovery | Support |
| --- | --- | --- | --- | --- | --- |
| Paillier2048 evaluation | fresh measured keygen | measured Enc(3)^11; encryption separate |1024 calculated payload bytes; network latency unmeasured | measured decrypt33 | Available, unaudited variable-time local reference; no computation proof |
| MPC evaluation/open matching HE API | — | — | — | — | UNSUPPORTED: existing adapter consumes full supplied witness including33; no evaluate/open API |
| REP3/Groth16 supplied-witness proof diagnostics | measured dealer split; public test SRS reused | joint proof/communication wall residual; pure compute unisolated |2720 measured framed TCP bytes each; exclusive latency unisolated | artifact read/parse only, not protocol opening; verifier separate | Available numeric constraint replay, not HE-equivalent evaluation/input binding |
| Public-b11/authorized-original-input proof binding | — | — | — | — | UNSUPPORTED: revise relation/key to bind public coefficient/context and authorized input commitment/ranges |
| Hardware-attested execution | — | — | — | — | NOT-RUN: no real enclave/quote chain/verifier/trust root |

## Raw seconds, in repetition order

| Path | Setup | Input preparation | Computation or joint work | Output / verification | End-to-end scope |
| --- | --- | --- | --- | --- | --- |
| HE0 | 1.804986458 | encrypt 0.099317875 | exponent 0.000240625 | decrypt 0.097665875 | 2.002210833 calculated operational phase sum |
| HE1 | 0.870654125 | encrypt 0.108224417 | exponent 0.000255083 | decrypt 0.107536167 | 1.086669792 calculated operational phase sum |
| HE2 | 2.659773875 | encrypt 0.108313375 | exponent 0.000269750 | decrypt 0.106660833 | 2.875017833 calculated operational phase sum |
| proof0 | split 0.004919459 | included in joint work | 0.013911083 calculated wall after split | parse 0.000048083; verify 0.009048625 | 0.126109292 measured wrapper |
| proof1 | split 0.005185917 | included in joint work | 0.026581500 calculated wall after split | parse 0.000037958; verify 0.006339958 | 0.136066875 measured wrapper |
| proof2 | split 0.004448667 | included in joint work | 0.026335542 calculated wall after split | parse 0.000029292; verify 0.006552750 | 0.135437417 measured wrapper |

Displayed decimals are rounded renderings of the raw second clocks. Joint work
is a residual, not pure computation; it overlaps communication. MPC wrapper
includes relay shutdown/drain/IO and verification; these columns are not disjoint
and must not be added. No normalized speedup or same-assurance claim is made.
HE logical two-message/one-roundtrip and1024-byte counts are calculated local
flow accounting, not observed network throughput/latency. MPC protocol rounds,
exclusive communication, pure compute and output-opening costs remain unmeasured.
No SRS ceremony is measured. The real verifier rejected wrong output34; HE valid
malleation33→34 was accepted by HE and detected only by the synthetic oracle.

3 new contract tests,16 pipeline tests, governance, Ruff/format and strict mypy
pass locally. Actual3 MPC proofs verified on the installed pinned runtime.
Bootstrap is optional existing external setup, not an automatic PR CI install.
The strict missing interface and participant/collusion/visibility matrix are in
experiments/s02-he-mpc/README.md. Hardware attestation remains pending. New
contribution DCO authorization is pending review of this #82 continuation;
no sign-off is fabricated. No merge/scientific status promotion requested.
