# ADR-003: Is a federated-run runtime repository scope?

Status: accepted on 2026-12-04 (option A).
Decision: in-scope
Decision record: https://github.com/FZKML/fzkml/issues/214#issuecomment-7421354034
Decision owner: repository maintainer (DEC-4).
Scope: #214 (OS-26); consumed by every OS issue listed in `governance/os-epic-v1.json`.
Process: the design-issue rule of `GOVERNANCE.md:10-15` and the decision process of #5.
This ADR changes none of #5's criteria and none of the M0–M6 milestone criteria.

## Question

The charter excludes the work today: "Networking, deployment, production
training … are outside the initial implementation scope" (`docs/CHARTER.md:13-15`).
The operating-system issue plan of 2026-12-03 (OS-01 #190 … OS-34 #221) proposes
a runtime that runs a federated round across separate processes, with an
operator CLI, durable recipients, backup and restore, key custody and a pilot
readiness gate. Before stages 3–5 of that plan start, the maintainer decides
whether that runtime belongs in this repository.

## Alternatives

| Option | Meaning | Consequence for the plan |
| --- | --- | --- |
| A. In scope | The repository hosts a research runtime for synthetic and pilot rounds, still labelled research-only. | Stages 1–5 proceed in this repository; the charter paragraph is amended to name the runtime and its limits. |
| B. Research library with a downstream runtime | The repository keeps protocol types, relations, verifiers and evidence; a separate repository owns processes, deployment and operations. | Stages 1–3 stay here (decisions, one synthetic multi-process demonstration, versioned protocol change, publication control); stage 4–5 items move to the downstream repository and are tracked there. |
| C. Defer | No runtime work beyond the stage-2 synthetic demonstration until a reviewer (DEC-10) is appointed. | Stages 1–2 proceed; stages 3–5 stay blocked. This is the state while the decision is open. |

## Assumptions

- A runtime in either location remains research software. Neither option asserts
  production readiness, an external audit, differential privacy or malicious-client
  robustness (`docs/CHARTER.md:21-22`).
- No independent reviewer is appointed (`GOVERNANCE.md:14-15`). Protocol,
  cryptography and workflow changes in any stage wait for one rather than bypass review.
- Stage 2 (one synthetic multi-process round, OS-10 … OS-13, OS-28, OS-31) is useful
  under every option: it is evidence for the existing M2 research issues (#46, #51).
- The epic records issue state only. A capability counts as delivered when it is on
  `main` and its stated exit test passes there, not when a session branch is green.

## Decision

On 2026-12-04 the maintainer chose option A: the repository hosts a research
runtime for synthetic and pilot rounds, still labelled research-only. Stages 3–5 of
the epic proceed in this repository. No dissent was recorded. The assumptions above
still hold: no reviewer independent of the authors is appointed (DEC-2 names the
maintainer as reviewer, which is not independent review), and nothing here asserts
production readiness, an external audit, differential privacy or malicious-client
robustness.

## Rationale for the interim state (superseded)

While DEC-4 is open the epic opens with the charter row marked `undecided` and
every stage-3, stage-4 and stage-5 item marked `blocked`
(`governance/os-epic-v1.json`, field `charter.blocked_stages`). Stage 1 and
stage 2 continue. `scripts/check_os_epic.py` fails when this ADR has no
`Decision:` line, when the recorded decision is not one of `in-scope`,
`downstream`, `deferred` or `undecided`, or when a blocked stage carries an
unblocked item while the decision is `undecided` or `deferred`.

## Recording the decision

The maintainer replaces `Decision: undecided` with `in-scope`, `downstream` or
`deferred`, adds the date and the decision record (an issue comment URL on #214),
updates `charter.status` in `governance/os-epic-v1.json`, and amends the charter
paragraph that links this ADR. Dissent, if any, is recorded here with its rationale
(`GOVERNANCE.md:17-20`).

## Limitations

An ADR records a decision. It does not appoint a reviewer, an approver or an
operator, and it is not evidence that any runtime capability exists.
