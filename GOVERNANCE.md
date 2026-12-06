# Governance and review

## Authority and decisions

Consenting maintainers are recorded in MAINTAINERS.md. Routine changes need a
maintainer review, passing applicable checks, and documented validation. Authors
do not approve their own security-sensitive changes. Release authority belongs
to a listed maintainer after the release checklist and required reviews pass.

Protocol, cryptography, privacy, learning-validity, provenance-policy, or review
control changes need a public design issue stating the alternatives, assumptions,
affected claims, validation plan, and decision rationale. A qualified reviewer
independent of the author must approve security-sensitive changes. Cross-domain
changes need evidence of review for each affected domain. No such independent
reviewer is currently appointed; these changes wait rather than bypass review.

For contested protocol decisions, record objections and seek an independent domain
review. The maintainer records the resolution and dissent with a rationale; absent
adequate review or consensus on security assumptions, keep existing behavior and
defer the change. Conduct matters use the private route in CODE_OF_CONDUCT.md.

Maintainers join only with explicit consent, demonstrated contribution/review
capacity, a recorded appointment decision, and verified repository permissions.
Departures and succession require a recorded handover of review/release/security
responsibilities, contact routes, and access. If the sole maintainer is unavailable,
releases pause; contributors may propose a successor or maintain a clearly labeled
fork, but cannot claim existing authority without an authorized transfer.

## Review configuration

Once present on the default branch, `.github/CODEOWNERS` routes owner review for protocol,
cryptography, learning, claims, provenance, and CI paths, including CODEOWNERS itself.
GitHub uses the last matching pattern. Multiple owners on one line allow **any one**
of them to satisfy a code-owner approval; they do not require every listed owner.
The independent/domain review requirement above is a separate review rule.

Before merging this foundation, configure protection or a ruleset for `main`:
require PRs, one approving review, code-owner review, stale approval dismissal,
resolved conversations, and `governance` plus `dco` status checks. Restrict bypass
and direct pushes, including administrators where available. Changes to CODEOWNERS,
workflow files, governance policy, and validators require independent review.
DEC-2 (2026-12-04): no reviewer independent of the authors is appointed. The
maintainer reviews workflow changes and the OS-27/OS-28 protocol designs; this is
recorded as maintainer review, and the independent-review requirement stays unmet.
Do not mark the control active merely because the files exist.

`docs/FOUNDATION-EVIDENCE.md` records actual configuration verification and gaps.
Test ownership through a PR touching a protected path, inspect requested
reviewers and CODEOWNERS errors, and confirm a missing review/check prevents merge.
Repeat after owner, access, ruleset, or workflow changes. A local syntax check
cannot establish GitHub access or protected-branch behavior.

## Releases

A release sign-off records the exact commit/tag, actual passing checks, claim
status, known limitations, provenance/terms review, archive contents, contact
readiness, independent approvals, and citation version/date. Do not release while
mandatory review or reporting-channel verification remains pending. Announce
scientific results only to the extent supported by linked evidence.

## Pilot readiness and operating-system coordination

No multi-institution trial or scale claim starts until the maintainer signs
`governance/pilot-readiness-v1.json` (#213). The checklist names participating
institutions and their signed authorization, data rights and release audience, an
independent reviewer and the reviewed commit, the registered profile ID, the
threat model copied from the profile file, the incident owner and contact, four
separately measured cost rows (client, recipient, verifier, proof generation),
a rollback plan, and separate training-client and recipient rosters with their
operators. `uv run --locked python scripts/check_governance.py --pilot-readiness
governance/pilot-readiness-v1.json` fails while any entry is empty or TBD, when a
recipient is identified with a training client, or when a multi-institution
recipient is operated by a client or coordinator operator. A complete checklist is
an administrative record, not a security or privacy finding.

The runtime-scope decision is ADR-003 (`docs/ADR-003-RUNTIME-SCOPE.md`, DEC-4).
`governance/os-epic-v1.json` lists every operating-system issue with one stage,
entry condition, exit test and owner; `scripts/check_os_epic.py` checks it offline
and, given an issue export, that every `[OS-nn]` issue appears exactly once.
