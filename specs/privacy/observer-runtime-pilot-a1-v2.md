# Who holds what in a pilot-a1 run, current runtime (FZK-R024, #52; S02-E1 a)

Table: `specs/privacy/observer-runtime-pilot-a1-v2.json`. Code:
`src/fzkml_transcript/run_observers.py`. Tests: `tests/test_run_observers.py`, and the real runs
of the disclosure harness (`canary-harness-v2.md`).

`observer-views-pilot-a1-v1.json` describes the runtime of 2026-12-04. The publication policy
and the FZK-R069 review packet pin its digest, so it stays unchanged. This table extends it.

## What is no longer true in version 1

| Observer | Item | v1 | Now |
| --- | --- | --- | --- |
| client | weighted sum | visible in its status view | not visible |
| operator | weighted sum | visible in the status view | not in status; the demo console still prints it |
| public | weighted sum | in the published file (F1) | not published; the model still limits it to a few values (F5) |
| recipient | packet shares | stored in plaintext | stored sealed; the key lies next to the store for the same OS user |
| client | its three sealed frames | not listed | kept in `run/client-retry/` until `client-forget` (PR #432, not on `main`) |
| operator | role stdout and stderr | not listed | kept in `run/output/` |

## Who can compute what

This is exact linear algebra over the values each role holds in a released round. "Minimal"
means that no smaller subset is enough.

| Value | Minimal sets of colluding roles |
| --- | --- |
| weighted sum S | coordinator; authority; auditor; any two recipients; all three clients |
| one client's update | that client; any two recipients; the other two clients with the coordinator, authority or auditor |

So the coordinator together with **one** recipient learns S and no single update. The public and
the operator learn neither exactly. Tests check the result against a search over concrete
sharings that uses no linear algebra.

**Not covered:** range effects (a sum of ±136 fixes all three updates), the released model, what
an update reveals about a client's inputs, commitments and proofs (#107), and timing.

## Provers and what they see

The witness is `x`, `y` and two commitment blinds (`aggregation::Witness`).

| Prover | One prover sees | What protects the client | In this runtime |
| --- | --- | --- | --- |
| trusted cluster | the full witness | trust in its own machine and administrators | yes: each client proves in its own process |
| outsourced prover | the full witness | trust in the operator, or a checked attestation | no |
| collaborative provers | one secret share each | security of the multi-party protocol, and too few provers colluding | no |

Zero knowledge hides the witness from whoever checks the proof. It does not hide it from
whoever makes the proof. In the collaborative case, the client has to build the shares itself.

All other roles run on the single trusted host of the local round.

The table separates roles, not users. The host user can read every key and store, so it learns
everything.

## The four undecided public fields (#219)

`observer-publication-proposal-v1.json` holds the exact edits that mark `model`, `denominator`,
`accountant_root` and `timing` as not public, and the digest of the resulting table. **It is not
applied.** It needs the recorded DEC-9 answer. After that, the same change refreshes the digest in
`ci/publication-policy-round-v1.json` and in the FZK-R069 packet. No further field is published.

## Limits

* Declared holders of honest processes. A compromised role can copy what it holds.
* Only files left by a demo run. Process memory, sockets, swap and deleted blocks are out.
* The disclosure harness also scans a rotated setup, ledger copies and operator output. Retired,
  pending and abandoned authority keys fall under the general row `setup-keys` (`setup/keys/*.key`). Who
  keeps a retired key is an open decision (#346).
* No DP mechanism runs, so nothing here is a differential-privacy statement.
* No independent security review (DEC-10 is open).
